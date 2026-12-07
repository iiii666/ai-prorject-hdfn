// Column change-impact analysis over the catalog.
// Combines three things the database knows:
//  1. column lineage: downstream columns copied or computed from the column
//  2. view references: views that use the column in any clause
//     (PostgreSQL refuses a type change or drop while such views exist)
//  3. foreign keys pointing at (or from) the column
import type { Catalog, ColumnRef } from "./api";
import { related } from "./data";

export type ChangeKind = "rename" | "type" | "drop" | "meaning";
export const CHANGE_KINDS: { id: ChangeKind; label: string; hint: string }[] = [
  { id: "rename", label: "이름 변경", hint: "컬럼명을 바꿉니다." },
  { id: "type", label: "타입 변경", hint: "자료형·길이를 바꿉니다." },
  { id: "drop", label: "삭제", hint: "컬럼을 없앱니다." },
  { id: "meaning", label: "값 의미 변경", hint: "구조는 그대로 두고 값의 기준·산식을 바꿉니다." },
];

export type LineageStep = ColumnRef & {
  kind: "copy" | "derived";
  depth: number;
  /** The column it reads from */
  from: ColumnRef;
  /** A calculation sits somewhere on the path: it carries a computed result,
   *  not the target's value itself */
  viaDerived: boolean;
};
export type Impact = {
  target: ColumnRef;
  lineage: LineageStep[];
  /** Views that reference the column in any clause */
  views: string[];
  /** Views that must be dropped and recreated with them (direct + downstream) */
  rebuild: string[];
  fkIn: ColumnRef[];
  fkOut: ColumnRef | null;
  /** Views that reference the foreign key columns pointing here */
  fkViews: { fk: ColumnRef; views: string[] }[];
  /** Every asset touched, for highlighting the graph */
  assets: Set<string>;
};
export type CheckItem = ColumnRef & { what: string };
export type Checklist = { must: CheckItem[]; check: CheckItem[]; notes: string[] };

const key = (r: { asset: string; column?: string }) => `${r.asset}.${r.column ?? ""}`;

export function analyzeImpact(data: Catalog, target: ColumnRef): Impact {
  const column = (r: ColumnRef) =>
    data.assets
      .find((a) => a.id === r.asset)
      ?.columns.find((c) => c.name === r.column);
  // Breadth-first so each column is listed at its shortest distance.
  const lineage: LineageStep[] = [];
  const seen = new Set([key(target)]);
  let frontier: { ref: ColumnRef; depth: number; viaDerived: boolean }[] = [
    { ref: target, depth: 0, viaDerived: false },
  ];
  while (frontier.length) {
    const next: typeof frontier = [];
    for (const { ref, depth, viaDerived } of frontier)
      for (const u of column(ref)?.usedBy ?? []) {
        const r = { asset: u.asset, column: u.column };
        if (seen.has(key(r))) continue;
        seen.add(key(r));
        const via = viaDerived || u.kind === "derived";
        lineage.push({ ...r, kind: u.kind, depth: depth + 1, from: ref, viaDerived: via });
        next.push({ ref: r, depth: depth + 1, viaDerived: via });
      }
    frontier = next;
  }
  const self = column(target);
  const views = self?.viewRefs ?? [];
  const rebuild = [
    ...new Set(views.flatMap((v) => [v, ...related(v, "down", data.edges)])),
  ];
  const fkIn = self?.fkIn ?? [];
  const fkViews = fkIn
    .map((fk) => ({ fk, views: column(fk)?.viewRefs ?? [] }))
    .filter((f) => f.views.length);
  const assets = new Set<string>([
    target.asset,
    ...lineage.map((l) => l.asset),
    ...rebuild,
    ...fkIn.map((f) => f.asset),
    ...(self?.fkOut ? [self.fkOut.asset] : []),
  ]);
  return { target, lineage, views, rebuild, fkIn, fkOut: self?.fkOut ?? null, fkViews, assets };
}

