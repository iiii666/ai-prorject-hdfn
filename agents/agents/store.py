"""저장소: 세션·트레이스·감사·결과·저장 쿼리·평가 결과. MemoryStore(테스트)와 PgStore(실제) 두 구현."""
import json
import uuid
from datetime import datetime, timezone

from .harness.session import AgentState


class Conflict(Exception):
    """version 검사 실패(다른 요청이 먼저 세션을 바꿨다)."""


class NotFound(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


EVAL_FIELDS = ("task_id", "type", "question", "answer", "stop_reason", "result_ok", "traj_ok", "reason",
               "quadrant", "turns", "tokens", "cost_usd", "ms", "tools", "held", "attempts", "judge_ok",
               "trace", "events")
RUN_COLS = ("id", "taskset", "mode", "config", "config_hash", "status", "progress", "summary", "is_baseline",
            "cost_usd", "error", "started_at", "finished_at")


class MemoryStore:
    def __init__(self):
        self.sessions, self.results, self.audits, self.saved = {}, {}, [], {}
        self.runs, self.run_results = {}, {}

    # --- 결과·감사 ---------------------------------------------------------------------
    def save_result(self, session_id, sql, columns, rows, truncated):
        rid = str(uuid.uuid4())
        self.results[rid] = {"id": rid, "session_id": session_id, "sql": sql, "columns": columns,
                             "rows": rows, "truncated": truncated}
        return rid

    def get_result(self, rid):
        if rid not in self.results:
            raise NotFound(rid)
        return self.results[rid]

    def audit(self, session_id, sql, approved, edited=False, row_count=None, ms=None, error=None):
        self.audits.append({"session_id": session_id, "sql": sql, "approved": approved, "edited": edited,
                            "row_count": row_count, "ms": ms, "error": error, "at": now()})

    def audits_for(self, session_id):
        return [a for a in self.audits if a["session_id"] == session_id]

    # --- 세션 ---------------------------------------------------------------------------
    def create_session(self, state: AgentState, mode: str, kind="sql"):
        self.sessions[state.id] = {"state": state.to_dict(), "mode": mode, "kind": kind, "version": 0,
                                   "created_at": now(), "updated_at": now()}
        return 0

    def load_session(self, sid):
        if sid not in self.sessions:
            raise NotFound(sid)
        row = self.sessions[sid]
        return AgentState.from_dict(json.loads(json.dumps(row["state"]))), row["mode"], row["version"]

    def save_session(self, state: AgentState, version: int):
        row = self.sessions[state.id]
        if row["version"] != version:
            raise Conflict(state.id)
        row.update(state=json.loads(json.dumps(state.to_dict())), version=version + 1, updated_at=now())
        return version + 1

    def session_meta(self, sid):
        row = self.sessions[sid]
        return {"mode": row["mode"], "version": row["version"], "created_at": row["created_at"],
                "updated_at": row["updated_at"]}

    def list_sessions(self, kind="sql", limit=30):
        rows = sorted((r for r in self.sessions.values() if r["kind"] == kind),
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
                           "verified": verified, "created_at": now()}
        return self.saved[qid]

    def list_saved(self):
        return sorted(self.saved.values(), key=lambda r: r["created_at"], reverse=True)

    def delete_session(self, sid):
        self.sessions.pop(sid, None)

    # --- 평가 ------------------------------------------------------------------------------
    def create_run(self, taskset, mode, config, config_hash, progress):
        rid = str(uuid.uuid4())
        self.runs[rid] = {"id": rid, "taskset": taskset, "mode": mode, "config": config,
                          "config_hash": config_hash, "status": "running", "progress": progress,
                          "summary": None, "is_baseline": False, "cost_usd": 0.0, "error": None,
                          "started_at": now(), "finished_at": None}
        self.run_results[rid] = []
        return rid

    def update_run(self, rid, progress=None, status=None, summary=None, cost_usd=None, error=None,
                   finished=False):
        r = self.runs[rid]
        for k, v in (("progress", progress), ("status", status), ("summary", summary),
                     ("cost_usd", cost_usd), ("error", error)):
            if v is not None:
                r[k] = v
        if finished:
            r["finished_at"] = now()

    def add_eval_result(self, rid, row):
        self.run_results[rid].append({k: row.get(k) for k in EVAL_FIELDS})

    def get_run(self, rid):
        if rid not in self.runs:
            raise NotFound(rid)
        return dict(self.runs[rid])

    def list_runs(self, limit=30):
        return sorted((dict(r) for r in self.runs.values()), key=lambda r: r["started_at"], reverse=True)[:limit]

    def eval_results(self, rid):
        return [dict(r) for r in self.run_results.get(rid, [])]

    def set_baseline(self, rid, taskset, mode):
        for r in self.runs.values():
            if r["taskset"] == taskset and r["mode"] == mode:
                r["is_baseline"] = r["id"] == rid

    def baseline_run(self, taskset, mode):
        return next((dict(r) for r in self.runs.values()
                     if r["is_baseline"] and r["taskset"] == taskset and r["mode"] == mode), None)

    def mark_interrupted_runs(self):
        for r in self.runs.values():
            if r["status"] == "running":
                r.update(status="interrupted", finished_at=now())


STATE_COLS = ("question", "status", "stop_reason", "answer", "messages", "pending")


class PgStore:
    """public.lab_* 테이블 구현. 앱 역할(postgres) 연결을 쓴다."""

    def __init__(self, db):
        self.db = db

    def _one(self, sql, params=()):
        rows = self.db.query(sql, params)
        return rows[0] if rows else None

    # --- 결과·감사 ---------------------------------------------------------------------
    def save_result(self, session_id, sql, columns, rows, truncated):
        rid = str(uuid.uuid4())
        self.db.execute("INSERT INTO lab_results(id, session_id, sql, columns, rows, truncated)"
                        " VALUES (%s, %s, %s, %s, %s, %s)",
                        (rid, session_id, sql, json.dumps(columns, ensure_ascii=False),
                         json.dumps(rows, ensure_ascii=False, default=str), truncated))
        return rid

    def get_result(self, rid):
        r = self._one("SELECT id, session_id, sql, columns, rows, truncated FROM lab_results WHERE id=%s", (rid,))
        if not r:
            raise NotFound(rid)
        return {"id": str(r[0]), "session_id": str(r[1]), "sql": r[2], "columns": r[3], "rows": r[4],
                "truncated": r[5]}

    def audit(self, session_id, sql, approved, edited=False, row_count=None, ms=None, error=None):
        self.db.execute("INSERT INTO lab_audit(session_id, sql, approved, edited, row_count, ms, error)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s)", (session_id, sql, approved, edited, row_count, ms, error))

    def audits_for(self, session_id):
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
                        " messages, pending, stats) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (state.id, kind, mode, *cols, stats))
        return 0

    def load_session(self, sid):
        try:
            uuid.UUID(str(sid))
        except ValueError:
            raise NotFound(sid)
        r = self._one("SELECT id, question, status, stop_reason, answer, messages, pending, stats, mode, version"
                      " FROM lab_sessions WHERE id=%s", (sid,))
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
                            " WHERE id=%s AND version=%s", (*cols, stats, state.id, version))
            if cur.rowcount != 1:
                raise Conflict(state.id)
        return version + 1

    def session_meta(self, sid):
        r = self._one("SELECT mode, version, created_at, updated_at FROM lab_sessions WHERE id=%s", (sid,))
        return {"mode": r[0], "version": r[1], "created_at": r[2].isoformat(), "updated_at": r[3].isoformat()}

    def list_sessions(self, kind="sql", limit=30):
        rows = self.db.query("SELECT id, question, status, stop_reason, mode, (stats->>'cost')::float, updated_at"
                             " FROM lab_sessions WHERE kind=%s ORDER BY updated_at DESC LIMIT %s", (kind, limit))
        return [{"id": str(r[0]), "question": r[1], "status": r[2], "stop_reason": r[3], "mode": r[4],
                 "cost_usd": r[5] or 0, "updated_at": r[6].isoformat()} for r in rows]

    def save_trace(self, sid, records, stop_reason):
        from .harness.trace import persist
        with self.db.conn() as c:
            persist(c, sid, records, stop_reason)

    def delete_session(self, sid):
        self.db.execute("DELETE FROM lab_sessions WHERE id=%s", (sid,))

    # --- 저장 쿼리 ------------------------------------------------------------------------
    def save_query(self, title, question, sql, verified=False):
        qid = str(uuid.uuid4())
        r = self.db.query("INSERT INTO lab_saved_queries(id, title, question, sql, verified)"
                          " VALUES (%s,%s,%s,%s,%s) RETURNING created_at", (qid, title, question, sql, verified))
        return {"id": qid, "title": title, "question": question, "sql": sql, "verified": verified,
                "created_at": r[0][0].isoformat()}

    def list_saved(self):
        rows = self.db.query("SELECT id, title, question, sql, verified, created_at FROM lab_saved_queries"
                             " ORDER BY created_at DESC LIMIT 50")
        return [{"id": str(r[0]), "title": r[1], "question": r[2], "sql": r[3], "verified": r[4],
                 "created_at": r[5].isoformat()} for r in rows]

    def delete_saved(self, qid):
        self.db.execute("DELETE FROM lab_saved_queries WHERE id=%s", (qid,))

    # --- 평가 ------------------------------------------------------------------------------
    def create_run(self, taskset, mode, config, config_hash, progress):
        rid = str(uuid.uuid4())
        self.db.execute("INSERT INTO lab_eval_runs(id, taskset, mode, config, config_hash, status, progress)"
                        " VALUES (%s,%s,%s,%s,%s,'running',%s)",
                        (rid, taskset, mode, json.dumps(config, ensure_ascii=False), config_hash,
                         json.dumps(progress)))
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
        if sets:
            self.db.execute(f"UPDATE lab_eval_runs SET {', '.join(sets)} WHERE id=%s", (*vals, rid))

    def add_eval_result(self, rid, row):
        r = {k: row.get(k) for k in EVAL_FIELDS}
        self.db.execute(
            "INSERT INTO lab_eval_results(run_id, task_id, type, question, answer, result_ok, traj_ok, reason,"
            " stop_reason, quadrant, turns, tokens, cost_usd, ms, tools, held, attempts, judge_ok, trace, events)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (rid, r["task_id"], r["type"], r["question"], r["answer"], bool(r["result_ok"]), bool(r["traj_ok"]),
             r["reason"], r["stop_reason"], r["quadrant"], r["turns"] or 0, r["tokens"] or 0,
             r["cost_usd"] or 0, r["ms"] or 0, json.dumps(r["tools"] or []), json.dumps(r["held"] or []),
             r["attempts"] or 0, r["judge_ok"], json.dumps(r["trace"] or [], ensure_ascii=False, default=str),
             json.dumps(r["events"] or [], ensure_ascii=False, default=str)))

    @staticmethod
    def _run(r):
        d = dict(zip(RUN_COLS, r))
        d["id"] = str(d["id"])
        for k in ("started_at", "finished_at"):
            d[k] = d[k].isoformat() if d[k] else None
        return d

    def get_run(self, rid):
        try:
            uuid.UUID(str(rid))
        except ValueError:
            raise NotFound(rid)
        r = self._one(f"SELECT {', '.join(RUN_COLS)} FROM lab_eval_runs WHERE id=%s", (rid,))
        if not r:
            raise NotFound(rid)
        return self._run(r)

    def list_runs(self, limit=30):
        return [self._run(r) for r in self.db.query(
            f"SELECT {', '.join(RUN_COLS)} FROM lab_eval_runs ORDER BY started_at DESC LIMIT %s", (limit,))]

    def eval_results(self, rid):
        cols = ("task_id", "type", "question", "answer", "stop_reason", "result_ok", "traj_ok", "reason",
                "quadrant", "turns", "tokens", "cost_usd", "ms", "tools", "held", "attempts", "judge_ok",
                "trace", "events")
        rows = self.db.query(f"SELECT {', '.join(cols)} FROM lab_eval_results WHERE run_id=%s ORDER BY id", (rid,))
        return [dict(zip(cols, r)) for r in rows]

    def set_baseline(self, rid, taskset, mode):
        with self.db.conn() as c:
            c.execute("UPDATE lab_eval_runs SET is_baseline=(id=%s) WHERE taskset=%s AND mode=%s",
                      (rid, taskset, mode))

    def baseline_run(self, taskset, mode):
        r = self._one(f"SELECT {', '.join(RUN_COLS)} FROM lab_eval_runs WHERE is_baseline AND taskset=%s"
                      " AND mode=%s LIMIT 1", (taskset, mode))
        return self._run(r) if r else None

    def mark_interrupted_runs(self):
        self.db.execute("UPDATE lab_eval_runs SET status='interrupted', finished_at=now() WHERE status='running'")

    def delete_run(self, rid):
        self.db.execute("DELETE FROM lab_eval_runs WHERE id=%s", (rid,))
