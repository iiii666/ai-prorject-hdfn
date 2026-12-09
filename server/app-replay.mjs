import { replayDemos, demoTimeline, demoDuration } from "./app-replay-demos.mjs";
import { filters } from "./analytics.mjs";
import { all, dateAdd, one } from "./db.mjs";
import { openAI } from "./custom.mjs";

const schema = {
  type: "object",
  additionalProperties: false,
  required: ["hypothesis", "experiment"],
  properties: { hypothesis: { type: "string" }, experiment: { type: "string" } },
};

function stage(session) {
  if (session.order_id != null) return "purchase";
  if (session.added_cart) return "cart";
  if (session.viewed_product) return "product";
  return "home";
}

function timeline(session) {
  const total = session.duration_seconds;
  const screens = [{ screen: "home", action: "앱 열기" }];
  if (session.viewed_product || session.added_cart || session.order_id != null)
    screens.push({ screen: "product", action: "상품 상세 열기" });
  if (session.added_cart || session.order_id != null)
    screens.push({ screen: "cart", action: "장바구니 열기" });
  if (session.order_id != null) screens.push({ screen: "purchase", action: "구매 화면 열기" });
  return screens.map((item, index) => {
    const at = Math.floor(total * index / screens.length);
    return { ...item, at, duration: Math.floor(total * (index + 1) / screens.length) - at };
  });
}

export async function appReplay(params, analyze = false, call = openAI) {
  const range = await filters(params);
  if (range.channel === "오프라인") throw new Error("400:모바일 앱 또는 전체 채널을 선택하세요.");
  const scope = range.store ? " AND a.store_id=?" : "";
  const args = [range.start, range.end, ...(range.store ? [Number(range.store)] : [])];
  const from = `FROM app_sessions a JOIN customers c ON c.id=a.customer_id
    JOIN stores s ON s.id=a.store_id WHERE a.session_date BETWEEN ? AND ?${scope}`;
  const select = `SELECT a.id,a.customer_id,c.name customer,a.session_date date,a.store_id,s.name store,
    a.duration_seconds,a.viewed_product,a.added_cart,a.order_id`;
  const id = params.get("session");
  const query = (params.get("q") || "").trim().slice(0, 80);
  const demoId = params.get("demo") === "1" ? "123456" : query;
  const scenario = replayDemos.get(demoId);
  let demoSession = null;
  if (scenario) {
    const store = range.store
      ? await one("SELECT id,name FROM stores WHERE id=?", [Number(range.store)])
      : await one("SELECT id,name FROM stores ORDER BY id LIMIT 1");
    demoSession = {
      id: Number(demoId), customer_id: Number(demoId),
      customer: `시연용 고객 · ${scenario.title}`,
      date: range.end, store_id: store?.id, store: store?.name ?? "점포 미지정",
      duration_seconds: demoDuration, viewed_product: Number(scenario.stage !== "home"),
      added_cart: Number(scenario.stage === "cart"), order_id: null,
    };
  }

  if (!id && !analyze) {
    if (demoSession) return [demoSession];
    const name = query.replace(/[%_]/g, "").trim();
    if (!name) return [];
    return all(
      `${select} ${from} AND (c.name LIKE ? OR CAST(c.id AS TEXT)=?)
       ORDER BY a.session_date DESC,a.id DESC LIMIT 40`,
      [...args, `%${name}%`, query],
    );
  }

  if (!id || !/^\d+$/.test(id) || !Number.isSafeInteger(Number(id)))
    throw new Error("400:세션 번호를 확인하세요.");
  const session = scenario
    ? (demoSession?.id === Number(id) ? demoSession : null)
    : await one(`${select} ${from} AND a.id=?`, [...args, Number(id)]);
  if (!session) throw new Error("400:조회 조건 안에서 세션을 찾을 수 없어요.");

  const lastStage = stage(session);
  if (!analyze) return {
    session,
    events: scenario ? demoTimeline(scenario) : timeline(session),
    lastStage, demo: Boolean(scenario),
    duration: scenario ? demoDuration : session.duration_seconds,
    focusTarget: scenario?.focus,
  };
  const duration = scenario ? demoDuration : session.duration_seconds;
  if (lastStage === "purchase") return { status: "purchased" };

  const comparisonStart = dateAdd(session.date, -28);
  const condition = lastStage === "cart"
    ? "AND added_cart=1"
    : lastStage === "product" ? "AND viewed_product=1" : "";
  const cohort = session.store_id == null ? { sessions: 0, purchased: 0 } : await one(
    `SELECT COUNT(*) sessions,COUNT(order_id) purchased FROM app_sessions
     WHERE store_id=? AND session_date BETWEEN ? AND ? ${scenario ? "" : "AND id<>?"} ${condition}`,
    [session.store_id, comparisonStart, session.date, ...(scenario ? [] : [session.id])],
  );
  const playbook = {
    cart: ["장바구니 세션", "장바구니까지 진행했지만 이 세션에서 주문이 연결되지 않았어요.", "장바구니에서 예상 총액과 배송비를 일찍 표시하고 구매 전환율을 비교해 보세요."],
    product: ["상품 조회 세션", "상품을 조회했지만 장바구니나 주문 기록이 없어요.", "상품 상세에 배송 예정일과 옵션·재고 정보를 쉽게 찾을 수 있게 하고 장바구니 진입률을 비교해 보세요."],
    home: ["앱 세션 전체", "상품 조회와 구매 연결이 기록되지 않았어요.", "홈의 검색 진입점이나 주요 상품 링크를 강조하고 상품 조회율을 비교해 보세요."],
  };
  const [cohortLabel, observation, experiment] = playbook[lastStage];
  const base = {
    status: "ready", mode: "rules", cohort, cohortLabel, comparisonStart,
    observation: scenario?.observation ?? observation,
    hypothesis: scenario?.hypothesis ?? "세션 요약만으로 이탈 이유를 확인할 수 없어요.",
    experiment: scenario?.experiment ?? experiment,
  };
  if (!process.env.OPENAI_API_KEY) return base;

  try {
    const result = await call(
      "앱 운영 점검을 작성한다. 관측된 세션 요약과 비교 집계만 사용한다. 심리, 가격 확인, 결제 오류 등 관측하지 않은 사실을 단정하지 않는다. 가능한 가설 한 문장과 비교 지표를 포함한 검증 실험 한 문장을 한국어로 작성한다. 시연 행동이 제공되면 그 시나리오를 근거로 가설을 세울 수 있지만 실제 고객 행동이나 비교 집계에 포함된 행동이라고 표현하지 않는다. 제공된 행동에 가장 관련 있는 개선 한 가지를 선택한다.",
      {
        observation: base.observation, durationSeconds: duration, cohortLabel, cohort,
        suggestedExperiment: base.experiment,
        ...(scenario ? { demoActions: scenario.actions.map(({ at, action }) => ({ at, action })) } : {}),
      },
      schema,
    );
    if (typeof result.hypothesis !== "string" || typeof result.experiment !== "string" ||
        !result.hypothesis.trim() || !result.experiment.trim()) return base;
    return { ...base, mode: "ai", hypothesis: result.hypothesis.slice(0, 240), experiment: result.experiment.slice(0, 240) };
  } catch {
    return base;
  }
}
