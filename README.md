# EXECUTRACE

EXECUTRACE giúp bạn xem việc thực hiện một lệnh cổ phiếu tốn kém hay thuận lợi như thế nào so với thời điểm quyết định giao dịch. Công cụ tổng hợp giá và khối lượng đã khớp, so sánh với giá tham chiếu, rồi tính chi phí thực thi (**TCA**).

Trong tài liệu này:

- **Lệnh theo dõi (`PO-...`)**: lệnh tổng do EXECUTRACE tạo để gom các lần đặt lệnh thực tế.
- **Mã lệnh NEO (`orderId`)**: mã NEO cấp cho từng lệnh bạn đặt trên app NEO. Một `PO-...` có thể gắn với nhiều `orderId`.
- **Khối lượng khớp (fill)**: số cổ phiếu thực sự được mua hoặc bán.
- **Giá tham chiếu (benchmark)**: giá dùng để so sánh kết quả thực thi, ví dụ giá lúc quyết định hoặc tại thời điểm đánh giá.
- **Implementation Shortfall (IS)**: tổng chi phí ước tính do giá thay đổi, lệnh khớp chưa đủ và phí giao dịch. Kết quả được hiển thị bằng VND và bps; **1 bps = 0,01%**.

Bạn có thể dùng EXECUTRACE theo hai cách:

| Cách dùng | Dữ liệu | Phù hợp khi |
|---|---|---|
| **Mô phỏng** | Dữ liệu do chương trình tạo | Muốn thử ứng dụng, xem báo cáo TCA mà chưa cần tài khoản NEO |
| **Dữ liệu thực** | Lệnh và dữ liệu thị trường thu thập từ NEO | Muốn phân tích lệnh đã đặt và có dữ liệu fills/giá NEO |

> **Lưu ý:** EXECUTRACE không đặt lệnh thay bạn. Dữ liệu mô phỏng không phải giao dịch thật, không đại diện cho thị trường và không phải khuyến nghị đầu tư.

## Bắt đầu nhanh trên Windows

### 1. Cài đặt lần đầu

- Cài Python **3.11 trở lên** và chọn tùy chọn thêm Python vào `PATH`.
- Giải nén dự án, mở PowerShell tại thư mục có `setup.bat`.
- Chạy:

```powershell
.\setup.bat
```

Tập lệnh này tạo môi trường Python riêng `.venv`, cài các thư viện cần thiết và tạo file `.env` từ mẫu. **Không cần điền tài khoản NEO để chạy mô phỏng hoặc mở dashboard.**

### 2. Mở dashboard

Trong cùng thư mục dự án, chạy:

```powershell
.\run dashboard
```

Mở địa chỉ được in ra trong cửa sổ PowerShell; mặc định là <http://localhost:8501>. Để dừng ứng dụng, nhấn `Ctrl+C` trong cửa sổ đang chạy.

### 3. Xem kết quả mô phỏng

1. Chọn trang **Mô phỏng** ở thanh bên.
2. Nhập **Số lệnh muốn mô phỏng**. Đây là số lượng lệnh mẫu, **không phải số cổ phiếu**.
3. Nhấn **Chạy mô phỏng, phân tích TCA và kiểm định**. Nút này vừa tạo lệnh mẫu, vừa tính kết quả và kiểm tra công thức/chất lượng dữ liệu.
4. Xem kết quả tổng hợp, cảnh báo dữ liệu và chọn từng lệnh để xem chi tiết.

Mô phỏng chạy offline. Kết quả được đánh dấu `SIMULATED`, chỉ dùng để thử cách tính và giao diện.

## Kết quả TCA gồm những gì?

- **Implementation Shortfall (IS):** chi phí thực thi ước tính, hiển thị bằng VND và điểm cơ bản (bps).
- **Fill rate và giá khớp trung bình.**
- **Phân rã chi phí:** delay, execution, opportunity và explicit cost.
- **Thông tin spread và diễn biến giá sau giao dịch**, nếu dữ liệu cần thiết có sẵn.
- **Gợi ý cách đặt lệnh:** chiến lược slice, mức chủ động và mức hạn chế khi spread/rủi ro khớp chưa đủ.
- **Cảnh báo chất lượng dữ liệu** và nguồn dữ liệu được dùng để tính.

