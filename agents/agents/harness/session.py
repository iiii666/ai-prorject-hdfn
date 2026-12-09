"""Session: store=False 입력 배열을 직접 들고 다닌다(bardroh day07/3). 저장·복원, 압축, 오프로딩."""
import uuid
from dataclasses import dataclass, field, asdict


@dataclass
class AgentState:
    id: str
    question: str
    messages: list = field(default_factory=list)
    pending: list = field(default_factory=list)     # 승인·입력을 기다리는 도구 호출
    turns: int = 0
    tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    seconds: float = 0.0                            # 사람을 기다린 시간을 뺀 실행 시간
    status: str = "running"
    stop_reason: str | None = None
    answer: str | None = None
    answer_warning: str | None = None
    raw_answer: str | None = None                   # 검증 게이트가 바꾸기 전 모델의 답(운영 평가 2차 확인 근거)
    policy_version: int = 0
    trace: list = field(default_factory=list)
    events: list = field(default_factory=list)
    results: list = field(default_factory=list)     # run_sql 결과 id(오프로딩)
    held: list = field(default_factory=list)        # 출력 게이트에 걸린 숫자

    @classmethod
    def new(cls, question, sid=None):
        return cls(id=sid or str(uuid.uuid4()), question=question, policy_version=1,
                   messages=[{"role": "user", "content": question}])

    def stop(self, why, seconds, answer=None):
        self.stop_reason, self.seconds = why, seconds
        if answer is not None:
            self.answer = answer
        self.status = {"완료": "done", "승인 대기": "needs_approval",
                       "입력 대기": "needs_input"}.get(why, "stopped")
        return self

    def resolve(self, call_id, output):
        """대기 중인 호출에 결과를 붙인다. 모두 풀리면 루프를 이어갈 수 있다."""
        self.pending = [p for p in self.pending if p["call_id"] != call_id]
        self.messages.append({"type": "function_call_output", "call_id": call_id, "output": output})
        if not self.pending:
            self.status, self.stop_reason = "running", None

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


KEEP_TOOLS = frozenset({"list_tables", "describe_table"})   # 스키마는 작고 계속 필요하므로 압축하지 않는다


def compact(messages, keep_last=2, limit=200, keep_tools=KEEP_TOOLS):
    """오래된 도구 결과를 한 줄 요약으로 바꾼 사본을 돌려준다(원본 유지).

    스키마 메타데이터(list_tables, describe_table)는 압축하지 않는다. 압축하면 모델이 같은 뷰를
    다시 조회하는 반복이 생긴다(2026-11-29 실제 AI 평가에서 확인).
    """
    names = {m["call_id"]: m.get("name") for m in messages if m.get("type") == "function_call"}
    idx = [i for i, m in enumerate(messages) if m.get("type") == "function_call_output"
           and names.get(m["call_id"]) not in keep_tools]
    old = set(idx[:-keep_last] if keep_last else idx)
    out = []
    for i, m in enumerate(messages):
        if i in old and len(m["output"]) > limit:
            head = " ".join(m["output"].split())[:80]
            m = {**m, "output": f"[압축됨] {head}… (원문 {len(m['output'])}자, 필요하면 도구를 다시 부른다)"}
        out.append(m)
    return out


def preview(result_id, result, n):
    """결과 전체는 저장소에 두고(오프로딩) 모델에게는 앞 n행과 요약만 준다."""
    rows = result["rows"]
    total = len(rows)
    cut = total > n or result.get("truncated")
    note = f"총 {total}행{'(500행 상한으로 잘림)' if result.get('truncated') else ''}"
    note += f" 중 앞 {min(n, total)}행만 보인다(잘림)." if cut else "."
    return {"result_id": result_id, "columns": result["columns"], "rows": rows[:n],
            "row_count": total, "truncated": bool(cut), "note": note}
