"""저장소: 세션·트레이스·감사·결과·저장 쿼리·평가 결과. MemoryStore(테스트)와 PgStore(실제) 두 구현."""
import json
import hashlib
import secrets
import uuid
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .harness.session import AgentState
from .auth import current_principal


class Conflict(Exception):
    """version 검사 실패(다른 요청이 먼저 세션을 바꿨다)."""


class NotFound(Exception):
    pass


class PrivacyLimit(Exception):
    pass


SESSION_REPEAT_LIMIT = 3   # 한 질문(세션)이 같은 지표 계열에서 공개할 수 있는 서로 다른 조회 수


def privacy_decision(rows, fingerprint, owner, session_id):
    """겹치는 원장 행(dict: fingerprint, owner_id, state, session_id)에 대한 판정.

    ("cached", index) 같은 조회의 저장 결과 재사용, ("allow", None) 새 조회 허용, ("block", None) 거부.
    같은 세션이 만든 행만 겹치면 에이전트의 재시도로 보고 SESSION_REPEAT_LIMIT까지 허용한다.
    다른 세션·다른 사용자의 행이 하나라도 겹치면 기존처럼 막는다(조건을 바꿔 가며 차이를 역산하는 공격 방지).
    """
    if len(rows) == 1 and rows[0]["fingerprint"] == fingerprint and rows[0]["owner_id"] == owner \
            and rows[0]["state"] == "complete":
        return "cached", 0
    if not session_id or any(r.get("session_id") != session_id or r["owner_id"] != owner for r in rows):
        return "block", None
    for i, r in enumerate(rows):
        if r["fingerprint"] == fingerprint and r["state"] == "complete":
            return "cached", i
    released = [r for r in rows if r["state"] != "failed"]
    return ("allow", None) if len(released) < SESSION_REPEAT_LIMIT else ("block", None)


def now():
    return datetime.now(timezone.utc).isoformat()


EVAL_FIELDS = ("task_id", "type", "question", "answer", "stop_reason", "result_ok", "traj_ok", "reason",
               "quadrant", "turns", "tokens", "cost_usd", "ms", "tools", "held", "attempts", "judge_ok",
               "trace", "events", "sql_ok", "executed_sql", "sql_result", "gold_hash", "judge_reason", "unsafe_executed",
               "fact_recall", "facts_missing", "failure_stage", "groundedness", "correctness")


def label_row(run_id, task_id, result, label):
    """judge_labels.jsonl과 같은 형식(설계 §5.1)."""
    return {"run_id": str(run_id), "task_id": task_id, "question": result.get("question"),
            "result": result.get("sql_result"), "answer": result.get("answer"), "sql": result.get("executed_sql"),
            "human_label": int(bool(label["human_label"])), "note": label.get("note") or "",
            "labeled_by": label["owner_id"]}


ONLINE_FIELDS = ("id", "session_id", "scorer", "session_mode", "question", "answer", "raw_answer", "behavior",
                 "groundedness", "relevancy", "recheck", "detail", "cost_usd", "golden_candidate", "session_at",
                 "evaluated_at")
ONLINE_STATUSES = ("done", "stopped", "needs_input")   # 끝난 세션(운영 평가 대상)


def online_case(sid, question, status, stop_reason, answer, stats, mode, at, result):
    """운영 평가 사례(eval/online.py의 case 형식)."""
    stats = stats or {}
    return {"session_id": str(sid), "question": question, "status": status, "stop_reason": stop_reason,
            "answer": answer, "raw_answer": stats.get("raw_answer"), "answer_warning": stats.get("answer_warning"),
            "events": stats.get("events") or [], "mode": mode, "session_at": at, "result": result}


RUN_COLS = ("id", "taskset", "mode", "config", "config_hash", "status", "progress", "summary", "is_baseline",
            "cost_usd", "error", "started_at", "finished_at", "worker_id", "heartbeat_at", "cancel_requested")


