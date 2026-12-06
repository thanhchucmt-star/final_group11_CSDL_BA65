-- =====================================================================
-- DELIVERY & LOGISTICS MANAGEMENT SYSTEM
-- Test scenarios for procedures and triggers.
-- Run after 01, 02 and 03 on freshly loaded data (the scenarios change data;
-- reload 01_schema_and_data.sql + 02_views_procedures_triggers.sql to reset).
-- Negative tests go through test_expect_error(), which runs a statement,
-- catches the error and prints PASS when the database rejects it, so the
-- whole script runs to the end without stopping.
-- The full automated suite (with a PASS/FAIL total) is tests/run_all_tests.py.
-- =====================================================================
USE delivery_logistics;

DROP PROCEDURE IF EXISTS test_expect_error;
DELIMITER $$
CREATE PROCEDURE test_expect_error(IN p_test VARCHAR(120), IN p_sql TEXT)
BEGIN
    DECLARE v_msg TEXT DEFAULT NULL;
    DECLARE CONTINUE HANDLER FOR SQLEXCEPTION
        GET DIAGNOSTICS CONDITION 1 v_msg = MESSAGE_TEXT;
    SET @test_stmt = p_sql;
    PREPARE s FROM @test_stmt;
    EXECUTE s;
    DEALLOCATE PREPARE s;
    SELECT p_test AS test_case,
           IF(v_msg IS NULL, 'FAIL (statement was accepted)', 'PASS (rejected)') AS result,
           v_msg AS database_message;
END$$
DELIMITER ;

-- ---------------------------------------------------------------------
-- S1. sp_assign_driver: normal assignment
--     Order 164 (Pending, inner-city route) -> driver 3 (Inner City, free)
-- ---------------------------------------------------------------------
SELECT order_id, order_status FROM delivery_order WHERE order_id = 164;
CALL sp_assign_driver(164, 3, '2026-11-17 16:30:00', 2, @r);
SELECT @r AS sp_result;
SELECT o.order_id, o.order_status, a.assignment_id, a.driver_id, a.status AS attempt_status
FROM delivery_order o JOIN assignment a ON a.order_id = o.order_id
WHERE o.order_id = 164;

-- S2. sp_assign_driver: reassignment (the open attempt is updated, not duplicated)
CALL sp_assign_driver(164, 5, '2026-11-17 16:45:00', 2, @r);
SELECT @r AS sp_result;
SELECT assignment_id, order_id, driver_id, assigned_date, status
FROM assignment WHERE order_id = 164;

-- S3. sp_assign_driver: business-rule rejections.
--     Each broken rule raises SQLSTATE '45000'; the procedure rolls back, so nothing is written.
CALL test_expect_error('S3a driver on leave',
  "CALL sp_assign_driver(166, 8, '2026-11-17 16:50:00', 2, @r)");
CALL test_expect_error('S3b wrong fleet for the route',
  "CALL sp_assign_driver(162, 3, '2026-11-17 16:50:00', 2, @r)");
CALL test_expect_error('S3c order already delivered',
  "CALL sp_assign_driver(1, 3, '2026-11-17 16:50:00', 2, @r)");
CALL test_expect_error('S3d order does not exist',
  "CALL sp_assign_driver(999, 3, '2026-11-17 16:50:00', 2, @r)");
CALL test_expect_error('S3e assigned before the order date',
  "CALL sp_assign_driver(166, 7, '2026-11-01 08:00:00', 2, @r)");
-- unknown staff id: the INSERT fails on fk_asg_staff; the handler rolls back and re-raises
CALL test_expect_error('S3f SQL error inside the call (unknown staff)',
  "CALL sp_assign_driver(166, 7, '2026-11-17 16:50:00', 999, @r)");
SELECT order_id, order_status,
       (SELECT COUNT(*) FROM assignment WHERE order_id = 166) AS attempts
FROM delivery_order WHERE order_id = 166;                      -- still Pending, no attempt written

-- ---------------------------------------------------------------------
-- S4. sp_complete_delivery + trigger trg_assignment_after_update
--     Closing the attempt as Delivered moves the order to Delivered
-- ---------------------------------------------------------------------
SET @asg = (SELECT assignment_id FROM assignment WHERE order_id = 164 AND status = 'In Progress');
CALL sp_complete_delivery(@asg, '2026-11-17 17:40:00', TRUE, NULL, @r);
SELECT @r AS sp_result;
SELECT order_id, order_status, delivery_date, cod_amount, cod_status, fee_status, overall_status
FROM delivery_order WHERE order_id = 164;
CALL test_expect_error('S4a closing an attempt that is already closed',
  CONCAT("CALL sp_complete_delivery(", @asg, ", '2026-11-17 18:00:00', TRUE, NULL, @r)"));

-- ---------------------------------------------------------------------
-- S5. COD triggers (trg_cod_before_insert, trg_cod_after_insert)
--     Order 164 has COD 4,465,000: partial cash, then the rest by transfer
-- ---------------------------------------------------------------------
INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method, remarks)
VALUES (164, '2026-11-17 17:40:00', 2000000, 'Cash', 'Partial cash at delivery');
SELECT order_id, cod_amount, cod_status, overall_status FROM delivery_order WHERE order_id = 164;

INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method, remarks)
VALUES (164, '2026-11-17 20:15:00', 2465000, 'Transfer', 'Remaining balance by transfer');
SELECT order_id, cod_amount, cod_status, fee_status, overall_status FROM delivery_order WHERE order_id = 164;

CALL test_expect_error('S5a over-collection on a fully collected order',
  "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (164, '2026-11-17 21:00:00', 1000, 'Cash')");