IS dương thể hiện chi phí bất lợi theo cách tính của ứng dụng. Một số chỉ số cần giá tham chiếu và dữ liệu thị trường phù hợp; nếu thiếu dữ liệu, ứng dụng sẽ báo chưa tính được thay vì tự tạo giá.

## Ước tính Pre-trade không tạo order ID

Muốn tham khảo spread/chi phí trước khi đặt lệnh, vào trang **Ước tính Pre-trade** trên dashboard. Nhập mã cổ phiếu, chiều mua/bán và khối lượng rồi nhấn **Ước tính**. Trang này:

- Không tạo parent order, không tạo `PO-...`, không cần `neo_order_id` và không gửi lệnh lên NEO.
- Chỉ đọc bid/ask từ snapshot NEO gần nhất đã được ghi vào database; không có snapshot hợp lệ thì sẽ báo chưa thể ước tính.
- Hiển thị timestamp của snapshot. Timestamp không đảm bảo quote còn mới; đặc biệt ngoài giờ giao dịch, không coi giá cũ là quote hiện tại.
- Cho kết quả tham khảo dựa trên spread, không phải TCA thực, không đảm bảo lệnh sẽ khớp và không thay thế dự báo tác động thị trường/chi phí thực tế.

Để thu thập snapshot, mở PowerShell tại thư mục dự án trong giờ giao dịch:

```powershell
.\run neo check-login
.\run neo live --symbols MWG
```

Đổi `MWG` thành mã cần theo dõi. Để cửa sổ `live` chạy; lệnh này ghi các dữ liệu NEO thực sự nhận được vào database. Tải lại dashboard và kiểm tra số **Market snapshots NEO** ở trang **Dữ liệu thực** có tăng, sau đó thử lại trang **Ước tính Pre-trade**.

Nếu báo chưa có snapshot, hãy kiểm tra mã cổ phiếu, trạng thái đăng nhập/kết nối và đảm bảo luồng đã nhận được `stockInfo` cho mã đó. Không dùng `neo record` thay cho `neo live`: `record` chỉ lưu JSONL, chưa ghi database cho đến khi chạy `.\run neo replay --file neo_raw.jsonl`. Ngoài giờ, NEO có thể không phát quote; khả năng có dữ liệu sau giờ chưa được xác minh. CSV chỉ có giá đóng cửa không có bid/ask nên không đủ để tính spread.

## Phân tích một lệnh thực từ NEO

Trang **Dữ liệu thực** ghi nhận lệnh bạn muốn phân tích. Việc nhập lệnh ở đây **chỉ tạo thông tin theo dõi**, không gửi lệnh lên NEO hay công ty chứng khoán. Để có kết quả TCA thực, cần thu thập dữ liệu NEO, liên kết lệnh và có fills cùng giá benchmark.

### Bước 1: Cấu hình tài khoản NEO

Mở file `.env` ở thư mục gốc dự án và điền thông tin đăng nhập NEO:

```text
NEO_USERNAME=<số_lưu_ký>
NEO_PASSWORD=<mật_khẩu>
```

Thay phần trong dấu `< >` bằng thông tin của bạn và không gõ dấu `< >`. Không gửi file `.env` cho người khác, không đưa file này lên Git. Chỉ cần làm bước này nếu dùng dữ liệu NEO thật.

Kiểm tra đăng nhập:

```powershell
.\run neo check-login
```

### Bước 2: Tạo lệnh theo dõi trên dashboard

1. Mở trang **Dữ liệu thực**.
2. Nhập mã cổ phiếu, chiều mua/bán, khối lượng, giá tại thời điểm quyết định và thời gian kết thúc đánh giá.
3. Nhấn **Lưu lệnh cần phân tích** và ghi lại mã `PO-...` hiện trên trang.

`PO-...` là mã parent order nội bộ do EXECUTRACE tạo. Đây **không phải** mã lệnh NEO. Nếu chỉ muốn ước tính trước giao dịch mà không tạo bất kỳ mã lệnh nào, dùng trang **Ước tính Pre-trade** ở trên. Form này dành cho trường hợp muốn tạo lệnh theo dõi trong EXECUTRACE:

