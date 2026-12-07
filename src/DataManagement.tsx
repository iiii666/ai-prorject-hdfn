import { useEffect, useRef, useState } from "react";
import { Search, ShieldCheck } from "lucide-react";
import { request } from "./api";
import type { Asset, Catalog, ColumnRef, Settings, Bootstrap } from "./api";
import { related } from "./data";
import { analyzeImpact } from "./impact";
import { ColumnImpact } from "./ColumnImpact";
import { Panel, DataTable, num, timestamp } from "./components";
export function CatalogPage({
  data,
  onOpen,
}: {
  data: Catalog;
  onOpen: (id: string) => void;
}) {
  const [query, setQuery] = useState(""),
    [type, setType] = useState(""),
    [scope, setScope] = useState("business");
  const inScope = data.assets.filter(
    (a) =>
      scope === "all" ||
      (scope === "unregistered" ? !a.registered : !a.internal),
  );
  const list = inScope.filter(
    (a) =>
      (!type || a.type === type) &&
      `${a.id} ${a.name} ${a.description} ${a.owner} ${a.domain} ${a.columns.map((c) => `${c.name} ${c.label}`).join(" ")}`
        .toLowerCase()
        .includes(query.toLowerCase()),
  );
  const internal = data.assets.filter((a) => a.internal).length,
    unregistered = data.assets.filter((a) => !a.registered).length;
  return (
    <Panel
      title="DB 데이터 자산"
      aside={
        <span className="muted">
          {list.length}개 표시 · DB 전체 {data.assets.length}개 · 설명 미등록{" "}
          {unregistered}개
        </span>
      }
    >
      <div className="catalog-tools">
        <label className="search">
          <Search size={17} />
          <input
            aria-label="데이터 자산 검색"
            placeholder="테이블명, 컬럼명(한글 포함), 설명, 오너, 도메인 검색"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <select
          aria-label="자산 범위"
          value={scope}
          onChange={(e) => setScope(e.target.value)}
        >
          <option value="business">업무 데이터</option>
          <option value="unregistered">설명 미등록</option>
          <option value="all">전체 (앱 내부 테이블 {internal}개 포함)</option>
        </select>
        <select
          aria-label="자산 유형"
          value={type}
          onChange={(e) => setType(e.target.value)}
        >
          <option value="">전체 유형</option>
          {[...new Set(inScope.map((a) => a.type))].map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
      </div>
      <DataTable
        headers={["자산명", "유형", "설명", "행 수", "오너", "리니지"]}
        rows={list.map((a) => [
          <span className="asset-name">
            {a.schema !== "public" && (
              <small className="schema-tag">{a.schema}</small>
            )}
            <strong>{a.name}</strong>
          </span>,
          <span className="type-tag">{a.type}</span>,
          a.description || <span className="muted">설명 미등록</span>,
          num(a.rows),
          a.owner || <span className="muted">미지정</span>,
          a.internal ? (
            <span className="muted">의존 관계 없음</span>
          ) : (
            <button className="text-button blue" onClick={() => onOpen(a.id)}>
              흐름 보기 →
            </button>
          ),
        ])}
      />
    </Panel>
  );
}
const shortType = (t: string) =>
  t
    .replace("character varying", "varchar")
    .replace("timestamp with time zone", "timestamptz")
    .replace("timestamp without time zone", "timestamp");
// One line per column: name, Korean label, type, then where the column comes
// from (views) or which downstream columns read it (tables).
function ColumnList({
  asset,
  onSelect,
  onImpact,
}: {
  asset: Asset;
  onSelect: (id: string) => void;
  onImpact: (column: string) => void;
}) {
  const view = asset.kind === "view";
  // Tolerate an API that predates column lineage (no usedBy/label yet).
  const columns = asset.columns.map((c) => ({ ...c, usedBy: c.usedBy ?? [] }));
  const copied = columns.filter((c) => c.origin?.kind === "copy").length,
    derived = columns.filter((c) => c.origin?.kind === "derived").length,
    used = columns.filter((c) => c.usedBy.length).length;
  const ref = (r: ColumnRef) => (
    <span key={r.asset + "." + r.column} className="col-ref">
      <button onClick={() => onSelect(r.asset)}>{r.asset}</button>.{r.column}
    </span>
  );
  return (
    <>
      <h4>
        실제 DB 컬럼 {columns.length}개
        <small>
          {view
            ? `가져옴 ${copied} · 이 뷰에서 생성 ${derived}`
            : `뒤 테이블에서 사용 ${used} · 미사용 ${columns.length - used}`}
        </small>
      </h4>
      <ul className="column-list">
        {columns.map((c) => {
          const o = c.origin;
          return (
            <li key={c.name} className={o?.kind || "table"}>
              <div className="col-main">
                <code>{c.name}</code>
                {c.pk ? <em>PK</em> : null}
                <span className="col-label">{c.label || "명칭 미등록"}</span>
                <small>{shortType(c.type)}</small>
                <button
                  className="impact-btn"
                  title="이 컬럼을 바꾸면 함께 고쳐야 할 곳"
                  onClick={() => onImpact(c.name)}
                >
                  영향도
                </button>
              </div>
              {(c.fkOut || (c.fkIn?.length ?? 0) > 0) && (
                <div className="col-origin">
                  {c.fkOut && (
                    <>
                      <span className="col-tag fk">FK</span>→ {ref(c.fkOut)}
                    </>
                  )}
                  {(c.fkIn?.length ?? 0) > 0 && (
                    <span className="col-tag fk">외래 키로 참조됨 {c.fkIn.length}</span>
                  )}
                </div>
              )}
              <div className="col-origin">
                {o?.kind === "copy" ? (
                  <>
                    <span className="col-tag from">가져옴</span>← {ref(o.source)}
                  </>
                ) : o?.kind === "derived" ? (
                  <>
                    <span className="col-tag made">이 뷰에서 생성</span>
                    <code title={o.expr}>{o.expr}</code>
                    {o.inputs.length > 0 && (
                      <span className="col-inputs">
                        재료 {o.inputs.map(ref)}
                      </span>
                    )}
                  </>
                ) : o ? (
                  <span className="col-tag">출처 확인 불가</span>
                ) : c.usedBy.length ? (
                  <>
                    <span className="col-tag used">뒤에서 사용 {c.usedBy.length}</span>→{" "}
                    {c.usedBy.slice(0, 3).map(ref)}
                    {c.usedBy.length > 3 && ` 외 ${c.usedBy.length - 3}`}
                  </>
                ) : (
                  <span className="col-tag">뒤에서 사용 안 함</span>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </>
  );
}
// Lineage canvas geometry: nodes are 172×112 on a 230px column / 135px row grid.
const NODE_W = 172,
  NODE_MID = 53,
  ROW_TOP = 80,
  ROW_H = 135,
  ROW_GAP = ROW_H - 112,
  COL_GAP = 230 - NODE_W;
type Point = { x: number; y: number };
// An edge between adjacent columns is a plain curve. An edge that skips
// columns would cross the nodes in between and look as if it flowed through
// them, so it runs along the empty gap between two rows instead. Edges sharing
// a gap are spread apart a few pixels so they do not merge into one line.
export function edgePath(a: Point, b: Point, laneUse: Map<number, number>) {
  const x1 = a.x + NODE_W,
    y1 = a.y + NODE_MID,
    x2 = b.x,
    y2 = b.y + NODE_MID;
  if (x2 - x1 <= COL_GAP + 1)
    return `M ${x1} ${y1} C ${x1 + 38} ${y1}, ${x2 - 40} ${y2}, ${x2} ${y2}`;
  // Gap k lies just above row k (k = 0 is the strip above the first row).
  const k = Math.max(0, Math.round(((y1 + y2) / 2 - ROW_TOP) / ROW_H));
  const used = laneUse.get(k) || 0;
  laneUse.set(k, used + 1);
  const offset = (used % 2 ? 1 : -1) * Math.ceil(used / 2) * 4;
  const lane = ROW_TOP + k * ROW_H - ROW_GAP / 2 + offset;
  const h = COL_GAP / 2;
  return (
    `M ${x1} ${y1} C ${x1 + h * 0.7} ${y1}, ${x1 + h * 0.3} ${lane}, ${x1 + h} ${lane}` +
    ` L ${x2 - h} ${lane}` +
    ` C ${x2 - h * 0.3} ${lane}, ${x2 - h * 0.7} ${y2}, ${x2} ${y2}`
  );
}
// Row of each node: a view sits level with the average row of its sources
// (pushed down only when that row is taken), so dependency lines stay as
// close to horizontal as possible. Source tables keep the catalog order.
export function layoutRows(
  assets: { id: string; depth: number }[],
  edges: { source: string; target: string }[],
) {
  const row = new Map<string, number>();
  const maxDepth = Math.max(0, ...assets.map((a) => a.depth));
  for (let d = 0; d <= maxDepth; d++) {
    const column = assets
      .filter((a) => a.depth === d)
      .map((a, i) => {
        const rows = edges
          .filter((e) => e.target === a.id && row.has(e.source))
          .map((e) => row.get(e.source)!);
        return {
          id: a.id,
          want: d && rows.length ? rows.reduce((x, y) => x + y, 0) / rows.length : i,
        };
      })
      .sort((x, y) => x.want - y.want);
    let next = 0;
    for (const n of column) {
      const r = Math.max(next, Math.round(n.want));
      row.set(n.id, r);
      next = r + 1;
    }
  }
  return row;
}
export function LineagePage({
  data,
  initial,
}: {
  data: Catalog;
  initial: string;
}) {
  // "" = nothing selected: the whole graph is shown fully lit.
  const [selected, setSelected] = useState(initial),
    [direction, setDirection] = useState("both"),
    [query, setQuery] = useState(""),
    // Column of the selected asset whose change impact is shown ("" = none).
    [impactColumn, setImpactColumn] = useState("");
  const canvas = useRef<HTMLDivElement>(null),
    panel = useRef<HTMLElement>(null);
  // Bring the selected node into view (it may be far down the full graph)
  // and show the new asset's details from the top.
  useEffect(() => {
    canvas.current
      ?.querySelector(".flow-node.selected")
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
    panel.current?.querySelector(".asset-body")?.scrollTo({ top: 0 });
    setImpactColumn("");
  }, [selected]);
  // App-internal tables take no part in any view dependency: keep them out of the graph.
  const lineageAssets = data.assets.filter((a) => !a.internal);
  if (!lineageAssets.length)
    return <div className="empty">등록된 자산이 없습니다.</div>;
  const asset = data.assets.find((a) => a.id === selected) || null;
  const up = asset ? related(asset.id, "up", data.edges) : [],
    down = asset ? related(asset.id, "down", data.edges) : [];
  // The whole graph is always drawn; a selection only highlights its flow.
  const upSet = new Set(direction !== "down" ? up : []),
    downSet = new Set(direction !== "up" ? down : []);
  // With a column impact open, the graph shows what that change touches.
  const impact =
    asset && impactColumn && asset.columns.some((c) => c.name === impactColumn)
      ? analyzeImpact(data, { asset: asset.id, column: impactColumn })
      : null;
  const fkAssets = new Set(
    impact ? [...impact.fkIn.map((f) => f.asset), ...(impact.fkOut ? [impact.fkOut.asset] : [])] : [],
  );
  const lit = (id: string) =>
    impact
      ? impact.assets.has(id)
      : !asset || id === asset.id || upSet.has(id) || downSet.has(id);
  const onPath = (e: { source: string; target: string }) =>
    impact
      ? impact.assets.has(e.source) &&
        impact.assets.has(e.target) &&
        !fkAssets.has(e.target)
      : !asset ||
        (upSet.has(e.source) && (e.target === asset.id || upSet.has(e.target))) ||
        (downSet.has(e.target) && (e.source === asset.id || downSet.has(e.source)));
  // Clicking the selected node again clears the selection.
  const toggle = (id: string) => setSelected((s) => (s === id ? "" : id));
  const q = query.trim().toLowerCase();
  const matches = q
    ? lineageAssets.filter((a) =>
        `${a.id} ${a.name} ${a.description} ${a.domain} ${a.owner} ${a.columns.map((c) => `${c.name} ${c.label}`).join(" ")}`
          .toLowerCase()
          .includes(q),
      )
    : [];
  const matched = new Set(matches.map((a) => a.id));
  const pick = (id: string) => {
    setSelected(id);
    setQuery("");
  };
  const rows = layoutRows(lineageAssets, data.edges);
  // One column per SQL dependency depth (0 = source tables), labelled with
  // the stage names registered for the assets at that depth.
  const columnCount = Math.max(4, ...lineageAssets.map((a) => a.depth + 1));
  const stages = Array.from({ length: columnCount }, (_, d) =>
    [
      ...new Set(
        lineageAssets.filter((a) => a.depth === d).map((a) => a.type),
      ),
    ].join(" · "),
  );
  const nodes = lineageAssets.map((a) => ({
    ...a,
    x: 25 + a.depth * 230,
    y: ROW_TOP + (rows.get(a.id) ?? 0) * ROW_H,
  }));
  const width = Math.max(950, 30 + columnCount * 230);
  const laneUse = new Map<number, number>();
  const height = Math.max(440, ...nodes.map((a) => a.y + 155));
  const ids = nodes.map((a) => a.id);
  const lookup = new Map(nodes.map((a) => [a.id, a]));
  return (
    <div className="lineage-page">
      <div className="lineage-kpis">
        {[
          [
            "추적 중인 DB 자산",
            num(lineageAssets.length),
            `테이블 및 SQL 뷰 · 앱 내부 ${data.assets.length - lineageAssets.length}개 제외`,
          ],
          [
            "컬럼 단위 연결",
            num(
              data.assets.reduce(
                (n, a) => n + a.columns.reduce((m, c) => m + (c.usedBy?.length || 0), 0),
                0,
              ),
            ),
            "뒤 테이블 컬럼이 읽는 앞 테이블 컬럼",
          ],
          ["SQL 의존 관계", num(data.edges.length), "실제 뷰 정의 기준"],
          asset
            ? ["영향 받는 자산", num(down.length), "선택한 테이블 뒤에 이어지는 전체"]
            : ["원천 테이블", num(lineageAssets.filter((a) => !a.depth).length), "의존 단계 0"],
        ].map(([a, b, c]) => (
          <article key={a}>
            <span>{a}</span>
            <strong>{b}</strong>
            <small>{c}</small>
          </article>
        ))}
      </div>
      <div className="lineage-layout">
        <section className="flow-panel">
          <div className="panel-head">
            <div>
              <h2>End-to-End 데이터 흐름</h2>
              <p>
                노드를 클릭하면 그 흐름을 강조하고, 한 번 더 클릭하면 전체
                보기로 돌아갑니다.
              </p>
            </div>
            <div className="flow-filters">
              <div className="lineage-search">
                <label className="search">
                  <Search size={14} />
                  <input
                    aria-label="리니지 자산 검색"
                    placeholder="자산·컬럼 검색"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && matches[0]) pick(matches[0].id);
                      if (e.key === "Escape") setQuery("");
                    }}
                  />
                </label>
                {q && (
                  <ul className="lineage-results" role="listbox">
                    {matches.slice(0, 8).map((a) => (
                      <li key={a.id}>
                        <button onClick={() => pick(a.id)}>
                          <strong>{a.id}</strong>
                          <small>
                            {a.type} · {a.domain}
                          </small>
                        </button>
                      </li>
                    ))}
                    {!matches.length && (
                      <li className="none">일치하는 자산이 없습니다.</li>
                    )}
                    {matches.length > 8 && (
                      <li className="none">
                        외 {matches.length - 8}개 · 그래프에 테두리로 표시
                      </li>
                    )}
                  </ul>
                )}
              </div>
              <select
                aria-label="강조할 리니지 방향"
                value={direction}
                onChange={(e) => setDirection(e.target.value)}
              >
                <option value="both">앞뒤 모두</option>
                <option value="up">가져오는 테이블만</option>
                <option value="down">뒤에 이어지는 테이블만</option>
              </select>
            </div>
          </div>
          <div className="flow-scroll">
            <div className="flow-canvas" ref={canvas} style={{ width, height }}>
              <div
                className="flow-columns"
                style={{
                  gridTemplateColumns: `repeat(${columnCount},230px)`,
                  padding: "20px 25px",
                }}
              >
                {stages.map((s) => (
                  <span key={s}>{s}</span>
                ))}
              </div>
              <svg
                className="connections"
                width={width}
                height={height}
                aria-hidden="true"
              >
                <defs>
                  <marker
                    id="arrow"
                    viewBox="0 0 10 10"
                    refX="8"
                    refY="5"
                    markerWidth="5"
                    markerHeight="5"
                    orient="auto"
                  >
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#35c4bd" />
                  </marker>
                  <marker
                    id="arrow-dim"
                    viewBox="0 0 10 10"
                    refX="8"
                    refY="5"
                    markerWidth="5"
                    markerHeight="5"
                    orient="auto"
                  >
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#2e4862" />
                  </marker>
                </defs>
                {data.edges
                  .filter(
                    (e) => ids.includes(e.source) && ids.includes(e.target),
                  )
                  // Paths are computed in a fixed order so lanes do not move
                  // with the selection; highlighted edges are drawn last (on top).
                  .map((e) => ({
                    e,
                    d: edgePath(lookup.get(e.source)!, lookup.get(e.target)!, laneUse),
                    on: onPath(e),
                  }))
                  .sort((x, y) => Number(x.on) - Number(y.on))
                  .map(({ e, d, on }) => (
                    <path
                      key={e.source + ">" + e.target}
                      d={d}
                      fill="none"
                      stroke={on ? "#35c4bd" : "#2e4862"}
                      strokeWidth={on ? 2.5 : 1.5}
                      markerEnd={on ? "url(#arrow)" : "url(#arrow-dim)"}
                    />
                  ))}
              </svg>
              {nodes.map((a) => (
                <button
                  key={a.id}
                  className={`flow-node ${
                    !asset
                      ? ""
                      : a.id === asset.id
                        ? "selected"
                        : lit(a.id)
                          ? fkAssets.has(a.id) && !impact?.rebuild.includes(a.id)
                            ? "related fk"
                            : "related"
                          : "dimmed"
                  } ${matched.has(a.id) ? "match" : ""}`}
                  style={{ left: a.x, top: a.y }}
                  aria-pressed={a.id === asset?.id}
                  onClick={() => toggle(a.id)}
                >
                  <small
                    className={`engine ${a.type.toLowerCase().replace(" ", "-")}`}
                  >
                    POSTGRESQL ·{" "}
                    {a.schema !== "public" ? `${a.schema} · ` : ""}
                    {a.kind === "table" ? "TABLE" : "VIEW"}
                  </small>
                  <strong>{a.name}</strong>
                  <span>
                    {num(a.rows)} rows · {a.domain}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </section>
        <aside className="asset-panel" ref={panel}>
          {asset ? (
            <>
              <div className="panel-head">
                <h2>{impact ? "컬럼 영향도 분석" : "선택한 자산"}</h2>
                <button className="text-button" onClick={() => setSelected("")}>
                  전체 보기
                </button>
              </div>
              {impact ? (
                <ColumnImpact
                  key={impactColumn}
                  data={data}
                  impact={impact}
                  onSelect={setSelected}
                  onClose={() => setImpactColumn("")}
                />
              ) : (
              <div className="asset-body">
                <h3>{asset.name}</h3>
                <p>
                  {asset.description ||
                    "설명이 등록되지 않은 자산입니다. 구조와 의존 관계는 DB에서 직접 조회했습니다."}
                </p>
                <ColumnList
                  asset={asset}
                  onSelect={setSelected}
                  onImpact={setImpactColumn}
                />
                <h4>가져오는 테이블 {up.length}개</h4>
                <div className="chips">
                  {up.map((id) => (
                    <button key={id} onClick={() => setSelected(id)}>
                      {id}
                    </button>
                  ))}
                  {!up.length && <span>가져오는 테이블 없음(원천 테이블)</span>}
                </div>
                <h4>뒤에 이어지는 테이블 {down.length}개</h4>
                <div className="chips">
                  {down.map((id) => (
                    <button key={id} onClick={() => setSelected(id)}>
                      {id}
                    </button>
                  ))}
                  {!down.length && <span>뒤에 이어지는 테이블 없음</span>}
                </div>
                <div className="impact-note">
                  <ShieldCheck size={18} />
                  <span>
                    스키마 변경 시 뒤에 이어지는 테이블 {down.length}개의 영향 검토가 필요합니다.
                    API 코드의 직접 조회 관계는 이 그래프에 포함하지 않습니다.
                  </span>
                </div>
              </div>
              )}
            </>
          ) : (
            <>
              <div className="panel-head">
                <h2>전체 흐름</h2>
                <span>선택 없음</span>
              </div>
              <div className="asset-body">
                <h3>전체 데이터 흐름</h3>
                <p>
                  노드를 클릭하거나 위 검색창에서 자산을 찾으면 그 자산의
                  가져오는 테이블과 뒤에 이어지는 테이블만 강조됩니다. 같은 노드를 다시 클릭하면 이
                  전체 보기로 돌아옵니다.
                </p>
                <dl>
                  {[
                    ...Array.from({ length: columnCount }, (_, d) => [
                      d ? `${d}단계 · ${stages[d] || "-"}` : `원천 · ${stages[0]}`,
                      `${lineageAssets.filter((a) => a.depth === d).length}개`,
                    ]),
                    ["SQL 의존 관계", `${data.edges.length}개`],
                  ].map(([k, v]) => (
                    <div key={k}>
                      <dt>{k}</dt>
                      <dd>{v}</dd>
                    </div>
                  ))}
                </dl>
                <h4>뒤에 이어지는 테이블이 많은 자산</h4>
                <div className="chips">
                  {lineageAssets
                    .map((a) => ({ id: a.id, n: related(a.id, "down", data.edges).length }))
                    .filter((a) => a.n)
                    .sort((a, b) => b.n - a.n || a.id.localeCompare(b.id))
                    .slice(0, 6)
                    .map((a) => (
                      <button key={a.id} onClick={() => pick(a.id)}>
                        {a.id} · 뒤 테이블 {a.n}
                      </button>
                    ))}
                </div>
              </div>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
export function SettingsPage({
  bootstrap,
  onSave,
}: {
  bootstrap: Bootstrap;
  onSave: (s: Settings) => void;
}) {
  const [name, setName] = useState(bootstrap.settings.workspaceName),
    [alerts, setAlerts] = useState(bootstrap.settings.alertsEnabled),
    [saving, setSaving] = useState(false),
    [error, setError] = useState("");
  return (
    <div className="settings-grid">
      <Panel title="워크스페이스 설정">
        <form
          className="settings-form"
          onSubmit={async (e) => {
            e.preventDefault();
            setSaving(true);
            setError("");
            try {
              const s = await request<Settings>("/api/settings", {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  workspaceName: name,
                  alertsEnabled: alerts,
                }),
              });
              onSave(s);
            } catch (e) {
              setError((e as Error).message);
            } finally {
              setSaving(false);
            }
          }}
        >
          <label>
            워크스페이스 이름
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={50}
            />
          </label>
          <label>
            표준 시간대
            <input value="Asia/Seoul (KST, UTC+9)" readOnly />
          </label>
          <label className="check-label">
            <input
              type="checkbox"
              checked={alerts}
              onChange={(e) => setAlerts(e.target.checked)}
            />{" "}
            적재 상태 알림 표시
          </label>
          {error && (
            <p className="danger" role="alert">
              {error}
            </p>
          )}
          <button className="primary" disabled={saving}>
            {saving ? "저장 중…" : "DB에 설정 저장"}
          </button>
          <p className="muted">
            설정은 PostgreSQL DB에 저장되어 브라우저와 서버를 다시 실행해도
            유지됩니다.
          </p>
        </form>
      </Panel>
      <Panel title="DB 연결 및 데이터 범위">
        <div className="settings-info">
          <h3>PostgreSQL · 샘플 데이터베이스</h3>
          <p>
            샘플 데이터 범위
            <br />
            {bootstrap.seed.start_date} ~ {bootstrap.seed.end_date}
          </p>
          <p>
            최초 생성: {timestamp(bootstrap.seed.created_at)} KST
            <br />
            데이터 버전: {bootstrap.seed.version}
          </p>
          <p>
            최초 실행 시 DB를 자동 생성합니다. 이후 같은 DB를 계속 조회하며 새로
            실행해도 데이터가 초기화되지 않습니다.
          </p>
          <p>
            이 프로토타입의 고객과 거래는 모두 생성한 샘플입니다. 실제
            현대백화점 데이터와 로그인 인증은 연결하지 않았습니다.
          </p>
        </div>
      </Panel>
    </div>
  );
}
