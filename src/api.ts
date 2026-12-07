import { useEffect, useState } from "react";
export type Settings = { workspaceName: string; alertsEnabled: boolean };
export type Seed = {
  start_date: string;
  end_date: string;
  created_at: string;
  version: number;
};
export type Bootstrap = {
  stores: { id: number; name: string }[];
  channels: string[];
  seed: Seed;
  settings: Settings;
  operationalStart?: string;
};
export type Campaign = {
  id: number;
  name: string;
  channel: string;
  start_date: string;
  end_date: string;
  target: number;
  converted: number;
  planned: number;
  spent: number;
  revenue: number;
  conversion: number | null;
  progress: number | null;
  status: string;
};
export type Analytics = {
  range: {
    start: string;
    end: string;
    previousStart: string;
    previousEnd: string;
    days: number;
    store: string;
    channel: string;
  };
  seed: Seed;
  queriedAt: string;
  summary: {
    sales: number;
    orders: number;
    activeCustomers: number;
    averageOrder: number;
    salesChange: number | null;
    customerChange: number | null;
    orderChange: number | null;
    averageChange: number | null;
  };
  customers: {
    total: number;
    active: number;
    new: number;
    repeat: number;
    repurchaseRate: number | null;
    dormant: number;
    totalChange: number | null;
    newChange: number | null;
    repurchaseChange: number | null;
    grades: { grade: string; count: number; share: number | null }[];
    segments: {
      name: string;
      count: number;
      sales: number;
      share: number | null;
      averageOrder: number;
    }[];
  };
  sales: {
    trend: { date: string; sales: number; previous: number; orders: number }[];
    categories: {
      category: string;
      sales: number;
      quantity: number;
      share: number | null;
    }[];
    byStore: { name: string; sales: number; orders: number }[];
  };
  campaigns: {
    items: Campaign[];
    target: number;
    converted: number;
    spent: number;
    planned: number;
    revenue: number;
    conversion: number | null;
    conversionChange: number | null;
  };
  app: {
    sessions: number;
    users: number;
    viewed: number;
    cart: number;
    purchased: number;
    duration: number;
    conversion: number | null;
    dailyAverage: number;
    userChange: number | null;
    conversionChange: number | null;
    daily: { date: string; users: number; sessions: number }[];
  };
  budget: {
    planned: number;
    spent: number;
    salesTarget: number;
    remaining: number;
    execution: number | null;
    achievement: number | null;
    departments: {
      department: string;
      planned: number;
      spent: number;
      salesTarget: number;
      execution: number | null;
    }[];
  };
  insights: { title: string; body: string }[];
};
export type Asset = {
  id: string;
  name: string;
  /** PostgreSQL schema (public, lab) */
  schema: string;
  kind: "table" | "view";
  /** Stage label from asset_metadata, or TABLE/VIEW when not registered */
  type: string;
  /** SQL dependency distance from the source tables */
  depth: number;
  /** Has a human-written entry in asset_metadata */
  registered: boolean;
  /** Application-only table with no metadata and no view dependency */
  internal: boolean;
  domain: string;
  description: string;
  owner: string;
  rows: number;
  columns: AssetColumn[];
  /** Views only: SELECT text, reloptions and roles with SELECT */
  definition?: string;
  options?: string[];
  readers?: string[];
  updatedAt: string;
};
export type ColumnRef = { asset: string; column: string };
export type AssetColumn = {
  name: string;
  /** Column number (attnum / cid) */
  num: number;
  type: string;
  pk: number;
  /** Korean business name ("" when unknown) */
  label: string;
  /** View columns only: copied from a source column, computed in the view, or unreadable */
  origin?:
    | { kind: "copy"; source: ColumnRef }
    | { kind: "derived"; expr: string; inputs: ColumnRef[] }
    | { kind: "unknown" };
  /** Downstream view columns that read this column */
  usedBy: (ColumnRef & { kind: "copy" | "derived" })[];
  /** Views that reference this column in any clause (select, join, where…) */
  viewRefs: string[];
  /** Foreign key columns that point at this column */
  fkIn: ColumnRef[];
  /** The column this column references as a foreign key */
  fkOut: ColumnRef | null;
};
export type Catalog = {
  assets: Asset[];
  edges: { source: string; target: string }[];
  pipelines: {
    id: number;
    name: string;
    status: string;
    finished_at: string;
    processed_rows: number;
  }[];
  updatedAt: string;
};
export type OrderList = {
  page: number;
  pageSize: number;
  total: number;
  items: {
    id: number;
    customer: string;
    grade: string;
    store: string;
    channel: string;
    date: string;
    amount: number;
    method: string;
  }[];
};
export async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  let r: Response;
  try {
    r = await fetch(path, options);
  } catch (e) {
    // 화면이 요청을 취소한 경우는 그대로 넘긴다.
    if ((e as Error).name === "AbortError") throw e;
    // 서버가 꺼져 있거나 요청 중 연결이 끊기면 브라우저는 상태 코드 없이
    // "Failed to fetch"(TypeError)만 준다. 원인과 해결 방법을 한국어로 알린다.
    throw new Error(
      "서버에 연결할 수 없습니다. 개발 서버(npm run dev)가 실행 중인지 확인한 뒤 페이지를 새로 고치세요. 요청 처리 중 서버가 다시 시작되었다면 한 번 더 시도하세요.",
    );
  }
  if (!r.ok) {
    if (r.status === 401) window.dispatchEvent(new Event("agentlab:unauthorized"));
    let message = "서버 연결을 확인하세요.";
    try {
      message = (await r.json()).error || message;
    } catch {
      /* Non-JSON proxy error. */
    }
    throw new Error(message);
  }
  return r.json();
}
export function useApi<T>(path: string | null, revision = 0) {
  const [state, setState] = useState<{
    data: T | null;
    loading: boolean;
    error: string;
  }>({ data: null, loading: true, error: "" });
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    setState({ data: null, loading: true, error: "" });
    request<T>(path, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted)
          setState({ data, loading: false, error: "" });
      })
      .catch((e) => {
        if (!controller.signal.aborted)
          setState({ data: null, loading: false, error: e.message });
      });
    return () => controller.abort();
  }, [path, revision]);
  return state;
}
