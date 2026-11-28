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
