-- =====================================================================
-- DELIVERY & LOGISTICS MANAGEMENT SYSTEM
-- Part C: views, stored procedures, triggers
-- Run after 01_schema_and_data.sql
-- =====================================================================
USE delivery_logistics;

-- =====================================================================
-- VIEWS
-- =====================================================================

-- V0. Reference date of the data: the time of the latest business event
--     recorded in the database. Every "age" or "days since" figure is measured
--     from this date, never from the server clock, so the results are the same
--     whichever day the scripts are run.
CREATE OR REPLACE VIEW v_data_as_of AS
SELECT CAST(GREATEST(
         (SELECT MAX(changed_at) FROM order_status_history),
         COALESCE((SELECT MAX(collection_date)   FROM cod_collection), '1000-01-01'),
         COALESCE((SELECT MAX(payment_date)      FROM payment),        '1000-01-01'),
         COALESCE((SELECT MAX(delivery_end_time) FROM assignment),     '1000-01-01')
       ) AS DATETIME) AS as_of;

-- V1. One line per active (non-cancelled) order: who sent it, which driver
--     holds it now (latest assignment), and how much COD is still missing.
CREATE OR REPLACE VIEW v_order_summary AS
SELECT
    o.order_id,
    o.order_date,
    c.full_name                                   AS customer_name,
    COALESCE(c.business_name, '(individual)')     AS business_name,
    d.full_name                                   AS driver_name,
    o.order_status,
    o.overall_status,
    o.shipping_fee,
    o.fee_status,
    o.cod_amount,
    COALESCE(cc.total_collected, 0)               AS total_collected,
    o.cod_amount - COALESCE(cc.total_collected, 0) AS cod_remaining,
    o.cod_status
FROM delivery_order AS o
JOIN customer       AS c  ON c.customer_id = o.customer_id
LEFT JOIN (SELECT order_id, MAX(assignment_id) AS last_assignment_id
           FROM assignment
           GROUP BY order_id)                AS la ON la.order_id = o.order_id
LEFT JOIN assignment AS a ON a.assignment_id = la.last_assignment_id
LEFT JOIN driver     AS d ON d.driver_id     = a.driver_id
LEFT JOIN (SELECT order_id, SUM(amount_collected) AS total_collected
           FROM cod_collection
           GROUP BY order_id)                AS cc ON cc.order_id = o.order_id
WHERE o.order_status <> 'Cancelled';

-- V2. Monthly volume and money. Fee billed is counted by order month;
--     fee received and COD collected are counted by the month the cash came in.
CREATE OR REPLACE VIEW v_monthly_shipping_revenue AS
SELECT
    m.yr                              AS `year`,
    m.mon                             AS `month`,
    m.total_orders,
    m.delivered_orders,
    m.cancelled_orders,
    m.total_shipping_fee,
    COALESCE(p.fee_received, 0)       AS shipping_fee_received,
    COALESCE(k.cod_collected, 0)      AS total_cod_collected
FROM (SELECT YEAR(o.order_date)  AS yr,
             MONTH(o.order_date) AS mon,
             COUNT(*)                                   AS total_orders,
             SUM(o.order_status = 'Delivered')          AS delivered_orders,
             SUM(o.order_status = 'Cancelled')          AS cancelled_orders,
             SUM(CASE WHEN o.order_status <> 'Cancelled'
                      THEN o.shipping_fee ELSE 0 END)   AS total_shipping_fee
      FROM delivery_order AS o
      GROUP BY yr, mon) AS m
LEFT JOIN (SELECT YEAR(pm.payment_date) AS yr, MONTH(pm.payment_date) AS mon,
                  SUM(pm.amount) AS fee_received
           FROM payment AS pm
           WHERE pm.payment_type = 'Customer'
           GROUP BY yr, mon) AS p ON p.yr = m.yr AND p.mon = m.mon
