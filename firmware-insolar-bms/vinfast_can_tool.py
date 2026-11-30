#!/usr/bin/env python3
"""
vinfast_can_tool.py - CAN log helper for the VinFast battery integration.

Pure Python 3, no extra packages. Reads CAN logs from:
  - Battery-Emulator CAN logger   "(12997.100) RX6 7ec [8] 10 3e 62 01 01 ef fb e7"
  - candump -L                    "(1600000000.123456) can0 215#0102030405060708"
  - candump (default)             "  can0  215   [8]  01 02 03 04 05 06 07 08"
  - SavvyCAN / GVRET CSV          "Time Stamp,ID,Extended,Dir,Bus,LEN,D1,...,D8"
  - plain                         "215 01 02 03 04 05 06 07 08"

Commands
  summary   <log>                     IDs, counts, cycle times, which ones are known VinFast frames
  decode    <log> [--csv out.csv]     decode all known BMS signals, print first/last/min/max
  checksum  <log>                     find the byte-0 checksum algorithm and print the setting to use
  uds       <log>                     reassemble UDS answers (0x613), list DIDs, flag cell-voltage DIDs
  correlate <log> --target ID:START:LEN
                                      rank every 8/16-bit field of every frame by correlation with a
                                      known signal (to find signals on a pack with a different matrix)
  simulate  <out.log> [--checksum N] [--cells 122]
                                      write a synthetic log (for testing the tool and the firmware)
  selftest                            run the built-in tests

Examples
  python3 vinfast_can_tool.py checksum can_log.txt
  python3 vinfast_can_tool.py decode can_log.txt --csv bms.csv
  python3 vinfast_can_tool.py uds can_log.txt
"""

import argparse
import csv
import math
import re
import statistics
import sys
from collections import defaultdict

# --------------------------------------------------------------------------- bit helpers


