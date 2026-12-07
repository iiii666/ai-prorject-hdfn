// Schema change agent: detection, impact-based proposals, SQL guard,
// rehearsal (always rolled back) and decisions, on the SQLite fixture.
import test, { after } from "node:test";
import assert from "node:assert/strict";

process.env.DW_TEST_SQLITE = "1";
process.env.DW_DB_PATH = ":memory:";
const { seed, close, db, all } = await import("../server/db.mjs");
await seed();
const sc = await import("../server/schema-change.mjs");
const { catalog } = await import("../server/catalog.mjs");
const { appendColumn } = await import("../server/column-lineage.mjs");
await sc.initializeSchemaChanges();
// Rule-based proposals only: never call the network from tests.
delete process.env.OPENAI_API_KEY;
after(close);

const table = (id, columns) => ({
  id,
  kind: "table",
  internal: false,
  depth: 0,
  columns: columns.map(([name, type, num]) => ({ name, type, num, usedBy: [], viewRefs: [], fkIn: [], fkOut: null })),
});

test("diff tells renames, type changes, additions, drops and dropped views apart", () => {
  const base = {
    assets: [
      table("t", [["id", "bigint", 1], ["code", "varchar(10)", 2], ["old", "text", 3], ["gone", "text", 4]]),
      { ...table("settings", [["key", "text", 1]]), internal: true },
      { id: "v1", kind: "view", internal: false, depth: 1, columns: [] },
      { id: "v2", kind: "view", internal: false, depth: 2, columns: [] },
    ],
    edges: [],
  };
  const cur = {
    assets: [
      table("t", [["id", "bigint", 1], ["code", "varchar(40)", 2], ["renamed", "text", 3], ["added", "date", 5]]),
      table("settings", [["key", "text", 1], ["extra", "text", 2]]),
      { id: "v1", kind: "view", internal: false, depth: 1, columns: [] },
    ],
    edges: [],
  };
  const changes = sc.diffSnapshots(base, cur);
  const brief = changes.map((c) => `${c.kind}:${c.asset}.${c.column}`).sort();
  assert.deepEqual(brief, ["add:t.added", "drop:t.gone", "rename:t.old", "type:t.code", "views_dropped:v2."]);
  assert.equal(changes.find((c) => c.kind === "rename").after.name, "renamed");
  assert.equal(changes.find((c) => c.kind === "type").after.type, "varchar(40)");
  // Keys are stable, so a review stays attached to its change.
  assert.deepEqual(sc.diffSnapshots(base, cur).map((c) => c.key), changes.map((c) => c.key));
});

test("the first look saves a baseline, later table changes are detected", async () => {
  const first = await sc.schemaChanges();
  assert.equal(first.baselineCreated, true);
  assert.deepEqual(first.changes, []);
  assert.ok(first.tables.some((t) => t.id === "orders"));
  assert.ok(!first.tables.some((t) => t.id === "schema_baseline"));

  db.exec("ALTER TABLE orders ADD COLUMN coupon_code TEXT");
  db.exec("ALTER TABLE products RENAME COLUMN category TO category_name");
  const next = await sc.schemaChanges();
  assert.equal(next.baselineCreated, false);
  const brief = next.changes.map((c) => `${c.kind}:${c.asset}.${c.column}`).sort();
  assert.deepEqual(brief, ["add:orders.coupon_code", "rename:products.category"]);
});

test("a detected addition gets options, and rehearsal leaves nothing behind", async () => {
  const { changes } = await sc.schemaChanges();
  const add = changes.find((c) => c.kind === "add");
  const review = await sc.analyzeChange({ key: add.key });
  assert.equal(review.status, "proposed");
  assert.equal(review.proposal.mode, "rules");
  assert.deepEqual(review.proposal.options.map((o) => o.id), ["propagate", "keep", "revert"]);
  assert.equal(review.proposal.recommended, "keep");
  assert.deepEqual(review.proposal.impact.tableViews, ["dw_fact_orders"]);

  const revert = review.proposal.options.find((o) => o.id === "revert");
  assert.match(revert.sql, /ALTER TABLE "orders" DROP COLUMN "coupon_code"/);
  const rehearsed = await sc.rehearseOption(review.id, { option: "revert" });
  const result = rehearsed.proposal.options.find((o) => o.id === "revert").rehearsal;
  assert.equal(result.ok, true);
  assert.equal(result.executed, 1);
  // Rolled back: the column is still there.
  assert.ok((await all("SELECT name FROM pragma_table_info('orders')")).some((c) => c.name === "coupon_code"));

  // A failing script reports the statement that failed.
  const failed = await sc.rehearseOption(review.id, {
    option: "revert",
    sql: 'ALTER TABLE "orders" DROP COLUMN "coupon_code"; ALTER TABLE "orders" DROP COLUMN "no_such_column";',
  });
  const bad = failed.proposal.options.find((o) => o.id === "revert").rehearsal;
  assert.equal(bad.ok, false);
  assert.equal(bad.error.index, 1);
  assert.match(bad.failed, /no_such_column/);
});

