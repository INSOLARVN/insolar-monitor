# Pin VinFast (BMS zin) → biến tần hybrid HV — INSOLAR

Bản này là Battery-Emulator (mã nguồn mở, GPL-3.0) có thêm driver cho pin xe VinFast chạy BMS zin.
Biến tần nhìn thấy pin như một pin lưu trữ HV bình thường. Chọn giao thức biến tần có sẵn của Battery-Emulator, ví dụ **Pylontech HV**, giống cách bản "TechboxCorp" đang làm.

> **Trạng thái:** firmware đã build và đã chạy kiểm thử tự động (744 bài test, gồm 12 bài cho VinFast) trên log CAN giả lập.
> **CHƯA thử với pin thật.** Lần cắm đầu tiên phải làm theo mục 6, có người theo dõi, chưa nối HV ra biến tần.

---

## 1. Đã làm được gì

| Chức năng | Cách làm |
|---|---|
| Đọc BMS: áp, dòng, SOC/SOH/SOE, cell min/max, nhiệt độ, dòng và công suất cho phép sạc/xả, cách điện, trạng thái relay, cờ lỗi | Giải mã khung CAN bus pin (500 kbit/s) theo ma trận CAN BEV của VinFast được công khai trên GitHub. Bản "TechboxCorp" hiển thị đúng các thông số này. |
| Tự đóng contactor | Thiết bị đóng vai VCU và gateway, gửi các khung 0x199 (xin bật HV), 0x219 (cho phép sạc), 0x085 (không va chạm), 0x217 và 0x502 (giữ BMS thức) |
| Checksum byte 0 (không công khai) | **Tự học** từ khung BMS gửi ra (thử 10 thuật toán phổ biến). Nếu không khớp, công cụ Python dò mọi CRC8 rồi nhập tham số vào phần Cài đặt |
| Nhận đủ các đời VF | Tự đo **số cell nối tiếp** (áp pack ÷ áp cell trung bình) và **hóa học** (LFP hay NMC). Dung lượng kWh lấy từ chính BMS |
| Điện áp từng cell | Đọc qua UDS (0x693 → 0x613). Có chế độ **quét DID** để tìm, vì VinFast không công bố DID |
| An toàn | Khi BMS chưa báo HV ON thì công suất cho phép bằng 0. BMS báo lỗi mức ≥3 thì gỡ yêu cầu HV. Khi có thermal runaway, cầu chì đứt, rò cách điện, HVIL hở hoặc relay dính thì phát sự kiện lỗi |
| Trang web | Trang pin hiện bảng trạng thái BMS VinFast, cờ lỗi 0x225/0x455, kết quả quét DID |

## 2. Phần cứng

- Mạch chạy Battery-Emulator có **2 cổng CAN**: một cổng cho pin, một cổng cho biến tần. Có hai loại mạch có file firmware dựng sẵn:
  - **LilyGo T-2CAN** (ESP32-S3): file `firmware/lilygo_2CAN_330/` (khuyên dùng)
  - **LilyGo T-CAN485** (+ module MCP2515 cho CAN thứ hai): file `firmware/lilygo_330/`
- Nguồn 12 V ổn định (acquy hoặc nguồn tổ ong 12 V có acquy đệm) cấp cho BMS và mạch.
- Biến tần hybrid **HV**. Kiểm tra dải điện áp pin của biến tần phải bao trùm dải của pack, ví dụ VF3 122S LFP là khoảng 340–445 V.
- Cầu chì DC, CB DC và cáp HV đúng tiết diện.

## 3. Đấu nối giắc hạ áp của pack

Cần tìm trên giắc LV của pack (sơ đồ đi dây xe hoặc đo thực tế) các chân sau:

1. **KL30 +12 V** và **GND**.
2. **KL15 / wake (IGN)**: cấp 12 V để đánh thức BMS. Trên trang web, dòng "IGN" phải hiện ON.
3. **CAN-H / CAN-L của bus pin**, nối vào cổng CAN "Battery" của mạch. Không dùng bus OBD hay PT.
4. **HVIL**: vòng khóa liên động HV phải được nối kín. Nếu dòng "HVIL" trên trang web khác 0 thì vòng đang hở.

Tôi không có sơ đồ chân giắc của từng đời VF, nên phần này anh phải tự tìm hoặc đo. **Tuyệt đối không mở vỏ pack.**

**Tiếp địa:** nối vỏ kim loại pack và vỏ biến tần xuống cọc tiếp địa chung. **Không** nối cực DC+ hoặc DC− của pin xuống đất (hệ pin thả nổi, nối đất là BMS báo lỗi cách điện). Mạch ESP32 chỉ cần chung GND với nguồn 12 V.

## 4. Nạp firmware

**Lần đầu (qua cáp USB, máy tính Windows):**
1. Vào INSOLAR Monitor › **Gateway** › bấm **Tải phần mềm nạp firmware (Windows)**, giải nén cả thư mục.
2. Cắm mạch vào máy tính bằng cáp USB có dây dữ liệu.
3. Mở **INSOLAR-NapFirmware.exe**, chọn cổng COM và loại mạch, bấm **Nạp firmware**.
   Windows báo "Windows protected your PC" thì bấm *More info* › *Run anyway*.
   Không thấy cổng COM: cài driver CH340/CH9102, hoặc giữ nút BOOT trên mạch khi cắm cáp.

**Cập nhật về sau (qua Wi-Fi):** tải **firmware (cập nhật qua Wi-Fi)** trên Monitor, mở trang của mạch › **Cập nhật** › chọn `firmware.bin` đúng loại mạch.

## 5. Cài đặt trên web (Wi-Fi "battery-emulator-xxxx", mật khẩu 123456789, mở 192.168.4.1)

1. **Battery:** chọn `VinFast (VF3/5/6/7/8/9/e34) original BMS`.
2. **Inverter protocol:** chọn giao thức hợp với biến tần (Pylontech HV, BYD HVS…). Xem bảng tương thích trong wiki Battery-Emulator.
3. Phần VinFast:
   - *BMS current positive = discharge*: để mặc định (tick).
   - *Act as VCU*: tick. Bỏ tick chỉ khi cắm nghe lén cạnh xe thật.
   - *Frame checksum*: để **Learn from BMS (auto)**.
   - *Battery chemistry*: để Autodetect, hoặc chọn LFP/NMC nếu đã biết chắc. Chọn tay thì luôn được ưu tiên.

## 6. Lần chạy đầu (chưa nối HV ra biến tần)

Mở trang **Battery** trên web và kiểm tra theo thứ tự:

1. **Checksum** phải hiện "da hoc". Nếu cứ "dang hoc" mãi thì xem mục 8.
2. **Tu nhan dien** phải hiện đúng số cell (VF3 = 122) và đúng hóa học.
3. **Trang thai he thong** phải là 1 ("san sang dong HV"). **Muc loi** phải là 0.
4. **Co loi BMS (0x225)** phải trống. Ý nghĩa ba cờ quan trọng nhất:
   - `ERR: HV state request from VCU (0x199)`: BMS không chấp nhận khung 0x199, thường do sai checksum.
   - `ERR: charge allowed from VCU (0x219)`: tương tự, với khung 0x219.
   - `ERR: crash state from ACM (0x085)`: tương tự, với khung 0x085.
5. Bấm **Close contactors**. **Relay** phải chuyển sang "precharge" rồi "+ dong, - dong", và **HV** chuyển sang "HV ON".
6. Chỉ khi mọi bước trên đều ổn mới nối HV ra biến tần.

## 7. Lấy điện áp từng cell