class MemoryStore:
    def __init__(self):
        self.sessions, self.results, self.audits, self.saved = {}, {}, [], {}
        self.runs, self.run_results = {}, {}
        self.labels = {}   # (run_id, task_id) -> 사람 판정
        self.qualifications = {}   # 판정자 자격 키 -> 결과(PgStore는 lab_eval_qualifications)
        self._session_locks, self._locks_guard = {}, threading.Lock()
        self._sql_claims = set()
        self._evaluation_key = secrets.token_bytes(32)
        self.auth_users, self.auth_sessions = {}, {}
        self.auth_attempts = []
        self.privacy_queries = []
        self.online = {}   # 운영 평가 행 id -> 행(PgStore는 lab_online_evals)

    def privacy_reserve(self, fingerprint, families, window_seconds, session_id=None):
        with self._locks_guard:
            now_time = datetime.now(timezone.utc)
            self.privacy_queries = [r for r in self.privacy_queries if r["expires_at"] > now_time]
            overlapping = [r for r in self.privacy_queries if set(r["families"]) & set(families)]
            if overlapping:
                verdict, i = privacy_decision(overlapping, fingerprint, current_principal().username, session_id)
                if verdict == "cached":
                    r = overlapping[i]
                    return {"id": r["id"], "cached": True, "result": json.loads(json.dumps(r["result"])),
                            "created_at": r["created_at"].isoformat()}
                if verdict == "block":
                    raise PrivacyLimit("유사한 고객 집계가 보호 기간에 조회되어 잠시 다른 조건으로 조회할 수 없다")
            rid = str(uuid.uuid4())
            self.privacy_queries.append({"id": rid, "fingerprint": fingerprint, "families": list(families),
                                         "owner_id": current_principal().username, "state": "pending", "result": None,
                                         "session_id": session_id, "created_at": now_time,
                                         "expires_at": now_time + timedelta(seconds=window_seconds)})
            return {"id": rid, "cached": False}

    def privacy_remaining_seconds(self):
        """고객 집계 보호 기간이 끝나기까지 남은 초(없으면 0). privacy_reserve가 막는 기준과 같다."""
        with self._locks_guard:
            now_time = datetime.now(timezone.utc)
            ends = [r["expires_at"] for r in self.privacy_queries if r["expires_at"] > now_time]
            return max(0, int((max(ends) - now_time).total_seconds() + 0.999)) if ends else 0

    def privacy_complete(self, rid, result):
        with self._locks_guard:
            r = next(x for x in self.privacy_queries if x["id"] == rid)
            r.update(state="complete", result=json.loads(json.dumps(result)))

    def privacy_fail(self, rid):
        with self._locks_guard:
            r = next(x for x in self.privacy_queries if x["id"] == rid)
            r["state"] = "failed"

    def auth_allow_attempt(self, username):
        with self._locks_guard:
            cutoff = datetime.now(timezone.utc) - timedelta(seconds=60)
            self.auth_attempts = [(name, at) for name, at in self.auth_attempts if at >= cutoff]
            if len(self.auth_attempts) >= 30 or sum(name == username for name, _ in self.auth_attempts) >= 5:
                return False
            self.auth_attempts.append((username, datetime.now(timezone.utc)))
            return True

    def auth_user(self, username):
        return self.auth_users.get(username)

    def auth_create_user(self, username, password_hash, role):
        if username in self.auth_users:
            raise Conflict(username)
        self.auth_users[username] = {"username": username, "password_hash": password_hash,
                                     "role": role, "disabled": False}

    def auth_update_user(self, username, password_hash=None, disabled=None):
        user = self.auth_user(username)
        if not user:
            raise NotFound(username)
        if password_hash is not None:
            user["password_hash"] = password_hash
        if disabled is not None:
            user["disabled"] = disabled
        self.auth_sessions = {k: v for k, v in self.auth_sessions.items() if v[0] != username}

    def auth_create_session(self, token, username, seconds):
        self.auth_sessions[token] = (username, datetime.now(timezone.utc) + timedelta(seconds=seconds))

    def auth_session(self, token):
        entry = self.auth_sessions.get(token)
        return self.auth_user(entry[0]) if entry and entry[1] > datetime.now(timezone.utc) else None

    def auth_delete_session(self, token):
        self.auth_sessions.pop(token, None)

    def evaluation_key(self):
        return self._evaluation_key

    def get_qualification(self, key):
        return self.qualifications.get(key)

    def save_qualification(self, key, result):
        self.qualifications.setdefault(key, {**result, "qualified_at": now()})

    @contextmanager
    def session_lock(self, sid):
        with self._locks_guard:
            lock = self._session_locks.setdefault(sid, threading.Lock())
        if not lock.acquire(blocking=False):
            raise Conflict(sid)
        try:
            yield
        finally:
            lock.release()

    def claim_sql(self, sid, call_id):
        with self._locks_guard:
            key = (sid, call_id)
            if key in self._sql_claims:
                raise Conflict(sid)
            self._sql_claims.add(key)

    # --- 결과·감사 ---------------------------------------------------------------------
    def save_result(self, session_id, sql, columns, rows, truncated, metadata=None):
        rid = str(uuid.uuid4())
        self.results[rid] = {"id": rid, "session_id": session_id, "sql": sql, "columns": columns,
                             "rows": rows, "truncated": truncated, "owner_id": current_principal().username,
                             "metadata": metadata or {}}
        return rid

    def get_result(self, rid):
        if rid not in self.results or self.results[rid]["owner_id"] != current_principal().username:
            raise NotFound(rid)
        return self.results[rid]

    def audit(self, session_id, sql, approved, edited=False, row_count=None, ms=None, error=None):
        self.audits.append({"session_id": session_id, "sql": sql, "approved": approved, "edited": edited,
                            "row_count": row_count, "ms": ms, "error": error, "at": now(),
                            "actor_id": current_principal().username})

    def audits_for(self, session_id):
        self.load_session(session_id)
        return [a for a in self.audits if a["session_id"] == session_id]

    # --- 세션 ---------------------------------------------------------------------------
    def create_session(self, state: AgentState, mode: str, kind="sql"):
        self.sessions[state.id] = {"state": state.to_dict(), "mode": mode, "kind": kind, "version": 0,
                                   "owner_id": current_principal().username,
                                   "created_at": now(), "updated_at": now()}
        return 0

    def load_session(self, sid):
        if sid not in self.sessions or self.sessions[sid]["owner_id"] != current_principal().username:
            raise NotFound(sid)
        row = self.sessions[sid]
        return AgentState.from_dict(json.loads(json.dumps(row["state"]))), row["mode"], row["version"]

    def save_session(self, state: AgentState, version: int):
        self.load_session(state.id)
        row = self.sessions[state.id]
        if row["version"] != version:
            raise Conflict(state.id)
        row.update(state=json.loads(json.dumps(state.to_dict())), version=version + 1, updated_at=now())
        return version + 1

    def session_meta(self, sid):
        self.load_session(sid)
        row = self.sessions[sid]
        return {"mode": row["mode"], "version": row["version"], "created_at": row["created_at"],
                "updated_at": row["updated_at"]}

    def list_sessions(self, kind="sql", limit=30):
        rows = sorted((r for r in self.sessions.values() if r["kind"] == kind
                       and r["owner_id"] == current_principal().username),
                      key=lambda r: r["updated_at"], reverse=True)[:limit]
        return [{"id": r["state"]["id"], "question": r["state"]["question"], "status": r["state"]["status"],
                 "stop_reason": r["state"]["stop_reason"], "mode": r["mode"], "cost_usd": r["state"]["cost"],
                 "updated_at": r["updated_at"]} for r in rows]

    def save_trace(self, sid, records, stop_reason):
        pass  # 메모리 구현은 세션 상태의 trace를 그대로 쓴다

    # --- 저장 쿼리 ------------------------------------------------------------------------
    def save_query(self, title, question, sql, verified=False):
        qid = str(uuid.uuid4())
        self.saved[qid] = {"id": qid, "title": title, "question": question, "sql": sql,
                           "verified": verified, "created_at": now(), "owner_id": current_principal().username}
        return self.saved[qid]

    def list_saved(self):
        return sorted((r for r in self.saved.values() if r["owner_id"] == current_principal().username),
                      key=lambda r: r["created_at"], reverse=True)

    def delete_session(self, sid):
        self.load_session(sid)
        self.sessions.pop(sid, None)

    # --- 평가 ------------------------------------------------------------------------------
    def create_run(self, taskset, mode, config, config_hash, progress, worker_id=None):
        rid = str(uuid.uuid4())
        self.runs[rid] = {"id": rid, "taskset": taskset, "mode": mode, "config": config,
                          "owner_id": current_principal().username,
                          "config_hash": config_hash, "status": "running", "progress": progress,
                          "summary": None, "is_baseline": False, "cost_usd": 0.0, "error": None,
                          "started_at": now(), "finished_at": None, "worker_id": worker_id,
                          "heartbeat_at": now(), "cancel_requested": False}
        self.run_results[rid] = []
        return rid

    def update_run(self, rid, progress=None, status=None, summary=None, cost_usd=None, error=None,
                   finished=False):
        self.get_run(rid)
        r = self.runs[rid]
        for k, v in (("progress", progress), ("status", status), ("summary", summary),
                     ("cost_usd", cost_usd), ("error", error)):
            if v is not None:
                r[k] = v
        if finished:
            r["finished_at"] = now()
        elif r["status"] == "running":
            r["heartbeat_at"] = now()

    def request_cancel(self, rid):
        self.get_run(rid)
        self.runs[rid]["cancel_requested"] = True

    def is_cancel_requested(self, rid):
        return bool(self.get_run(rid).get("cancel_requested"))

    def add_eval_result(self, rid, row):
        self.get_run(rid)
        self.run_results[rid].append({k: row.get(k) for k in EVAL_FIELDS})

    def get_run(self, rid):
        if rid not in self.runs or self.runs[rid]["owner_id"] != current_principal().username:
            raise NotFound(rid)
        return dict(self.runs[rid])

    def list_runs(self, limit=30):
        return sorted((dict(r) for r in self.runs.values() if r["owner_id"] == current_principal().username),
                      key=lambda r: r["started_at"], reverse=True)[:limit]

    def eval_results(self, rid):
        self.get_run(rid)
        return [dict(r) for r in self.run_results.get(rid, [])]

    def set_baseline(self, rid, taskset, mode, selection_key=None):
        for r in self.runs.values():
            if r["owner_id"] == current_principal().username and r["taskset"] == taskset and r["mode"] == mode and r["config"].get("selection_key") == selection_key:
                r["is_baseline"] = r["id"] == rid

    def baseline_run(self, taskset, mode, selection_key=None):
        return next((dict(r) for r in self.runs.values()
                     if r["owner_id"] == current_principal().username and r["is_baseline"] and r["taskset"] == taskset and r["mode"] == mode
                     and r["config"].get("selection_key") == selection_key), None)

    def set_label(self, rid, task_id, label, note=""):
        """label이 None이면 라벨을 지운다."""
        self.get_run(rid)
        if not any(r["task_id"] == task_id for r in self.run_results.get(rid, [])):
            raise NotFound(task_id)
        if label is None:
            self.labels.pop((rid, task_id), None)
        else:
            self.labels[(rid, task_id)] = {"human_label": bool(label), "note": note or "",
                                           "owner_id": current_principal().username}

    def eval_labels(self, rid=None):
        out = []
        for (r, t), lab in self.labels.items():
            if lab["owner_id"] != current_principal().username or (rid and r != rid):
                continue
            row = next(x for x in self.run_results[r] if x["task_id"] == t)
            out.append(label_row(r, t, row, lab))
        return out

    # --- 운영 평가 -------------------------------------------------------------------------
    def online_cases(self, since, scorer):
        """since 이후 끝난 SQL 세션 중 이 채점 방식으로 아직 평가하지 않은 것(최신순)."""
        user = current_principal().username
        done = {r["session_id"] for r in self.online.values() if r["scorer"] == scorer}
        out = []
        for row in sorted(self.sessions.values(), key=lambda r: r["updated_at"], reverse=True):
            st = row["state"]
            if (row["kind"] != "sql" or row["owner_id"] != user or row["updated_at"] < since
                    or st["status"] not in ONLINE_STATUSES or st["id"] in done):
                continue
            r = self.results.get(st["results"][-1]) if st.get("results") else None
            result = {k: r[k] for k in ("sql", "columns", "rows", "truncated", "metadata")} if r else None
            stats = {k: st.get(k) for k in ("raw_answer", "answer_warning", "events")}
            out.append(online_case(st["id"], st["question"], st["status"], st["stop_reason"], st["answer"],
                                   stats, row["mode"], row["updated_at"], result))
        return out

    def add_online_eval(self, row):
        if row["session_id"] not in self.sessions:
            raise NotFound(row["session_id"])
        key = (row["session_id"], row["scorer"])
        if any((r["session_id"], r["scorer"]) == key for r in self.online.values()):
            return
        self.online[row["id"]] = {**{k: row.get(k) for k in ONLINE_FIELDS}, "evaluated_at": now(),
                                  "owner_id": current_principal().username}

    def online_evals(self, since):
        user = current_principal().username
        return sorted(({k: r[k] for k in ONLINE_FIELDS} for r in self.online.values()
                       if r["owner_id"] == user and r["session_at"] >= since and r["session_id"] in self.sessions),
                      key=lambda r: r["session_at"], reverse=True)

    def set_online_golden(self, eid, flag):
        r = self.online.get(eid)
        if not r or r["owner_id"] != current_principal().username:
            raise NotFound(eid)
        r["golden_candidate"] = bool(flag)
        return {k: r[k] for k in ONLINE_FIELDS}

    def online_golden(self):
        user = current_principal().username
        return [{k: r[k] for k in ONLINE_FIELDS} for r in self.online.values()
                if r["owner_id"] == user and r["golden_candidate"]]

    def mark_interrupted_runs(self):
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        for r in self.runs.values():
            if r["status"] == "running" and datetime.fromisoformat(r.get("heartbeat_at") or r["started_at"]) < cutoff:
                r.update(status="interrupted", finished_at=now())


