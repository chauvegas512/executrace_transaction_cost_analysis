# Trạng thái hạng mục (đối chiếu spec §8 MVP checklist)

| Hạng mục | Trạng thái | Bằng chứng |
|---|---|---|
| Tạo parent order, ghi benchmark | Xong | Dashboard màn hình 1; `tests/test_service.py` |
| Nhiều child order / parent | Xong | Simulator (`SIM-xxx-C1..`) |
| Từng fill kèm timestamp, phí | Xong | `execution_fills`; `checks.py` |
| Snapshot + provenance | Xong | `market_snapshots.source`; check C09 |
| Provider-neutral market observations | Xong | `market_observations`; NEO + provider CSV |
| Post-trade horizon benchmarks | Một phần | 5/15/30/60m, session close, daily close, T+1 when data exists |
| Giá khớp TB, fill rate | Xong | `tests/test_tca.py`, `formula_cases.py` |
| IS BUY/SELL | Xong | `formula_cases.py` (spec + mirror) |
| Phân rã Delay/Execution/Opportunity/Explicit | Xong | đồng nhất thức 500 ca ngẫu nhiên |
| Quoted/effective spread khi có snapshot | Xong | `service.py` (không dùng snapshot tương lai) |
| VWAP cost chỉ khi có dữ liệu toàn thị trường | Xong (cần total_volume/value luỹ kế ở hai đầu) | `service.py` |
| Phân biệt NEO / SIMULATED / USER_INPUT | Xong | check C09; dashboard banner |
| Cảnh báo chất lượng dữ liệu | Xong | `checks.py`, dashboard |
| Xuất báo cáo tái lập theo lệnh | Một phần | Màn hình 4 (JSON/CSV) + `reports/`; báo cáo từng lệnh dạng PDF chưa làm |
| Unit test + kiểm định kịch bản | Xong | `run test`, `run validate` |
| Kiểm định dữ liệu NEO thật | **Chưa** (cần chạy thật) | `real_data.py` đã sẵn sàng; báo cáo ghi NO_DATA tới khi có dữ liệu |

## Việc còn mở
1. Chạy NEO thật lần đầu để xác nhận định dạng message `stockInfo` (có bọc `{channel,data}` không), kiểu auth trading stream, chu kỳ heartbeat.
2. Mã trạng thái lệnh cổ phiếu (`orderStatus`) → `status_map`; `feeRate/taxRate` (đơn vị) → phí thực tế.
3. Cấu trúc payload `/trading/orderBook` (hiện đối chiếu qua CSV `neo_order_id, filled_qty, avg_price`).
4. `stockInfo` thiếu timestamp: cân nhắc dùng `marketVolume`/giờ thị trường để giảm sai lệch.
5. Hiệu chuẩn tham số simulator từ dữ liệu thật nếu muốn dùng cho phân tích thay vì chỉ kiểm tra pipeline.
6. Xác minh với NEO về stockInfo ngoài giờ và lịch sử OHLCV theo từng mã; lịch nghỉ/phiên hiện không được tự suy đoán.
