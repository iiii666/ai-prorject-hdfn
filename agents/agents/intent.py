"""Conservative checks of a small, explicit subset of question conditions.

This is not a natural-language understanding or SQL correctness proof. Unsupported
wording and query shapes are marked for review rather than treated as verified.
"""
import re
from datetime import date, timedelta

import sqlglot
from sqlglot import exp

VERSION = "intent-2026-12-10.2"
DATE_COLUMNS = {"ordered_at", "paid_at", "joined_at", "targeted_at", "session_date", "date", "start_date", "end_date"}
DATE_SOURCES = {"ordered_at": {"v_orders"}, "paid_at": {"v_payments"}, "joined_at": {"v_customers"},
                "targeted_at": {"v_campaign_targets"}, "session_date": {"v_app_sessions"},
                "date": {"v_budget_daily", "v_campaign_spend"}, "start_date": {"v_campaigns"},
                "end_date": {"v_campaigns"}}
# When orders are joined, the period anchors on ordered_at unless the question
# names another event. "결제일" means payment date only. Session and campaign
# target questions may anchor on their own date or on the order date (R17).
EVENT_DATES = ((re.compile(r"결제일"), {"paid_at"}),
               (re.compile(r"세션"), {"session_date", "ordered_at"}),
               (re.compile(r"대상\s*지정|지정일"), {"targeted_at", "ordered_at"}))
# Dimensions a revenue query may join without duplicating payments: each order row
# points to at most one of them (view -> (parent view, parent's foreign key)).
# App sessions are excluded because several sessions may link to one order.
REVENUE_DIMENSIONS = {"v_stores": ("v_orders", "store_id"), "v_customers": ("v_orders", "customer_id"),
                      "v_campaign_targets": ("v_orders", "campaign_target_id"),
                      "v_campaigns": ("v_campaign_targets", "campaign_id")}
# Views whose rows are dated events. A query component that reads one must carry the period.
FACT_VIEWS = {"v_orders", "v_payments", "v_campaign_targets", "v_app_sessions", "v_budget_daily", "v_campaign_spend"}
CHANNEL_TABLES = {"v_orders", "v_app_sessions", "v_campaign_targets", "v_campaigns", "v_campaign_spend", "v_budget_daily"}
PERIOD = re.compile(r"지난\s*(?:달|월|주|해|분기)|이번\s*(?:달|월|주|해|분기)|전\s*분기|최근|작년|올해|올\s*한\s*해|전년|금년|"
                    r"연초|연말|어제|오늘|"
                    r"(?<!\d)20\d{2}(?!\d)|\d+\s*(?:일|주|월|개월|년|분기)|상반기|하반기")
# "26년", "'26년", "26년도"처럼 두 자리로 쓴 연도는 20xx년으로 읽는다. 데이터가 2020년대 표본이라 20~39만 연도로 본다.
# "25년간", "30년 이상"처럼 기간·햇수를 뜻하는 표현은 연도가 아니므로 건드리지 않는다.
YEAR2 = re.compile(r"(?<!\d)['’‘]?([2-3]\d)\s*년(?:도)?(?!\s*(?:간|동안|째|전|후|차|이상|이하|미만|이내|넘))")


def normalize_years(text):
    return YEAR2.sub(lambda m: f"20{m[1]}년", text or "")


STORE = re.compile(r"더현대\s*서울|[가-힣A-Za-z0-9]{2,20}(?:본점|점)|압구정|판교|더현대|(?<![가-힣])본점")
# 점포 이름은 DB의 이름(v_stores.name)으로 맞춘다. 약칭·띄어쓰기 차이는 같은 점포로 본다. 본점은 압구정본점이다.
STORE_NAMES = {"압구정": "압구정본점", "본점": "압구정본점", "판교": "판교점", "더현대": "더현대 서울", "더현대서울": "더현대 서울"}


def canonical_store(name):
    key = re.sub(r"\s+", "", name)
    return STORE_NAMES.get(key, key)


