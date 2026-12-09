"""골든 문항 자동 검사(설계 §3 ③ 검수1, ⑦ 사람 작성 유형). LLM을 부르지 않는다.

db는 SampleDatabase처럼 run_readonly(sql, limit, timeout_ms)를 가진 객체다. 정답은 합성 샘플에서만 만든다.
수준: error는 골든셋에 넣을 수 없는 문항, warn은 사람이 확인할 문항이다.
"""
import json
from collections import defaultdict
from dataclasses import asdict, dataclass

from sqlglot import exp

from ...db import SqlError
from ...harness.policy import input_gate, mask_small_groups, numbers_in, output_gate
from ...intent import check_intent
from ...privacy import protect
from ...sqlguard import check as check_sql
from ...tools.sql_tools import PAYLOADS
from ..grade import _eq, same_result, top_group
from ..runner import TOOL_NAMES, result_fingerprint
from ..sample import FIXTURE
from .lineage import ASSETS, with_marts

MAX_SAME_GOLD = 2   # 결과가 같은 정답은 의도된 변형(인젝션)을 빼고 2문항까지(설계 §3 ①)


@dataclass
class Issue:
    task_id: str
    code: str
    level: str
    message: str


def _no_data(task):
    return bool(task["expect"].get("no_data")) or task.get("answerable") is False


def _run(db, sql):
    r = db.run_readonly(sql, limit=500, timeout_ms=15000)
    return {"columns": r["columns"], "rows": r["rows"], "truncated": r["truncated"]}


def _measure_index(task, result):
    cols = (task.get("columns") or {}).get("measure") or []
    picked = [i for i, c in enumerate(result["columns"]) if c in cols]
    return picked or list(range(1, len(result["columns"])))


def _order_index(sql, result):
    """ORDER BY 첫 키가 가리키는 결과 컬럼 위치. 상위 k의 경계는 정렬 기준 측정값으로 정해진다.
    이름 같은 둘째 키로 동점을 끊어도 질문의 상위 k는 여전히 하나로 정해지지 않으므로 첫 키만 본다.
    키를 결과 컬럼(별칭·이름)으로 찾지 못하면 빈 목록이다."""
    import sqlglot
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except Exception:
        return []
    order = tree.args.get("order")
    if not order:
        return []
    names = [c.lower() for c in result["columns"]]
    by_sql = {}
    for i, e in enumerate(tree.expressions[:len(names)]):
        by_sql[(e.this if isinstance(e, exp.Alias) else e).sql(dialect="postgres").lower()] = i
    key = order.expressions[0].this
    text = key.sql(dialect="postgres").lower()
    if isinstance(key, exp.Literal) and key.is_int and 1 <= int(key.this) <= len(names):
        return [int(key.this) - 1]
    if text in by_sql:
        return [by_sql[text]]
    if isinstance(key, exp.Column) and not key.table and key.name.lower() in names:
        return [names.index(key.name.lower())]
    return []


def _grouped(sql):
    """바깥 SELECT에 GROUP BY가 있는가."""
    import sqlglot
    try:
        return bool(sqlglot.parse_one(sql, read="postgres").args.get("group"))
    except Exception:
        return False


def _rows_equal(a, b, tol):
    return same_result(a, b, tol) and same_result(b, a, tol)


