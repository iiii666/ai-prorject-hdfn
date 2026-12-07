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
    alias, views = {}, set()
    for t in tree.find_all(exp.Table):
        if t.name in ALLOWED_VIEWS and t.db in ("", "lab"):
            views.add(t.name)
            alias[t.alias_or_name] = t.name
            alias[t.name] = t.name
    pairs, joins = set(), 0
    for j in tree.find_all(exp.Join):
        joins += 1
        on = j.args.get("on")
        side = j.this.name if isinstance(j.this, exp.Table) else None
        refs = {alias[c.table] for c in (on.find_all(exp.Column) if on else []) if c.table in alias}
        if side in ALLOWED_VIEWS:
            refs.add(side)
        if len(refs) == 2:
            pairs.add(tuple(sorted(refs)))
        elif len(refs) > 2 and side in refs:
            pairs.update(tuple(sorted((side, other))) for other in refs - {side})
    return {"views": sorted(views), "join_pairs": [list(p) for p in sorted(pairs)], "joins": joins}
