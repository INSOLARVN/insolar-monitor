# Firmware bộ chuyển đổi pin INSOLAR BMS (lưu mã nguồn)

Firmware chạy trên mạch ESP32 (LilyGo T-2CAN / T-CAN485), đặt giữa pin xe VinFast (BMS zin) và biến tần HV.
Dựa trên Battery-Emulator (GPL-3.0), bản gốc commit `11c2e7c`.

- `insolar-bms.patch` — toàn bộ thay đổi của INSOLAR. Dựng lại mã nguồn:
  ```
  git clone https://github.com/dalathegreat/Battery-Emulator && cd Battery-Emulator
  git checkout 11c2e7c && git am ../insolar-bms.patch
  pip install platformio && pio run -e lilygo_2CAN_330
  ```
- `README_VI.md` — hướng dẫn lắp và chạy lần đầu.
- `vinfast_can_tool.py` — công cụ phân tích log CAN (checksum, giải mã, DID cell).
- `flasher-windows.c` — mã nguồn INSOLAR-NapFirmware.exe (build: x86_64-w64-mingw32-gcc).
- File tải về đã build sẵn: `public/download/` (trang Gateway của Monitor có nút tải).
