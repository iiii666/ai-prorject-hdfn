"""Conservative checks of a small, explicit subset of question conditions.

This is not a natural-language understanding or SQL correctness proof. Unsupported
wording and query shapes are marked for review rather than treated as verified.
"""
import re
from datetime import date, timedelta

import sqlglot
from sqlglot import exp

VERSION = "intent-2026-12-11.1"   # .1: 완료 조건을 CASE·FILTER로 건 결제 금액 합계도 매출 정의로 인정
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


# "…점"으로 끝나지만 점포 이름이 아닌 말. "현대백화점 상품권"(결제 수단), "기준점", "시점" 등.
NOT_STORE = ("백화점", "기준점", "시점", "관점", "지점", "장점", "단점", "문제점", "차이점", "공통점", "중점", "정점",
             "거점", "상점", "개선점", "시작점", "출발점", "접점", "만점", "평점", "초점", "득점", "쟁점", "요점",
             "약점", "강점", "허점", "분기점", "교차점", "반환점", "편의점", "할인점", "대리점", "가맹점", "직영점",
             "전문점", "면세점", "아울렛점")
STORE_EXCLUDE = re.compile(r"(?:본점|점|서울|압구정|판교|더현대)\s*(?:은|는|을|를|이|가|만)?\s*(?:제외|빼|아닌|이외)")
STORE_VAGUE = re.compile(r"다른\s*(?:점포|지점|매장)|나머지|그\s*외|기타\s*(?:점포|지점|매장)|타\s*(?:점포|지점|매장)")


def store_mentions(text):
    out = set()
    for word in STORE.findall(text):
        stop = next((s for s in NOT_STORE if re.sub(r"\s+", "", word).endswith(s)), None)
        if stop is None:
            out.add(canonical_store(word))
            continue
        head = re.sub(r"\s+", "", word)[:-len(stop)]
        if head in STORE_NAMES:  # "판교지점" → 판교점
            out.add(STORE_NAMES[head])
    return out


# 채널: "매장에서 구매", "앱 주문"처럼 채널을 뜻하는 말도 채널 조건으로 본다. "매장별"·"매장 매출"은 점포 이야기라 제외.
CHANNEL = re.compile(r"모바일(?:\s*앱)?|앱\s*채널|오프라인|온라인|앱\s*(?:주문|구매|결제|매출|판매)|앱(?:에서|으로)|"
                     r"매장(?:에서)?\s*(?:구매|주문|결제)")
# 주문 채널 값은 이 둘뿐이다(sql_tools 스키마 설명, schema_check). 온라인 주문은 모바일 앱 주문이다.
CHANNELS = frozenset({"모바일 앱", "오프라인"})
CHANNEL_EXCLUDE = re.compile(r"(?:모바일(?:\s*앱)?|앱(?:\s*채널)?|오프라인|온라인)\s*(?:은|는|을|를|이|가|만)?\s*"
                             r"(?:제외|빼|아닌|이외)")


def canonical_channel(text):
    if "오프라인" in text or text.startswith("매장"):
        return "오프라인"
    return "모바일 앱"


# 매출과 같은 말. "실적"(예산·실적 표)과 "결제 금액"(결제 수단별 합계처럼 결제 표 자체를 묻는 말)은 매출 정의
# (완료 주문)와 다른 질문일 수 있어 넣지 않는다. 골든 문항 agg-005가 "결제 수단별 결제 금액 합계"다.
REVENUE = r"매출|판매액|판매\s*금액"


def _latest(question, answers, pattern, reset=None):
    value = question or ""
    for answer in answers or []:
        if pattern.search(answer) or (reset and reset.search(answer)):
            value = answer
    return value


RELATIVE = re.compile(r"지난|이번|최근|작년|올해|올\s*한\s*해|전년|금년|연초|연말|어제|오늘|내일|이후|이전|이래|"
                      r"전\s*분기|째\s*주|주차|초순|중순|하순|월초|월말")
# 연·월·일·분기·반기 하나를 가리키는 말. 연도가 없으면 앞에서 말한 연도를 이어 쓴다("2025년 1월부터 3월까지").
MENTION = re.compile(r"(?<!\d)(?:(?P<y>20\d{2})\s*년?\s*)?(?:(?P<q>[1-4])\s*분기|(?P<h>[상하])\s*반기"
                     r"|(?P<m>1[0-2]|0?[1-9])\s*월(?:\s*(?P<d>[12]\d|3[01]|0?[1-9])\s*일)?"
                     r"|(?P<d2>[12]\d|3[01]|0?[1-9])\s*일)?(?!\d)")
