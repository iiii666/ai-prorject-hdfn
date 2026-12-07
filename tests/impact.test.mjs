// Column change-impact checklist (src/impact.ts) against the fixture catalog.
import test, { after } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";

process.env.DW_TEST_SQLITE = "1";
process.env.DW_DB_PATH = ":memory:";
const { seed, close } = await import("../server/db.mjs");
await seed();
const { catalog } = await import("../server/analytics.mjs");

// src/impact.ts is TypeScript for the browser: bundle it for Node.
const dir = mkdtempSync(join(tmpdir(), "impact-test-"));
const outfile = join(dir, "impact.mjs");
await build({
  entryPoints: [fileURLToPath(new URL("../src/impact.ts", import.meta.url))],
  bundle: true,
  format: "esm",
  platform: "node",
  outfile,
  logLevel: "error",
});
const { analyzeImpact, checklist } = await import(pathToFileURL(outfile));
after(async () => {
  rmSync(dir, { recursive: true, force: true });
  await close();
});

const data = await catalog();
const names = (items) => items.map((i) => (i.column ? `${i.asset}.${i.column}` : i.asset)).sort();

test("orders.id impact follows lineage, view references and foreign keys", () => {
  const impact = analyzeImpact(data, { asset: "orders", column: "id" });
  assert.deepEqual(names(impact.lineage), [
    "dw_fact_orders.id",
    "mart_customer_ltv.orders",
    "report_customers.orders",
  ]);
  // report_customers.orders copies a count, not the id itself.
  assert.ok(impact.lineage.find((l) => l.asset === "report_customers").viaDerived);
  assert.ok(!impact.lineage.find((l) => l.asset === "dw_fact_orders").viaDerived);
  assert.deepEqual(impact.views, ["dw_fact_orders"]);
  assert.deepEqual(names(impact.fkIn), [
    "app_sessions.order_id",
    "order_items.order_id",
    "payments.order_id",
  ]);
  // Rebuilding dw_fact_orders drops every view built on it.
  assert.deepEqual([...impact.rebuild].sort(), [
    "dw_fact_orders",
    "mart_customer_ltv",
    "mart_sales_daily",
    "report_customers",
    "report_sales",
  ]);
});

test("the checklist depends on the kind of change", () => {
  const impact = analyzeImpact(data, { asset: "orders", column: "id" });
  const rename = checklist(impact, "rename");
  assert.deepEqual(rename.must, []);
  assert.deepEqual(names(rename.check), ["dw_fact_orders.id"]);

  const type = checklist(impact, "type");
  for (const fk of ["app_sessions.order_id", "order_items.order_id", "payments.order_id"])
    assert.ok(names(type.must).includes(fk), fk);
  assert.ok(names(type.must).includes("report_sales"));
  assert.ok(names(type.check).includes("mart_customer_ltv.orders"));

  const drop = checklist(impact, "drop");
  assert.ok(names(drop.must).includes("dw_fact_orders.id"));
  // A copied count is a calculation result: reviewed, not removed.
  assert.ok(!names(drop.must).includes("report_customers.orders"));
  assert.ok(names(drop.check).includes("report_customers.orders"));

  const meaning = checklist(impact, "meaning");
  assert.deepEqual(meaning.must, []);
  assert.ok(names(meaning.check).includes("payments.order_id"));
});

test("an item is never listed as both required and to check", () => {
  for (const a of data.assets.filter((a) => !a.internal))
    for (const c of a.columns) {
      const impact = analyzeImpact(data, { asset: a.id, column: c.name });
      for (const kind of ["rename", "type", "drop", "meaning"]) {
        const l = checklist(impact, kind);
        const must = new Set(names(l.must));
        assert.ok(names(l.check).every((x) => !must.has(x)), `${a.id}.${c.name} ${kind}`);
      }
    }
});
