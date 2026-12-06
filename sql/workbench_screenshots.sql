-- Queries for the three MySQL Workbench screenshots in the report (Group 11)
USE delivery_logistics;

-- W1. Objects and row counts
SELECT table_name AS object_name, table_type, table_rows
FROM information_schema.tables WHERE table_schema = 'delivery_logistics'
ORDER BY table_type, table_name;

-- W2. v_order_summary with the brief's single status (overall_status)
SELECT order_id, customer_name, driver_name, order_status, overall_status,
       shipping_fee, fee_status, cod_amount, total_collected, cod_status
FROM v_order_summary
WHERE order_id IN (1, 9, 25, 42, 100, 151, 156, 159, 164, 166);

-- W3. A business rule raised as a real error (SQLSTATE 45000)
CALL sp_assign_driver(166, 8, '2026-11-17 16:50:00', 2, @r);