RANGE_SEP = re.compile(r"(?:부터|에서)?\s*(?:~|∼|-)?\s*")
LIST_SEP = re.compile(r"(?:과|와|및|,|하고|그리고|이랑|랑|대비|vs\.?|VS\.?)")


def _months(start, n):
    month = start.month - 1 + n
    return date(start.year + month // 12, month % 12 + 1, 1)


def _normalize_dates(text):
    text = re.sub(r"(?<!\d)(20\d{2})[-./](\d{1,2})[-./](\d{1,2})(?!\d)", r"\1년 \2월 \3일", text)
    text = re.sub(r"(?<!\d)(20\d{2})[-./](\d{1,2})(?![\d.])", r"\1년 \2월", text)
    # "1~3월" → "1월~3월"
    return re.sub(r"(?<![\d.])(\d{1,2})\s*[~∼-]\s*(\d{1,2})\s*(월|일|분기)", r"\1\3~\2\3", text)


def _mention_interval(m, year, month):
    y = int(m["y"]) if m["y"] else year
    if y is None:
        raise LookupError("연도 없음")
    if m["q"]:
        start = date(y, 3 * int(m["q"]) - 2, 1)
        return start, _months(start, 3), y, None
    if m["h"]:
        start = date(y, 1 if m["h"] == "상" else 7, 1)
        return start, _months(start, 6), y, None
    if m["m"]:
        mo = int(m["m"])
        if m["d"]:
            start = date(y, mo, int(m["d"]))
            return start, start + timedelta(days=1), y, mo
        start = date(y, mo, 1)
        return start, _months(start, 1), y, mo
    if m["d2"]:
        if month is None or m["y"]:
            raise LookupError("월 없음")
        start = date(y, month, int(m["d2"]))
        return start, start + timedelta(days=1), y, month
    start = date(y, 1, 1)
    return start, date(y + 1, 1, 1), y, None


def _period(text):
    """질문의 기간을 [start, end) 하나로 읽는다. 읽지 못하면 ("relative_or_range", …)로 확인 필요를 남긴다.

    지원: 연·월·일, 분기(1분기), 반기(상반기), 범위(부터~까지, ~), 이어지는 기간의 나열(3월과 4월).
    상대 기간(지난달·최근)과 이어지지 않는 나열(3월과 5월), 날짜 사이에 다른 말이 낀 경우는 확인 필요."""
    reset = re.search(r"전체\s*기간|기간\s*(?:제한\s*없|전체)", text)
    if reset:
        return ("relative_or_range", None, None) if PERIOD.search(text[:reset.start()] + text[reset.end():]) else None
    if not PERIOD.search(text):
        return None
    relative = ("relative_or_range", None, None)
    if RELATIVE.search(text) or re.search(r"(?:년|월|일|분기|반기|20\d{2})\s*(?:은|는|을|를|이|가|만)?\s*"
                                          r"(?:제외|빼|아닌|이외)", text):
        return relative
    text = _normalize_dates(text)
    mentions = [m for m in MENTION.finditer(text) if any(m.group(g) for g in ("y", "q", "h", "m", "d2"))]
    if not mentions or (len(mentions) == 1 and re.search(r"부터|까지|~|∼|사이", text)):
        return relative  # "3월부터"처럼 한쪽 끝만 있는 범위
    rest = text
    for m in reversed(mentions):
        rest = rest[:m.start()] + " " + rest[m.end():]
    if PERIOD.search(rest):
        return relative
    try:
        year = month = None
        intervals = []
        for m in mentions:
            start, end, year, month = _mention_interval(m, year, month)
            intervals.append((start, end))
    except LookupError:
        return relative
    except ValueError:
        return ("invalid", None, None)
    start, end = intervals[0]
    for (a, b), (prev, cur) in zip(intervals[1:], zip(mentions, mentions[1:])):
        between = text[prev.end():cur.start()].strip()
        if between and RANGE_SEP.fullmatch(between) and (between not in ("부터", "에서")
                                                         or text[cur.end():].lstrip().startswith(("까지", "사이"))):
            if a < start:
                return ("invalid", None, None)
            end = max(end, b)
        elif LIST_SEP.fullmatch(between) and (a <= end and b >= start):
            # 나열은 이어질 때만 한 기간으로 본다(3월과 4월 → 3/1~5/1).
            start, end = min(start, a), max(end, b)
        else:
            return relative
    return ("absolute", start, end)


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



def _conjuncts(node):
    """AND로 묶인 조건 전부(OR·NOT 덩어리도 하나로 포함한다)."""
    if node is None:
        return []
    if isinstance(node, exp.Paren):
        return _conjuncts(node.this)
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def _value_filter(conjuncts, name, sources, tables, required_alias=None):
    """열 하나에 걸린 값 조건을 (포함 집합 또는 None, 제외 집합)으로 읽는다.

    = / IN / <> / != / NOT IN 과 문자열 값만 읽는다. 그 밖의 모양(OR, LIKE 등)이 그 열에 걸려 있으면 "invalid".
    조건이 없으면 None."""
    include, exclude, seen = None, set(), False
    for p in conjuncts:
        columns = [c for c in p.find_all(exp.Column) if _column(c, name, sources, tables)]
        if not columns:
            continue
        seen = True
        if required_alias is not None and any(c.table.lower() != required_alias for c in columns):
            return "invalid"
        negated = isinstance(p, exp.Not)
        body = _unwrap(p.this) if negated else p
        values = None
        if isinstance(body, (exp.EQ, exp.NEQ)):
            pairs = ((body.this, body.expression), (body.expression, body.this))
            values = next(({_literal(v)} for c, v in pairs if c in columns and _literal(v) is not None), None)
            negated ^= isinstance(body, exp.NEQ)
        elif isinstance(body, exp.In) and body.this in columns and not body.args.get("query"):
            literals = [_literal(v) for v in body.expressions]
            values = set(literals) if literals and None not in literals else None
        if values is None:
            return "invalid"
        if negated:
            exclude |= values
        else:
            include = values if include is None else include & values
    return (include, exclude) if seen else None


def _values_match(found, want, universe=None):
    """want = ("in", 집합) | ("out", 집합). universe를 알면(채널) 남는 값 집합으로 비교한다."""
    if found == "invalid":
        return False
    include, exclude = found if found else (None, set())
    if universe is not None:
        left = (include if include is not None else universe) - exclude
        target = want[1] if want[0] == "in" else universe - want[1]
        return left == target and (found is not None or target == universe)
    if want[0] == "in":
        return include == want[1] and not (exclude & want[1])
    return include is None and exclude == want[1]


RATIO = re.compile(r"비율|비중|퍼센트|백분율|%|점유율")


def _conditional_predicates(select):
    """SELECT 목록 집계의 FILTER(WHERE …)와 CASE WHEN 조건에서 AND로 묶인 조건.

    HAVING은 보지 않는다. 고객 보호가 붙이는 코호트 조건(FILTER(WHERE NOT COALESCE(조건, FALSE)))이 거기 있다."""
    found = []
    filters = [f for p in select.expressions for f in p.find_all(exp.Filter)]
    cases = [c for p in select.expressions for c in p.find_all(exp.Case)]
    for flt in filters:
        where = flt.args.get("expression")
        if isinstance(where, exp.Where):
            found += _conjuncts(where.this)
    for case in cases:
        # 거르는 CASE만: WHEN 하나에 ELSE가 없거나 0·NULL. ELSE p.amount처럼 나머지도 더하면 거르지 않는다.
        ifs, default = case.args.get("ifs") or [], case.args.get("default")
        if len(ifs) == 1 and (default is None or isinstance(default, exp.Null) or _literal(default) in ("0", "0.0")):
            found += _conjuncts(ifs[0].this)
        else:
            found.append(case)  # 그 열을 다루면 "invalid"가 된다
    return found


PERCENT = {"1", "1.0", "100", "100.0"}


def _strip_scale(node):
    """ROUND(…), CAST, 괄호, 상수 곱하기(* 100), COALESCE(x, 0), NULLIF(x, 0)를 벗긴다."""
    while True:
        if isinstance(node, (exp.Paren, exp.Cast, exp.Round)):
            node = node.this
        elif isinstance(node, exp.Mul) and _literal(_unwrap(node.expression)) in PERCENT:
            node = node.this
        elif isinstance(node, exp.Mul) and _literal(_unwrap(node.this)) in PERCENT:
            node = node.expression
        elif isinstance(node, exp.Nullif) and _literal(node.expression) in ("0", "0.0"):
            node = node.this
        elif _zero_default(node) is not node:
            node = _zero_default(node)
        else:
            return node


def _amount_sum(node, payment_alias):
    node = _strip_scale(node)
    if isinstance(node, exp.Filter):
        node = node.this
    if not isinstance(node, exp.Sum):
        return False
    value = node.this
    if isinstance(value, exp.Case):
        # SUM(CASE WHEN 조건 THEN p.amount [ELSE 0 | ELSE NULL] END)
        ifs, default = value.args.get("ifs") or [], value.args.get("default")
        if len(ifs) != 1 or not (default is None or isinstance(default, exp.Null)
                                 or _literal(default) in ("0", "0.0")):
            return False
        value = ifs[0].args.get("true")
    return (isinstance(value, exp.Column) and value.table.lower() == payment_alias
            and value.name.lower() == "amount")


def _amount_share(node, payment_alias):
    """매출 비중: SUM(amount) FILTER(…) * 100 / SUM(amount) 같은 매출끼리의 나눗셈."""
    node = _strip_scale(node)
    return (isinstance(node, exp.Div) and _amount_sum(node.this, payment_alias)
            and _amount_sum(node.expression, payment_alias))


def _completed_amount(node, order_alias, payment_alias):
    """완료 조건을 집계식 안에 건 결제 금액 합계. WHERE o.status = 'completed'와 같은 매출이다.

    SUM(CASE WHEN o.status = 'completed' THEN p.amount [ELSE 0 | ELSE NULL] END)
    SUM(p.amount) FILTER (WHERE o.status = 'completed')
    ELSE p.amount처럼 완료가 아닌 결제를 더하는 모양은 인정하지 않는다."""
    def completed(cond):
        while isinstance(cond, exp.Paren):
            cond = cond.this
        return isinstance(cond, exp.EQ) and any(
            isinstance(col, exp.Column) and col.table.lower() == order_alias
            and col.name.lower() == "status" and _literal(value) == "completed"
            for col, value in ((cond.this, cond.expression), (cond.expression, cond.this)))

    def amount(col):
        return (isinstance(col, exp.Column) and col.table.lower() == payment_alias
                and col.name.lower() == "amount")

    if isinstance(node, exp.Filter) and isinstance(node.this, exp.Sum) and amount(node.this.this):
        where = node.expression
        return completed(where.this if isinstance(where, exp.Where) else where)
    if isinstance(node, exp.Sum) and isinstance(node.this, exp.Case):
        case = node.this
        ifs, default = case.args.get("ifs") or [], case.args.get("default")
        return (len(ifs) == 1 and completed(ifs[0].this) and amount(ifs[0].args.get("true"))
                and (default is None or isinstance(default, exp.Null) or _literal(default) in ("0", "0.0")))
    return False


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


def _revenue_join_filters(select, order_alias, payment_alias):
    """JOIN ON에 건 조건 중 WHERE처럼 결제 금액 합계를 거르는 것.

    INNER JOIN의 ON 조건은 WHERE와 같다. LEFT JOIN은 붙는 쪽만 거른다: 결제를 붙이는 LEFT JOIN의 ON이거나,
    주문을 붙이는 LEFT JOIN의 ON이고 결제가 그 뒤에 주문에 붙을 때(점포 LEFT JOIN 주문 LEFT JOIN 결제)만
    조건에 맞지 않는 주문의 결제가 빠진다. 결제가 FROM이면 주문 쪽 조건으로 결제가 빠지지 않는다."""
    joins = select.args.get("joins") or []
    if any(str(j.args.get("side") or "").upper() in ("RIGHT", "FULL") for j in joins):
        return []
    base = select.args.get("from_") or select.args.get("from")
    base_alias = base.this.alias_or_name.lower() if base is not None and isinstance(base.this, exp.Table) else None
    aliases = [j.this.alias_or_name.lower() if isinstance(j.this, exp.Table) else None for j in joins]
    out = []
    for i, j in enumerate(joins):
        on = j.args.get("on")
        if on is None:
            continue
        side = str(j.args.get("side") or "").upper()
        if (not side or aliases[i] == payment_alias
                or (aliases[i] == order_alias and base_alias != payment_alias and payment_alias in aliases[i + 1:])):
            out += _mandatory(on)
    return out


def _revenue_order(select, predicates, sources, ratio=False):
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
                           for col, value in ((p.this, p.expression), (p.expression, p.this)))
                       for p in predicates + _revenue_join_filters(select, order_alias, payment_alias))
        projections = [_zero_default(p.this if isinstance(p, exp.Alias) else p) for p in select.expressions]
        amount = any(isinstance(agg, exp.Sum) and isinstance(agg.this, exp.Column)
                     and agg.this.table.lower() == payment_alias and agg.this.name.lower() == "amount"
                     for agg in projections)
        amount = amount or (ratio and any(_amount_share(agg, payment_alias) for agg in projections))
        if complete and amount:
            return order_alias
        if any(_completed_amount(agg, order_alias, payment_alias) for agg in projections):
            return order_alias
    return None