LEFT JOIN (SELECT YEAR(c.collection_date) AS yr, MONTH(c.collection_date) AS mon,
                  SUM(c.amount_collected) AS cod_collected
           FROM cod_collection AS c
           GROUP BY yr, mon) AS k ON k.yr = m.yr AND k.mon = m.mon
ORDER BY m.yr, m.mon;

-- V3. Driver performance plus COD cash still held by each driver
--     (cash collected at the door minus cash handed over to accounting).
CREATE OR REPLACE VIEW v_driver_performance AS
SELECT
    d.driver_id,
    d.full_name                                AS driver_name,
    d.region,
    d.driver_status,
    COALESCE(s.total_orders, 0)                AS total_orders,
    COALESCE(s.successful_deliveries, 0)       AS successful_deliveries,
    COALESCE(s.failed_deliveries, 0)           AS failed_deliveries,
    COALESCE(s.in_progress, 0)                 AS in_progress,
    ROUND(100 * s.successful_deliveries
          / NULLIF(s.successful_deliveries + s.failed_deliveries, 0), 1) AS success_rate_pct,
    s.avg_delivery_minutes,
    COALESCE(k.cash_collected, 0)              AS cod_cash_collected,
    COALESCE(r.cash_remitted, 0)               AS cod_cash_remitted,
    COALESCE(k.cash_collected, 0) - COALESCE(r.cash_remitted, 0) AS cod_cash_on_hand
FROM driver AS d
LEFT JOIN (SELECT a.driver_id,
                  COUNT(DISTINCT a.order_id)        AS total_orders,
                  SUM(a.status = 'Delivered')       AS successful_deliveries,
                  SUM(a.status = 'Failed')          AS failed_deliveries,
                  SUM(a.status = 'In Progress')     AS in_progress,
                  ROUND(AVG(CASE WHEN a.status = 'Delivered'
                                 THEN TIMESTAMPDIFF(MINUTE, a.delivery_start_time,
                                                    a.delivery_end_time) END), 0)
                                                    AS avg_delivery_minutes
           FROM assignment AS a
           GROUP BY a.driver_id) AS s ON s.driver_id = d.driver_id
LEFT JOIN (SELECT a.driver_id, SUM(c.amount_collected) AS cash_collected
           FROM assignment AS a
           JOIN cod_collection AS c ON c.order_id = a.order_id AND c.payment_method = 'Cash'
           WHERE a.status = 'Delivered'
           GROUP BY a.driver_id) AS k ON k.driver_id = d.driver_id
LEFT JOIN (SELECT a.driver_id, SUM(p.amount) AS cash_remitted
           FROM assignment AS a
           JOIN payment AS p ON p.order_id = a.order_id AND p.payment_type = 'Driver'
           WHERE a.status = 'Delivered'
           GROUP BY a.driver_id) AS r ON r.driver_id = d.driver_id
WHERE d.driver_status <> 'Inactive';

-- V4. Delivered orders whose COD has not been fully collected (debt follow-up list)
CREATE OR REPLACE VIEW v_cod_outstanding AS
SELECT
    o.order_id,
    c.full_name                                    AS customer_name,
    o.receiver_name,
    o.receiver_phone,
    o.delivery_date,
    o.cod_amount,
    COALESCE(cc.total_collected, 0)                AS amount_collected,
    o.cod_amount - COALESCE(cc.total_collected, 0) AS remaining_amount,
    DATEDIFF(r.as_of, o.delivery_date)             AS days_since_delivery
FROM delivery_order AS o
CROSS JOIN v_data_as_of AS r                       -- reference date, not CURRENT_DATE
JOIN customer       AS c ON c.customer_id = o.customer_id
LEFT JOIN (SELECT order_id, SUM(amount_collected) AS total_collected
           FROM cod_collection
           GROUP BY order_id) AS cc ON cc.order_id = o.order_id
WHERE o.order_status = 'Delivered'
  AND o.cod_amount > 0
  AND o.cod_status <> 'Fully Collected';


