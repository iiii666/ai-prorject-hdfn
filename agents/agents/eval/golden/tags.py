"""gold_sql에서 커버리지 태그(사용한 뷰, 조인 조합)를 계산한다.

손으로 적은 태그는 gold_sql이 바뀌면 낡는다. 그래서 views·join_pairs는 저장하지 않고 매번 계산한다.
"""
import sqlglot
from sqlglot import exp

from ...sqlguard import ALLOWED_VIEWS


def derive_tags(sql: str | None) -> dict:
    """{"views": [...], "join_pairs": [[a, b], ...], "joins": n}. SQL이 없거나 파싱하지 못하면 빈 태그."""
    if not sql:
        return {"views": [], "join_pairs": [], "joins": 0}
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return {"views": [], "join_pairs": [], "joins": 0, "error": "parse"}
    # 별칭 -> 그 별칭이 나타내는 뷰 집합. CTE와 하위 쿼리는 안에서 읽는 뷰 전부다(R18: CTE를 거친 조인).
    alias, views = {}, set()
    for t in tree.find_all(exp.Table):
        if t.name in ALLOWED_VIEWS and t.db in ("", "lab"):
            views.add(t.name)
            alias[t.alias_or_name] = {t.name}
            alias[t.name] = {t.name}
    derived = set()                                       # CTE·하위 쿼리 별칭
    for node in [*tree.find_all(exp.CTE), *tree.find_all(exp.Subquery)]:
        if node.alias:
            derived.add(node.alias)
            alias[node.alias] = {t.name for t in node.this.find_all(exp.Table) if t.name in ALLOWED_VIEWS}
    for t in tree.find_all(exp.Table):                    # CTE 이름을 다른 별칭으로 읽은 경우
        if t.name in alias and t.alias and t.alias not in alias:
            alias[t.alias] = alias[t.name]
            derived.add(t.alias)
    pairs, joins, edges = set(), 0, []
    for j in tree.find_all(exp.Join):
        joins += 1
        on = j.args.get("on")
        side = j.this.alias_or_name if isinstance(j.this, (exp.Table, exp.Subquery)) else None
        sides = {c.table for c in (on.find_all(exp.Column) if on else []) if c.table in alias}
        if side in alias:
            sides.add(side)
        if len(sides) == 2:
            links = [tuple(sorted(sides))]
        elif len(sides) > 2 and side in sides:
            links = [(side, other) for other in sides - {side}]
        else:
            links = []
        edges += links
    # 따로 집계한 두 CTE를 같은 차원(예: 점포)에 이으면 두 CTE의 뷰도 함께 쓴 조합으로 센다(R18 예산×매출).
    for hub in {a for e in edges for a in e}:
        spokes = sorted({b for e in edges if hub in e for b in e if b != hub and b in derived})
        edges += [(a, b) for i, a in enumerate(spokes) for b in spokes[i + 1:]]
    pairs.update(tuple(sorted((x, y))) for a, b in edges for x in alias[a] for y in alias[b] if x != y)
    return {"views": sorted(views), "join_pairs": [list(p) for p in sorted(pairs)], "joins": joins}