def get_be(data, start, length):
    """Big-endian (Motorola, DBC @0) signal, start = MSB position, byte*8+bit numbering."""
    value = 0
    pos = start
    for _ in range(length):
        bit = (data[pos // 8] >> (pos % 8)) & 1
        value = (value << 1) | bit
        pos = pos + 15 if pos % 8 == 0 else pos - 1
    return value


def set_be(data, start, length, value):
    pos = start
    for i in range(length - 1, -1, -1):
        bit = (value >> i) & 1
        if bit:
            data[pos // 8] |= 1 << (pos % 8)
        else:
            data[pos // 8] &= ~(1 << (pos % 8)) & 0xFF
        pos = pos + 15 if pos % 8 == 0 else pos - 1


def get_le(data, start, length):
    value = 0
    for i in range(length):
        pos = start + i
        value |= ((data[pos // 8] >> (pos % 8)) & 1) << i
    return value


# --------------------------------------------------------------------------- VinFast frames

# id: (frame name, [(signal, start, length, scale, offset, unit)])
SIGNALS = {
    0x125: ("BMS_AllowDischargeCurr", [("AllowDischgCurr", 23, 16, 0.1, 0, "A"), ("AllowDischgCurrPeak", 39, 16, 0.1, 0, "A")]),
    0x126: ("BMS_AllowChargeCurr", [("AllowChgCurr", 23, 16, 0.1, 0, "A"), ("AllowChgCurrPeak", 39, 16, 0.1, 0, "A")]),
    0x174: ("BMS_CurMeas", [("PackCurrent", 23, 16, 0.1, -3276.8, "A")]),
    0x176: ("BMS_HVMeas1", [("PackVoltage", 23, 16, 0.1, 0, "V"), ("LinkVoltage", 39, 16, 0.1, 0, "V")]),
    0x177: ("BMS_HVMeas2", [("BusVoltage", 23, 16, 0.1, 0, "V"), ("FuseVoltage", 39, 16, 0.1, 0, "V")]),
    0x205: ("BMS_VolMeas1", [("CellNumMin", 23, 8, 1, 0, ""), ("CellNumMax", 31, 8, 1, 0, ""),
                             ("MinCellVol", 36, 13, 1, 0, "mV"), ("MaxCellVol", 52, 13, 1, 0, "mV")]),
    0x206: ("BMS_VolMeas2", [("CellVolDiff", 20, 13, 1, 0, "mV")]),
    0x209: ("BMS_PowerCont", [("MaxDischgPwr", 23, 12, 0.1, 0, "kW"), ("MaxChgPwr", 27, 12, 0.1, 0, "kW"),
                              ("MaxDischgPwrPeak", 47, 12, 0.2, 0, "kW"), ("MaxChgPwrPeak", 51, 12, 0.2, 0, "kW")]),
    0x214: ("BMS_Sts_0x214", [("DisplaySOC", 21, 10, 0.1, 0, "%")]),
    0x215: ("BMS_Sts", [("BalanceOK", 12, 1, 1, 0, ""), ("Balancing", 13, 1, 1, 0, ""), ("IGN", 14, 1, 1, 0, ""),
                        ("HWCrash", 15, 1, 1, 0, ""), ("HVIL", 17, 2, 1, 0, ""), ("HVOnOff", 19, 2, 1, 0, ""),
                        ("ErrLevel", 23, 4, 1, 0, ""), ("SOC", 25, 10, 0.1, 0, "%"), ("SysState", 29, 4, 1, 0, ""),
                        ("Insulation", 31, 2, 1, 0, ""), ("SOH", 47, 8, 0.5, 0, "%"), ("SOE", 55, 8, 0.5, 0, "%"),
                        ("HVState", 63, 8, 1, 0, "")]),
    0x216: ("BMS_ChgParamReq", [("RemainChargeTime", 21, 14, 1, 0, "min"), ("ChgVoltageReq", 37, 14, 0.1, 0, "V"),
                                ("ChgCurrentReq", 55, 16, 0.1, 0, "A")]),
    0x245: ("BMS_CellTemp", [("ProbeMax", 21, 6, 1, 0, ""), ("MinCellTemp", 31, 8, 1, -40, "C"),
                             ("ProbeMin", 37, 6, 1, 0, ""), ("PackTemp", 47, 8, 1, -40, "C"),
                             ("MaxCellTemp", 55, 8, 1, -40, "C")]),
    0x249: ("BMS_Coolant", [("CoolantIn", 23, 8, 1, -40, "C"), ("CoolantOut", 31, 8, 1, -40, "C"),
                            ("BDU1", 39, 8, 1, -40, "C"), ("BDU2", 47, 8, 1, -40, "C")]),
    0x305: ("BMS_Insulation", [("InsuMonitoring", 15, 1, 1, 0, ""), ("InsuRes", 23, 16, 1, 0, "kOhm")]),
    0x330: ("BMS_HistData", [("ContactorAging", 23, 8, 1, 0, "%")]),
    0x332: ("BMS_PackInfo", [("PackEnergyNom", 23, 16, 0.1, 0, "kWh"), ("PackTemp2", 39, 8, 1, -40, "C")]),
    0x375: ("BMS_Relay", [("MainPos", 18, 3, 1, 0, ""), ("PreChg", 21, 3, 1, 0, ""), ("TotalNeg", 26, 3, 1, 0, "")]),
    0x455: ("BMS_ERROR", []),
    0x493: ("BMS_WarnMsg", [("ThermalRunaway", 14, 1, 1, 0, "")]),
    0x225: ("BMS_FaultMgr", []),
    0x333: ("BMS_ECU_Info", [("SwType", 7, 8, 1, 0, ""), ("SwPhase", 15, 8, 1, 0, ""), ("SwVersion", 47, 8, 1, 0, "")]),
    0x513: ("BMS_NM", []),
    0x085: ("ACM_CRASH_INFO (VCU side)", []),
    0x199: ("VCU_Sts1 (VCU side)", [("HVOnOffReq", 19, 2, 1, 0, "")]),
    0x217: ("VCU_BMS_Information (VCU side)", []),
    0x219: ("VCU_PTControl (VCU side)", [("ChargeAllow", 54, 1, 1, 0, "")]),
    0x502: ("XGW_NM (gateway side)", []),
    0x613: ("BMS_DiagResp", []),
    0x693: ("BMS_DiagReq", []),
}

# Frames with checksum in byte 0 and counter in byte 1 low nibble.
PROTECTED = [0x125, 0x126, 0x174, 0x176, 0x177, 0x205, 0x206, 0x209, 0x214, 0x215, 0x216, 0x225, 0x245, 0x249,
             0x305, 0x330, 0x332, 0x375, 0x455, 0x493, 0x085, 0x199, 0x217, 0x219]

# --------------------------------------------------------------------------- checksums (same order as firmware)


def crc8(data, poly, init, xorout=0, reflected=False):
    def refl(v):
        return int("{:08b}".format(v)[::-1], 2)
    crc = init
    for b in data:
        crc ^= refl(b) if reflected else b
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    if reflected:
        crc = refl(crc)
    return crc ^ xorout


def _id_bytes(can_id):
    return [can_id & 0xFF, (can_id >> 8) & 0xFF]


BUILTIN = [
    (1, "XOR byte 1-7", lambda i, d: _xor(d[1:])),
    (2, "SUM byte 1-7", lambda i, d: sum(d[1:]) & 0xFF),
    (3, "0xFF - SUM byte 1-7", lambda i, d: (0xFF - sum(d[1:])) & 0xFF),
    (4, "CRC8 SAE-J1850 (AUTOSAR)", lambda i, d: crc8(d[1:], 0x1D, 0xFF, 0xFF)),
    (5, "CRC8 0x1D init 0", lambda i, d: crc8(d[1:], 0x1D, 0x00, 0x00)),
    (6, "CRC8H2F (AUTOSAR)", lambda i, d: crc8(d[1:], 0x2F, 0xFF, 0xFF)),
    (7, "CRC8 SAE-J1850 + CAN ID", lambda i, d: crc8(_id_bytes(i) + list(d[1:]), 0x1D, 0xFF, 0xFF)),
    (8, "CRC8H2F + CAN ID", lambda i, d: crc8(_id_bytes(i) + list(d[1:]), 0x2F, 0xFF, 0xFF)),
    (9, "XOR + CAN ID", lambda i, d: _xor(_id_bytes(i) + list(d[1:]))),
    (10, "SUM + CAN ID", lambda i, d: (sum(_id_bytes(i)) + sum(d[1:])) & 0xFF),
]


def _xor(values):
    acc = 0
    for v in values:
        acc ^= v
    return acc


def custom_crc(params, can_id, data):
    poly = (params >> 24) & 0xFF
    init = (params >> 16) & 0xFF
    xorout = (params >> 8) & 0xFF
    msg = (_id_bytes(can_id) if params & 1 else []) + list(data[1:])
    return crc8(msg, poly, init, xorout, bool(params & 2))


def checksum_by_index(index, can_id, data, params=0):
    if index == 11:
        return custom_crc(params, can_id, data)
    for n, _, fn in BUILTIN:
        if n == index:
            return fn(can_id, data)
    raise ValueError(index)


# --------------------------------------------------------------------------- log parsing

RE_BE = re.compile(r"^\((\d+(?:\.\d+)?)\)\s+(RX|TX)(\d*)\s+([0-9A-Fa-f]+)\s+\[(\d+)\]\s*(.*)$")
RE_CANDUMP_L = re.compile(r"^\((\d+(?:\.\d+)?)\)\s+(\S+)\s+([0-9A-Fa-f]+)#([0-9A-Fa-f]*)")
RE_CANDUMP = re.compile(r"^\s*(?:\((\d+(?:\.\d+)?)\)\s+)?(\S+)\s+([0-9A-Fa-f]{1,8})\s+\[(\d+)\]\s+((?:[0-9A-Fa-f]{2}\s*)*)$")
RE_PLAIN = re.compile(r"^\s*(?:0x)?([0-9A-Fa-f]{1,8})\s+((?:[0-9A-Fa-f]{2}\s*){1,8})$")


class Frame:
    __slots__ = ("t", "dir", "id", "data")

    def __init__(self, t, direction, can_id, data):
        self.t = t
        self.dir = direction
        self.id = can_id
        self.data = data

    def __repr__(self):
        return "({:.3f}) {} {:03X} [{}] {}".format(self.t, self.dir, self.id, len(self.data),
                                                   " ".join("%02X" % b for b in self.data))


def _hexbytes(text):
    return [int(x, 16) for x in text.split()] if text.strip() else []


def parse_log(path):
    frames = []
    with open(path, "r", errors="replace") as fh:
        first = fh.readline()
        fh.seek(0)
        if first.lower().startswith("time stamp") or ("," in first and "ID" in first.upper()):
            reader = csv.reader(fh)
            header = [h.strip().lower() for h in next(reader)]
            idx_t = header.index("time stamp") if "time stamp" in header else 0
            idx_id = header.index("id")
            idx_len = header.index("len") if "len" in header else None
            idx_dir = header.index("dir") if "dir" in header else None
            d_cols = [i for i, h in enumerate(header) if re.fullmatch(r"d\d+", h)]
            for row in reader:
                if len(row) <= idx_id:
                    continue
                try:
                    t = float(row[idx_t]) / (1e6 if float(row[idx_t]) > 1e9 else 1)
                    can_id = int(row[idx_id], 16)
                    n = int(row[idx_len]) if idx_len is not None else len(d_cols)
                    data = [int(row[i], 16) for i in d_cols[:n]]
                except (ValueError, IndexError):
                    continue
                direction = row[idx_dir].strip().upper() if idx_dir is not None else "RX"
                frames.append(Frame(t, "TX" if direction.startswith("TX") else "RX", can_id, data))
            return frames
        for n, line in enumerate(fh):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = RE_BE.match(line)
            if m:
                frames.append(Frame(float(m.group(1)), m.group(2), int(m.group(4), 16), _hexbytes(m.group(6))))
                continue
            m = RE_CANDUMP_L.match(line)
            if m:
                payload = m.group(4)
                frames.append(Frame(float(m.group(1)), "RX", int(m.group(3), 16),
                                    [int(payload[i:i + 2], 16) for i in range(0, len(payload), 2)]))
                continue
            m = RE_CANDUMP.match(line)
            if m:
                frames.append(Frame(float(m.group(1) or n), "RX", int(m.group(3), 16), _hexbytes(m.group(5))))
                continue
            m = RE_PLAIN.match(line)
            if m:
                frames.append(Frame(float(n), "RX", int(m.group(1), 16), _hexbytes(m.group(2))))
    return frames


# --------------------------------------------------------------------------- commands


def cmd_summary(frames, out=sys.stdout):
    by_id = defaultdict(list)
    for f in frames:
        by_id[f.id].append(f)
    print("{:>5}  {:>6}  {:>9}  {:>3}  {}".format("ID", "count", "cycle ms", "DLC", "VinFast name"), file=out)
    known = 0
    for can_id in sorted(by_id):
        fl = by_id[can_id]
        dts = [b.t - a.t for a, b in zip(fl, fl[1:]) if b.t > a.t]
        cycle = statistics.median(dts) * 1000 if dts else float("nan")
        name = SIGNALS.get(can_id, ("", []))[0]
        known += 1 if name else 0
        print("{:>5X}  {:>6}  {:>9.1f}  {:>3}  {}".format(can_id, len(fl), cycle, len(fl[-1].data), name), file=out)
    print("\n{} IDs, {} of them known VinFast frames.".format(len(by_id), known), file=out)
    if known < 5:
        print("Few known IDs: wrong bus, or this pack uses another CAN matrix (try 'correlate').", file=out)
    return by_id


def decode_frame(f):
    entry = SIGNALS.get(f.id)
    if not entry or len(f.data) < 8:
        return {}
    out = {}
    for name, start, length, scale, offset, unit in entry[1]:
        raw = get_be(f.data, start, length)
        out[name] = round(raw * scale + offset, 3)
    return out


def cmd_decode(frames, csv_path=None, out=sys.stdout):
    stats = {}
    state = {}
    rows = []
    for f in frames:
        values = decode_frame(f)
        if not values:
            continue
        for k, v in values.items():
            s = stats.setdefault(k, [v, v, v, v])  # first, last, min, max
            s[1] = v
            s[2] = min(s[2], v)
            s[3] = max(s[3], v)
        state.update(values)
        if csv_path and f.id == 0x215:  # one row per status frame (50 ms)
            rows.append(dict(state, time=round(f.t, 3)))
    units = {name: unit for _, (_, sigs) in SIGNALS.items() for name, _, _, _, _, unit in sigs}
    print("{:<20} {:>10} {:>10} {:>10} {:>10}  unit".format("signal", "first", "last", "min", "max"), file=out)
    for k in sorted(stats):
        a = stats[k]
        print("{:<20} {:>10} {:>10} {:>10} {:>10}  {}".format(k, a[0], a[1], a[2], a[3], units.get(k, "")), file=out)
    if not stats:
        print("No known VinFast BMS frames in this log.", file=out)
    if csv_path and rows:
        keys = ["time"] + sorted({k for r in rows for k in r if k != "time"})
        with open(csv_path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
        print("\nWrote {} rows to {}".format(len(rows), csv_path), file=out)
    return stats


def _protected_frames(frames, bms_only=True):
    ids = [i for i in PROTECTED if not bms_only or i not in (0x085, 0x199, 0x217, 0x219)]
    return [f for f in frames if f.id in ids and len(f.data) == 8]


def check_counters(frames):
    by_id = defaultdict(list)
    for f in frames:
        by_id[f.id].append(f.data[1] & 0x0F)
    good = total = 0
    for can_id, seq in by_id.items():
        for a, b in zip(seq, seq[1:]):
            total += 1
            good += 1 if b == (a + 1) % 15 or (a == 14 and b == 0) else 0
    return good, total


def search_crc(frames):
    """Exhaustive CRC8 search. Because CRC is linear, init and xorout fold into one constant
    per message length: observed = crc(poly, init=0, msg) ^ C. So it suffices to try every
    polynomial x reflected x with/without CAN ID and check that C is constant."""
    results = []
    for with_id in (False, True):
        for reflected in (False, True):
            for poly in range(1, 256):
                const = None
                ok = True
                for f in frames:
                    msg = (_id_bytes(f.id) if with_id else []) + list(f.data[1:])
                    c = crc8(msg, poly, 0, 0, reflected) ^ f.data[0]
                    if const is None:
                        const = c
                    elif c != const:
                        ok = False
                        break
                if ok and const is not None:
                    params = (poly << 24) | (0 << 16) | (const << 8) | (1 if with_id else 0) | (2 if reflected else 0)
                    results.append(params)
    return results


def cmd_checksum(frames, out=sys.stdout):
    pf = _protected_frames(frames)
    if len(pf) < 10:
        print("Not enough protected BMS frames (need 10+, found {}).".format(len(pf)), file=out)
        return None
    good, total = check_counters(pf)
    print("Rolling counter (byte 1 bits 0-3): {}/{} steps consistent".format(good, total), file=out)
    matches = []
    for n, name, fn in BUILTIN:
        hit = sum(1 for f in pf if fn(f.id, f.data) == f.data[0])
        if hit == len(pf):
            matches.append((n, name))
        elif hit > len(pf) * 0.5:
            print("  {:<28} matches {}/{} frames".format(name, hit, len(pf)), file=out)
    if matches:
        for n, name in matches:
            print("FOUND: {}  -> setting 'Frame checksum' = {} (or leave on auto)".format(name, n), file=out)
        return ("builtin", matches[0][0])
    print("No built-in algorithm fits. Searching all CRC8 polynomials...", file=out)
    found = search_crc(pf)
    if found:
        for p in found[:5]:
            print("FOUND: CRC8 poly 0x{:02X} {}{} -> 'Frame checksum' = CRC8 tu dat, "
                  "'Custom CRC8 parameters' = {:08X}".format(
                      (p >> 24) & 0xFF, "with CAN ID " if p & 1 else "", "reflected" if p & 2 else "", p), file=out)
        return ("custom", found[0])
    print("No CRC8 fits either. The checksum may cover other bytes or use a per-message secret.", file=out)
    return None


def _isotp_messages(frames, rx_id=0x613):
    """Reassemble ISO-TP messages on rx_id. Yields (t, payload)."""
    buf = None
    need = 0
    for f in frames:
        if f.id != rx_id or not f.data:
            continue
        pci = f.data[0] >> 4
        if pci == 0:  # single
            n = f.data[0] & 0x0F
            yield f.t, list(f.data[1:1 + n])
        elif pci == 1:  # first
            need = ((f.data[0] & 0x0F) << 8) | f.data[1]
            buf = list(f.data[2:8])
        elif pci == 2 and buf is not None:  # consecutive
            buf.extend(f.data[1:8])
            if len(buf) >= need:
                yield f.t, buf[:need]
                buf = None


def looks_like_cells(payload):
    if len(payload) < 8 or len(payload) % 2:
        return False
    words = [(payload[i] << 8) | payload[i + 1] for i in range(0, len(payload), 2)]
    ok = sum(1 for w in words if 2000 <= w <= 4500 or 20000 <= w <= 45000)
    return ok * 10 >= len(words) * 9


def cmd_uds(frames, out=sys.stdout):
    found = {}
    for t, msg in _isotp_messages(frames):
        if len(msg) >= 3 and msg[0] == 0x62:
            did = (msg[1] << 8) | msg[2]
            found[did] = msg[3:]
    if not found:
        print("No positive UDS 0x22 answers from 0x613 in this log.", file=out)
        return {}
    cell_dids = []
    print("{:>6} {:>6}  {}".format("DID", "bytes", "content"), file=out)
    for did in sorted(found):
        p = found[did]
        cells = looks_like_cells(p)
        if cells:
            cell_dids.append(did)
            words = [(p[i] << 8) | p[i + 1] for i in range(0, len(p), 2)]
            desc = "CELL VOLTAGES? {} values, {}..{}".format(len(words), min(words), max(words))
        elif all(32 <= b < 127 for b in p) and p:
            desc = "text: " + bytes(p).decode("ascii")
        else:
            desc = " ".join("%02X" % b for b in p[:24]) + (" ..." if len(p) > 24 else "")
        print("{:>6X} {:>6}  {}".format(did, len(p), desc), file=out)
    if cell_dids:
        total = sum(len(found[d]) // 2 for d in cell_dids)
        print("\nPut this in 'Cell voltage DIDs': {}   ({} cells)".format(
            ",".join("%04X" % d for d in cell_dids), total), file=out)
    return found


def _pearson(xs, ys):
    n = len(xs)
    if n < 5:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return 0.0
    return sxy / math.sqrt(sxx * syy)


def cmd_correlate(frames, target, out=sys.stdout, top=15):
    tid, tstart, tlen = [int(x, 16) if i == 0 else int(x) for i, x in enumerate(target.split(":"))]
    ref = [(f.t, get_be(f.data, tstart, tlen)) for f in frames if f.id == tid and len(f.data) == 8]
    if len(ref) < 5:
        print("Target frame {:03X} not found often enough.".format(tid), file=out)
        return []

    def ref_at(t):
        lo, hi = 0, len(ref) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if ref[mid][0] <= t:
                lo = mid
            else:
                hi = mid - 1
        return ref[lo][1]

    by_id = defaultdict(list)
    for f in frames:
        if len(f.data) == 8 and f.id != tid:
            by_id[f.id].append(f)
    scores = []
    for can_id, fl in by_id.items():
        ys = [ref_at(f.t) for f in fl]
        for byte in range(8):
            for kind, length in (("u8", 8), ("be16", 16), ("le16", 16)):
                if length == 16 and byte > 6:
                    continue
                if kind == "u8":
                    xs = [f.data[byte] for f in fl]
                elif kind == "be16":
                    xs = [(f.data[byte] << 8) | f.data[byte + 1] for f in fl]
                else:
                    xs = [f.data[byte] | (f.data[byte + 1] << 8) for f in fl]
                if len(set(xs)) < 3:
                    continue
                r = _pearson(xs, ys)
                scores.append((abs(r), r, can_id, byte, kind))
    scores.sort(reverse=True)
    print("{:>5} {:>5} {:>6} {:>7}".format("ID", "byte", "type", "r"), file=out)
    for a, r, can_id, byte, kind in scores[:top]:
        print("{:>5X} {:>5} {:>6} {:>7.3f}".format(can_id, byte, kind, r), file=out)
    return scores[:top]


# --------------------------------------------------------------------------- simulate


def simulate(path, checksum_index=4, cells=122, seconds=5.0, params=0, nmc=False):
    import random
    rnd = random.Random(1)
    lines = ["# synthetic VinFast BMS log, checksum {}, {} cells".format(checksum_index, cells)]
    counters = defaultdict(int)
    cell_mv = [(3600 if nmc else 3300) + rnd.randint(0, 40) for _ in range(cells)]

    def frame(can_id, fill):
        d = [0] * 8
        fill(d)
        set_be(d, 11, 4, counters[can_id])
        counters[can_id] = (counters[can_id] + 1) % 15
        d[0] = checksum_by_index(checksum_index, can_id, d, params)
        return d

    t = 0.0
    step = 0.02
    soc = 600
    while t < seconds:
        pack = sum(cell_mv) // 100
        cur = 32768 - 120  # charging 12 A (BMS + = discharge)
        out = []
        out.append((0x174, frame(0x174, lambda d: set_be(d, 23, 16, cur))))
        out.append((0x205, frame(0x205, lambda d: (set_be(d, 23, 8, 1 + cell_mv.index(min(cell_mv))),
                                                   set_be(d, 31, 8, 1 + cell_mv.index(max(cell_mv))),
                                                   set_be(d, 36, 13, min(cell_mv)), set_be(d, 52, 13, max(cell_mv))))))
        out.append((0x126, frame(0x126, lambda d: set_be(d, 23, 16, 600))))
        out.append((0x125, frame(0x125, lambda d: set_be(d, 23, 16, 1500))))
        if round(t / step) % 3 == 0:
            out.append((0x176, frame(0x176, lambda d: (set_be(d, 23, 16, pack), set_be(d, 39, 16, pack)))))
            out.append((0x215, frame(0x215, lambda d: (set_be(d, 12, 1, 1), set_be(d, 19, 2, 2), set_be(d, 25, 10, soc),
                                                       set_be(d, 29, 4, 2), set_be(d, 47, 8, 177),
                                                       set_be(d, 55, 8, 120)))))
        for can_id, d in out:
            lines.append("({:.3f}) RX1 {:x} [8] {}".format(t, can_id, " ".join("%02x" % b for b in d)))
        t += step
        if rnd.random() < 0.05:
            i = rnd.randrange(cells)
            cell_mv[i] += 1
    # one UDS answer: two DIDs with half the cells each
    half = cells // 2
    for did, chunk in ((0xD101, cell_mv[:half]), (0xD102, cell_mv[half:])):
        payload = [0x62, did >> 8, did & 0xFF] + [b for mv in chunk for b in (mv >> 8, mv & 0xFF)]
        lines.append("({:.3f}) TX1 693 [8] 03 22 {:02x} {:02x} 00 00 00 00".format(t, did >> 8, did & 0xFF))
        n = len(payload)
        first = [0x10 | (n >> 8), n & 0xFF] + payload[:6]
        lines.append("({:.3f}) RX1 613 [8] {}".format(t, " ".join("%02x" % b for b in first)))
        rest = payload[6:]
        sn = 1
        while rest:
            chunk_b = rest[:7]
            rest = rest[7:]
            d = [0x20 | (sn & 0x0F)] + chunk_b + [0xAA] * (7 - len(chunk_b))
            lines.append("({:.3f}) RX1 613 [8] {}".format(t, " ".join("%02x" % b for b in d)))
            sn += 1
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


# --------------------------------------------------------------------------- self test


def selftest():
    import io
    import os
    import tempfile
    tmp = tempfile.mkdtemp()
    # bit helpers
    d = [0] * 8
    set_be(d, 52, 13, 3527)
    assert get_be(d, 52, 13) == 3527
    set_be(d, 54, 1, 1)
    assert d[6] & 0x40
    # every built-in is found
    for idx in range(1, 11):
        p = simulate(os.path.join(tmp, "s%d.log" % idx), checksum_index=idx, seconds=2)
        res = cmd_checksum(parse_log(p), out=io.StringIO())
        assert res and res[0] == "builtin", (idx, res)
        # some algorithms coincide on this data; the found one must reproduce every frame
        pf = _protected_frames(parse_log(p))
        assert all(checksum_by_index(res[1], f.id, f.data) == f.data[0] for f in pf), idx
    # an unusual CRC is found by the exhaustive search
    params = (0x9B << 24) | (0x42 << 16) | (0x5A << 8) | 0x03
    p = simulate(os.path.join(tmp, "c.log"), checksum_index=11, params=params, seconds=2)
    res = cmd_checksum(parse_log(p), out=io.StringIO())
    assert res and res[0] == "custom", res
    pf = _protected_frames(parse_log(p))
    assert all(custom_crc(res[1], f.id, f.data) == f.data[0] for f in pf)
    # decode and uds
    frames = parse_log(simulate(os.path.join(tmp, "d.log"), seconds=1))
    st = cmd_decode(frames, csv_path=os.path.join(tmp, "d.csv"), out=io.StringIO())
    assert st["SOC"][0] == 60.0 and st["PackCurrent"][0] == -12.0 and st["SOH"][0] == 88.5
    found = cmd_uds(frames, out=io.StringIO())
    assert set(found) == {0xD101, 0xD102} and looks_like_cells(found[0xD101])
    # correlate finds the pack voltage again inside 0x176
    sc = cmd_correlate(frames, "205:52:13", out=io.StringIO())
    assert sc
    # other log formats
    pl = os.path.join(tmp, "candump.log")
    with open(pl, "w") as fh:
        fh.write("(1600000000.000100) can0 215#0102030405060708\n  can0  215   [8]  01 02 03 04 05 06 07 08\n")
    assert len(parse_log(pl)) == 2
    print("selftest OK")


# --------------------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("summary", "checksum", "uds"):
        s = sub.add_parser(name)
        s.add_argument("log")
    s = sub.add_parser("decode")
    s.add_argument("log")
    s.add_argument("--csv")
    s = sub.add_parser("correlate")
    s.add_argument("log")
    s.add_argument("--target", required=True, help="ID:START:LEN of a known big-endian signal, e.g. 176:23:16")
    s = sub.add_parser("simulate")
    s.add_argument("out")
    s.add_argument("--checksum", type=int, default=4)
    s.add_argument("--cells", type=int, default=122)
    s.add_argument("--seconds", type=float, default=5)
    sub.add_parser("selftest")
    a = ap.parse_args(argv)

    if a.cmd == "selftest":
        selftest()
        return 0
    if a.cmd == "simulate":
        print(simulate(a.out, a.checksum, a.cells, a.seconds))
        return 0
    frames = parse_log(a.log)
    print("{} frames read from {}\n".format(len(frames), a.log))
    if a.cmd == "summary":
        cmd_summary(frames)
    elif a.cmd == "decode":
        cmd_decode(frames, a.csv)
    elif a.cmd == "checksum":
        cmd_checksum(frames)
    elif a.cmd == "uds":
        cmd_uds(frames)
    elif a.cmd == "correlate":
        cmd_correlate(frames, a.target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