-- =====================================================================
-- STORED PROCEDURES
-- =====================================================================
DROP PROCEDURE IF EXISTS sp_assign_driver;
DROP PROCEDURE IF EXISTS sp_complete_delivery;
DROP PROCEDURE IF EXISTS sp_monthly_cod_report;

DELIMITER $$

-- SP1. Assign (or reassign) a driver to an order.
--   Rules: order must exist, have a planned route and not be Delivered/Cancelled;
--   driver must exist, be Active and belong to the fleet the route needs
--   (any Inter-Province leg -> Inter-Province driver); a driver carries at most
--   5 orders in progress at a time.
--   If the order already has an attempt in progress, that row is updated
--   (reassignment); otherwise a new ASSIGNMENT row is inserted.
--   The order then moves to 'In Transit'.
--   Errors: every broken rule raises SQLSTATE '45000' with a specific message;
--   the handler rolls the transaction back and re-raises the error, so the
--   caller (Workbench, Python) receives a real error and nothing is written.
--   On success p_result holds a confirmation message.
CREATE PROCEDURE sp_assign_driver(
    IN  p_order_id      INT UNSIGNED,
    IN  p_driver_id     INT UNSIGNED,
    IN  p_assigned_date DATETIME,
    IN  p_staff_id      INT UNSIGNED,
    OUT p_result        VARCHAR(255))
BEGIN
    DECLARE c_max_load        INT DEFAULT 5;
    DECLARE v_order_status    VARCHAR(20)  DEFAULT NULL;
    DECLARE v_order_date      DATETIME     DEFAULT NULL;
    DECLARE v_driver_status   VARCHAR(20)  DEFAULT NULL;
    DECLARE v_driver_region   VARCHAR(20)  DEFAULT NULL;
    DECLARE v_route_count     INT          DEFAULT 0;
    DECLARE v_needed_region   VARCHAR(20)  DEFAULT NULL;
    DECLARE v_load            INT          DEFAULT 0;
    DECLARE v_open_asg        INT UNSIGNED DEFAULT NULL;
    DECLARE v_open_driver     INT UNSIGNED DEFAULT NULL;
    DECLARE v_msg             VARCHAR(128);

    -- any error (a broken rule below or a server error): undo and re-raise
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET p_result = NULL;
    START TRANSACTION;
    -- Locking reads: the order row and the driver row stay locked until
    -- COMMIT/ROLLBACK, so two dispatchers cannot assign the same order twice
    -- or push the same driver past capacity at the same moment.
    SELECT order_status, order_date INTO v_order_status, v_order_date
    FROM delivery_order WHERE order_id = p_order_id FOR UPDATE;
    IF v_order_status IS NULL THEN
        SET v_msg = CONCAT('Order ', p_order_id, ' does not exist');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
    IF v_order_status IN ('Delivered', 'Cancelled') THEN
        SET v_msg = CONCAT('Order ', p_order_id, ' is already ', v_order_status);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
    IF p_assigned_date < v_order_date THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Assigned date is earlier than the order date';
    END IF;

    SELECT COUNT(*),
           IF(SUM(r.route_type = 'Inter-Province') > 0, 'Inter-Province', 'Inner City')
      INTO v_route_count, v_needed_region
    FROM order_route AS orr
    JOIN route AS r ON r.route_id = orr.route_id
    WHERE orr.order_id = p_order_id;
    IF v_route_count = 0 THEN
        SET v_msg = CONCAT('Order ', p_order_id, ' has no planned route');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT driver_status, region INTO v_driver_status, v_driver_region
    FROM driver WHERE driver_id = p_driver_id FOR UPDATE;
    IF v_driver_status IS NULL THEN
        SET v_msg = CONCAT('Driver ', p_driver_id, ' does not exist');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
    IF v_driver_status <> 'Active' THEN
        SET v_msg = CONCAT('Driver ', p_driver_id, ' is not available (', v_driver_status, ')');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
    IF v_driver_region <> v_needed_region THEN
        SET v_msg = CONCAT('Order ', p_order_id, ' needs an ', v_needed_region,
                           ' driver; driver ', p_driver_id, ' is ', v_driver_region);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- Locking reads (FOR SHARE / FOR UPDATE) read the latest committed rows.
    -- A plain SELECT would read the REPEATABLE READ snapshot taken at the
    -- first plain read above, and miss an assignment committed by another
    -- session while this one waited for the driver lock.
    SELECT COUNT(*) INTO v_load
    FROM assignment
    WHERE driver_id = p_driver_id AND status = 'In Progress' AND order_id <> p_order_id
    FOR SHARE;
    IF v_load >= c_max_load THEN
        SET v_msg = CONCAT('Driver ', p_driver_id, ' already carries ', v_load,
                           ' orders in progress (limit ', c_max_load, ')');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT assignment_id, driver_id INTO v_open_asg, v_open_driver
    FROM assignment
    WHERE order_id = p_order_id AND status = 'In Progress'
    LIMIT 1
    FOR UPDATE;
    IF v_open_driver = p_driver_id THEN
        SET v_msg = CONCAT('Order ', p_order_id, ' is already assigned to driver ', p_driver_id);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    IF v_open_asg IS NOT NULL THEN
        UPDATE assignment
           SET driver_id = p_driver_id, assigned_by = p_staff_id,
               assigned_date = p_assigned_date, delivery_start_time = p_assigned_date
         WHERE assignment_id = v_open_asg;
        SET p_result = CONCAT('Order ', p_order_id, ' reassigned from driver ',
                              v_open_driver, ' to driver ', p_driver_id);
    ELSE
        INSERT INTO assignment (order_id, driver_id, assigned_by, assigned_date,
                                delivery_start_time, status)
        VALUES (p_order_id, p_driver_id, p_staff_id, p_assigned_date,
                p_assigned_date, 'In Progress');
        SET p_result = CONCAT('Assignment ', LAST_INSERT_ID(), ' created, order ',
                              p_order_id, ' is now In Transit');
    END IF;
    IF v_order_status = 'Pending' THEN
        UPDATE delivery_order
           SET order_status = 'In Transit', status_changed_at = p_assigned_date
         WHERE order_id = p_order_id;
    END IF;
    COMMIT;
