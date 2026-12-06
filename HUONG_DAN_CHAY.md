# Hướng dẫn chạy dự án trên máy (Delivery & Logistics, đề 2)

## 1. Nội dung thư mục

| Thư mục / file | Nội dung |
|---|---|
| `report/Final_Group11_CSDL_BA65.pdf`, `.docx` | Báo cáo nộp (tiếng Anh) |
| `sql/00_full_build.sql` | Toàn bộ CSDL trong một file (01 + 02 + 03 đúng thứ tự) |
| `sql/01_schema_and_data.sql` | Tạo CSDL, 10 bảng, ràng buộc, dữ liệu mẫu (Part B) |
| `sql/02_views_procedures_triggers.sql` | 5 view, 3 procedure, 9 trigger (Part C) |
| `sql/03_security_roles.sql` | 3 role và 3 tài khoản demo |
| `sql/04_test_scenarios.sql` | Kịch bản kiểm thử S1 đến S11 (làm thay đổi dữ liệu) |
| `sql/05_analytics_queries.sql` | 7 truy vấn phân tích A1 đến A7 |
| `python/report.py` | Chương trình Python: biểu đồ + CSV |
| `python/generate_data.py` | Script sinh dữ liệu mẫu (seed 65, chạy lại ra đúng dữ liệu cũ) |
| `tests/run_all_tests.py` | Dựng lại CSDL và chạy 176 kiểm tra tự động, in tổng PASS/FAIL |
| `tests/test_concurrency.py` | Kiểm thử đồng thời C1 đến C3 |
| `tools/` | Script vẽ ERD, sơ đồ kiến trúc và ảnh kết quả truy vấn từ lần chạy thật |
| `output/` | Biểu đồ, CSV, log kết quả kiểm thử đã chạy |
| `docs/` | ERD, sơ đồ, ảnh MySQL Workbench và ảnh kết quả truy vấn dùng trong báo cáo |
| `setup_mac.sh` | Nạp CSDL bằng một lệnh trên Mac hoặc Linux |

Yêu cầu: MySQL **8.0.16 trở lên** (bản cũ hơn bỏ qua CHECK constraint mà không báo lỗi). Kiểm tra bằng `SELECT VERSION();`.

## 2. Nạp CSDL

### Cách A: MySQL Workbench

1. Mở kết nối `root` (hoặc tài khoản quản trị).
2. `File > Open SQL Script...` chọn `sql/00_full_build.sql`, bấm Execute (biểu tượng tia sét) để chạy cả file. File này gồm 01 → 02 → 03 theo đúng thứ tự: dữ liệu nạp trước, trigger tạo sau.
3. Ở khung Schemas bấm Refresh, mở `delivery_logistics` sẽ thấy Tables (10), Views (6), Stored Procedures (3).

### Cách B: Terminal

```bash
cd <thư mục dự án>
bash setup_mac.sh
```

Script hỏi user và mật khẩu MySQL, kiểm tra phiên bản, chạy 01 → 03 rồi in số đối tượng và kết quả kiểm tra toàn vẹn (9 dòng đều phải bằng 0). Nếu báo không tìm thấy lệnh `mysql`, dùng Cách A hoặc cài `brew install mysql-client`.

## 3. Tự kiểm tra trong Workbench

```sql
USE delivery_logistics;
SELECT * FROM v_data_integrity_check;        -- 9 luật, cột violations đều = 0
SELECT * FROM v_order_summary LIMIT 20;
SELECT * FROM v_monthly_shipping_revenue;
SELECT * FROM v_driver_performance;
SELECT * FROM v_cod_outstanding;

CALL sp_assign_driver(164, 3, '2026-11-17 16:30:00', 2, @r);  SELECT @r;   -- vi phạm quy tắc sẽ báo lỗi 1644 (SQLSTATE 45000)
CALL sp_monthly_cod_report(2026, 10, @total);                 SELECT @total;
```

Chạy toàn bộ `04_test_scenarios.sql` để xem các ca kiểm thử: mỗi ca bị từ chối đúng thiết kế hiện `PASS (rejected)`. File 04 làm thay đổi dữ liệu; muốn quay về trạng thái ban đầu thì chạy lại `00_full_build.sql`.

Bộ kiểm thử tự động (176 kiểm tra, tự dựng lại CSDL trước và sau khi chạy):

```bash
python tests/run_all_tests.py --user root
```


## 4. Chạy Python

```bash
pip3 install -r python/requirements.txt
cd python
python3 report.py                 # dùng tài khoản report_app, mật khẩu: Report#2026
python3 report.py --user root     # hoặc tài khoản khác, mật khẩu được hỏi khi chạy
python3 report.py --year 2026 --month 10
```

Biểu đồ ghi vào `output/charts/`, CSV vào `output/csv/`. Biểu đồ dùng Times New Roman nếu máy có phông này (Mac có sẵn).

Kiểm thử đồng thời (chạy trên dữ liệu vừa nạp, tự tạo đơn thử nghiệm):

```bash
python3 tests/test_concurrency.py --user root
```

## 5. Ghi chú

- Mật khẩu các tài khoản demo nằm trong `sql/03_security_roles.sql`; đổi trước khi dùng ngoài bài tập.
- Mọi số liệu "tuổi nợ" và "data as of" tính theo ngày của sự kiện cuối cùng trong dữ liệu (view `v_data_as_of`), nên chạy lại vào ngày nào cũng ra đúng số trong báo cáo.
