"""골든셋 커버리지 표(설계 §3 ①). DB가 필요 없다."""
from collections import Counter

from ...sqlguard import ALLOWED_VIEWS
from .tags import derive_tags

MIN_PER_VIEW = 4
MIN_PER_JOIN = 2
MIN_PER_DOMAIN = 4
# 설계에서 반드시 다루기로 한 조인 조합(이름, 뷰 쌍)
TARGET_JOINS = [
    ("고객×주문", ("v_customers", "v_orders")),
    ("주문×결제", ("v_orders", "v_payments")),
    ("주문×상품", ("v_order_items", "v_products")),
    ("캠페인 대상×주문", ("v_campaign_targets", "v_orders")),
    ("앱 세션×주문", ("v_app_sessions", "v_orders")),
    ("캠페인×집행", ("v_campaign_spend", "v_campaigns")),
    ("예산×매출", ("v_budget_daily", "v_orders")),
]


def coverage(tasks: list[dict]) -> dict:
    views, pairs, domains = Counter(), Counter(), Counter()
    for t in tasks:
        tags = derive_tags(t.get("gold_sql"))
        views.update(tags["views"])
        pairs.update(tuple(p) for p in tags["join_pairs"])
        if (t.get("lineage") or {}).get("domain"):
            domains[t["lineage"]["domain"]] += 1
    view_rows = [{"view": v, "n": views[v], "target": MIN_PER_VIEW, "ok": views[v] >= MIN_PER_VIEW}
                 for v in sorted(ALLOWED_VIEWS)]
    join_rows = [{"name": name, "pair": list(pair), "n": pairs[pair], "target": MIN_PER_JOIN,
                  "ok": pairs[pair] >= MIN_PER_JOIN} for name, pair in TARGET_JOINS]
    domain_rows = [{"domain": d, "n": n, "target": MIN_PER_DOMAIN, "ok": n >= MIN_PER_DOMAIN}
                   for d, n in sorted(domains.items())]
    return {
        "n": len(tasks),
        "by_type": dict(Counter(t["type"] for t in tasks)),
        "by_split": dict(Counter(t.get("split") or "미지정" for t in tasks)),
        "by_pattern": dict(Counter((t.get("tags") or {}).get("pattern") or "-" for t in tasks)),
        "views": view_rows,
        "joins": join_rows,
        "domains": domain_rows,
        "other_joins": [{"pair": list(p), "n": n} for p, n in sorted(pairs.items())
                        if p not in {pair for _, pair in TARGET_JOINS}],
        "unmet": [r["view"] for r in view_rows if not r["ok"]] + [r["name"] for r in join_rows if not r["ok"]],
    }