END$$

-- SP2. Close a delivery attempt as Delivered or Failed.
--   The AFTER UPDATE trigger on ASSIGNMENT then updates the order.
--   Same error convention as SP1: SQLSTATE '45000', rollback, nothing written.
CREATE PROCEDURE sp_complete_delivery(
    IN  p_assignment_id INT UNSIGNED,
    IN  p_end_time      DATETIME,
    IN  p_success       BOOLEAN,
    IN  p_note          VARCHAR(255),
    OUT p_result        VARCHAR(255))
BEGIN
    DECLARE v_status   VARCHAR(20) DEFAULT NULL;
    DECLARE v_start    DATETIME    DEFAULT NULL;
    DECLARE v_order_id INT UNSIGNED;
    DECLARE v_new      VARCHAR(20);
    DECLARE v_msg      VARCHAR(128);

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET p_result = NULL;
    START TRANSACTION;
    SELECT status, delivery_start_time, order_id INTO v_status, v_start, v_order_id
    FROM assignment WHERE assignment_id = p_assignment_id FOR UPDATE;   -- lock the attempt
    IF v_status IS NULL THEN
        SET v_msg = CONCAT('Assignment ', p_assignment_id, ' does not exist');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
    IF v_status <> 'In Progress' THEN
        SET v_msg = CONCAT('Assignment ', p_assignment_id, ' is already ', v_status);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
    IF p_end_time < v_start THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'End time is earlier than start time';
    END IF;

    UPDATE assignment
       SET status = IF(p_success, 'Delivered', 'Failed'),
           delivery_end_time = p_end_time,
           note = p_note
     WHERE assignment_id = p_assignment_id;

    SELECT order_status INTO v_new FROM delivery_order WHERE order_id = v_order_id;
    COMMIT;
    SET p_result = CONCAT('Assignment ', p_assignment_id, ' closed as ',
                          IF(p_success, 'Delivered', 'Failed'),
                          ', order ', v_order_id, ' is now ', v_new);