# 채널: "매장에서 구매", "앱 주문"처럼 채널을 뜻하는 말도 채널 조건으로 본다. "매장별"·"매장 매출"은 점포 이야기라 제외.
CHANNEL = re.compile(r"모바일(?:\s*앱)?|앱\s*채널|오프라인|온라인|앱\s*(?:주문|구매|결제)|앱(?:에서|으로)|"
                     r"매장(?:에서)?\s*(?:구매|주문|결제)")


def canonical_channel(text):
    if "오프라인" in text or text.startswith("매장"):
        return "오프라인"
    return "온라인" if "온라인" in text else "모바일 앱"


# 매출과 같은 말. "실적"(예산·실적 표)과 "결제 금액"(결제 수단별 합계처럼 결제 표 자체를 묻는 말)은 매출 정의
# (완료 주문)와 다른 질문일 수 있어 넣지 않는다. 골든 문항 agg-005가 "결제 수단별 결제 금액 합계"다.
REVENUE = r"매출|판매액|판매\s*금액"
ABSOLUTE = re.compile(r"(?<!\d)(20\d{2})(?:\s*년(?:\s*(\d{1,2})\s*월(?:\s*(\d{1,2})\s*일)?)?"
                      r"|[-./](\d{1,2})(?:[-./](\d{1,2}))?)?(?!\d)")


def _latest(question, answers, pattern, reset=None):
    value = question or ""
    for answer in answers or []:
        if pattern.search(answer) or (reset and reset.search(answer)):
            value = answer
    return value


def _period(text):
    reset = re.search(r"전체\s*기간|기간\s*(?:제한\s*없|전체)", text)
    if reset:
        return ("relative_or_range", None, None) if PERIOD.search(text[:reset.start()] + text[reset.end():]) else None
    if not PERIOD.search(text):
        return None
    matches = list(ABSOLUTE.finditer(text))
    if (len(matches) != 1 or re.search(r"지난|이번|최근|작년|올해|전년|금년|부터|까지|이후|이전|~|∼", text)
            or (matches and PERIOD.search(text[:matches[0].start()] + text[matches[0].end():]))
            or re.search(r"(?:년|월|일|20\d{2})\s*(?:은|는|을|를|이|가|만)?\s*(?:제외|빼|아닌|이외)", text)):
        return ("relative_or_range", None, None)
    m = matches[0]
    try:
        year, month, day = int(m[1]), int(m[2] or m[4] or 1), int(m[3] or m[5] or 1)
        start = date(year, month, day)
        if m[3] or m[5]:
            end = start + timedelta(days=1)
        elif m[2] or m[4]:
            end = date(year + (month == 12), month % 12 + 1, 1)
        else:
            end = date(year + 1, 1, 1)
        return ("absolute", start, end)
    except ValueError:
        return ("invalid", None, None)


def _mandatory(node):
    if isinstance(node, exp.Paren):
        return _mandatory(node.this)
    if isinstance(node, exp.And):
        return _mandatory(node.this) + _mandatory(node.expression)
    return [node] if node is not None and not isinstance(node, (exp.Or, exp.Not)) else []


def _zero_default(node):
    """COALESCE(SUM(...), 0)은 SUM(...)과 같은 매출 정의다(G5d nod-005). 다른 기본값은 그대로 둔다."""
    if (isinstance(node, exp.Coalesce) and len(node.expressions) == 1
            and _literal(node.expressions[0]) in ("0", "0.0")):
        return node.this
    return node


def _literal(node):
    if isinstance(node, exp.Literal):
        return str(node.this)
    return None


def _column(node, name, sources, allowed):
    if not isinstance(node, exp.Column) or node.name.lower() != name:
        return False
    if node.table:
        return sources.get(node.table.lower()) in allowed
    return len(sources) == 1 and next(iter(sources.values())) in allowed