FLIP = {exp.GTE: exp.LTE, exp.GT: exp.LT, exp.LTE: exp.GTE, exp.LT: exp.GT, exp.EQ: exp.EQ}


def _unwrap(node):
    while isinstance(node, (exp.Cast, exp.Paren)):
        node = node.this
    return node


def _day(node):
    """'2025-03-01', DATE '2025-03-01', '2025-03-01'::date → date. 시각이 붙은 값은 읽지 않는다(문자열 비교가 달라진다)."""
    value = _literal(_unwrap(node))
    if value is None or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _prefix_interval(value):
    """'2025', '2025-03', '2025-03-01' → 그 연·월·일의 [start, end). 날짜 열이 모두 'YYYY-MM-DD' 문자열이라
    앞자리가 같으면 그 기간 안이다."""
    m = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", value or "")
    if not m:
        return None
    try:
        if m[3]:
            start = date(int(m[1]), int(m[2]), int(m[3]))
            return start, start + timedelta(days=1)
        if m[2]:
            start = date(int(m[1]), int(m[2]), 1)
            return start, _months(start, 1)
        return date(int(m[1]), 1, 1), date(int(m[1]) + 1, 1, 1)
    except ValueError:
        return None


TRUNC_UNITS = {"YEAR": 12, "QUARTER": 3, "MONTH": 1}
FORMAT_LENGTH = {"%Y": 4, "%Y-%m": 7, "%Y-%m-%d": 10}


