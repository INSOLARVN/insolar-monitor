// MỚI (30/11/2026): bộ chuyển đổi pin INSOLAR BMS (ESP32 chạy firmware Battery-Emulator bản INSOLAR,
// đọc BMS zin của pin xe VinFast… rồi giả làm pin Pylontech HV cho biến tần).
// Thiết bị tự gửi lên /gw/push mỗi 10 giây đúng gói JSON của trang /insolar.json trên mạch:
//   soc, rsoc, soh (0,01 %), v (0,1 V), a (0,1 A, + = SẠC), p (W, + = SẠC), chg/dis (W cho phép),
//   cmin/cmax (mV), tmin/tmax (0,1 °C), cap/rem/in/out (Wh), ins (kΩ, -1 = không có), bms (0 = mất BMS, 1 chờ, 2 đang chạy, 3 lỗi),
//   st (0 bình thường, 1 cảnh báo, 2 lỗi, 3 đang cập nhật), vmax/vmin (0,1 V), lfp, bat, inv, hw, fw, cloud, cells[] (mV).
// Chỉ chép số thiết bị gửi (không suy đoán). Đổi dấu sang quy ước app: pin + = XẢ.
import { emptyDetail } from "./canonical.js";

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const BMS_STATE = ["Mất kết nối BMS", "Chờ", "Đang chạy (HV đóng)", "Lỗi BMS"];
const EMU_STATE = ["Bình thường", "Cảnh báo", "Lỗi", "Đang cập nhật"];

export function detailFromInsolarBms(j, gw = {}) {
  const d = emptyDetail();
  const v = num(j.v) === null ? null : j.v / 10;
  const aChg = num(j.a) === null ? null : j.a / 10; // + = sạc (theo thiết bị)
  const b = d.battery;
  b.soc = num(j.soc) === null ? null : j.soc / 100;
  b.soh = j.sohok && num(j.soh) !== null ? j.soh / 100 : null;
  b.voltage = v;
  b.current = aChg === null ? null : -aChg || 0;
  b.power = num(j.p) === null ? null : -j.p || 0;
  b.temp = num(j.tmax) === null ? null : j.tmax / 10;
  b.capacity_kwh = num(j.cap) ? j.cap / 1000 : null;
  // Thiết bị gửi giới hạn theo W (không phải A) → hiện ở dòng "Công suất sạc / xả cho phép", không tự quy ra A.
  b.status = BMS_STATE[j.bms] ?? null;

  const cells = Array.isArray(j.cells) ? j.cells.map((x) => (num(x) && x > 500 ? x / 1000 : null)) : [];
  const hasCells = cells.filter((x) => x !== null).length > cells.length * 0.8 && cells.length > 0;
  const bms = {
    type: "INSOLAR BMS" + (j.bat ? " · " + j.bat : ""),
    current_charge_positive: true,
    voltage: v,
    current: aChg,
    soc: b.soc,
    temp_max: num(j.tmax) === null ? undefined : j.tmax / 10,
    temp_min: num(j.tmin) === null ? undefined : j.tmin / 10,
    state: EMU_STATE[j.st] ?? undefined,
    protections: j.bms === 0 ? ["Mất kết nối BMS"] : j.bms === 3 ? ["BMS báo lỗi"] : [],
    alarms: j.st === 1 ? ["Thiết bị có cảnh báo (xem trang Sự kiện trên mạch)"] : j.st === 2 ? ["Thiết bị báo lỗi (xem trang Sự kiện trên mạch)"] : [],
    settings: [
      ["Biến tần đang giả lập", j.inv, ""],
      ["Dải áp pack cho phép", num(j.vmin) && num(j.vmax) ? `${j.vmin / 10} – ${j.vmax / 10}` : null, "V"],
      ["Công suất sạc / xả cho phép", num(j.chg) !== null ? `${(j.chg / 1000).toFixed(1)} / ${(j.dis / 1000).toFixed(1)}` : null, "kW"],
      ["Đã nạp / đã xả từ khi bật mạch", num(j.in) !== null ? `${(j.in / 1000).toFixed(1)} / ${(j.out / 1000).toFixed(1)}` : null, "kWh"],
      ["Còn lại", num(j.rem) !== null && num(j.cap) ? `${(j.rem / 1000).toFixed(1)} / ${(j.cap / 1000).toFixed(1)}` : null, "kWh"],
      ["Cách điện", num(j.ins) !== null && j.ins >= 0 ? j.ins : null, "kΩ"],
      ["Loại cell", j.lfp ? "LFP" : "NMC/NCA", ""],
      ["Mạch / phần mềm", [j.hw, j.fw].filter(Boolean).join(" · ") || null, ""],
    ].filter((r) => r[1] !== null && r[1] !== undefined && r[1] !== "").map(([name, value, uom]) => ({ name, value, uom })),
  };
  if (hasCells) {
    bms.cells = cells;
    const ok = cells.filter((x) => x !== null);
    bms.cell_v_max = Math.max(...ok);
    bms.cell_v_min = Math.min(...ok);
    bms.cell_v_avg = +(ok.reduce((s, x) => s + x, 0) / ok.length).toFixed(3);
    bms.cell_max_index = cells.indexOf(bms.cell_v_max) + 1;
    bms.cell_min_index = cells.indexOf(bms.cell_v_min) + 1;
  } else if (num(j.cmin) && num(j.cmax)) {
    // Chưa đọc được từng cell: chỉ có cell thấp/cao nhất BMS báo
    bms.cell_v_max = j.cmax / 1000;
    bms.cell_v_min = j.cmin / 1000;
  }
  if (num(bms.cell_v_max) && num(bms.cell_v_min)) bms.cell_delta_mv = Math.round((bms.cell_v_max - bms.cell_v_min) * 1000);
  d.bms = bms;

  d.device = {
    profile: "insolar_bms",
    profile_label: "Bộ chuyển đổi pin INSOLAR BMS",
    manufacturer: "INSOLAR",
    type: j.bat || null,
    firmware: j.fw || null,
    state: EMU_STATE[j.st] ?? null,
    fault: j.st === 2 ? "Thiết bị báo lỗi" : null,
  };
  d.source = "gateway";
  d.gateway = { id: gw.id || null, fw: j.fw || null, rssi: null, transport: "insolar_bms" };
  d.settings = [];
  d.settings_enabled = false;
  d.updated = new Date().toISOString();
  return d;
}
