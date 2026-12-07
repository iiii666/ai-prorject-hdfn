import test from "node:test";
import assert from "node:assert/strict";
import { columnOrigins, columnReferences, parseView } from "../server/column-lineage.mjs";

const COLUMNS = {
  orders: ["id", "customer_id", "store_id", "ordered_at", "status"],
  payments: ["id", "order_id", "amount", "method"],
  customers: ["id", "name", "grade"],
  stores: ["id", "name"],
};
const resolve = (n) => (n.replace(/^public\./, "") in COLUMNS ? n.replace(/^public\./, "") : null);
const columnsOf = (id) => COLUMNS[id] || [];
const origins = (sql) => columnOrigins(sql, resolve, columnsOf);
const describe = (map) =>
  Object.fromEntries(
    [...map].map(([k, o]) => [
      k,
      o.kind === "copy"
        ? `${o.source.asset}.${o.source.column}`
        : `=${o.inputs.map((i) => `${i.asset}.${i.column}`).join("+")}`,
    ]),
  );

test("copied columns resolve through aliases, casts and star expansion", () => {
  assert.deepEqual(
    describe(
      origins(
        "CREATE VIEW IF NOT EXISTS v AS SELECT o.*, p.amount, (p.method)::text AS pay FROM orders o JOIN payments p ON p.order_id=o.id WHERE o.status='completed'",
      ),
    ),
    {
      id: "orders.id",
      customer_id: "orders.customer_id",
      store_id: "orders.store_id",
      ordered_at: "orders.ordered_at",
      status: "orders.status",
      amount: "payments.amount",
      pay: "payments.method",
    },
  );
});

test("an alias does not swallow the next JOIN keyword", () => {
  const p = parseView("SELECT orders.id, payments.amount FROM orders JOIN payments ON payments.order_id=orders.id");
  assert.deepEqual(p.relations, [
    { name: "orders", alias: "orders" },
    { name: "payments", alias: "payments" },
  ]);
});

test("computed columns list the source columns they read, not functions or keywords", () => {
  const m = origins(
    "SELECT c.id AS customer_id, count(o.id) AS orders, COALESCE(sum(p.amount), (0)::numeric) AS ltv, count(*) AS n, count(DISTINCT o.customer_id) AS buyers FROM (customers c LEFT JOIN orders o ON ((o.customer_id = c.id))) JOIN payments p ON p.order_id = o.id GROUP BY c.id",
  );
  assert.deepEqual(describe(m), {
    customer_id: "customers.id",
    orders: "=orders.id",
    ltv: "=payments.amount",
    n: "=",
    buyers: "=orders.customer_id",
  });
  assert.equal(m.get("ltv").expr, "COALESCE(sum(p.amount), (0)::numeric)");
});

test("ambiguous unqualified columns are not attributed to a guessed source", () => {
  // Both orders and payments have "id".
  const m = origins("SELECT id FROM orders o JOIN payments p ON p.order_id = o.id");
  assert.equal(m.get("id").kind, "derived");
  assert.deepEqual(m.get("id").inputs, []);
});

test("unsupported view shapes are reported as unreadable", () => {
  assert.equal(origins("SELECT id FROM orders UNION SELECT id FROM payments"), null);
  assert.equal(origins("SELECT x.id FROM (SELECT id FROM orders) x"), null);
  assert.equal(origins("SELECT id FROM unknown_table"), null);
});

test("column references include JOIN, WHERE and GROUP BY usage, not output aliases", () => {
  const refs = columnReferences(
    "SELECT c.id AS customer_id, count(o.id) AS orders FROM customers c LEFT JOIN orders o ON o.customer_id = c.id WHERE o.status = 'completed' GROUP BY c.id",
    resolve,
    columnsOf,
  );
  assert.deepEqual(
    refs.map((r) => `${r.asset}.${r.column}`).sort(),
    ["customers.id", "orders.customer_id", "orders.id", "orders.status"],
  );
  // "AS orders" is an alias, and the literal 'completed' is not a column.
  assert.deepEqual(
    columnReferences("SELECT o.*, p.amount FROM orders o JOIN payments p ON p.order_id = o.id", resolve, columnsOf)
      .map((r) => `${r.asset}.${r.column}`)
      .sort(),
    [
      "orders.customer_id", "orders.id", "orders.ordered_at", "orders.status", "orders.store_id",
      "payments.amount", "payments.order_id",
    ],
  );
});

test("a cast type is not a column and does not hide the next reference", () => {
  const cols = { t: ["id", "date", "status"] };
  const refs = columnReferences(
    "SELECT t.id FROM t WHERE (t.id)::text = '1' AND t.status = 'x'",
    (n) => (n in cols ? n : null),
    (id) => cols[id] || [],
  );
  assert.deepEqual(refs.map((r) => r.column).sort(), ["id", "status"]);
  const castOnly = columnReferences(
    "SELECT t.id FROM t WHERE t.id::date IS NOT NULL",
    (n) => (n in cols ? n : null),
    (id) => cols[id] || [],
  );
  assert.deepEqual(castOnly.map((r) => r.column), ["id"]);
});