def _equal(predicates, name, expected, sources, tables, required_alias=None):
    found = False
    for p in predicates:
        columns = [c for c in p.find_all(exp.Column) if _column(c, name, sources, tables)
                   and (required_alias is None or c.table.lower() == required_alias)]
        if not columns:
            continue
        if not isinstance(p, exp.EQ):
            return False
        matched = any(col in columns and _literal(value) == expected
                      for col, value in ((p.this, p.expression), (p.expression, p.this)))
        if not matched:
            return False
        found = True
    return found


RATIO = re.compile(r"비율|비중|퍼센트|백분율|%|점유율")


def _mentions(predicates, name, sources, tables):
    """WHERE의 필수 조건 중 해당 열을 다루는 것이 있는지."""
    return any(_column(c, name, sources, tables) for p in predicates for c in p.find_all(exp.Column))


def _conditional_predicates(select):
    """집계의 FILTER(WHERE …)와 CASE WHEN 조건에서 항상 함께 적용되는 조건(AND로 묶인 것)."""
    found = []
    for flt in select.find_all(exp.Filter):
        where = flt.args.get("expression")
        if isinstance(where, exp.Where):
            found += _mandatory(where.this)
    for case in select.find_all(exp.Case):
        for branch in case.args.get("ifs") or []:
            found += _mandatory(branch.this)
    return found


def _store_joined(select, predicates, sources, required_alias=None):
    if set(sources.values()) == {"v_stores"}:
        return True
    candidates = list(predicates)
    for join in select.args.get("joins") or []:
        candidates.extend(_mandatory(join.args.get("on")))
    for p in candidates:
        if not isinstance(p, exp.EQ):
            continue
        for store_id, foreign_key in ((p.this, p.expression), (p.expression, p.this)):
            if (_column(store_id, "id", sources, {"v_stores"}) and isinstance(foreign_key, exp.Column)
                    and foreign_key.name.lower() in {"store_id", "home_store_id"}
                    and foreign_key.table.lower() in sources
                    and sources[foreign_key.table.lower()] != "v_stores"
                    and (required_alias is None or foreign_key.table.lower() == required_alias)):
                return True
    return False


def _revenue_order(select, predicates, sources):
    if list(sources.values()).count("v_orders") != 1 or list(sources.values()).count("v_payments") != 1:
        return None
    if any(name not in {"v_orders", "v_payments"} | set(REVENUE_DIMENSIONS) for name in sources.values()):
        return None
    if any(list(sources.values()).count(name) > 1 for name in REVENUE_DIMENSIONS):
        return None
    links = []
    candidates = list(predicates)
    for join in select.args.get("joins") or []:
        candidates.extend(_mandatory(join.args.get("on")))
    for p in candidates:
        if not isinstance(p, exp.EQ):
            continue
        for order_id, payment_id in ((p.this, p.expression), (p.expression, p.this)):
            if (isinstance(order_id, exp.Column) and isinstance(payment_id, exp.Column)
                    and order_id.name.lower() == "id" and payment_id.name.lower() == "order_id"
                    and sources.get(order_id.table.lower()) == "v_orders"
                    and sources.get(payment_id.table.lower()) == "v_payments"):
                links.append((order_id.table.lower(), payment_id.table.lower()))
    for order_alias, payment_alias in links:
        valid_dimensions = True
        for alias, table in sources.items():
            if table not in REVENUE_DIMENSIONS:
                continue
            parent_table, foreign_key = REVENUE_DIMENSIONS[table]
            parents = [a for a, t in sources.items() if t == parent_table]
            if parent_table == "v_orders":
                parents = [order_alias]
            connected = any(isinstance(p, exp.EQ) and any(
                isinstance(left, exp.Column) and left.table.lower() == alias and left.name.lower() == "id"
                and isinstance(right, exp.Column) and right.table.lower() in parents and right.name.lower() == foreign_key
                for left, right in ((p.this, p.expression), (p.expression, p.this))) for p in candidates)
            if not connected:
                valid_dimensions = False
        if not valid_dimensions:
            continue
        complete = any(isinstance(p, exp.EQ) and
                       any(isinstance(col, exp.Column) and col.table.lower() == order_alias
                           and col.name.lower() == "status" and _literal(value) == "completed"
                           for col, value in ((p.this, p.expression), (p.expression, p.this))) for p in predicates)
        projections = [_zero_default(p.this if isinstance(p, exp.Alias) else p) for p in select.expressions]
        amount = any(isinstance(agg, exp.Sum) and isinstance(agg.this, exp.Column)
                     and agg.this.table.lower() == payment_alias and agg.this.name.lower() == "amount"
                     for agg in projections)
        if complete and amount:
            return order_alias
    return None