END$$

-- SP3. COD collected in one month, one row per day (for Python charts);
--      the month total is also returned in the OUT parameter.
CREATE PROCEDURE sp_monthly_cod_report(
    IN  p_year  SMALLINT,
    IN  p_month TINYINT,
    OUT p_total DECIMAL(14,2))
BEGIN
    DECLARE v_from DATETIME;
    DECLARE v_to   DATETIME;

    IF p_month NOT BETWEEN 1 AND 12 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Month must be between 1 and 12';
    END IF;

    SET v_from = MAKEDATE(p_year, 1) + INTERVAL (p_month - 1) MONTH;
    SET v_to   = v_from + INTERVAL 1 MONTH;

    SELECT COALESCE(SUM(amount_collected), 0) INTO p_total
    FROM cod_collection
    WHERE collection_date >= v_from AND collection_date < v_to;

    SELECT DATE(c.collection_date)                     AS collection_day,
           COUNT(*)                                    AS collections,
           COUNT(DISTINCT c.order_id)                  AS orders,
           SUM(CASE WHEN c.payment_method = 'Cash'
                    THEN c.amount_collected ELSE 0 END) AS cash_amount,
           SUM(CASE WHEN c.payment_method = 'Transfer'
                    THEN c.amount_collected ELSE 0 END) AS transfer_amount,
           SUM(c.amount_collected)                     AS total_collected
    FROM cod_collection AS c
    WHERE c.collection_date >= v_from AND c.collection_date < v_to
    GROUP BY DATE(c.collection_date)
    ORDER BY collection_day;
END$$


-- =====================================================================
-- TRIGGERS
-- =====================================================================
DROP TRIGGER IF EXISTS trg_order_before_insert$$
DROP TRIGGER IF EXISTS trg_cod_before_insert$$
DROP TRIGGER IF EXISTS trg_cod_after_insert$$
DROP TRIGGER IF EXISTS trg_payment_before_insert$$
DROP TRIGGER IF EXISTS trg_payment_after_insert$$
DROP TRIGGER IF EXISTS trg_assignment_after_update$$
DROP TRIGGER IF EXISTS trg_order_before_update$$
DROP TRIGGER IF EXISTS trg_order_after_insert$$
DROP TRIGGER IF EXISTS trg_order_after_update$$

-- T1. Every new order starts as Pending with statuses derived from its amounts.
CREATE TRIGGER trg_order_before_insert
BEFORE INSERT ON delivery_order
FOR EACH ROW
BEGIN
    SET NEW.order_status      = 'Pending';
    SET NEW.status_changed_at = NEW.order_date;
    SET NEW.delivery_date     = NULL;
    SET NEW.cod_status    = IF(NEW.cod_amount = 0, 'Not Required', 'Uncollected');
    SET NEW.fee_status    = IF(NEW.shipping_fee = 0, 'Paid', 'Unpaid');
END$$