test("waiting keeps the change pending; proceeding runs the SQL and accepts the change", async () => {
  const { changes } = await sc.schemaChanges();
  const add = changes.find((c) => c.kind === "add");
  const review = await sc.analyzeChange({ key: add.key });

  const waiting = await sc.waitOn(review.id, { note: "적재 담당자 확인 후" });
  assert.equal(waiting.status, "waiting");
  let listed = await sc.schemaChanges();
  assert.equal(listed.changes.find((c) => c.key === add.key).review.status, "waiting");

  // A failing script changes nothing and is reported with its statement.
  const broken = {
    ...waiting.proposal,
    options: waiting.proposal.options.map((o) =>
      o.id === "revert" ? { ...o, sql: 'ALTER TABLE "orders" DROP COLUMN "coupon_code";\nALTER TABLE "orders" DROP COLUMN "nope";' } : o,
    ),
  };
  db.prepare("UPDATE schema_change_reviews SET proposal=? WHERE id=?").run(JSON.stringify(broken), review.id);
  await assert.rejects(sc.applyOption(review.id, { option: "revert" }), /2번째 문장/);
  assert.ok((await all("SELECT name FROM pragma_table_info('orders')")).some((c) => c.name === "coupon_code"));

  // "Undo the addition": the column goes away and the change is no longer reported.
  db.prepare("UPDATE schema_change_reviews SET proposal=? WHERE id=?").run(JSON.stringify(waiting.proposal), review.id);
  const done = await sc.applyOption(review.id, { option: "revert", note: "잘못 추가됨" });
  assert.equal(done.status, "applied");
  assert.equal(done.decision.executed, 1);
  assert.ok(!(await all("SELECT name FROM pragma_table_info('orders')")).some((c) => c.name === "coupon_code"));
  listed = await sc.schemaChanges();
  assert.ok(!listed.changes.some((c) => c.kind === "add"));
  // The other pending change is still there.
  assert.ok(listed.changes.some((c) => c.kind === "rename"));
  await assert.rejects(sc.applyOption(review.id, { option: "keep" }), /이미 반영/);
});

test("accepting a change without SQL updates only that column in the baseline", async () => {
  const { changes } = await sc.schemaChanges();
  const rename = changes.find((c) => c.kind === "rename");
  const review = await sc.analyzeChange({ key: rename.key });
  assert.deepEqual(review.proposal.options.map((o) => o.id), ["propagate", "keep", "revert"]);
  const done = await sc.applyOption(review.id, { option: "keep" });
  assert.equal(done.decision.executed, 0);
  assert.deepEqual((await sc.schemaChanges()).changes, []);
  // The column now carries its new name in the baseline.
  db.exec("ALTER TABLE products ADD COLUMN memo TEXT");
  const next = (await sc.schemaChanges()).changes.map((c) => `${c.kind}:${c.asset}.${c.column}`);
  assert.deepEqual(next, ["add:products.memo"]);
});

test("a planned type change rebuilds dependent views around the change", async () => {
  const snap = sc.snapshotOf(await catalog());
  const change = sc.plannedChange({ asset: "orders", column: "id", kind: "type", to: "numeric(20)" }, snap);
  const p = sc.ruleProposal(change, snap);
  assert.equal(p.risk, "high");
  const sql = p.options.find((o) => o.id === "adapt").sql;
  const at = (s) => sql.indexOf(s);
  // Downstream views go first, recreated in dependency order afterwards.
  assert.ok(at('DROP VIEW "report_sales"') < at('DROP VIEW "dw_fact_orders"'));
  assert.ok(at('DROP VIEW "dw_fact_orders"') < at('ALTER TABLE "orders" ALTER COLUMN "id" TYPE numeric(20)'));
  for (const fk of ["payments", "order_items", "app_sessions"])
    assert.ok(sql.includes(`ALTER TABLE "${fk}" ALTER COLUMN "order_id" TYPE numeric(20)`), fk);
  assert.ok(at('CREATE VIEW "dw_fact_orders"') < at('CREATE VIEW "mart_sales_daily"'));
  assert.ok(at('CREATE VIEW "mart_sales_daily"') < at('CREATE VIEW "report_sales"'));
  assert.doesNotMatch(sql, /CREATE VIEW "\w+" AS\nCREATE/); // the fixture's CREATE prefix is stripped

  assert.throws(() => sc.plannedChange({ asset: "orders", column: "id", kind: "type", to: "bigint; drop" }, snap), /타입/);
  assert.throws(() => sc.plannedChange({ asset: "settings", column: "key", kind: "drop" }, snap), /원천 테이블/);
  assert.throws(() => sc.plannedChange({ asset: "orders", column: "status", kind: "rename", to: "id" }, snap), /겹치지/);
});