def _date_bounds(predicates, start, end, sources, question, required_alias=None):
    bounds = {}
    for p in predicates:
        referenced = [c for c in p.find_all(exp.Column) if c.name.lower() in DATE_COLUMNS
                      and _column(c, c.name.lower(), sources, DATE_SOURCES[c.name.lower()])]
        if referenced and not isinstance(p, (exp.EQ, exp.GTE, exp.GT, exp.LTE, exp.LT)):
            return False
        if not isinstance(p, (exp.EQ, exp.GTE, exp.GT, exp.LTE, exp.LT)):
            continue
        col, literal = p.this, _literal(p.expression)
        if not isinstance(col, exp.Column) or col.name.lower() not in DATE_COLUMNS or literal is None:
            if referenced:
                return False
            continue
        if not _column(col, col.name.lower(), sources, DATE_SOURCES[col.name.lower()]):
            continue
        allowed = next((cols for word, cols in EVENT_DATES if word.search(question or "")), None)
        if allowed is not None and col.name.lower() not in allowed:
            continue
        if allowed is None and "v_orders" in sources.values() and col.name.lower() != "ordered_at":
            continue
        if required_alias and col.name.lower() == "ordered_at" and col.table.lower() != required_alias:
            continue
        try:
            value = date.fromisoformat(literal)
        except ValueError:
            continue
        key = (col.table.lower(), col.name.lower())
        entry = bounds.setdefault(key, [None, None])
        if isinstance(p, exp.EQ):
            upper = value + timedelta(days=1)
            entry[:] = [max(entry[0] or value, value), min(entry[1] or upper, upper)]
        elif isinstance(p, exp.GTE):
            entry[0] = max(entry[0] or value, value)
        elif isinstance(p, exp.GT):
            value += timedelta(days=1)
            entry[0] = max(entry[0] or value, value)
        elif isinstance(p, exp.LT):
            entry[1] = min(entry[1] or value, value)
        elif isinstance(p, exp.LTE):
            value += timedelta(days=1)
            entry[1] = min(entry[1] or value, value)
    return any(low == start and high == end for low, high in bounds.values())


def _components(tree):
    """WITH 쿼리를 (select, sources, predicates) 조각으로 나눈다(R18).

    지원하는 모양: 각 CTE 본문과 바깥 SELECT가 SELECT 하나이고, 그 안의 하위 쿼리는 WHERE 없이 CTE 이름만
    읽는다(동점 1위: WHERE n = (SELECT MIN(n) FROM cte)).
    sources에는 실제 뷰만 넣는다(CTE 이름은 뺀다). 그 밖의 모양은 None(확인 필요)이다."""
    if not isinstance(tree, exp.Select) or not tree.args.get("with_") or list(tree.find_all(exp.SetOperation)):
        return None
    ctes = tree.args["with_"].expressions
    names = {c.alias_or_name.lower() for c in ctes}
    bodies = [c.this for c in ctes]
    outer = tree.copy()
    outer.set("with_", None)
    parts = []
    for body in [*bodies, outer]:
        if not isinstance(body, exp.Select):
            return None
        # 하위 쿼리는 CTE 이름만 읽을 때 허용한다(예: 동점 1위를 모두 고르는 = (SELECT MIN(n) FROM cte)).
        nested = [s for s in body.find_all(exp.Select) if s is not body]
        if any(t.name.lower() not in names for s in nested for t in s.find_all(exp.Table)):
            return None
        if any(s.args.get("where") for s in nested):
            return None
        tables = list(body.find_all(exp.Table))
        sources = {t.alias_or_name.lower(): t.name.lower() for t in tables if t.name.lower() not in names}
        where = body.args.get("where")
        parts.append((body, sources, _mandatory(where.this) if where else []))
    return parts