-- T2. Reject COD that cannot be valid: order without COD, order not picked up
--     yet or cancelled, or a collection that would exceed the COD amount.
CREATE TRIGGER trg_cod_before_insert
BEFORE INSERT ON cod_collection
FOR EACH ROW
BEGIN
    DECLARE v_status    VARCHAR(20);
    DECLARE v_cod       DECIMAL(12,2);
    DECLARE v_collected DECIMAL(12,2);
    DECLARE v_msg       VARCHAR(255);

    -- FOR UPDATE locks the order row: two collections for the same order are
    -- checked one after the other, so their sum cannot slip past cod_amount
    SELECT order_status, cod_amount INTO v_status, v_cod
    FROM delivery_order WHERE order_id = NEW.order_id FOR UPDATE;

    IF v_cod = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Order has no COD amount to collect';
    END IF;
    IF v_status NOT IN ('In Transit', 'Delivered') THEN
        SET v_msg = CONCAT('COD cannot be collected for an order that is ', v_status);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT COALESCE(SUM(amount_collected), 0) INTO v_collected
    FROM cod_collection WHERE order_id = NEW.order_id
    FOR SHARE;                                   -- latest committed rows, not an old snapshot
    IF v_collected + NEW.amount_collected > v_cod THEN
        SET v_msg = CONCAT('Over-collection: only ', v_cod - v_collected,
                           ' of COD remains for order ', NEW.order_id);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
END$$

-- T3. After each COD collection, recalculate the total collected for the
--     order and update cod_status (Partially Collected / Fully Collected).
CREATE TRIGGER trg_cod_after_insert
AFTER INSERT ON cod_collection
FOR EACH ROW
BEGIN
    DECLARE v_total DECIMAL(12,2);

    SELECT COALESCE(SUM(amount_collected), 0) INTO v_total
    FROM cod_collection WHERE order_id = NEW.order_id;

    UPDATE delivery_order
       SET cod_status = CASE
                          WHEN v_total >= cod_amount THEN 'Fully Collected'
                          WHEN v_total > 0           THEN 'Partially Collected'
                          ELSE 'Uncollected'
                        END
     WHERE order_id = NEW.order_id;
END$$

-- T4. Reject payments that exceed what is owed:
--     Customer: total fee payments cannot exceed shipping_fee.
--     Driver:   cash handed over cannot exceed COD cash collected.
CREATE TRIGGER trg_payment_before_insert
BEFORE INSERT ON payment
FOR EACH ROW
BEGIN
    DECLARE v_fee   DECIMAL(12,2);
    DECLARE v_limit DECIMAL(12,2);
    DECLARE v_done  DECIMAL(12,2);
    DECLARE v_msg   VARCHAR(255);

    -- lock the order row so concurrent payments for one order are checked in turn
    SELECT shipping_fee INTO v_fee FROM delivery_order WHERE order_id = NEW.order_id FOR UPDATE;
    IF NEW.payment_type = 'Customer' THEN
        SET v_limit = v_fee;
    ELSE
        SELECT COALESCE(SUM(amount_collected), 0) INTO v_limit
        FROM cod_collection WHERE order_id = NEW.order_id AND payment_method = 'Cash'
        FOR SHARE;
    END IF;

    SELECT COALESCE(SUM(amount), 0) INTO v_done
    FROM payment WHERE order_id = NEW.order_id AND payment_type = NEW.payment_type
    FOR SHARE;

    IF v_done + NEW.amount > v_limit THEN
        SET v_msg = CONCAT(NEW.payment_type, ' payment exceeds the amount due (',
                           v_limit - v_done, ' remaining) for order ', NEW.order_id);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
END$$

-- T5. After a customer payment, update fee_status of the order.
CREATE TRIGGER trg_payment_after_insert
AFTER INSERT ON payment
FOR EACH ROW
BEGIN
    DECLARE v_paid DECIMAL(12,2);

    IF NEW.payment_type = 'Customer' THEN
        SELECT COALESCE(SUM(amount), 0) INTO v_paid
        FROM payment WHERE order_id = NEW.order_id AND payment_type = 'Customer';

        UPDATE delivery_order
           SET fee_status = CASE
                              WHEN v_paid >= shipping_fee THEN 'Paid'
                              WHEN v_paid > 0             THEN 'Partially Paid'
                              ELSE 'Unpaid'
                            END
         WHERE order_id = NEW.order_id;
    END IF;
END$$

