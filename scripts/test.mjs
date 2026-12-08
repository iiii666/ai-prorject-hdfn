import { spawn } from "node:child_process";
const p = spawn(
  process.execPath,
  [
    "--test",
    "tests/custom.test.mjs",
    "tests/database.test.mjs",
    "tests/evidence.test.mjs",
    "tests/workspace.test.mjs",
    "tests/investigation.test.mjs",
    "tests/task-investigations.test.mjs",
    "tests/task-workflow.test.mjs",
    "tests/lab-proxy.test.mjs",
    "tests/column-lineage.test.mjs",
    "tests/impact.test.mjs",
    "tests/schema-change.test.mjs",
    "tests/schema-eval.test.mjs",
  ],
  {
    stdio: "inherit",
    env: { ...process.env, DW_TEST_SQLITE: "1", DW_DB_PATH: ":memory:" },
  },
);
p.on("exit", (code) => (process.exitCode = code || 0));
