// /api/lab/* → Python 에이전트 서비스(:3002)의 /lab/* 로 넘기는 얇은 프록시.
// 동일 출처 검사는 프록시 앞(index.mjs)에서 labWriteAllowed로 적용한다.
import { request as httpRequest } from "node:http";
import "./config.mjs";

export const LAB_TARGET =
  process.env.LAB_URL || `http://127.0.0.1:${process.env.LAB_PORT || 3002}`;
const labTargetUrl = new URL(LAB_TARGET);
if (labTargetUrl.protocol !== "http:") throw new Error("에이전트 서비스 주소는 HTTP여야 합니다.");
if ((process.env.LAB_AUTH_MODE || "local").toLowerCase() === "shared" &&
    !["127.0.0.1", "localhost", "::1", "[::1]"].includes(labTargetUrl.hostname))
  throw new Error("공유 인증 모드의 에이전트 서비스는 로컬 호스트에 있어야 합니다.");
const MAX_BODY = 65536;

function agentCookie(req) {
  return (req.headers.cookie || "")
    .split(";")
    .map((v) => v.trim())
    .find((v) => v.startsWith("agent_lab_session="));
}

export async function labSharedReady(target = LAB_TARGET) {
  return await new Promise((resolve) => {
    const up = httpRequest(new URL("/lab/health", target), { timeout: 5000 }, (r) => {
      let body = "";
      r.setEncoding("utf8");
      r.on("data", (chunk) => { body += chunk; if (body.length > 4096) up.destroy(); });
      r.on("end", () => {
        try { resolve(r.statusCode === 200 && JSON.parse(body).auth_required === true); }
        catch { resolve(false); }
      });
      r.on("error", () => resolve(false));
    });
    up.on("timeout", () => up.destroy());
    up.on("error", () => resolve(false));
    up.end();
  });
}

export async function labPrincipal(req, target = LAB_TARGET) {
  const cookie = agentCookie(req);
  if (!cookie) return null;
  return await new Promise((resolve) => {
    const up = httpRequest(new URL("/lab/auth/me", target),
      { method: "GET", headers: { cookie, accept: "application/json" }, timeout: 5000 }, (r) => {
        let body = "";
        r.setEncoding("utf8");
        r.on("data", (chunk) => { body += chunk; if (body.length > 4096) up.destroy(); });
        r.on("end", () => {
          try {
            const user = JSON.parse(body);
            resolve(r.statusCode === 200 && user.mode === "shared" && user.username !== "local" &&
              ["admin", "user"].includes(user.role) ? user : null);
          } catch { resolve(null); }
        });
        r.on("error", () => resolve(null));
      });
    up.on("timeout", () => up.destroy());
    up.on("error", () => resolve(null));
    up.end();
  });
}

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
  const sessionCookie = agentCookie(req);
  if (sessionCookie) headers.cookie = sessionCookie;
  if (body.length) headers["content-length"] = String(body.length);
  await new Promise((resolve) => {
    const up = httpRequest(
      new URL(url.pathname.replace(/^\/api/, "") + url.search, target),
      { method: req.method, headers, timeout: 180000 },
      (r) => {
        res.writeHead(r.statusCode || 502, {
          "Content-Type": r.headers["content-type"] || "application/json",
          "Cache-Control": "no-store",
          ...(r.headers["set-cookie"] ? { "Set-Cookie": r.headers["set-cookie"] } : {}),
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
