import { spawn } from "node:child_process";
if (Number(process.versions.node.split(".")[0]) < 24) {
  console.error("Node.js 24 LTS 이상이 필요합니다. node -v로 확인하세요.");
  process.exit(1);
}
const children = [];
let ending = false;
function stop(code = 0) {
  if (ending) return;
  ending = true;
  for (const child of children) child.kill("SIGTERM");
  process.exitCode = code;
}
function watch(child) {
  children.push(child);
  child.on("error", (e) => {
    console.error(e);
    stop(1);
  });
  child.on("exit", (code) => stop(code || 0));
  return child;
}
const api = watch(
  spawn(process.execPath, ["server/index.mjs"], {
    stdio: ["inherit", "inherit", "inherit", "ipc"],
    env: { ...process.env, PORT: "3001" },
  }),
);
// AI 에이전트 랩(Python, :3002)은 선택 사항이다. uv가 없거나 꺼져도 기존 탭은 그대로 동작한다.
if (process.env.LAB_DISABLE !== "1") {
  const lab = spawn("uv", ["run", "python", "-m", "agents"], {
    cwd: "agents",
    stdio: "inherit",
    env: { ...process.env, LAB_PORT: process.env.LAB_PORT || "3002" },
  });
  children.push(lab);
  lab.on("error", (e) =>
    console.warn(
      e.code === "ENOENT"
        ? "[agent-lab] uv가 없어 에이전트 서비스를 건너뜁니다. https://docs.astral.sh/uv/ 설치 후 다시 실행하세요."
        : `[agent-lab] 에이전트 서비스를 시작하지 못했습니다: ${e.message}`,
    ),
  );
  lab.on("exit", (code) => {
    if (!ending && code)
      console.warn(`[agent-lab] 에이전트 서비스가 종료되었습니다(코드 ${code}). 기존 탭은 계속 동작합니다.`);
  });
}
// Only expose Vite after the database is seeded and the API is listening.
api.once("message", (message) => {
  if (message.type === "dw-ready" && !ending)
    watch(
      spawn(
        process.execPath,
        ["node_modules/vite/bin/vite.js", "--host", "127.0.0.1"],
        { stdio: "inherit" },
      ),
    );
});
process.on("SIGINT", () => stop());
process.on("SIGTERM", () => stop());
