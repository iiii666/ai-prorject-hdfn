import {
  ArrowLeft, BatteryFull, Check, Heart, House, LayoutGrid, Search,
  ShoppingBag, Signal, UserRound, Wifi,
} from "lucide-react";
const shoe = new URL("./assets/replay-runner.jpg", import.meta.url).href;

export type ReplayScreen = "home" | "product" | "cart" | "checkout" | "purchase";

const titles: Record<ReplayScreen, string> = {
  home: "홈",
  product: "상품 상세",
  cart: "장바구니",
  checkout: "주문서",
  purchase: "구매 완료",
};
const product = "포레스트 러너";
const price = "89,000원";

export default function ReplayPhone({ screen, target }: { screen: ReplayScreen; target?: string }) {
  return (
    <section className="app-replay-preview" aria-label={`시연용 앱 미리보기 · ${titles[screen]}`}>
      <div className="app-replay-preview-label">
        <strong>앱 화면 미리보기</strong><span>시연용 화면</span>
      </div>
      <div className="app-replay-phone">
        <div className="app-replay-phone-screen" data-target={target}>
          <div className="replay-shop-status" aria-hidden="true">
            <span>9:41</span><i /><span><Signal /><Wifi /><BatteryFull /></span>
          </div>
          <div className="replay-shop-header">
            {screen === "home" ? <strong>현대백화점</strong> : <><ArrowLeft size={17} aria-hidden="true" /><strong>{titles[screen]}</strong></>}
            <ShoppingBag size={17} aria-hidden="true" />
          </div>
          <div className="replay-shop-content" key={screen}>
            {screen === "home" && (
              <>
                <div className="replay-shop-search" data-part="search"><Search size={14} /> {target === "search-empty" ? "포레스트 운동화" : "상품을 찾아보세요"}</div>
                {target === "search-empty" ? (
                  <div className="replay-shop-empty" data-part="search-empty">
                    <Search size={23} /><strong>검색 결과가 없어요</strong>
                    <span>상품명이나 카테고리로 다시 검색해 보세요.</span>
                  </div>
                ) : <>
                <div className="replay-shop-banner">
                  <span>슈즈 컬렉션</span><strong>가볍게, 더 멀리.</strong>
                  <img src={shoe} alt="아이보리와 초록색 러닝화" />
                </div>
                <div className="replay-shop-home-item">
                  <h4>추천 상품</h4>
                  <div><img src={shoe} alt="" /><span>{product}<strong>{price}</strong></span><Heart size={16} /></div>
                </div>
                </>}
              </>
            )}
            {screen === "product" && (
              <>
                <img className="replay-shop-product-photo" src={shoe} alt="아이보리와 초록색 포레스트 러너" />
                <div className="replay-shop-detail">
                  <span className="replay-shop-tag">스니커즈</span>
                  <h4>{product}</h4><strong>{price}</strong>
                  <div className="replay-shop-option" data-part="options"><span>색상 · 아이보리 / 포레스트</span><span>사이즈 · 250 mm</span></div>
                  {target === "stock" && <p className="replay-shop-policy" data-part="stock">260 mm · 현재 품절</p>}
                  <p className="replay-shop-policy" data-part="policy">배송 평균 2~3일 · 수령 후 7일 이내 반품 신청</p>
                </div>
              </>
            )}
            {screen === "cart" && (
              <div className="replay-shop-cart">
                <h4>담은 상품 <small>1개</small></h4>
                <div className="replay-shop-cart-item" data-part="item">
                  <img src={shoe} alt="" />
                  <div><strong>{product}</strong><p>아이보리 / 포레스트 · 250 mm</p><span>{price}</span></div>
                </div>
                <dl data-part="total"><dt>상품 금액</dt><dd>{price}</dd><dt>배송비</dt><dd>3,000원</dd>
                  <dt className="replay-shop-total">결제 예정 금액</dt><dd className="replay-shop-total">92,000원</dd></dl>
              </div>
            )}
            {screen === "checkout" && (
              <div className="replay-shop-cart replay-shop-checkout">
                <h4>배송 및 결제</h4>
                <p className="replay-shop-policy">배송지 · 기본 배송지</p>
                <p className="replay-shop-policy">배송 예정 · 주문 후 2~3일</p>
                {target === "coupon" && <p className="replay-shop-policy" data-part="coupon">신규 고객 10% 쿠폰 선택</p>}
                {target === "coupon-rejected" && <p className="replay-shop-policy" data-part="coupon-rejected">쿠폰 적용 불가 · 10만 원 이상 주문 시 사용 가능</p>}
                {target === "payment" && <p className="replay-shop-policy" data-part="payment">결제 수단 · 신용카드 / 계좌이체</p>}
                <dl data-part="shipping">
                  <dt>상품 금액</dt><dd>{price}</dd>
                  <dt>기본 배송비</dt><dd>3,000원</dd>
                  <dt className="replay-shop-total">최종 결제 금액</dt><dd className="replay-shop-total">92,000원</dd>
                </dl>
              </div>
            )}
            {screen === "purchase" && (
              <div className="replay-shop-confirmation">
                <div><Check size={28} /></div>
                <h4>주문이 완료됐어요</h4>
                <p>{product} · 1개</p><strong>92,000원</strong>
              </div>
            )}
          </div>
          {screen === "home" ? (
            <div className="replay-shop-tabs" aria-label="앱 메뉴">
              <span><House />홈</span><span><LayoutGrid />카테고리</span>
              <span><Heart />찜</span><span><UserRound />마이</span>
            </div>
          ) : (
            <div className="replay-shop-footer">
              <span>{screen === "product" ? "장바구니 담기" : screen === "cart" ? "주문서로 이동" : screen === "checkout" ? "92,000원 결제하기" : "주문 내역 보기"}</span>
            </div>
          )}
          {target === "exit" && <p className="replay-shop-exit" role="status">주문 연결 없이 세션 종료</p>}
          <div className="replay-shop-home-indicator" aria-hidden="true" />
        </div>
      </div>
    </section>
  );
}
