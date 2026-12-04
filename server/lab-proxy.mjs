// /api/lab/* → Python 에이전트 서비스(:3002)의 /lab/* 로 넘기는 얇은 프록시.
// 동일 출처 검사는 프록시 앞(index.mjs)에서 labWriteAllowed로 적용한다.
import { request as httpRequest } from "node:http";

export const LAB_TARGET =
  process.env.LAB_URL || `http://127.0.0.1:${process.env.LAB_PORT || 3002}`;
const MAX_BODY = 65536;

export function labWriteAllowed(req) {
  if (["GET", "HEAD"].includes(req.method)) return true;
  const origin = req.headers.origin;
  const allowed = process.env.APP_ORIGIN || `http://${req.headers.host}`;
  if (origin && origin !== allowed) return false;
  return req.headers["sec-fetch-site"] !== "cross-site";
}

function send(res, status, data) {
  if (res.headersSent) return res.end();
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  res.end(JSON.stringify(data));
}

export async function proxyLab(req, res, target = LAB_TARGET) {
  const url = new URL(req.url, "http://localhost");
  const chunks = [];
  let size = 0;
  for await (const c of req) {
    size += c.length;
    if (size > MAX_BODY)
      return send(res, 413, { error: "요청이 너무 큽니다." });
    chunks.push(c);
  }
  const body = Buffer.concat(chunks);
  const headers = { accept: "application/json" };
  if (req.headers["content-type"])
    headers["content-type"] = req.headers["content-type"];
  if (body.length) headers["content-length"] = String(body.length);
  await new Promise((resolve) => {
    const up = httpRequest(
      new URL(url.pathname.replace(/^\/api/, "") + url.search, target),
      { method: req.method, headers, timeout: 180000 },
      (r) => {
        res.writeHead(r.statusCode || 502, {
          "Content-Type": r.headers["content-type"] || "application/json",
          "Cache-Control": "no-store",
        });
        r.pipe(res);
        r.on("end", resolve);
        r.on("error", resolve);
      },
    );
    up.on("timeout", () => up.destroy(new Error("timeout")));
    up.on("error", (e) => {
      send(
        res,
        e.message === "timeout" ? 504 : 503,
        e.message === "timeout"
          ? { error: "에이전트 서비스 응답 시간이 초과되었습니다.", service: "slow" }
          : {
              error:
                "에이전트 서비스가 실행 중이 아닙니다. npm run dev로 함께 시작하거나 agents 폴더에서 uv run python -m agents를 실행하세요.",
              service: "down",
            },
      );
      resolve();
    });
    up.end(body);
  });
}