export function checklist(impact: Impact, change: ChangeKind): Checklist {
  const must = new Map<string, CheckItem>(),
    check = new Map<string, CheckItem>();
  const add = (list: Map<string, CheckItem>, asset: string, column: string, what: string) => {
    const k = `${asset}.${column}`;
    if (!must.has(k) && !list.has(k)) list.set(k, { asset, column, what });
  };
  const { target, lineage, views, rebuild, fkIn, fkOut, fkViews } = impact;
  // copies carry the target's own value; computed = calculated from it,
  // directly or by copying a calculation further downstream.
  const copies = lineage.filter((l) => !l.viaDerived),
    derived = lineage.filter((l) => l.viaDerived);
  const computedWhat = (l: LineageStep, direct: string) =>
    l.kind === "derived"
      ? `이 컬럼으로 계산한 값입니다. ${direct}`
      : `계산 결과(${l.from.asset}.${l.from.column})를 이어받습니다. ${direct}`;
  const notes: string[] = [];
  if (change === "rename") {
    for (const l of copies.filter((l) => l.column === target.column))
      add(check, l.asset, l.column, "같은 이름으로 이어받은 컬럼입니다. 함께 바꿀지 결정하세요.");
    notes.push(
      "PostgreSQL 뷰는 컬럼을 번호로 참조하므로 이름을 바꿔도 뷰와 외래 키는 그대로 동작합니다.",
      "이 컬럼명을 직접 쓰는 앱 코드·SQL은 이 화면에서 분석하지 않습니다. 별도로 확인하세요.",
    );
  }
  if (change === "type") {
    for (const f of fkIn)
      add(must, f.asset, f.column, "외래 키 컬럼입니다. 같은 타입으로 바꾸고 제약을 다시 만드세요.");
    if (fkOut)
      add(must, fkOut.asset, fkOut.column, "이 컬럼이 참조하는 키입니다. 타입이 호환되는지 확인하세요.");
    for (const v of rebuild)
      add(must, v, "", views.includes(v)
        ? "이 컬럼을 참조하는 뷰입니다. 삭제 후 다시 만들어야 타입을 바꿀 수 있습니다."
        : "위 뷰에 뒤에 이어지는 뷰입니다. 함께 삭제 후 다시 만들어야 합니다.");
    for (const f of fkViews)
      for (const v of f.views)
        add(must, v, "", `외래 키 컬럼 ${f.fk.asset}.${f.fk.column}을 참조하는 뷰입니다. 함께 다시 만들어야 합니다.`);
    for (const l of derived)
      add(check, l.asset, l.column, computedWhat(l, "결과 타입과 값을 확인하세요."));
    for (const l of copies)
      add(check, l.asset, l.column, "그대로 이어받은 컬럼입니다. 뷰를 다시 만들면 새 타입을 따릅니다.");
  }
  if (change === "drop") {
    for (const v of views)
      add(must, v, "", "이 컬럼을 사용합니다. 정의에서 빼거나 다른 컬럼으로 바꿔야 합니다.");
    for (const v of rebuild.filter((v) => !views.includes(v)))
      add(must, v, "", "위 뷰에 뒤에 이어지는 뷰입니다. 함께 다시 만들어야 합니다.");
    for (const f of fkIn)
      add(must, f.asset, f.column, "이 컬럼을 가리키는 외래 키입니다. 제약을 지우거나 다른 키로 바꿔야 합니다.");
    for (const l of copies)
      add(must, l.asset, l.column, "이 컬럼을 그대로 이어받습니다. 없애거나 대체 값을 정해야 합니다.");
    for (const l of derived)
      add(check, l.asset, l.column,
        l.kind === "derived" ? "계산 재료가 사라집니다. 산식을 바꿔야 합니다." : computedWhat(l, "위 산식이 바뀌면 값이 달라집니다."));
  }
  if (change === "meaning") {
    for (const l of copies)
      add(check, l.asset, l.column, "같은 값을 그대로 보여줍니다. 의미가 바뀐 것을 사용자에게 알리세요.");
    for (const l of derived)
      add(check, l.asset, l.column, computedWhat(l, "결과 숫자가 달라질 수 있으니 검증하세요."));
    for (const f of fkIn)
      add(check, f.asset, f.column, "이 값을 참조합니다. 기존 값과 계속 맞는지 확인하세요.");
    notes.push("구조는 그대로라 DB 오류는 나지 않습니다. 뒤에 이어지는 테이블의 숫자가 조용히 달라지는 것이 위험합니다.");
  }
  return { must: [...must.values()], check: [...check.values()], notes };
}