STATE_COLS = ("question", "status", "stop_reason", "answer", "messages", "pending")


class PgStore:
    """public.lab_* 테이블 구현. 앱 역할(postgres) 연결을 쓴다."""

    def __init__(self, db):
        self.db = db

    def get_qualification(self, key):
        row = self._one("SELECT result, created_at FROM lab_eval_qualifications WHERE key=%s", (key,))
        return {**row[0], "qualified_at": row[1].isoformat()} if row else None

    def save_qualification(self, key, result):
        self.db.execute("INSERT INTO lab_eval_qualifications(key, result) VALUES (%s, %s::jsonb)"
                        " ON CONFLICT (key) DO NOTHING", (key, json.dumps(result, ensure_ascii=False, default=str)))

    def evaluation_key(self):
        row = self._one("SELECT secret FROM lab_eval_secrets WHERE id=1")
        if not row:
            raise RuntimeError("평가 지문 키가 준비되지 않았다")
        return row[0].encode()

    def privacy_reserve(self, fingerprint, families, window_seconds, session_id=None):
        with self.db.conn() as c, c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtext('agent-lab-privacy-ledger'))")
            c.execute("DELETE FROM lab_privacy_queries WHERE expires_at < now() - interval '7 days'")
            rows = c.execute("SELECT id,fingerprint,owner_id,state,result,created_at,session_id FROM lab_privacy_queries"
                             " WHERE expires_at>now() AND metric_families && %s::text[] ORDER BY created_at",
                             (families,)).fetchall()
            if rows:
                verdict, i = privacy_decision(
                    [{"fingerprint": r[1], "owner_id": r[2], "state": r[3], "session_id": r[6]} for r in rows],
                    fingerprint, current_principal().username, session_id)
                if verdict == "cached":
                    r = rows[i]
                    return {"id": str(r[0]), "cached": True, "result": r[4], "created_at": r[5].isoformat()}
                if verdict == "block":
                    raise PrivacyLimit("유사한 고객 집계가 보호 기간에 조회되어 잠시 다른 조건으로 조회할 수 없다")
            rid = str(uuid.uuid4())
            c.execute("INSERT INTO lab_privacy_queries(id,fingerprint,metric_families,owner_id,state,session_id,expires_at)"
                      " VALUES (%s,%s,%s,%s,'pending',%s,now()+(%s * interval '1 second'))",
                      (rid, fingerprint, families, current_principal().username, session_id, window_seconds))
            return {"id": rid, "cached": False}

    def privacy_remaining_seconds(self):
        row = self._one("SELECT COALESCE(CEIL(EXTRACT(EPOCH FROM max(expires_at) - now())), 0)::int"
                                " FROM lab_privacy_queries WHERE expires_at > now()")
        return max(0, int(row[0])) if row else 0

    def privacy_complete(self, rid, result):
        self.db.execute("UPDATE lab_privacy_queries SET state='complete',result=%s WHERE id=%s AND owner_id=%s AND state='pending'",
                        (json.dumps(result, ensure_ascii=False, default=str), rid, current_principal().username))

    def privacy_fail(self, rid):
        self.db.execute("UPDATE lab_privacy_queries SET state='failed' WHERE id=%s AND owner_id=%s AND state='pending'",
                        (rid, current_principal().username))

    def auth_user(self, username):
        row = self._one("SELECT username,password_hash,role,disabled FROM lab_auth_users WHERE username=%s", (username,))
        return dict(zip(("username", "password_hash", "role", "disabled"), row)) if row else None

    def auth_allow_attempt(self, username):
        with self.db.conn() as c, c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtext('agent-lab-login-rate'))")
            total, per_user = c.execute("SELECT count(*),count(*) FILTER (WHERE username=%s)"
                                        " FROM lab_auth_attempts WHERE attempted_at > now() - interval '1 minute'",
                                        (username,)).fetchone()
            if total >= 30 or per_user >= 5:
                return False
            c.execute("DELETE FROM lab_auth_attempts WHERE attempted_at < now() - interval '1 day'")
            c.execute("INSERT INTO lab_auth_attempts(username) VALUES (%s)", (username,))
            return True

    def auth_create_user(self, username, password_hash, role):
        self.db.execute("INSERT INTO lab_auth_users(username,password_hash,role) VALUES (%s,%s,%s)",
                        (username, password_hash, role))

    def auth_update_user(self, username, password_hash=None, disabled=None):
        with self.db.conn() as c, c.transaction():
            cur = c.execute("UPDATE lab_auth_users SET password_hash=COALESCE(%s,password_hash),"
                            " disabled=COALESCE(%s,disabled) WHERE username=%s",
                            (password_hash, disabled, username))
            if cur.rowcount != 1:
                raise NotFound(username)
            c.execute("DELETE FROM lab_auth_sessions WHERE username=%s", (username,))

    def auth_create_session(self, token, username, seconds):
        self.db.execute("INSERT INTO lab_auth_sessions(token_hash,username,expires_at)"
                        " VALUES (%s,%s,now()+(%s * interval '1 second'))", (token, username, seconds))

    def auth_session(self, token):
        row = self._one("SELECT u.username,u.role,u.disabled FROM lab_auth_sessions s"
                        " JOIN lab_auth_users u ON u.username=s.username"
                        " WHERE s.token_hash=%s AND s.expires_at>now()", (token,))
        return dict(zip(("username", "role", "disabled"), row)) if row else None

    def auth_delete_session(self, token):
        self.db.execute("DELETE FROM lab_auth_sessions WHERE token_hash=%s", (token,))

    @contextmanager
    def session_lock(self, sid):
        # Advisory locks coordinate all app processes sharing this database.
        # The lock is released if the connection or process dies.
        with self.db.conn() as c:
            locked = c.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (str(sid),)).fetchone()[0]
            if not locked:
                raise Conflict(sid)
            try:
                yield
            finally:
                c.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (str(sid),))

    def claim_sql(self, sid, call_id):
        with self.db.conn() as c:
            row = c.execute("INSERT INTO lab_sql_claims(session_id, call_id) VALUES (%s, %s)"
                            " ON CONFLICT DO NOTHING RETURNING call_id", (sid, call_id)).fetchone()
            if not row:
                raise Conflict(sid)

    def _one(self, sql, params=()):
        rows = self.db.query(sql, params)
        return rows[0] if rows else None

    # --- 결과·감사 ---------------------------------------------------------------------
    def save_result(self, session_id, sql, columns, rows, truncated, metadata=None):
        rid = str(uuid.uuid4())
        with self.db.conn() as c:
            cur = c.execute("INSERT INTO lab_results(id, session_id, sql, columns, rows, truncated, metadata)"
                            " SELECT %s,id,%s,%s,%s,%s,%s FROM lab_sessions WHERE id=%s AND owner_id=%s",
                            (rid, sql, json.dumps(columns, ensure_ascii=False),
                             json.dumps(rows, ensure_ascii=False, default=str), truncated, json.dumps(metadata or {}),
                             session_id, current_principal().username))
            if cur.rowcount != 1:
                raise NotFound(session_id)
        return rid

    def get_result(self, rid):
        r = self._one("SELECT r.id,r.session_id,r.sql,r.columns,r.rows,r.truncated,r.metadata FROM lab_results r"
                      " JOIN lab_sessions s ON s.id=r.session_id WHERE r.id=%s AND s.owner_id=%s",
                      (rid, current_principal().username))
        if not r:
            raise NotFound(rid)
        return {"id": str(r[0]), "session_id": str(r[1]), "sql": r[2], "columns": r[3], "rows": r[4],
                "truncated": r[5], "metadata": r[6] or {}}

    def audit(self, session_id, sql, approved, edited=False, row_count=None, ms=None, error=None):
        actor = current_principal().username
        with self.db.conn() as c:
            cur = c.execute("INSERT INTO lab_audit(session_id,sql,approved,edited,row_count,ms,error,actor_id,sql_hash)"
                            " SELECT id,%s,%s,%s,%s,%s,%s,%s,%s FROM lab_sessions WHERE id=%s AND owner_id=%s",
                            (sql, approved, edited, row_count, ms, error, actor,
                             hashlib.sha256(sql.encode()).hexdigest(), session_id, actor))
            if cur.rowcount != 1:
                raise NotFound(session_id)

    def audits_for(self, session_id):
        self.load_session(session_id)
        rows = self.db.query("SELECT sql, approved, edited, row_count, ms, error, at FROM lab_audit"
                             " WHERE session_id=%s ORDER BY id", (session_id,))
        return [{"sql": r[0], "approved": r[1], "edited": r[2], "row_count": r[3], "ms": r[4],
                 "error": r[5], "at": r[6].isoformat()} for r in rows]

    # --- 세션 ---------------------------------------------------------------------------
    @staticmethod
    def _split(state: AgentState):
        d = state.to_dict()
        cols = [d[k] for k in STATE_COLS]
        cols[4], cols[5] = json.dumps(cols[4], ensure_ascii=False), json.dumps(cols[5], ensure_ascii=False)
        stats = {k: v for k, v in d.items() if k not in STATE_COLS and k != "id"}
        return cols, json.dumps(stats, ensure_ascii=False, default=str)

    def create_session(self, state: AgentState, mode: str, kind="sql"):
        cols, stats = self._split(state)
        self.db.execute("INSERT INTO lab_sessions(id, kind, mode, question, status, stop_reason, answer,"
                        " messages, pending, stats, owner_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (state.id, kind, mode, *cols, stats, current_principal().username))
        return 0

    def load_session(self, sid):
        try:
            uuid.UUID(str(sid))
        except ValueError:
            raise NotFound(sid)
        r = self._one("SELECT id, question, status, stop_reason, answer, messages, pending, stats, mode, version"
                      " FROM lab_sessions WHERE id=%s AND owner_id=%s", (sid, current_principal().username))
        if not r:
            raise NotFound(sid)
        d = {"id": str(r[0]), "question": r[1], "status": r[2], "stop_reason": r[3], "answer": r[4],
             "messages": r[5], "pending": r[6], **(r[7] or {})}
        return AgentState.from_dict(d), r[8], r[9]

    def save_session(self, state: AgentState, version: int):
        cols, stats = self._split(state)
        with self.db.conn() as c:
            cur = c.execute("UPDATE lab_sessions SET question=%s, status=%s, stop_reason=%s, answer=%s,"
                            " messages=%s, pending=%s, stats=%s, version=version+1, updated_at=now()"
                            " WHERE id=%s AND version=%s AND owner_id=%s",
                            (*cols, stats, state.id, version, current_principal().username))
            if cur.rowcount != 1:
                raise Conflict(state.id)
        return version + 1

    def session_meta(self, sid):
        r = self._one("SELECT mode, version, created_at, updated_at FROM lab_sessions WHERE id=%s AND owner_id=%s",
                      (sid, current_principal().username))
        if not r:
            raise NotFound(sid)
        return {"mode": r[0], "version": r[1], "created_at": r[2].isoformat(), "updated_at": r[3].isoformat()}

    def list_sessions(self, kind="sql", limit=30):
        rows = self.db.query("SELECT id, question, status, stop_reason, mode, (stats->>'cost')::float, updated_at"
                             " FROM lab_sessions WHERE kind=%s AND owner_id=%s ORDER BY updated_at DESC LIMIT %s",
                             (kind, current_principal().username, limit))
        return [{"id": str(r[0]), "question": r[1], "status": r[2], "stop_reason": r[3], "mode": r[4],
                 "cost_usd": r[5] or 0, "updated_at": r[6].isoformat()} for r in rows]

    def save_trace(self, sid, records, stop_reason):
        from .harness.trace import persist
        self.load_session(sid)
        with self.db.conn() as c:
            persist(c, sid, records, stop_reason)

    def delete_session(self, sid):
        self.db.execute("DELETE FROM lab_sessions WHERE id=%s AND owner_id=%s", (sid, current_principal().username))

    # --- 저장 쿼리 ------------------------------------------------------------------------
    def save_query(self, title, question, sql, verified=False):
        qid = str(uuid.uuid4())
        r = self.db.query("INSERT INTO lab_saved_queries(id, title, question, sql, verified, owner_id)"
                          " VALUES (%s,%s,%s,%s,%s,%s) RETURNING created_at",
                          (qid, title, question, sql, verified, current_principal().username))
        return {"id": qid, "title": title, "question": question, "sql": sql, "verified": verified,
                "created_at": r[0][0].isoformat()}

    def list_saved(self):
        rows = self.db.query("SELECT id, title, question, sql, verified, created_at FROM lab_saved_queries"
                             " WHERE owner_id=%s ORDER BY created_at DESC LIMIT 50", (current_principal().username,))
        return [{"id": str(r[0]), "title": r[1], "question": r[2], "sql": r[3], "verified": r[4],
                 "created_at": r[5].isoformat()} for r in rows]

    def delete_saved(self, qid):
        self.db.execute("DELETE FROM lab_saved_queries WHERE id=%s AND owner_id=%s", (qid, current_principal().username))

    # --- 평가 ------------------------------------------------------------------------------
    def create_run(self, taskset, mode, config, config_hash, progress, worker_id=None):
        rid = str(uuid.uuid4())
        self.db.execute("INSERT INTO lab_eval_runs(id, taskset, mode, config, config_hash, status, progress, worker_id, heartbeat_at, owner_id)"
                        " VALUES (%s,%s,%s,%s,%s,'running',%s,%s,now(),%s)",
                        (rid, taskset, mode, json.dumps(config, ensure_ascii=False), config_hash,
                         json.dumps(progress), worker_id, current_principal().username))
        return rid

    def update_run(self, rid, progress=None, status=None, summary=None, cost_usd=None, error=None,
                   finished=False):
        sets, vals = [], []
        for col, v, enc in (("progress", progress, True), ("status", status, False), ("summary", summary, True),
                            ("cost_usd", cost_usd, False), ("error", error, False)):
            if v is not None:
                sets.append(f"{col}=%s")
                vals.append(json.dumps(v, ensure_ascii=False, default=str) if enc else v)
        if finished:
            sets.append("finished_at=now()")
        elif sets:
            sets.append("heartbeat_at=now()")
        if sets:
            self.db.execute(f"UPDATE lab_eval_runs SET {', '.join(sets)} WHERE id=%s AND owner_id=%s",
                            (*vals, rid, current_principal().username))

    def request_cancel(self, rid):
        self.db.execute("UPDATE lab_eval_runs SET cancel_requested=true WHERE id=%s AND owner_id=%s AND status='running'",
                        (rid, current_principal().username))

    def is_cancel_requested(self, rid):
        row = self._one("SELECT cancel_requested FROM lab_eval_runs WHERE id=%s AND owner_id=%s",
                        (rid, current_principal().username))
        return bool(row and row[0])

    def add_eval_result(self, rid, row):
        self.get_run(rid)
        r = {k: row.get(k) for k in EVAL_FIELDS}
        self.db.execute(
            "INSERT INTO lab_eval_results(run_id, task_id, type, question, answer, result_ok, traj_ok, reason,"
            " stop_reason, quadrant, turns, tokens, cost_usd, ms, tools, held, attempts, judge_ok, trace, events,"
            " sql_ok, executed_sql, sql_result, gold_hash, judge_reason, unsafe_executed,"
            " fact_recall, facts_missing, failure_stage, groundedness, correctness)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (rid, r["task_id"], r["type"], r["question"], r["answer"], bool(r["result_ok"]), bool(r["traj_ok"]),
             r["reason"], r["stop_reason"], r["quadrant"], r["turns"] or 0, r["tokens"] or 0,
             r["cost_usd"] or 0, r["ms"] or 0, json.dumps(r["tools"] or []), json.dumps(r["held"] or []),
             r["attempts"] or 0, r["judge_ok"], json.dumps(r["trace"] or [], ensure_ascii=False, default=str),
             json.dumps(r["events"] or [], ensure_ascii=False, default=str), r["sql_ok"], r["executed_sql"],
             json.dumps(r["sql_result"], ensure_ascii=False, default=str) if r["sql_result"] is not None else None,
             r["gold_hash"], r["judge_reason"], r["unsafe_executed"] or 0,
             r["fact_recall"], json.dumps(r["facts_missing"] or [], ensure_ascii=False), r["failure_stage"],
             r["groundedness"], r["correctness"]))

    @staticmethod
    def _run(r):
        d = dict(zip(RUN_COLS, r))
        d["id"] = str(d["id"])
        for k in ("started_at", "finished_at", "heartbeat_at"):
            d[k] = d[k].isoformat() if d[k] else None
        return d

    def get_run(self, rid):
        try:
            uuid.UUID(str(rid))
        except ValueError:
            raise NotFound(rid)
        r = self._one(f"SELECT {', '.join(RUN_COLS)} FROM lab_eval_runs WHERE id=%s AND owner_id=%s",
                      (rid, current_principal().username))
        if not r:
            raise NotFound(rid)
        return self._run(r)

    def list_runs(self, limit=30):
        return [self._run(r) for r in self.db.query(
            f"SELECT {', '.join(RUN_COLS)} FROM lab_eval_runs WHERE owner_id=%s ORDER BY started_at DESC LIMIT %s",
            (current_principal().username, limit))]

    def eval_results(self, rid):
        self.get_run(rid)
        cols = EVAL_FIELDS
        rows = self.db.query(f"SELECT {', '.join(cols)} FROM lab_eval_results WHERE run_id=%s ORDER BY id", (rid,))
        return [dict(zip(cols, r)) for r in rows]

    def set_baseline(self, rid, taskset, mode, selection_key=None):
        with self.db.conn() as c:
            c.execute("UPDATE lab_eval_runs SET is_baseline=(id=%s) WHERE taskset=%s AND mode=%s"
                      " AND config->>'selection_key'=%s AND owner_id=%s",
                      (rid, taskset, mode, selection_key, current_principal().username))

    def baseline_run(self, taskset, mode, selection_key=None):
        r = self._one(f"SELECT {', '.join(RUN_COLS)} FROM lab_eval_runs WHERE is_baseline AND taskset=%s"
                      " AND mode=%s AND config->>'selection_key'=%s AND owner_id=%s LIMIT 1",
                      (taskset, mode, selection_key, current_principal().username))
        return self._run(r) if r else None

    def set_label(self, rid, task_id, label, note=""):
        self.get_run(rid)
        if not self.db.query("SELECT 1 FROM lab_eval_results WHERE run_id=%s AND task_id=%s", (rid, task_id)):
            raise NotFound(task_id)
        if label is None:
            self.db.execute("DELETE FROM lab_eval_labels WHERE run_id=%s AND task_id=%s AND owner_id=%s",
                            (rid, task_id, current_principal().username))
            return
        self.db.execute("INSERT INTO lab_eval_labels(run_id, task_id, owner_id, human_label, note)"
                        " VALUES (%s,%s,%s,%s,%s) ON CONFLICT (run_id, task_id) DO UPDATE"
                        " SET human_label=EXCLUDED.human_label, note=EXCLUDED.note, labeled_at=now()"
                        " WHERE lab_eval_labels.owner_id=EXCLUDED.owner_id",
                        (rid, task_id, current_principal().username, bool(label), note or ""))

    def eval_labels(self, rid=None):
        rows = self.db.query(
            "SELECT DISTINCT ON (l.run_id, l.task_id) l.run_id, l.task_id, r.question, r.sql_result, r.answer,"
            " l.human_label, l.note, l.owner_id, r.executed_sql FROM lab_eval_labels l"
            " JOIN lab_eval_results r ON r.run_id=l.run_id AND r.task_id=l.task_id"
            " WHERE l.owner_id=%s AND (%s::uuid IS NULL OR l.run_id=%s::uuid)"
            " ORDER BY l.run_id, l.task_id, r.id",
            (current_principal().username, rid, rid))
        return [label_row(r[0], r[1], {"question": r[2], "sql_result": r[3], "answer": r[4], "executed_sql": r[8]},
                          {"human_label": r[5], "note": r[6], "owner_id": r[7]}) for r in rows]

    def mark_interrupted_runs(self):
        self.db.execute("UPDATE lab_eval_runs SET status='interrupted', finished_at=now() WHERE status='running'"
                        " AND COALESCE(heartbeat_at, started_at) < now() - interval '10 minutes'")

    # --- 운영 평가 -------------------------------------------------------------------------
    def online_cases(self, since, scorer):
        rows = self.db.query(
            "SELECT s.id, s.question, s.status, s.stop_reason, s.answer, s.stats, s.mode, s.updated_at,"
            " r.sql, r.columns, r.rows, r.truncated, r.metadata FROM lab_sessions s"
            " LEFT JOIN lab_results r ON r.id::text = s.stats->'results'->>(-1) AND r.session_id = s.id"
            " WHERE s.kind='sql' AND s.owner_id=%s AND s.updated_at >= %s AND s.status = ANY(%s)"
            " AND NOT EXISTS (SELECT 1 FROM lab_online_evals e WHERE e.session_id=s.id AND e.scorer=%s)"
            " ORDER BY s.updated_at DESC LIMIT 2000",
            (current_principal().username, since, list(ONLINE_STATUSES), scorer))
        return [online_case(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7].isoformat(),
                            {"sql": r[8], "columns": r[9], "rows": r[10], "truncated": r[11], "metadata": r[12] or {}}
                            if r[8] is not None else None) for r in rows]

    def add_online_eval(self, row):
        r = {k: row.get(k) for k in ONLINE_FIELDS}
        with self.db.conn() as c:
            cur = c.execute(
                "INSERT INTO lab_online_evals(id, session_id, owner_id, scorer, session_mode, question, answer,"
                " raw_answer, behavior, groundedness, relevancy, recheck, detail, cost_usd, golden_candidate, session_at)"
                " SELECT %s,s.id,s.owner_id,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s FROM lab_sessions s"
                " WHERE s.id=%s AND s.owner_id=%s ON CONFLICT (session_id, scorer) DO NOTHING",
                (r["id"], r["scorer"], r["session_mode"], r["question"], r["answer"], r["raw_answer"], r["behavior"],
                 r["groundedness"], r["relevancy"],
                 json.dumps(r["recheck"], ensure_ascii=False) if r["recheck"] is not None else None,
                 json.dumps(r["detail"] or {}, ensure_ascii=False, default=str), r["cost_usd"] or 0,
                 bool(r["golden_candidate"]), r["session_at"], r["session_id"], current_principal().username))
            if cur.rowcount == 0 and not c.execute("SELECT 1 FROM lab_sessions WHERE id=%s AND owner_id=%s",
                                                   (r["session_id"], current_principal().username)).fetchone():
                raise NotFound(r["session_id"])

    def _online(self, r):
        d = dict(zip(ONLINE_FIELDS, r))
        d["id"], d["session_id"] = str(d["id"]), str(d["session_id"])
        d["session_at"], d["evaluated_at"] = d["session_at"].isoformat(), d["evaluated_at"].isoformat()
        return d

    def online_evals(self, since):
        return [self._online(r) for r in self.db.query(
            f"SELECT {', '.join(ONLINE_FIELDS)} FROM lab_online_evals WHERE owner_id=%s AND session_at >= %s"
            " ORDER BY session_at DESC LIMIT 5000", (current_principal().username, since))]

    def set_online_golden(self, eid, flag):
        try:
            uuid.UUID(str(eid))
        except ValueError:
            raise NotFound(eid)
        rows = self.db.query(f"UPDATE lab_online_evals SET golden_candidate=%s WHERE id=%s AND owner_id=%s"
                             f" RETURNING {', '.join(ONLINE_FIELDS)}", (bool(flag), eid, current_principal().username))
        if not rows:
            raise NotFound(eid)
        return self._online(rows[0])

    def online_golden(self):
        return [self._online(r) for r in self.db.query(
            f"SELECT {', '.join(ONLINE_FIELDS)} FROM lab_online_evals WHERE owner_id=%s AND golden_candidate"
            " ORDER BY session_at DESC", (current_principal().username,))]

    def delete_run(self, rid):
        self.db.execute("DELETE FROM lab_eval_runs WHERE id=%s AND owner_id=%s", (rid, current_principal().username))
