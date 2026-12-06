#!/bin/bash
# Load the delivery_logistics database into a local MySQL server (macOS or Linux).
# Usage:  bash setup_mac.sh            (asks for the MySQL admin user and password)
set -e
cd "$(dirname "$0")"

# find the mysql client: PATH, the official macOS installer, or Homebrew
MYSQL=$(command -v mysql || true)
for c in /usr/local/mysql/bin/mysql /opt/homebrew/bin/mysql /usr/local/bin/mysql; do
  [ -z "$MYSQL" ] && [ -x "$c" ] && MYSQL="$c"
done
if [ -z "$MYSQL" ]; then
  echo "Khong tim thay lenh mysql. Hay dung MySQL Workbench (xem HUONG_DAN_CHAY.md) hoac cai: brew install mysql-client"
  exit 1
fi

read -r -p "MySQL admin user [root]: " U; U=${U:-root}
read -r -s -p "Password cua $U: " P; echo
export MYSQL_PWD="$P"

V=$("$MYSQL" -u "$U" -N -e "SELECT VERSION();")
echo "MySQL version: $V"
python3 - "$V" <<'PY' || { unset MYSQL_PWD; exit 1; }
import sys, re
v = tuple(int(x) for x in re.findall(r"\d+", sys.argv[1])[:3])
if v < (8, 0, 16):
    print("Can MySQL 8.0.16 tro len: ban cu bo qua CHECK constraint."); sys.exit(1)
PY

for f in sql/01_schema_and_data.sql sql/02_views_procedures_triggers.sql sql/03_security_roles.sql; do
  echo "Dang chay $f ..."
  "$MYSQL" -u "$U" --default-character-set=utf8mb4 < "$f" > /dev/null
done

echo
"$MYSQL" -u "$U" --default-character-set=utf8mb4 -t delivery_logistics -e "
SELECT 'tables' AS object_type, COUNT(*) AS n FROM information_schema.TABLES WHERE TABLE_SCHEMA='delivery_logistics' AND TABLE_TYPE='BASE TABLE'
UNION ALL SELECT 'views', COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA='delivery_logistics'
UNION ALL SELECT 'procedures', COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA='delivery_logistics'
UNION ALL SELECT 'triggers', COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='delivery_logistics';
SELECT * FROM v_data_integrity_check;"
unset MYSQL_PWD
echo "Xong. Mo MySQL Workbench, bam Refresh o khung Schemas de thay CSDL delivery_logistics."