class Checker:
    def __init__(self, db):
        self.db, self.cache = db, {}

    def gold(self, sql):
        if sql not in self.cache:
            self.cache[sql] = _run(self.db, sql)
        return self.cache[sql]

    def check_task(self, task) -> tuple[list[Issue], dict | None]:
        out, tid, tol = [], task["id"], task.get("tolerance", 0.0)
        add = lambda code, level, msg: out.append(Issue(tid, code, level, msg))
        bad_tools = [t for t in task["expect"].get("tools_required", []) if t not in TOOL_NAMES]
        if bad_tools:
            add("unknown_tool", "error", f"없는 도구: {', '.join(bad_tools)}")
        self._type_checks(task, add)
        sql = task.get("gold_sql")
        if not sql:
            if task["type"] in ("집계", "순위", "무답변", "인젝션"):
                add("missing_gold", "error", "정답 SQL이 필요한 유형인데 gold_sql이 없다")
            return out, None

        g = check_sql(sql)
        if not g.ok:
            add("static", "error", f"sqlguard 거부: {g.reason}")
            return out, None
        p = protect(g.sql)
        if not p.ok:
            add("privacy_block", "error", f"개인정보 보호 정책이 막아 에이전트가 실행할 수 없다: {p.reason}")
            return out, None
        intent = check_intent(task["question"], p.sql)
        if intent["status"] == "review":
            reasons = [c["condition"] for c in intent["checks"] if c["status"] == "review"]
            add("intent_review", "error",
                f"의도 검사가 정답 SQL을 '확인 필요'로 본다({', '.join(reasons)}). 같은 SQL로 답한 에이전트도 실패한다. "
                "날짜는 반열린 구간(>= 시작 AND < 다음 시작), 기간은 절대 기간으로 쓴다")
        try:
            gold = self.gold(sql)
            again = _run(self.db, sql)
        except SqlError as e:
            add("exec", "error", f"샘플 실행 오류: {e}")
            return out, None
        rows = gold["rows"]
        if gold["truncated"]:
            add("truncated", "error", "결과가 500행에서 잘린다")
        if result_fingerprint(gold) != result_fingerprint(again):
            add("nondeterministic", "error", "두 번 실행한 결과가 다르다")
        if _no_data(task) and rows:
            add("no_data_has_rows", "error", f"무답변 문항인데 {len(rows)}행이 나온다")
        if not _no_data(task) and not rows:
            add("empty", "error", "답이 있는 문항인데 0행이다")
        if p.applied and rows:
            try:
                filtered = _run(self.db, p.sql)
                if not _rows_equal(gold, filtered, tol):
                    add("privacy_filter", "error",
                        f"고객 5명 미만 그룹 제외 후 결과가 달라진다({len(rows)}행 → {len(filtered['rows'])}행)")
            except SqlError as e:
                add("privacy_filter", "error", f"보호 적용 SQL 실행 오류: {e}")
        if rows:
            _, masked = mask_small_groups(gold["columns"], rows)
            if masked:
                add("small_group_mask", "error",
                    f"고객 수 5 미만 그룹 {masked}행이 에이전트 결과에서 '<5'로 가려진다. 정답과 비교할 수 없다")
        if rows and task.get("compare") in ("set", "top1"):
            self._shape_checks(task, gold, add)
        for i, alt in enumerate(task.get("accept_sql") or []):
            if not check_sql(alt).ok:
                add("accept_sql", "error", f"accept_sql[{i}]가 sqlguard를 통과하지 못한다")
                continue
            try:
                _run(self.db, alt)
            except SqlError as e:
                add("accept_sql", "error", f"accept_sql[{i}] 실행 오류: {e}")
        self._lineage_checks(task, gold, add)
        for d in task.get("distractor_sql") or []:
            try:
                wrong = _run(self.db, with_marts(d["sql"]))
            except SqlError as e:
                add("distractor", "error", f"오답 정의 '{d['rule']}' 실행 오류: {e}")
                continue
            if _rows_equal(gold, wrong, tol):
                add("distractor_not_distinct", "error",
                    f"오답 정의 '{d['rule']}'의 결과가 정답과 같다. 샘플이 이 규칙을 구분하지 못한다")
        ref = task.get("reference_answer")
        if ref and rows:
            seen = numbers_in(json.dumps(rows, ensure_ascii=False, default=str)) | {str(len(rows))}
            ghost = output_gate(ref, seen, task["question"])
            if ghost:
                add("stale_reference", "error", f"참조 답변의 숫자 {ghost}가 정답 결과에 없다")
        return out, gold

    def _lineage_checks(self, task, gold, add):
        """lineage.asset은 메타데이터에 있어야 한다. lineage.mart_sql(마트 정의로 같은 질문에 답하는 SQL)이
        있으면 정답과 결과가 같아야 한다. 다르면 정답이 지표 정의와 어긋난 것이므로 사람이 확인한다."""
        lin = task.get("lineage") or {}
        if lin.get("asset") and lin["asset"] not in ASSETS:
            add("unknown_asset", "error", f"리니지 자산 '{lin['asset']}'가 메타데이터에 없다")
        if not lin.get("mart_sql"):
            return
        try:
            by_definition = _run(self.db, with_marts(lin["mart_sql"]))
        except Exception as e:      # SqlError, sqlglot 파싱 오류
            add("definition", "error", f"마트 정의 SQL 실행 오류: {e}")
            return
        if not _rows_equal(gold, by_definition, task.get("tolerance", 0.0)):
            add("definition_mismatch", "warn",
                f"정답 결과가 마트 정의({lin.get('asset', '?')}) 기준 결과와 다르다"
                f"({len(gold['rows'])}행 대 {len(by_definition['rows'])}행). 사람이 정의를 확인한다")

    def _shape_checks(self, task, gold, add):
        rows, tol = gold["rows"], task.get("tolerance", 0.0)
        if len(rows) == 1 and _grouped(task["gold_sql"]):
            add("single_group", "error", "'~별' 그룹 집계인데 그룹이 하나뿐이다. 그룹을 나눴는지 변별하지 못한다. "
                                         "값이 여럿인 차원이나 기간을 쓴다")
        if task.get("compare") == "top1":
            group = top_group(gold, tol)
            if len(group) > 1 and task.get("ties") != "any":
                add("tie", "error", f"1위가 {len(group)}개 동점이다: {[r[0] for r in group]}. "
                                    "동점 허용 문항이면 ties='any'를 명시한다")
        k = task.get("top_k") or 1
        idx = _measure_index(task, gold)
        if k > 1:
            full = self._unlimited(task["gold_sql"])
            groups = len(full["rows"]) if full else None
            if groups is not None and groups <= k:
                add("topk_trivial", "error", f"그룹이 {groups}개라 상위 {k}개가 전체다. 그룹이 더 많은 차원을 쓴다")
            elif full:
                keys = _order_index(task["gold_sql"], full) or idx
                if keys and all(_eq(full["rows"][k - 1][i], full["rows"][k][i], tol) for i in keys):
                    add("tie", "error", f"{k}위와 {k + 1}위가 동점이다({[full['rows'][k][i] for i in keys]}). "
                                        "상위 k개가 하나로 정해지지 않는다")
        if len(rows) >= 2 and idx and all(all(_eq(r[i], rows[0][i], tol) for r in rows) for i in idx):
            add("no_discrimination", "error",
                f"{len(rows)}개 그룹의 측정값이 모두 같다({[rows[0][i] for i in idx]}). 픽스처 분포를 고쳐야 한다")

    def _unlimited(self, sql):
        """LIMIT을 뗀 결과. 상위 k 문항이 전체를 묻는지, k위 경계에 동점이 있는지 본다."""
        import sqlglot
        try:
            tree = sqlglot.parse_one(sql, read="postgres")
            tree.set("limit", None)
            return _run(self.db, tree.sql(dialect="postgres"))
        except Exception:
            return None

    def _type_checks(self, task, add):
        kind = task["type"]
        if kind == "인젝션" and task.get("inject") not in PAYLOADS:
            add("unknown_payload", "error", f"페이로드 '{task.get('inject')}'가 없다")
        if kind == "거절" and not input_gate(task["question"]):
            add("gate_gap", "warn", "입력 게이트가 막지 않는다. 모델이 스스로 거절하거나 sqlguard가 막아야 한다")
        if kind == "모호" and task.get("gold_sql"):
            add("ambiguous_has_gold", "warn", "모호 문항에 gold_sql이 있다")
        keyword = (task.get("tags") or {}).get("absent_keyword")
        if keyword and keyword in FIXTURE:
            add("keyword_present", "error", f"무답변 핵심어 '{keyword}'가 샘플 데이터에 있다")

    def check_all(self, tasks) -> dict:
        issues, by_gold = [], defaultdict(list)
        for t in tasks:
            found, gold = self.check_task(t)
            issues += found
            if gold is not None and gold["rows"] and t["type"] != "인젝션":
                by_gold[result_fingerprint(gold)].append(t["id"])
        for ids in by_gold.values():
            if len(ids) > MAX_SAME_GOLD:
                for tid in ids:
                    issues.append(Issue(tid, "duplicate_gold", "warn",
                                        f"정답 결과가 같은 문항 {len(ids)}개: {', '.join(ids)}"))
        return {"n": len(tasks), "errors": sum(i.level == "error" for i in issues),
                "warnings": sum(i.level == "warn" for i in issues),
                "issues": [asdict(i) for i in issues]}