def _unwrap_top(tree):
    """동점 1위 모양 WITH t AS (S) SELECT ... FROM t WHERE m = (SELECT MAX|MIN(m) FROM t)이면 S를 돌려준다.

    바깥은 1위 값과 같은 행만 남기므로 조건(기간·채널·점포·매출 정의)은 S에서 확인하면 된다. 아니면 그대로."""
    with_ = tree.args.get("with_") if isinstance(tree, exp.Select) else None
    if not with_ or len(with_.expressions) != 1 or not isinstance(with_.expressions[0].this, exp.Select):
        return tree
    name = with_.expressions[0].alias_or_name.lower()
    tables = [t.name.lower() for t in tree.find_all(exp.Table)
              if not any(t in cte.find_all(exp.Table) for cte in with_.expressions)]
    where = tree.args.get("where")
    if set(tables) != {name} or tree.args.get("joins") or tree.args.get("group") or not where             or not isinstance(where.this, exp.EQ):
        return tree
    left, right = where.this.this, where.this.expression
    if isinstance(left, exp.Subquery):
        left, right = right, left
    sub = right.this if isinstance(right, exp.Subquery) else None
    if not isinstance(left, exp.Column) or not isinstance(sub, exp.Select) or sub.args.get("where")             or len(sub.expressions) != 1 or not isinstance(sub.expressions[0], (exp.Max, exp.Min)):
        return tree
    agg = sub.expressions[0].this
    if not isinstance(agg, exp.Column) or agg.name.lower() != left.name.lower():
        return tree
    return with_.expressions[0].this


def _join_predicates(select):
    """JOIN ON의 필수 조건. 기간 검사에서만 WHERE 조건과 함께 본다(LEFT JOIN ON에 날짜를 거는 경우)."""
    out = []
    for j in select.args.get("joins") or []:
        on = j.args.get("on")
        out += _mandatory(on) if on is not None else []
    return out