def _date_term(node):
    """날짜 조건의 열 쪽: (열, 꼴). 꼴은 ("value",) | ("prefix", n) | ("trunc", 단위) | ("extract", 부분)."""
    node = _unwrap(node)
    if isinstance(node, exp.Column):
        return node, ("value",)
    if isinstance(node, exp.Left) and isinstance(_unwrap(node.this), exp.Column):
        n = _literal(node.expression)
        return (_unwrap(node.this), ("prefix", int(n))) if n and n.isdigit() else None
    if isinstance(node, exp.Substring) and isinstance(_unwrap(node.this), exp.Column):
        start, n = _literal(node.args.get("start")), _literal(node.args.get("length"))
        return (_unwrap(node.this), ("prefix", int(n))) if start == "1" and n and n.isdigit() else None
    if isinstance(node, exp.TimeToStr) and isinstance(_unwrap(node.this), exp.Column):
        n = FORMAT_LENGTH.get(_literal(node.args.get("format")))
        return (_unwrap(node.this), ("prefix", n)) if n else None
    if isinstance(node, (exp.TimestampTrunc, exp.DateTrunc)) and isinstance(_unwrap(node.this), exp.Column):
        unit = str(node.args.get("unit").name if node.args.get("unit") else "").upper()
        return (_unwrap(node.this), ("trunc", unit)) if unit in TRUNC_UNITS or unit == "DAY" else None
    if isinstance(node, exp.Extract) and isinstance(_unwrap(node.expression), exp.Column):
        part = str(node.this.name).upper()
        return (_unwrap(node.expression), ("extract", part)) if part in ("YEAR", "QUARTER", "MONTH") else None
    return None