- Nếu database đã có snapshot bid/ask NEO cho mã cổ phiếu, dashboard hiển thị spread, chi phí tham khảo và đề xuất chia lệnh.
- Nếu chưa có snapshot, dashboard không ước tính giả; cần chạy thu thập NEO hoặc cung cấp quote hợp lệ.
- TCA đầy đủ sau khớp vẫn cần fills, arrival/evaluation benchmark và dữ liệu thị trường phù hợp.

### Bước 3: Bắt đầu thu thập dữ liệu và đặt lệnh trên NEO

Trong giờ giao dịch, mở một cửa sổ PowerShell tại thư mục dự án và chạy:

```powershell
.\run neo live --symbols MWG
```

Đổi `MWG` thành mã cổ phiếu bạn muốn theo dõi. Để cửa sổ này chạy trong lúc đặt lệnh trên app NEO; dữ liệu sẽ được ghi vào database. Nếu muốn đồng thời lưu bản ghi thô thành JSONL, có thể thêm tùy chọn `--out neo_raw.jsonl`.

Sau đó, đặt lệnh bằng app NEO như bình thường. Mã `orderId` được NEO cấp cho lệnh sẽ có trong chi tiết/lịch sử lệnh trên NEO; khi dùng tùy chọn `--out`, có thể tìm trường `"orderId"` trong file `neo_raw.jsonl`.

### Bước 4: Liên kết mã lệnh NEO với mã PO

Mở **cửa sổ PowerShell thứ hai** tại thư mục dự án. Dùng mã `orderId` của NEO và mã `PO-...` đã ghi lại:

```powershell
.\run neo link --neo-order-id <orderId-trên-NEO> --parent-id <PO-id-trên-dashboard>
```

Thay các phần trong dấu `< >` bằng mã thật, không gõ dấu `< >`. Ví dụ, `--neo-order-id` là mã do NEO cấp; `--parent-id` là mã do dashboard cấp. Nếu chia một parent order thành nhiều lệnh gửi trên NEO, cần liên kết từng `orderId` với cùng `PO-...`.

### Bước 5: Hoàn tất và xem kết quả

Để có giá đánh giá, hãy để luồng `live` chạy đủ đến thời gian kết thúc đánh giá đã khai báo. Sau thời điểm đó, chạy trong cửa sổ PowerShell thứ hai:

```powershell
.\run neo finalize --parent-id <PO-id-trên-dashboard>
```

Lệnh này chụp các benchmark có thể lấy từ dữ liệu đã thu thập và tính lại TCA. Cuối cùng, tải lại trang **Dữ liệu thực** để xem kết quả. Nếu thiếu fills, snapshots hoặc benchmark phù hợp, TCA vẫn có thể chưa tính được.

## Xem dữ liệu ngoài giờ giao dịch

`.\run neo live --symbols MWG` giữ kết nối và ghi mọi `stockInfo` NEO thực sự gửi. Hiện chưa xác minh được NEO có tiếp tục phát `stockInfo` sau khi sàn đóng cửa; ứng dụng không tạo giá thay thế nếu luồng dừng. Mapping NEO hiện không có exchange timestamp, nên các observation này mang quality `receive_time_only`; chúng không được coi bid/ask là quote hậu giao dịch đã xác thực.

Để bổ sung giá lịch sử cùng ngày, trong dashboard **Dữ liệu thực → Nạp dữ liệu lịch sử từ provider** tải CSV do nguồn dữ liệu bạn có quyền sử dụng cung cấp. CSV tối thiểu cần `symbol,timestamp,close` (có thể dùng `Date,Close` cho daily close); tùy chọn `open,high,low,volume,bid,ask,market_session`. Chọn đúng nguồn và trạng thái theo công bố của provider; mặc định là `unknown`. Daily close được lưu như last price, **không** suy ra bid/ask hoặc spread từ close.

SDK NEO cục bộ có endpoint intraday cho chỉ số thị trường, nhưng chưa thấy endpoint lịch sử OHLCV cho từng cổ phiếu. Vì vậy, dữ liệu lịch sử cổ phiếu phải được cung cấp bởi provider/CSV riêng cho đến khi NEO xác nhận API đó.

