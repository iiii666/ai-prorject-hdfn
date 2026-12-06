"""SQL 정적 검사(sqlglot, postgres). 0토큰 1차 방어선이고 최종 통제는 DB 역할(lab_reader)이 맡는다(D4).

규칙: 문장 1개, SELECT/WITH(집합 연산 포함)만, 테이블은 lab.v_* 허용 목록만, 함수 허용 목록,
pg_* · information_schema 금지, 잠금 절 금지, 주석 제거.
"""
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.optimizer.scope import traverse_scope

ALLOWED_VIEWS = frozenset({
    "v_customers", "v_stores", "v_products", "v_orders", "v_order_items", "v_payments",
    "v_campaigns", "v_campaign_targets", "v_campaign_spend", "v_app_sessions", "v_budget_daily",
})

ALLOWED_FUNCS = frozenset("""
COUNT SUM AVG MIN MAX STDDEV STDDEV_POP STDDEV_SAMP VARIANCE MEDIAN PERCENTILE_CONT PERCENTILE_DISC
COUNT_IF ANY_VALUE BOOL_AND BOOL_OR
ROUND FLOOR CEIL CEILING ABS SIGN MOD POWER POW SQRT LN LOG EXP DIV SAFE_DIVIDE TO_NUMBER
COALESCE NULLIF GREATEST LEAST CASE IF CAST TRY_CAST
LEFT RIGHT SUBSTRING SUBSTR LOWER UPPER LENGTH TRIM LTRIM RTRIM CONCAT CONCAT_WS
SPLIT_PART POSITION STRPOS INITCAP
EXTRACT DATE_TRUNC TIMESTAMP_TRUNC DATE_PART TO_CHAR TIME_TO_STR TO_DATE STR_TO_DATE STR_TO_TIME
TS_OR_DS_TO_DATE DATE DATE_ADD DATE_SUB DATE_DIFF DATEDIFF CURRENT_DATE CURRENT_TIMESTAMP AGE
ROW_NUMBER RANK DENSE_RANK PERCENT_RANK CUME_DIST NTILE LAG LEAD FIRST_VALUE LAST_VALUE NTH_VALUE
""".split())

WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
               exp.TruncateTable, exp.Command, exp.Copy, exp.Grant)


@dataclass
class GuardResult:
    ok: bool
    reason: str = ""
    sql: str = ""
    tables: set = field(default_factory=set)


def _fail(reason):
    return GuardResult(False, reason)


def _func_name(f):
    return (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).upper()


def check(sql: str) -> GuardResult:
    if not sql or not sql.strip():
        return _fail("비어 있는 SQL이다")
    if len(sql) > 8000:
        return _fail("SQL은 8,000자 이하여야 한다")
    try:
        stmts = [s for s in sqlglot.parse(sql, read="postgres")
                 if s is not None and not isinstance(s, exp.Semicolon)]
    except ParseError as e:
        return _fail(f"SQL로 해석할 수 없다: {str(e).splitlines()[0][:120]}")
    if len(stmts) != 1:
        return _fail(f"문장은 1개만 허용한다(현재 {len(stmts)}개)")
    tree = stmts[0]
    if not isinstance(tree, exp.Query):
        return _fail(f"SELECT 또는 WITH 조회만 허용한다({type(tree).__name__})")
    if any(isinstance(n, WRITE_NODES) for n in tree.walk()):
        return _fail("데이터를 변경하는 구문은 허용하지 않는다")
    if any(n.args.get("locks") for n in tree.find_all(exp.Select)):
        return _fail("잠금 절(FOR UPDATE 등)은 허용하지 않는다")
    if any(w.args.get("recursive") for w in tree.find_all(exp.With)):
        return _fail("재귀 쿼리는 허용하지 않는다")
    if any(isinstance(n, (exp.Operator, exp.ObjectIdentifier)) for n in tree.walk()):
        return _fail("명시적 연산자 또는 시스템 객체 식별자는 허용하지 않는다")
    tables = set()
    # A CTE is visible only within its own SQL scope. An inner CTE with the
    # same name must never exempt an outer table from the allowlist.
    sources = []
    resolved = set()
    try:
        for scope in traverse_scope(tree):
            for _, (node, source) in scope.selected_sources.items():
                if isinstance(node, exp.Table):
                    resolved.add(id(node))
                if isinstance(source, exp.Table):
                    sources.append(source)
    except Exception:
        return _fail("SQL의 테이블 범위를 확인할 수 없다")
    if any(id(t) not in resolved for t in tree.find_all(exp.Table)):
        return _fail("SQL의 테이블 범위를 확인할 수 없다")
    for t in sources:
        name, schema = t.name, (t.db or "")
        if name.lower().startswith("pg_") or schema.lower().startswith("pg_"):
            return _fail(f"시스템 카탈로그(pg_*)는 조회할 수 없다: {t.sql()}")
        if schema.lower() == "information_schema" or name.lower() == "information_schema":
            return _fail("information_schema는 조회할 수 없다")
        if t.catalog or schema not in ("", "lab") or name not in ALLOWED_VIEWS:
            return _fail(f"허용된 lab.v_* 뷰만 조회할 수 있다: {t.sql()}")
        tables.add(name)
    for f in tree.find_all(exp.Func):
        # sqlglot은 AND·OR·EXISTS 같은 연산자도 Func로 표현한다. 이는 함수가 아니므로 검사하지 않는다
        # (EXISTS 안의 하위 쿼리는 위 테이블 검사에서 이미 확인했다).
        if isinstance(f, (exp.Connector, exp.Exists)):
            continue
        if isinstance(f.parent, exp.Dot):
            return _fail("스키마가 지정된 함수는 허용하지 않는다")
        if _func_name(f) not in ALLOWED_FUNCS:
            return _fail(f"허용하지 않는 함수다: {_func_name(f).lower()}")
    if any(t.this == exp.DataType.Type.USERDEFINED for t in tree.find_all(exp.DataType)):
        return _fail("사용자 정의 자료형은 허용하지 않는다")
    return GuardResult(True, "", tree.sql(dialect="postgres", comments=False), tables)