def _date_constraint(p):
    """조건 하나를 (열, 하한, 상한) 또는 (열, "extract", 부분, 값)으로 읽는다. 읽지 못하면 None."""
    if isinstance(p, exp.Between):
        term = _date_term(p.this)
        low, high = _day(p.args.get("low")), _day(p.args.get("high"))
        if term and term[1] == ("value",) and low and high:
            return term[0], low, high + timedelta(days=1)
        return None
    if isinstance(p, exp.Like) and isinstance(_unwrap(p.this), exp.Column) and not isinstance(p.this, exp.Cast):
        pattern = _literal(p.expression) or ""
        m = re.fullmatch(r"(\d{4}(?:-\d{2}(?:-\d{2})?)?)(-?%)?", pattern)
        span = _prefix_interval(m[1]) if m and (m[2] or len(m[1]) == 10) else None
        return (p.this, *span) if span else None
    if type(p) not in FLIP:
        return None
    left, right, op = p.this, p.expression, type(p)
    if _date_term(left) is None:
        left, right, op = right, left, FLIP[op]
    term = _date_term(left)
    if term is None:
        return None
    col, form = term
    if form == ("value",):
        value = _day(right)
        if value is None:
            return None
        one = value + timedelta(days=1)
        return {exp.EQ: (col, value, one), exp.GTE: (col, value, None), exp.GT: (col, one, None),
                exp.LT: (col, None, value), exp.LTE: (col, None, one)}[op]
    if op is not exp.EQ:
        return None
    if form[0] == "prefix":
        value = _literal(_unwrap(right))
        span = _prefix_interval(value) if value and len(value) == form[1] else None
        return (col, *span) if span else None
    if form[0] == "trunc":
        value = _day(right)
        if value is None:
            return None
        if form[1] == "DAY":
            return col, value, value + timedelta(days=1)
        months = TRUNC_UNITS[form[1]]
        if value.day != 1 or (value.month - 1) % months:
            return col, value, value  # 잘린 값이 될 수 없는 날짜: 빈 기간
        return col, value, _months(value, months)
    value = _literal(_unwrap(right))
    return (col, "extract", form[1], int(value)) if value and value.isdigit() else None


