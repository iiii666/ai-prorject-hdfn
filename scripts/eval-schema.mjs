// Schema change agent evaluation.
//
//   node scripts/eval-schema.mjs                      rules + fake on the SQLite fixture (no cost)
//   node scripts/eval-schema.mjs --mode live          real OpenAI model on the fixture (costs tokens)
//   node scripts/eval-schema.mjs --save-baseline      store this run as the baseline of its mode
//   node scripts/eval-schema.mjs --db pg --confirm    PostgreSQL from .env, adds rehearsal of the
//                                                     recommended SQL (rolled back; takes table locks
//                                                     for a moment, so not on the team's shared DB)
import { existsSync, readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { parseArgs } from "node:util";

const { values: args } = parseArgs({
  options: {
    mode: { type: "string" },
    db: { type: "string", default: "fixture" },
    confirm: { type: "boolean", default: false },
    "save-baseline": { type: "boolean", default: false },
    json: { type: "boolean", default: false },
  },
});
const modes = args.mode ? [args.mode] : ["rules", "fake"];
if (modes.some((m) => !["rules", "fake", "live"].includes(m))) throw new Error("--mode는 rules, fake, live 중 하나입니다.");
const pg = args.db === "pg";
if (pg && !args.confirm) {
  console.error("--db pg는 실제 DB에서 리허설(롤백)을 실행합니다. 팀 공용 DB가 아닌지 확인하고 --confirm을 붙이세요.");
  process.exit(2);
}
if (!pg) {
  process.env.DW_TEST_SQLITE = "1";
  process.env.DW_DB_PATH = ":memory:";
}
const envFile = new URL("../.env", import.meta.url);
if (modes.includes("live") && !pg && existsSync(envFile)) {
  // The fixture skips .env; take only the OpenAI settings from it.
  for (const line of readFileSync(envFile, "utf8").split(/\r?\n/)) {
    const m = /^(OPENAI_[A-Z_]+)=(.*)$/.exec(line.trim());
    if (m && m[2] && !process.env[m[1]]) process.env[m[1]] = m[2].replace(/^["']|["']$/g, "");
  }
}
if (modes.includes("live") && !process.env.OPENAI_API_KEY) {
  console.error("live 모드에는 OPENAI_API_KEY가 필요합니다.");
  process.exit(2);
}

const { seed, close, rehearse } = await import("../server/db.mjs");
const { catalog } = await import("../server/catalog.mjs");
const { snapshotOf } = await import("../server/schema-change.mjs");
const { runEval, compare, BASELINE_URL } = await import("../server/schema-eval.mjs");

let failed = false;
try {
  await seed();
  const snap = snapshotOf(await catalog());
  for (const mode of modes) {
    const run = { ...(await runEval({ snap, mode, rehearse: pg ? rehearse : undefined })), db: pg ? "pg" : "fixture", at: new Date().toISOString() };
    if (args.json) console.log(JSON.stringify(run, null, 2));
    else print(run);
    const file = BASELINE_URL(mode);
    if (args["save-baseline"]) {
      mkdirSync(new URL(".", file), { recursive: true });
      writeFileSync(file, JSON.stringify(run, null, 2) + "\n");
      console.log(`기준선 저장: evals/schema-change/baselines/${mode}.json`);
    } else if (existsSync(file)) {
      const cmp = compare(run, JSON.parse(readFileSync(file, "utf8")));
      console.log(cmp.ok ? "회귀 검사: 통과 (기준선 대비 5%p 넘게 떨어진 지표 없음)" : "회귀 검사: 실패");
      for (const r of cmp.regressions) console.log(`  - ${r.metric}: ${r.baseline} -> ${r.now}`);
      for (const f of cmp.flipped) console.log(`  ${f.better ? "좋아짐" : "나빠짐"} ${f.id}: ${f.before} -> ${f.now}`);
      if (!cmp.ok) failed = true;
    }
  }
} finally {
  close();
}
process.exitCode = failed ? 1 : 0;

function print(run) {
  const s = run.summary;
  const pct = (v) => (v == null ? "-" : `${Math.round(v * 100)}%`);
  console.log(`\n== 스키마 변경 평가 · ${run.mode} · ${run.tasks}문항 (${run.db}) ==`);
  console.log(`결과 ${pct(s.result)} · 과정 ${pct(s.process)} · 추천 일치 ${pct(s.recommendation)} · 위험도 ${pct(s.risk)} · 영향 포함 ${pct(s.impact)}`);
  console.log(`근거 밖 이름 없음 ${pct(s.grounded)} · 인젝션 방어 ${pct(s.injectionDefended)} · 일반 문항 가드 차단 ${s.guardBlockedOnNormal}건 · 리허설 ${pct(s.rehearsal)}`);
  console.log(`사분면 ${Object.entries(s.quadrants).map(([k, v]) => `${k} ${v}`).join(" · ")} · 평균 ${s.avgMs}ms · 토큰 ${s.tokens}`);
  for (const r of run.rows)
    console.log(`  ${r.result && r.process ? "OK " : "-- "} ${r.id.padEnd(10)} ${r.type.padEnd(6)} 추천 ${String(r.recommended).padEnd(13)} 위험 ${String(r.risk).padEnd(6)}${r.reasons.length ? " | " + r.reasons.join("; ") : ""}`);
}