test("a planned drop of a referenced column is deprecated first", async () => {
  const snap = sc.snapshotOf(await catalog());
  const p = sc.ruleProposal(sc.plannedChange({ asset: "payments", column: "amount", kind: "drop" }, snap), snap);
  assert.equal(p.recommended, "deprecate");
  assert.equal(p.options.find((o) => o.id === "drop_together").sql, "");
  assert.match(p.options.find((o) => o.id === "deprecate").sql, /COMMENT ON COLUMN "payments"\."amount"/);
});

test("columns are appended only to plain views", () => {
  const resolve = (n) => n.replace(/^public\./, "");
  const plain = " SELECT o.id,\n    o.status\n   FROM (orders o\n     JOIN payments p ON ((p.order_id = o.id)))\n  WHERE ((o.status)::text = 'completed'::text);";
  assert.match(appendColumn(plain, "orders", "coupon_code", resolve), /o\.status,\n {4}o\.coupon_code\n {3}FROM \(orders o/);
  assert.equal(appendColumn(" SELECT store_id, sum(x) AS s FROM orders GROUP BY store_id", "orders", "c", resolve), null);
  assert.equal(appendColumn(plain, "customers", "c", resolve), null);
  assert.equal(appendColumn(plain, "orders", "status", resolve), null);
});

test("the SQL guard accepts DDL on known objects only", () => {
  const known = new Set(["orders", "lab.v_orders"]);
  assert.deepEqual(
    sc.checkScript(`ALTER TABLE "orders" ADD COLUMN x text; -- note\nCOMMENT ON COLUMN "orders"."x" IS 'a;b';`, known).statements,
    ['ALTER TABLE "orders" ADD COLUMN x text', `COMMENT ON COLUMN "orders"."x" IS 'a;b'`],
  );
  assert.ok(sc.checkScript('GRANT SELECT ON "lab"."v_orders" TO lab_reader', known).statements);
  for (const sql of [
    "DELETE FROM orders",
    "SELECT pg_terminate_backend(1)",
    "ALTER TABLE customers DROP COLUMN name",
    'ALTER TABLE orders ALTER COLUMN id TYPE bigint USING pg_sleep(10)::bigint',
    "CREATE VIEW orders AS SELECT 1; DROP TABLE orders",
    "ALTER TABLE orders ADD COLUMN x text DEFAULT $$a$$",
    "",
  ])
    assert.ok(sc.checkScript(sql, known).error, sql);
});

test("the LLM refines the proposal but its SQL passes the same guard", async () => {
  const snap = sc.snapshotOf(await catalog());
  const change = sc.plannedChange({ asset: "payments", column: "amount", kind: "drop" }, snap);
  const base = sc.ruleProposal(change, snap);
  process.env.OPENAI_API_KEY = "test";
  try {
    const p = await sc.aiProposal(change, snap, base, {
      call: async (_system, input) => {
        assert.ok(input.views.some((v) => v.id === "dw_fact_orders"));
        return {
          summary: "결제 금액을 지우면 매출 집계가 모두 멈춥니다.",
          risk: "high",
          recommended: "nonexistent",
          reason: "하류가 많습니다.",
          options: [
            { id: "deprecate", title: "폐기 예정 표시", description: "먼저 표시만 합니다.", sql: "DELETE FROM payments;" },
            { id: "keep", title: "보류", description: "지우지 않습니다.", sql: "" },
            { id: "rename_first", title: "이름 바꿔 두기", description: "레거시 이름으로 바꿉니다.", sql: 'ALTER TABLE "payments" RENAME COLUMN "amount" TO "amount_legacy";' },
          ],
          extra: [{ title: "리포트 검증", detail: "삭제 전후 매출 합계를 비교하세요." }],
        };
      },
    });
    assert.equal(p.mode, "ai");
    assert.equal(p.recommended, base.recommended); // unknown id: keep the rule's choice
    assert.equal(p.options.find((o) => o.id === "deprecate").sql, base.options.find((o) => o.id === "deprecate").sql);
    assert.ok(p.warnings.some((w) => w.includes("폐기 예정") && w.includes("DELETE") === false));
    assert.equal(p.options.find((o) => o.id === "rename_first").sqlBy, "ai");
    assert.equal(p.extra[0].title, "리포트 검증");

    const failed = await sc.aiProposal(change, snap, base, {
      call: async () => {
        throw new Error("OpenAI 연결 실패");
      },
    });
    assert.equal(failed.mode, "rules");
    assert.match(failed.aiError, /OpenAI/);
  } finally {
    delete process.env.OPENAI_API_KEY;
  }
});