def _date_bounds(predicates, start, end, sources, question, required_alias=None):
    bounds, extracts = {}, {}
    allowed = next((cols for word, cols in EVENT_DATES if word.search(question or "")), None)
    for p in predicates:
        referenced = [c for c in p.find_all(exp.Column) if c.name.lower() in DATE_COLUMNS
                      and _column(c, c.name.lower(), sources, DATE_SOURCES[c.name.lower()])]
        if not referenced:
            continue
        found = _date_constraint(p)
        if found is None:
            return False
        col = found[0]
        if col.name.lower() not in DATE_COLUMNS or not _column(col, col.name.lower(), sources,
                                                                 DATE_SOURCES[col.name.lower()]):
            return False
        if allowed is not None and col.name.lower() not in allowed:
            continue
        if allowed is None and "v_orders" in sources.values() and col.name.lower() != "ordered_at":
            continue
        if required_alias and col.name.lower() == "ordered_at" and col.table.lower() != required_alias:
            continue
        key = (col.table.lower(), col.name.lower())
        if found[1] == "extract":
            if extracts.setdefault(key, {}).setdefault(found[2], found[3]) != found[3]:
                return False
            continue
        entry = bounds.setdefault(key, [None, None])
        low, high = found[1], found[2]
        if low is not None:
            entry[0] = max(entry[0] or low, low)
        if high is not None:
            entry[1] = min(entry[1] or high, high)
    for key, parts in extracts.items():
        # EXTRACT(YEAR …) = 2025 [AND EXTRACT(MONTH|QUARTER …) = n]: 연도가 있어야 기간이 된다.
        if "YEAR" not in parts or ("MONTH" in parts and "QUARTER" in parts):
            return False
        try:
            if "MONTH" in parts:
                low = date(parts["YEAR"], parts["MONTH"], 1)
                high = _months(low, 1)
            elif "QUARTER" in parts:
                low = date(parts["YEAR"], 3 * parts["QUARTER"] - 2, 1)
                high = _months(low, 3)
            else:
                low, high = date(parts["YEAR"], 1, 1), date(parts["YEAR"] + 1, 1, 1)
        except ValueError:
            return False
        entry = bounds.setdefault(key, [None, None])
        entry[0] = max(entry[0] or low, low)
        entry[1] = min(entry[1] or high, high)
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
    stores = store_mentions(store_text)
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
        simple, sources, predicates, parts, select, where = False, {}, [], None, None, None

    def add(label, ok, reason):
        checks.append({"condition": label, "status": "matched" if ok else "review", "reason": reason if not ok else ""})

    ratio = bool(RATIO.search(question))
    revenue_order = (_revenue_order(select, predicates, sources, ratio) if revenue and simple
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

    def values_ok(want, name, tables, universe=None, alias=None):
        """WHERE의 값 조건이 요청과 같은지. 비율·비중 질문은 분모에 전체가 필요해 그 값을 FILTER/CASE 조건에
        걸므로, WHERE에 그 열 조건이 없을 때 FILTER/CASE 조건을 대신 본다."""
        found = _value_filter(conjuncts, name, sources, tables, alias)
        if _values_match(found, want, universe):
            return True
        if found is not None or not ratio or want[0] != "in" or len(want[1]) != 1:
            return False
        inner = _value_filter(_conditional_predicates(select), name, sources, tables, alias)
        return inner not in (None, "invalid") and _values_match(inner, want, universe)

    # WITH 쿼리는 사건(주문·결제 등)을 읽는 조각마다 같은 조건이 걸려 있어야 한다(기간과 같은 규칙).
    if simple:
        scopes = [(select, sources, predicates, _conjuncts(where.this) if where else [])]
    else:
        scopes = [(sel, srcs, preds, _conjuncts(sel.args["where"].this) if sel.args.get("where") else [])
                  for sel, srcs, preds in (parts or []) if FACT_VIEWS & set(srcs.values())]

    def values_ok(want, name, tables, universe=None, store=False):
        """WHERE의 값 조건이 요청과 같은지. 비율·비중 질문은 분모에 전체가 필요해 그 값을 FILTER/CASE 조건에
        걸므로, WHERE에 그 열 조건이 없을 때 FILTER/CASE 조건을 대신 본다."""
        if not scopes:
            return False
        for sel, srcs, preds, conj in scopes:
            alias = (_revenue_order(sel, preds, srcs, ratio) if revenue else None) if not simple else revenue_order
            if store:
                # 점포 이름은 v_stores에 있고, 매출 질문이면 그 점포가 매출 주문에 이어져 있어야 한다.
                if not (list(srcs.values()).count("v_stores") == 1 and _store_joined(sel, preds, srcs, alias)):
                    return False
                alias = None
            found = _value_filter(conj, name, srcs, tables, alias)
            if _values_match(found, want, universe):
                continue
            if found is not None or not ratio or want[0] != "in" or len(want[1]) != 1:
                return False
            inner = _value_filter(_conditional_predicates(sel), name, srcs, tables, alias)
            if inner in (None, "invalid") or not _values_match(inner, want, universe):
                return False
        return True

    if channels:
        want = ("out" if CHANNEL_EXCLUDE.search(channel_text) else "in", channels)
        ok = (not channel_ambiguous and channels <= CHANNELS
              and values_ok(want, "channel", CHANNEL_TABLES, CHANNELS))
        add("채널", ok, "요청한 채널이 실제 조회 조건에 적용됐는지 확인해 주세요.")
    if stores:
        want = ("out" if STORE_EXCLUDE.search(store_text) else "in", stores)
        vague = STORE_VAGUE.search(store_text) or re.search(r"(?:본점|점|서울)\s*(?:또는|혹은)", store_text)
        ok = not vague and not store_ambiguous and values_ok(want, "name", {"v_stores"}, store=True)
        add("점포", ok, "요청한 점포가 실제 조회 조건에 적용됐는지 확인해 주세요.")
    if revenue:
        ok = bool(revenue_order) or revenue_cte
        add("매출 정의", ok, "완료 주문의 결제 금액 합계와 조인 조건을 확인해 주세요.")
    return {"version": VERSION, "status": "review" if any(c["status"] == "review" for c in checks) else "matched",
            "checks": checks}


def answers_from_events(events):
    return [e.get("args", {}).get("answer", "") for e in events
            if e.get("tool") == "ask_user" and e.get("by") == "user"]