CALL test_expect_error('S5b COD on an order not yet picked up',
  "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (166, '2026-11-17 21:00:00', 100000, 'Cash')");
CALL test_expect_error('S5c COD on an order without COD',
  "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (159, '2026-11-17 21:00:00', 100000, 'Cash')");

-- S5d. The brief's rule "COD fully collected -> order Delivered/Paid":
--      order 158 is In Transit, fee already paid; the receiver pays the whole COD at the door.
--      trg_cod_after_insert sets cod_status, and overall_status follows in the same row.
SELECT order_id, order_status, cod_status, fee_status, overall_status FROM delivery_order WHERE order_id = 158;
INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method, remarks)
VALUES (158, '2026-11-17 16:20:00', 1210000, 'Cash', 'Full COD at the door');
SELECT order_id, order_status, cod_status, fee_status, overall_status FROM delivery_order WHERE order_id = 158;

-- ---------------------------------------------------------------------
-- S6. Payment triggers (trg_payment_before_insert, trg_payment_after_insert)
-- ---------------------------------------------------------------------
SELECT order_id, shipping_fee, fee_status FROM delivery_order WHERE order_id = 164;
INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method, notes)
VALUES (164, '2026-11-17 18:00:00', 28000, 'Customer', 'E-wallet', 'Shipping fee');
SELECT order_id, shipping_fee, fee_status, cod_status, overall_status FROM delivery_order WHERE order_id = 164;

INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method, notes)
VALUES (164, '2026-11-17 19:00:00', 2000000, 'Driver', 'Cash', 'COD cash handover to accounting');
SELECT driver_id, driver_name, cod_cash_collected, cod_cash_remitted, cod_cash_on_hand
FROM v_driver_performance WHERE driver_id = 5;

CALL test_expect_error('S6a shipping fee paid twice',
  "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (164, '2026-11-17 19:30:00', 5000, 'Customer', 'Cash')");
CALL test_expect_error('S6b driver hands over more cash than collected',
  "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (164, '2026-11-17 19:30:00', 1000, 'Driver', 'Cash')");

-- ---------------------------------------------------------------------
-- S7. Failed attempt, then re-delivery by another driver
--     Order 151 (In Transit, driver 2) fails -> back to Pending -> reassigned
-- ---------------------------------------------------------------------
SET @asg = (SELECT assignment_id FROM assignment WHERE order_id = 151 AND status = 'In Progress');
CALL sp_complete_delivery(@asg, '2026-11-17 16:10:00', FALSE, 'Receiver not reachable by phone', @r);
SELECT @r AS sp_result;
CALL sp_assign_driver(151, 7, '2026-11-17 17:00:00', 3, @r);
SELECT @r AS sp_result;
SELECT assignment_id, order_id, driver_id, status, note FROM assignment WHERE order_id = 151;

-- ---------------------------------------------------------------------
-- S8. Status state machine (trg_order_before_update) and audit trail
-- ---------------------------------------------------------------------
CALL test_expect_error('S8a Delivered -> Cancelled is illegal',
  "UPDATE delivery_order SET order_status = 'Cancelled' WHERE order_id = 1");
CALL test_expect_error('S8b Pending -> Delivered (skipping transport) is illegal',
  "UPDATE delivery_order SET order_status = 'Delivered', delivery_date = '2026-11-17 18:00:00' WHERE order_id = 166");
CALL test_expect_error('S8c CHECK: negative shipping fee',
  "INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone, order_date, shipping_fee) VALUES (1, 'a', 'b', 'c', '0900000000', '2026-11-17 18:00:00', -1000)");
CALL test_expect_error('S8d FK: order for a customer that does not exist',
  "INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone, order_date, shipping_fee) VALUES (999, 'a', 'b', 'c', '0900000000', '2026-11-17 18:00:00', 30000)");

-- legal: Pending -> Cancelled. The statement carries the business time of the event,
-- so the audit trail does not depend on the day the script is run.
UPDATE delivery_order SET order_status = 'Cancelled', status_changed_at = '2026-11-17 18:10:00'
WHERE order_id = 161;
SELECT history_id, order_id, old_status, new_status, changed_at
FROM order_status_history WHERE order_id IN (151, 161, 164) ORDER BY order_id, changed_at, history_id;

-- S9. New order: trigger T1 fixes the initial statuses whatever the INSERT says
INSERT INTO delivery_order (customer_id, created_by, pickup_address, delivery_address, receiver_name,
                            receiver_phone, order_date, shipping_fee, cod_amount, order_status, cod_status)
VALUES (3, 5, '12 Xuân Thủy, Cầu Giấy, Hà Nội', '88 Lò Đúc, Hai Bà Trưng, Hà Nội', 'Trần Thu Hà',
        '0912345678', '2026-11-17 18:05:00', 30000, 650000, 'Delivered', 'Fully Collected');
SELECT order_id, order_status, cod_status, fee_status, overall_status FROM delivery_order WHERE order_id = LAST_INSERT_ID();

-- ---------------------------------------------------------------------
-- S10. sp_monthly_cod_report
-- ---------------------------------------------------------------------
CALL sp_monthly_cod_report(2026, 10, @total);
SELECT @total AS cod_total_oct_2026;
CALL test_expect_error('S10a invalid month', "CALL sp_monthly_cod_report(2026, 13, @t)");

-- S11. After all scenarios the stored statuses must still match source rows
SELECT * FROM v_data_integrity_check;

DROP PROCEDURE IF EXISTS test_expect_error;