def check_intent(question, sql, answers=()):
    """Return checked conditions and whether a final answer needs review."""
    question = normalize_years(question)
    answers = [normalize_years(a) for a in (answers or [])]
    reset_period = re.compile(r"전체\s*기간|기간\s*(?:제한\s*없|전체)")
    period = _period(_latest(question, answers, PERIOD, reset_period))
    channel_text = _latest(question, answers, CHANNEL, re.compile(r"전체\s*채널|모든\s*채널"))
    channels = set(CHANNEL.findall(channel_text))
    channels = {canonical_channel(c) for c in channels}
    channel_all = bool(re.search(r"전체\s*채널|모든\s*채널", channel_text))
    channel_ambiguous = channel_all and bool(channels)
    if channel_all and not channels:
        channels.clear()
    store_text = _latest(question, answers, STORE, re.compile(r"전체\s*점포|모든\s*점포"))
    stores = {canonical_store(x) for x in STORE.findall(store_text)}
    store_all = bool(re.search(r"전체\s*점포|모든\s*점포", store_text))
    store_ambiguous = store_all and bool(stores)
    if store_all and not stores:
        stores.clear()
    revenue_text = _latest(question, answers, re.compile(REVENUE))
    revenue = (bool(re.search(REVENUE, revenue_text))
               and not re.search(rf"(?:{REVENUE})\s*(?:목표|예산|계획|예측)", revenue_text))
    checks = []
    if not (period or channels or stores or revenue):
        return {"version": VERSION, "status": "not_checked", "checks": checks}
    try:
        tree = _unwrap_top(sqlglot.parse_one(sql, read="postgres"))
        selects = list(tree.find_all(exp.Select))
        simple = len(selects) == 1 and not list(tree.find_all(exp.SetOperation))
        select = selects[0] if simple else None
        sources = {t.alias_or_name.lower(): t.name.lower() for t in select.find_all(exp.Table)} if select else {}
        where = select.args.get("where") if select else None
        predicates = _mandatory(where.this) if where else []
        parts = None if simple else _components(tree)
    except Exception:
        simple, sources, predicates, parts = False, {}, [], None

    def add(label, ok, reason):
        checks.append({"condition": label, "status": "matched" if ok else "review", "reason": reason if not ok else ""})

    revenue_order = (_revenue_order(select, predicates, sources) if revenue and simple
                     and not re.search(rf"(?:취소|환불).*(?:{REVENUE})|(?:{REVENUE}).*(?:취소|환불)", revenue_text) else None)
    revenue_cte = False
    if parts and revenue and not re.search(rf"(?:취소|환불).*(?:{REVENUE})|(?:{REVENUE}).*(?:취소|환불)", revenue_text):
        revenue_cte = any(_revenue_order(sel, preds, srcs) for sel, srcs, preds in parts)
    if period:
        if simple:
            ok = period[0] == "absolute" and _date_bounds(predicates + _join_predicates(select), period[1], period[2],
                                                          sources, question, revenue_order)
        else:
            # Every CTE (and the outer query) that reads dated events must carry the same period.
            dated = [(sel, srcs, preds) for sel, srcs, preds in (parts or []) if FACT_VIEWS & set(srcs.values())]
            ok = bool(dated) and period[0] == "absolute" and all(
                _date_bounds(preds, period[1], period[2], srcs, question,
                             _revenue_order(sel, preds, srcs) if revenue else None)
                for sel, srcs, preds in dated)
        add("기간", ok, "기간의 기준일 또는 SQL 날짜 조건을 자동으로 확인하지 못했습니다.")
    if channels:
        negative = re.search(r"(?:모바일(?:\s*앱)?|앱\s*채널|오프라인|온라인)\s*(?:은|는|을|를|이|가|만)?\s*(?:제외|빼|아닌|이외)", channel_text)
        ok = (simple and not negative and not channel_ambiguous and len(channels) == 1 and "온라인" not in channels
              and _equal(predicates, "channel", next(iter(channels)), sources, CHANNEL_TABLES, revenue_order))
        if (not ok and simple and not negative and not channel_ambiguous and len(channels) == 1
                and "온라인" not in channels and RATIO.search(question)
                and not _mentions(predicates, "channel", sources, CHANNEL_TABLES)):
            # 비율·비중 질문은 분모에 전체 채널이 필요해 WHERE 대신 FILTER/CASE 조건에 채널을 건다.
            ok = _equal(_conditional_predicates(select), "channel", next(iter(channels)),
                        sources, CHANNEL_TABLES, revenue_order)
        add("채널", ok, "요청한 채널이 실제 조회 조건에 적용됐는지 확인해 주세요.")
    if stores:
        negative = re.search(r"(?:본점|점|서울)\s*(?:은|는|을|를|이|가|만)?\s*(?:제외|빼|아닌|이외|과|와|하고|및|또는|혹은|,)", store_text)
        ok = (simple and not negative and not store_ambiguous and len(stores) == 1
              and list(sources.values()).count("v_stores") == 1
              and _equal(predicates, "name", next(iter(stores)), sources, {"v_stores"})
              and _store_joined(select, predicates, sources, revenue_order))
        add("점포", ok, "요청한 점포가 실제 조회 조건에 적용됐는지 확인해 주세요.")
    if revenue:
        ok = bool(revenue_order) or revenue_cte
        add("매출 정의", ok, "완료 주문의 결제 금액 합계와 조인 조건을 확인해 주세요.")
    return {"version": VERSION, "status": "review" if any(c["status"] == "review" for c in checks) else "matched",
            "checks": checks}


def answers_from_events(events):
    return [e.get("args", {}).get("answer", "") for e in events
            if e.get("tool") == "ask_user" and e.get("by") == "user"]