Với parent order có fill, mục **Post-trade Monitoring** có thể lưu quan sát 5/15/30/60 phút, cuối phiên, giá đóng cửa và T+1 khi dữ liệu tương ứng đã tồn tại. Chọn **Cập nhật quan sát theo horizon** sau khi nạp hoặc thu thập dữ liệu. Các benchmark này tách khỏi `evaluation_price` và TCA gốc. Hệ thống chỉ tính horizon ngắn khi có quan sát trong 5 phút sau mốc; cuối phiên cần source đánh dấu `regular`/`auction`; T+1 yêu cầu daily close vào ngày làm việc kế tiếp. Lịch ngày nghỉ và giờ phiên chưa được cấu hình tự động, nên mốc không xác nhận được sẽ hiện thiếu/không xác định.

Nếu muốn lưu dữ liệu NEO ra file để nạp vào database sau:

```powershell
.\run neo record --symbols MWG --out neo_raw.jsonl
```

`record` chỉ lưu file JSONL, chưa ghi dữ liệu vào database. Nạp file đã lưu bằng:

```powershell
.\run neo replay --file neo_raw.jsonl
```

Sau khi nạp, vẫn cần liên kết `orderId` với `PO-...` và chạy `finalize` để tính TCA.

## Dữ liệu và lệnh hữu ích

- Database mặc định: `data\executrace.db`. Database được giữ lại sau khi đóng dashboard.
- Báo cáo kiểm tra: thư mục `reports\`.
- Xem nội dung database và trạng thái báo cáo:

```powershell
.\run status
```

- Chạy kiểm tra dữ liệu và công thức, tạo báo cáo:

```powershell
.\run validate
```

- Chạy mô phỏng từ PowerShell thay vì dashboard:

```powershell
.\run simulate --n 100 --seed 42
```

- Chạy bộ kiểm thử của dự án:

```powershell
.\run test
```

Nếu cổng mặc định đang được sử dụng, mở dashboard ở cổng khác:

```powershell
.\run dashboard --port 8502
```

## Nếu chưa thấy kết quả hoặc gặp lỗi

| Hiện tượng | Nguyên nhân thường gặp và cách xử lý |
|---|---|
| Dashboard báo chưa có lệnh hoặc chưa có kết quả | Với mô phỏng, chạy mô phỏng trước. Với dữ liệu thực, nhập `PO-...`, thu thập dữ liệu NEO, liên kết fills và chạy `finalize`. |
| Đã nhập lệnh thực nhưng chưa có TCA | Đây là hành vi bình thường nếu chưa có fills NEO được liên kết hoặc thiếu benchmark. Nhập lệnh không tự gửi lệnh và không tự tạo dữ liệu giao dịch. |
| Không có dữ liệu NEO | Kiểm tra đăng nhập, mã cổ phiếu và thời điểm chạy `live`. Muốn phân tích ngoài giờ thì cần dữ liệu đã thu thập và lưu trước đó. |
| Đăng nhập NEO thất bại | Kiểm tra `NEO_USERNAME` và `NEO_PASSWORD` trong `.env`. Không chia sẻ thông tin đăng nhập để nhờ người khác kiểm tra. |
| PowerShell báo không nhận ra `.\run` | Đảm bảo PowerShell đang ở thư mục dự án và đã chạy `.\setup.bat`. |
| TCA báo thiếu benchmark hoặc giá | Kiểm tra luồng NEO có chạy qua các mốc thời gian cần phân tích hay không. Ứng dụng không tự thay thế dữ liệu còn thiếu. |

## Thư mục chính

| Thư mục | Nội dung |
|---|---|
| `executrace\dashboard` | Giao diện mô phỏng và phân tích dữ liệu thực |
| `executrace\analytics` | Tính TCA |
| `executrace\simulation` | Tạo dữ liệu mô phỏng |
| `executrace\neo` | Kết nối, thu thập và nạp dữ liệu NEO |
| `executrace\validation` | Kiểm tra công thức, kết quả và chất lượng dữ liệu |
| `tests` | Kiểm thử tự động |
| `data` | Database của ứng dụng |
| `reports` | Báo cáo được tạo |
