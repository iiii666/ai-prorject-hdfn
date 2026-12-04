import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { proxyLab, labWriteAllowed } from "../server/lab-proxy.mjs";

const listen = (srv) =>
  new Promise((r) => srv.listen(0, "127.0.0.1", () => r(srv.address().port)));

test("labWriteAllowed는 다른 출처의 변경 요청을 막는다", () => {
  const req = (method, headers) => ({
    method,
    headers: { host: "127.0.0.1:3001", ...headers },
  });
  assert.equal(labWriteAllowed(req("GET", { origin: "http://evil" })), true);
  assert.equal(labWriteAllowed(req("POST", {})), true);
  assert.equal(
    labWriteAllowed(req("POST", { origin: "http://127.0.0.1:3001" })),
    true,
  );
  assert.equal(labWriteAllowed(req("POST", { origin: "http://evil" })), false);
  assert.equal(
    labWriteAllowed(req("POST", { "sec-fetch-site": "cross-site" })),
    false,
  );
});

test("proxyLab은 /api/lab/* 를 /lab/* 로 전달하고 응답을 그대로 돌려준다", async () => {
  const seen = [];
  const upstream = createServer(async (req, res) => {
    let body = "";
    for await (const c of req) body += c;
    seen.push({ method: req.method, url: req.url, body });
    res.writeHead(201, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ ok: true }));
  });
  const upPort = await listen(upstream);
  const front = createServer((req, res) =>
    proxyLab(req, res, `http://127.0.0.1:${upPort}`),
  );
  const port = await listen(front);
  try {
    const r = await fetch(
      `http://127.0.0.1:${port}/api/lab/sql/sessions?x=1`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: "점포별 매출" }),
      },
    );
    assert.equal(r.status, 201);
    assert.deepEqual(await r.json(), { ok: true });
    assert.deepEqual(seen[0], {
      method: "POST",
      url: "/lab/sql/sessions?x=1",
      body: '{"question":"점포별 매출"}',
    });
  } finally {
    front.close();
    upstream.close();
  }
});

test("에이전트 서비스가 꺼져 있으면 503과 안내 문구를 준다", async () => {
  const dead = createServer();
  const deadPort = await listen(dead);
  await new Promise((r) => dead.close(r));
  const front = createServer((req, res) =>
    proxyLab(req, res, `http://127.0.0.1:${deadPort}`),
  );
  const port = await listen(front);
  try {
    const r = await fetch(`http://127.0.0.1:${port}/api/lab/health`);
    assert.equal(r.status, 503);
    const body = await r.json();
    assert.equal(body.service, "down");
    assert.match(body.error, /에이전트 서비스/);
  } finally {
    front.close();
  }
});
