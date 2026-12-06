"""Read-only reconciliation for a trusted administrator's shell.

Counts are sensitive operational information and are intentionally not exposed
to the agent, its model, or the shared HTTP API.
"""
import json
from datetime import datetime, timezone

SQL = """
WITH item_totals AS (
  SELECT order_id, SUM(quantity::numeric * unit_price::numeric) AS total
  FROM lab.v_order_items GROUP BY order_id
)
SELECT
  (SELECT COUNT(*) FROM lab.v_orders o LEFT JOIN lab.v_payments p ON p.order_id=o.id
   WHERE o.status='completed' AND p.id IS NULL) AS completed_without_payment,
  (SELECT COUNT(*) FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id=o.id
   WHERE o.status='cancelled') AS cancelled_with_payment,
  (SELECT COUNT(*) FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id=o.id
   LEFT JOIN item_totals i ON i.order_id=o.id
   WHERE o.status='completed' AND (i.order_id IS NULL OR p.amount <> i.total)) AS payment_items_differ,
  (SELECT COUNT(*) FROM lab.v_orders o JOIN lab.v_campaign_targets t ON t.id=o.campaign_target_id
   WHERE o.customer_id<>t.customer_id OR o.store_id<>t.store_id OR o.channel<>t.channel) AS order_target_mismatch,
  (SELECT COUNT(*) FROM lab.v_app_sessions s JOIN lab.v_orders o ON o.id=s.order_id
   WHERE s.customer_id<>o.customer_id OR s.store_id<>o.store_id OR s.channel<>o.channel) AS session_order_mismatch
"""


def reconcile(db):
    result = db.run_readonly(SQL, limit=1, timeout_ms=15000)
    if result["truncated"] or len(result["rows"]) != 1:
        raise RuntimeError("데이터 대사 결과를 확인할 수 없습니다")
    return {"checked_at": datetime.now(timezone.utc).isoformat(),
            "counts": dict(zip(result["columns"], result["rows"][0]))}


def main():
    from .db import Database
    db = Database.from_env()
    try:
        result = reconcile(db)
    finally:
        db.close()
    print("확인 필요 건수 (할인·환불·지연 적재 등 정상 사유를 업무 담당자가 확인):")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
