-- =====================================================================
-- DELIVERY & LOGISTICS MANAGEMENT SYSTEM
-- Analytical queries for management (CTE + window functions, MySQL 8).
-- Read-only; can be run by the dl_analyst role.
-- =====================================================================
USE delivery_logistics;

-- A1. Month-over-month growth and cumulative shipping revenue (LAG, running SUM)
--     Note: the last month in the data is incomplete (data as of 17 Nov 2026).
SELECT
    `year`, `month`, total_orders,
    LAG(total_orders) OVER w                                              AS prev_month_orders,
    ROUND(100 * (total_orders - LAG(total_orders) OVER w)
              / NULLIF(LAG(total_orders) OVER w, 0), 1)                   AS order_growth_pct,
    total_shipping_fee,
    SUM(total_shipping_fee) OVER (ORDER BY `year`, `month`)              AS cumulative_shipping_fee
FROM v_monthly_shipping_revenue
WINDOW w AS (ORDER BY `year`, `month`);

-- A2. Customer concentration (Pareto): rank, share and cumulative share of shipping revenue
WITH cust AS (
    SELECT c.customer_id,
           c.full_name,
           COALESCE(c.business_name, '(individual)') AS business_name,
           COUNT(*)            AS orders,
           SUM(o.shipping_fee) AS shipping_revenue,
           SUM(o.cod_amount)   AS cod_value
    FROM delivery_order AS o
    JOIN customer       AS c ON c.customer_id = o.customer_id
    WHERE o.order_status <> 'Cancelled'
    GROUP BY c.customer_id, c.full_name, c.business_name
)
SELECT RANK() OVER (ORDER BY shipping_revenue DESC)                     AS revenue_rank,
       business_name, orders, shipping_revenue,
       ROUND(100 * shipping_revenue / SUM(shipping_revenue) OVER (), 1) AS share_pct,
       ROUND(100 * SUM(shipping_revenue) OVER (ORDER BY shipping_revenue DESC
                                               ROWS UNBOUNDED PRECEDING)
                 / SUM(shipping_revenue) OVER (), 1)                    AS cumulative_share_pct
FROM cust
ORDER BY revenue_rank
LIMIT 10;

-- A3. Driver ranking inside each fleet (PARTITION BY region)
SELECT region, driver_name, successful_deliveries AS ok, failed_deliveries AS failed,
       success_rate_pct, avg_delivery_minutes AS avg_min,
       RANK() OVER (PARTITION BY region
                    ORDER BY success_rate_pct DESC, successful_deliveries DESC) AS rank_in_fleet
FROM v_driver_performance
WHERE successful_deliveries + failed_deliveries > 0
ORDER BY region, rank_in_fleet;

-- A4. Delivery lead time by fleet: mean, median (P50) and P90 via CUME_DIST,
--     plus first-attempt success rate
WITH fleet AS (
    SELECT orr.order_id,
           IF(SUM(r.route_type = 'Inter-Province') > 0, 'Inter-Province', 'Inner City') AS fleet
    FROM order_route AS orr
    JOIN route AS r ON r.route_id = orr.route_id
    GROUP BY orr.order_id
),
attempts AS (
    SELECT order_id, COUNT(*) AS n_attempts FROM assignment GROUP BY order_id
),
lead_time AS (
    SELECT f.fleet,
           TIMESTAMPDIFF(MINUTE, o.order_date, o.delivery_date) / 60 AS lead_hours,
           a.n_attempts
    FROM delivery_order AS o
    JOIN fleet    AS f ON f.order_id = o.order_id
    JOIN attempts AS a ON a.order_id = o.order_id
    WHERE o.order_status = 'Delivered'
),
ranked AS (
    SELECT lt.*, CUME_DIST() OVER (PARTITION BY fleet ORDER BY lead_hours) AS cd
    FROM lead_time AS lt
)
SELECT fleet,
       COUNT(*)                                   AS delivered_orders,
       ROUND(AVG(lead_hours), 1)                  AS avg_hours,
       ROUND(MIN(CASE WHEN cd >= 0.5 THEN lead_hours END), 1) AS p50_hours,
       ROUND(MIN(CASE WHEN cd >= 0.9 THEN lead_hours END), 1) AS p90_hours,
       ROUND(100 * AVG(n_attempts = 1), 1)        AS first_attempt_success_pct
FROM ranked
GROUP BY fleet;

-- A5. Where the time goes: average time an order spends in each status,
--     reconstructed from the audit trail with LEAD()
WITH steps AS (
    SELECT order_id, new_status, changed_at,
           LEAD(changed_at) OVER (PARTITION BY order_id ORDER BY changed_at, history_id) AS next_change
    FROM order_status_history
)
SELECT new_status                                                        AS stage,
       COUNT(*)                                                          AS episodes,
       ROUND(AVG(TIMESTAMPDIFF(MINUTE, changed_at, next_change)) / 60, 2) AS avg_hours_in_stage,
       ROUND(MAX(TIMESTAMPDIFF(MINUTE, changed_at, next_change)) / 60, 2) AS max_hours_in_stage
FROM steps
WHERE next_change IS NOT NULL
GROUP BY new_status;

-- A6. COD receivable ageing (how long delivered COD has stayed unpaid)
SELECT CASE WHEN days_since_delivery <= 7  THEN '1) 0-7 days'
            WHEN days_since_delivery <= 30 THEN '2) 8-30 days'
            WHEN days_since_delivery <= 90 THEN '3) 31-90 days'
            ELSE '4) over 90 days' END        AS age_bucket,
       COUNT(*)                               AS orders,
       SUM(remaining_amount)                  AS amount_outstanding
FROM v_cod_outstanding
GROUP BY age_bucket
ORDER BY age_bucket;

-- A7. Why the monthly COD report filters on a date range, not YEAR()/MONTH():
--     the range predicate can use idx_cod_date (type = range); wrapping the
--     column in functions forces a full scan (type = ALL).
ANALYZE TABLE cod_collection;

EXPLAIN SELECT SUM(amount_collected) FROM cod_collection
WHERE collection_date >= '2026-10-01' AND collection_date < '2026-11-01';

EXPLAIN SELECT SUM(amount_collected) FROM cod_collection
WHERE YEAR(collection_date) = 2026 AND MONTH(collection_date) = 10;
