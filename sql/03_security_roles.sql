-- =====================================================================
-- DELIVERY & LOGISTICS MANAGEMENT SYSTEM
-- Role-based access (MySQL 8 roles). Run as an administrative account
-- after 02_views_procedures_triggers.sql.
--
-- Principle: nobody except the DBA writes to order/assignment tables
-- directly. Dispatchers change orders only through procedures, so every
-- change passes the procedure checks and the triggers. Views and
-- procedures run with DEFINER rights, which is what lets a dispatcher
-- call sp_assign_driver without holding UPDATE on delivery_order.
-- =====================================================================
USE delivery_logistics;

DROP USER IF EXISTS 'dispatch_user'@'localhost', 'account_user'@'localhost', 'report_app'@'localhost';
DROP ROLE IF EXISTS 'dl_dispatcher', 'dl_accountant', 'dl_analyst';
CREATE ROLE 'dl_dispatcher', 'dl_accountant', 'dl_analyst';

-- Dispatcher: sees orders and drivers, acts only through procedures
GRANT SELECT  ON delivery_logistics.v_order_summary      TO 'dl_dispatcher';
GRANT SELECT  ON delivery_logistics.v_driver_performance TO 'dl_dispatcher';
GRANT SELECT  ON delivery_logistics.driver               TO 'dl_dispatcher';
GRANT SELECT  ON delivery_logistics.route                TO 'dl_dispatcher';
GRANT SELECT  ON delivery_logistics.order_route          TO 'dl_dispatcher';
GRANT EXECUTE ON PROCEDURE delivery_logistics.sp_assign_driver     TO 'dl_dispatcher';
GRANT EXECUTE ON PROCEDURE delivery_logistics.sp_complete_delivery TO 'dl_dispatcher';

-- Accountant: reads everything, records money, can never edit or delete money rows
GRANT SELECT ON delivery_logistics.*              TO 'dl_accountant';
GRANT INSERT ON delivery_logistics.cod_collection TO 'dl_accountant';
GRANT INSERT ON delivery_logistics.payment        TO 'dl_accountant';

-- Analyst / Python reporting program: read-only plus the report procedure
GRANT SELECT  ON delivery_logistics.* TO 'dl_analyst';
GRANT EXECUTE ON PROCEDURE delivery_logistics.sp_monthly_cod_report TO 'dl_analyst';

-- Demo accounts (change the passwords before any real use)
CREATE USER 'dispatch_user'@'localhost' IDENTIFIED BY 'Dispatch#2026';
CREATE USER 'account_user'@'localhost'  IDENTIFIED BY 'Account#2026';
CREATE USER 'report_app'@'localhost'    IDENTIFIED BY 'Report#2026';
GRANT 'dl_dispatcher' TO 'dispatch_user'@'localhost';
GRANT 'dl_accountant' TO 'account_user'@'localhost';
GRANT 'dl_analyst'    TO 'report_app'@'localhost';
SET DEFAULT ROLE ALL TO 'dispatch_user'@'localhost', 'account_user'@'localhost', 'report_app'@'localhost';

SHOW GRANTS FOR 'dispatch_user'@'localhost' USING 'dl_dispatcher';