1. Trong phần Cài đặt, tick **Scan BMS for DIDs at boot**, lưu, rồi khởi động lại.
2. Để chạy từ 20 phút đến 3 giờ. Trên trang Battery, các DID nào được đánh dấu "CO" ở cột "Giong dien ap cell?" sẽ được dùng ngay.
3. Ghi các DID đó vào ô **Cell voltage DIDs**, ví dụ `D101,D102`, rồi bỏ tick quét và lưu lại.

## 7b. Xem pin trên INSOLAR Monitor

1. Trên Monitor: **Gateway** › **+** › Dòng thiết bị: **"Bộ chuyển đổi pin INSOLAR BMS (pin xe VinFast…)"** › đặt tên › **Tạo gateway**.
   Monitor hiện 3 dòng: **Máy chủ**, **Gateway ID**, **Khóa** (khoá chỉ hiện một lần, chép lại ngay).
2. Cho mạch vào Wi-Fi có internet: trang của mạch › **Cài đặt** › *Network config* › nhập tên và mật khẩu Wi-Fi.
3. Trang của mạch › **Cài đặt** › *Integration settings*: bật **INSOLAR Monitor**, nhập Máy chủ, Gateway ID, Khóa › lưu › khởi động lại mạch.
4. Trên bảng tổng quan của mạch, góc trên hiện **"Đã gửi lên INSOLAR Monitor"** là xong. Báo "lỗi 401" là sai ID/khoá; "không kết nối được" là Wi-Fi chưa có internet.
5. Trên Monitor, trạm mới hiện SOC, SOH, điện áp, công suất sạc/xả, từng cell, trạng thái BMS; cập nhật 10 giây/lần.

## 8. Khi có vấn đề: ghi log CAN và dùng công cụ

Bật CAN logger của Battery-Emulator (ghi ra USB hoặc thẻ SD), cho chạy khoảng 30 giây, rồi dùng công cụ:

```
python3 vinfast_can_tool.py summary   log.txt   # ID nào có, chu kỳ, có phải VinFast không
python3 vinfast_can_tool.py checksum  log.txt   # tìm thuật toán checksum, in ra giá trị cài đặt
python3 vinfast_can_tool.py decode    log.txt --csv bms.csv
python3 vinfast_can_tool.py uds       log.txt   # DID nào trả lời, DID nào là điện áp cell
python3 vinfast_can_tool.py correlate log.txt --target 176:23:16   # tìm tín hiệu nếu pack dùng ma trận khác
python3 vinfast_can_tool.py selftest
```

Nếu `checksum` in ra "CRC8 tu dat", đặt *Frame checksum* = `CRC8 tu dat` và nhập giá trị hex nó in ra vào ô *Custom CRC8 parameters*.

Gửi tôi file log là tôi đọc và chỉnh driver được.

## 9. Giới hạn đã biết

- Ma trận CAN được lấy từ VF8/VF9. Đời VF3 khớp theo ảnh màn hình của TechboxCorp, nhưng chưa được kiểm chứng bằng log thật.
- Chưa rõ BMS có cần thêm khung nào khác để đóng HV hay không, ví dụ trạng thái khóa điện BCM 0x112. Các cờ lỗi trên trang web sẽ cho biết.
- Mỗi lần chỉ hỗ trợ 1 pack, chưa ghép song song 2–3 pack.
- Nếu BMS chỉ cho đọc DID điện áp cell trong phiên mở rộng (extended session) thì phải bổ sung thêm code.

## 10. File thay đổi so với Battery-Emulator gốc (commit 11c2e7c)

- Mới: `Software/src/battery/VINFAST-BATTERY.{h,cpp}`, `VINFAST-CAN-UTILS.h`, `test/battery/VinFastBatteryTest.cpp`, `tools/vinfast/*`
- Sửa: `Battery.h`, `BATTERIES.cpp`, `comm_nvm.cpp`, `settings_html.cpp`, `webserver.cpp`, `test/CMakeLists.txt`
- Bản vá: `insolar-bms.patch` (xem README.md cùng thư mục)