-- T6. When a delivery attempt is closed, move the order:
--     Delivered -> order Delivered (delivery_date = end time)
--     Failed    -> order back to Pending, ready to be reassigned
CREATE TRIGGER trg_assignment_after_update
AFTER UPDATE ON assignment
FOR EACH ROW
BEGIN
    IF NEW.status <> OLD.status THEN
        IF NEW.status = 'Delivered' THEN
            UPDATE delivery_order
               SET order_status = 'Delivered', delivery_date = NEW.delivery_end_time,
                   status_changed_at = NEW.delivery_end_time
             WHERE order_id = NEW.order_id;
        ELSEIF NEW.status = 'Failed' THEN
            UPDATE delivery_order
               SET order_status = 'Pending', status_changed_at = NEW.delivery_end_time
             WHERE order_id = NEW.order_id AND order_status = 'In Transit';
        END IF;
    END IF;
END$$

-- T7. Status state machine. Only these transitions are legal:
--       Pending    -> In Transit | Cancelled
--       In Transit -> Delivered  | Pending (failed attempt)
--       Delivered, Cancelled: final
--     Any other change (e.g. Delivered -> Cancelled) is rejected, whoever issues it.
--     status_changed_at carries the business time of the change (set by the
--     procedure/trigger that causes it, or NOW() for a manual change) and may
--     never move backwards, so the audit trail stays in time order.
CREATE TRIGGER trg_order_before_update
BEFORE UPDATE ON delivery_order
FOR EACH ROW
BEGIN
    DECLARE v_msg VARCHAR(255);
    IF NEW.order_status <> OLD.order_status
       AND NOT (   (OLD.order_status = 'Pending'    AND NEW.order_status IN ('In Transit', 'Cancelled'))
                OR (OLD.order_status = 'In Transit' AND NEW.order_status IN ('Delivered', 'Pending')) )
    THEN
        SET v_msg = CONCAT('Illegal status change for order ', OLD.order_id, ': ',
                           OLD.order_status, ' -> ', NEW.order_status);
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
    IF NEW.order_status <> OLD.order_status THEN
        IF NEW.status_changed_at <=> OLD.status_changed_at THEN
            SET NEW.status_changed_at = NOW();
        END IF;
        IF NEW.status_changed_at < OLD.status_changed_at THEN
            SET v_msg = CONCAT('Status change time for order ', OLD.order_id,
                               ' is earlier than its previous status change');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;
    IF NEW.order_status = 'Delivered' AND NEW.delivery_date IS NULL THEN
        SET NEW.delivery_date = NEW.status_changed_at;
    END IF;
END$$

-- T8 / T9. Audit trail: log creation and every status change.
CREATE TRIGGER trg_order_after_insert
AFTER INSERT ON delivery_order
FOR EACH ROW
BEGIN
    INSERT INTO order_status_history (order_id, old_status, new_status, changed_at)
    VALUES (NEW.order_id, NULL, NEW.order_status, NEW.status_changed_at);
END$$

CREATE TRIGGER trg_order_after_update
AFTER UPDATE ON delivery_order
FOR EACH ROW
BEGIN
    IF NEW.order_status <> OLD.order_status THEN
        INSERT INTO order_status_history (order_id, old_status, new_status, changed_at)
        VALUES (NEW.order_id, OLD.order_status, NEW.order_status, NEW.status_changed_at);
    END IF;
END$$

DELIMITER ;


-- =====================================================================
-- DATA INTEGRITY CHECK
-- The status columns are stored copies of facts held in child tables.
-- This view recomputes each fact from source rows and counts mismatches.
-- Every row must show 0 violations.
-- =====================================================================
CREATE OR REPLACE VIEW v_data_integrity_check AS
SELECT 'R1 cod_status matches COD collections' AS rule_name, COUNT(*) AS violations
FROM (SELECT o.order_id
      FROM delivery_order AS o
      LEFT JOIN (SELECT order_id, SUM(amount_collected) AS s FROM cod_collection GROUP BY order_id) AS c
             ON c.order_id = o.order_id
      WHERE o.cod_status <> CASE WHEN o.cod_amount = 0 THEN 'Not Required'
                                 WHEN COALESCE(c.s, 0) = 0 THEN 'Uncollected'
                                 WHEN c.s < o.cod_amount THEN 'Partially Collected'
                                 ELSE 'Fully Collected' END) AS x
