"""Trace: keep(resp)로 usage를 모으고 턴별 도구·토큰·비용·시간을 기록한다."""
import json

from ..config import cost_usd


class Trace:
    def __init__(self, state, prices):
        self.s, self.prices, self.ms = state, prices, 0.0

    def keep(self, r, ms):
        self.ms = ms
        self.s.input_tokens += r.usage.input_tokens
        self.s.output_tokens += r.usage.output_tokens
        return r

    def cost(self, r):
        return cost_usd(r.model, r.usage.input_tokens, r.usage.output_tokens, self.prices)

    def turn(self, s, r, calls):
        s.trace.append({"turn": s.turns, "tools": [c.name for c in calls],
                        "args": [c.arguments[:300] for c in calls],
                        "input_tokens": r.usage.input_tokens, "output_tokens": r.usage.output_tokens,
                        "cost_usd": round(self.cost(r), 6), "ms": round(self.ms), "tool_ms": 0,
                        "model": r.model, "events": []})

    def tool_time(self, ms):
        if self.s.trace:
            self.s.trace[-1]["tool_ms"] += round(ms)

    def event(self, name, grade, ok, args):
        e = {"turn": self.s.turns, "tool": name, "grade": grade, "approved": ok,
             "args": {k: str(v)[:500] for k, v in args.items()}}
        self.s.events.append(e)
        if self.s.trace:
            self.s.trace[-1]["events"].append(e)


def persist(conn, session_id, records, stop_reason=None):
    """lab_trace에 턴 기록을 남긴다(같은 세션의 이전 기록은 덮어쓴다)."""
    conn.execute("DELETE FROM lab_trace WHERE session_id=%s", (session_id,))
    if not records:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO lab_trace(session_id, turn, tools, input_tokens, output_tokens, cost_usd, ms,"
            " stop_reason, events) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [(session_id, t["turn"], json.dumps(t["tools"]), t["input_tokens"], t["output_tokens"],
              t["cost_usd"], t["ms"] + t.get("tool_ms", 0), stop_reason if i == len(records) - 1 else None,
              json.dumps(t["events"], ensure_ascii=False)) for i, t in enumerate(records)])