UNION ALL
SELECT 'R2 fee_status matches customer payments', COUNT(*)
FROM (SELECT o.order_id
      FROM delivery_order AS o
      LEFT JOIN (SELECT order_id, SUM(amount) AS s FROM payment
                 WHERE payment_type = 'Customer' GROUP BY order_id) AS p ON p.order_id = o.order_id
      WHERE o.fee_status <> CASE WHEN COALESCE(p.s, 0) = 0 AND o.shipping_fee > 0 THEN 'Unpaid'
                                 WHEN COALESCE(p.s, 0) < o.shipping_fee THEN 'Partially Paid'
                                 ELSE 'Paid' END) AS x
UNION ALL
SELECT 'R3 Delivered order has exactly one delivered attempt', COUNT(*)
FROM (SELECT o.order_id
      FROM delivery_order AS o
      LEFT JOIN assignment AS a ON a.order_id = o.order_id AND a.status = 'Delivered'
      WHERE o.order_status = 'Delivered'
      GROUP BY o.order_id
      HAVING COUNT(a.assignment_id) <> 1) AS x
UNION ALL
SELECT 'R4 delivery_date equals end time of delivered attempt', COUNT(*)
FROM delivery_order AS o
JOIN assignment AS a ON a.order_id = o.order_id AND a.status = 'Delivered'
WHERE o.delivery_date <> a.delivery_end_time
UNION ALL
SELECT 'R5 at most one attempt in progress per order', COUNT(*)
FROM (SELECT order_id FROM assignment WHERE status = 'In Progress'
      GROUP BY order_id HAVING COUNT(*) > 1) AS x
UNION ALL
SELECT 'R6 In Transit order has an attempt in progress', COUNT(*)
FROM delivery_order AS o
WHERE o.order_status = 'In Transit'
  AND NOT EXISTS (SELECT 1 FROM assignment AS a
                  WHERE a.order_id = o.order_id AND a.status = 'In Progress')
UNION ALL
SELECT 'R7 COD collected never exceeds COD amount', COUNT(*)
FROM (SELECT o.order_id FROM delivery_order AS o
      JOIN cod_collection AS c ON c.order_id = o.order_id
      GROUP BY o.order_id, o.cod_amount
      HAVING SUM(c.amount_collected) > o.cod_amount) AS x
UNION ALL
SELECT 'R8 driver hand-over never exceeds COD cash collected', COUNT(*)
FROM (SELECT p.order_id
      FROM payment AS p
      LEFT JOIN (SELECT order_id, SUM(amount_collected) AS cash FROM cod_collection
                 WHERE payment_method = 'Cash' GROUP BY order_id) AS c ON c.order_id = p.order_id
      WHERE p.payment_type = 'Driver'
      GROUP BY p.order_id, c.cash
      HAVING SUM(p.amount) > COALESCE(c.cash, 0)) AS x
UNION ALL
SELECT 'R9 current status and time equal last audit-trail entry', COUNT(*)
FROM delivery_order AS o
JOIN (SELECT h.order_id, h.new_status, h.changed_at,
             ROW_NUMBER() OVER (PARTITION BY h.order_id
                                ORDER BY h.changed_at DESC, h.history_id DESC) AS rn
      FROM order_status_history AS h) AS last_h
  ON last_h.order_id = o.order_id AND last_h.rn = 1
WHERE last_h.new_status <> o.order_status
   OR last_h.changed_at <> o.status_changed_at;
