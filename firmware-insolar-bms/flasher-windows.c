// INSOLAR - Nap firmware: one-window Windows tool that flashes the INSOLAR BMS firmware
// onto a LilyGo board with Espressif's esptool.exe (shipped next to this program).
//
// Folder layout expected next to the .exe:
//   esptool.exe
//   firmware\lilygo_2CAN_330\firmware.factory.bin
//   firmware\lilygo_330\firmware.factory.bin
//
// Build: x86_64-w64-mingw32-gcc -municode -mwindows -O2 -o INSOLAR-NapFirmware.exe flasher.c res.o -lcomctl32

#ifndef UNICODE
#define UNICODE
#endif
#define _UNICODE
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>
#include <wchar.h>
#include <stdio.h>
#include <stdlib.h>

#define ID_PORT 101
#define ID_REFRESH 102
#define ID_BOARD 103
#define ID_ERASE 104
#define ID_FLASH 105
#define ID_LOG 106
#define ID_PROGRESS 107
#define ID_STATUS 108
#define WM_APP_LOG (WM_APP + 1)
#define WM_APP_DONE (WM_APP + 2)
#define WM_APP_PROGRESS (WM_APP + 3)

typedef struct {
  const wchar_t* name;
  const wchar_t* chip;
  const wchar_t* folder;
} Board;

static const Board BOARDS[] = {
    {L"LilyGo T-2CAN (ESP32-S3) - khuyên dùng", L"esp32s3", L"lilygo_2CAN_330"},
    {L"LilyGo T-CAN485 (ESP32)", L"esp32", L"lilygo_330"},
};

static HWND g_wnd, g_port, g_board, g_erase, g_flash, g_log, g_progress, g_status, g_refresh;
static HFONT g_font, g_font_big;
static HBRUSH g_brush_bg, g_brush_head;
static wchar_t g_dir[MAX_PATH];
static volatile LONG g_busy = 0;

// ---------------------------------------------------------------- helpers

static void exe_dir(void) {
  GetModuleFileNameW(NULL, g_dir, MAX_PATH);
  wchar_t* slash = wcsrchr(g_dir, L'\\');
  if (slash) *slash = 0;
}

static void log_text(const wchar_t* text) {
  // Append at the end of the log box, converting lone \n to \r\n.
  size_t n = wcslen(text);
  wchar_t* buf = (wchar_t*)malloc((n * 2 + 1) * sizeof(wchar_t));
  if (!buf) return;
  size_t j = 0;
  for (size_t i = 0; i < n; i++) {
    if (text[i] == L'\r') continue;  // esptool redraws progress with \r: keep it on one line per update
    if (text[i] == L'\n') buf[j++] = L'\r';
    buf[j++] = text[i];
  }
  buf[j] = 0;
  int len = GetWindowTextLengthW(g_log);
  if (len > 60000) {  // keep the box small
    SendMessageW(g_log, EM_SETSEL, 0, 20000);
    SendMessageW(g_log, EM_REPLACESEL, FALSE, (LPARAM)L"");
    len = GetWindowTextLengthW(g_log);
  }
  SendMessageW(g_log, EM_SETSEL, len, len);
  SendMessageW(g_log, EM_REPLACESEL, FALSE, (LPARAM)buf);
  free(buf);
}

static void set_status(const wchar_t* text) { SetWindowTextW(g_status, text); }

// Lists COM ports from the registry, newest-looking (highest number) first so a just-plugged
// board is usually selected without touching anything.
static int fill_ports(void) {
  SendMessageW(g_port, CB_RESETCONTENT, 0, 0);
  HKEY key;
  int count = 0;
  int numbers[64];
  if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"HARDWARE\\DEVICEMAP\\SERIALCOMM", 0, KEY_READ, &key) == ERROR_SUCCESS) {
    for (DWORD i = 0; count < 64; i++) {
      wchar_t name[256], data[64];
      DWORD nlen = 256, dlen = sizeof(data), type;
      if (RegEnumValueW(key, i, name, &nlen, NULL, &type, (LPBYTE)data, &dlen) != ERROR_SUCCESS) break;
      if (type == REG_SZ && _wcsnicmp(data, L"COM", 3) == 0) numbers[count++] = _wtoi(data + 3);
    }
    RegCloseKey(key);
  }
  // sort descending
  for (int a = 0; a < count; a++)
    for (int b = a + 1; b < count; b++)
      if (numbers[b] > numbers[a]) {
        int t = numbers[a];
        numbers[a] = numbers[b];
        numbers[b] = t;
      }
  for (int i = 0; i < count; i++) {
    wchar_t item[16];
    swprintf(item, 16, L"COM%d", numbers[i]);
    SendMessageW(g_port, CB_ADDSTRING, 0, (LPARAM)item);
  }
  if (count) SendMessageW(g_port, CB_SETCURSEL, 0, 0);
  return count;
}

// ---------------------------------------------------------------- flashing thread

typedef struct {
  wchar_t port[16];
  int board;
  int erase;
} Job;

static void post_log(const wchar_t* text) {
  wchar_t* copy = _wcsdup(text);
  if (copy) PostMessageW(g_wnd, WM_APP_LOG, 0, (LPARAM)copy);
}

// Runs one esptool command, streams its output to the log, returns the exit code.
static DWORD run_esptool(const wchar_t* args) {
  wchar_t cmd[2048];
  swprintf(cmd, 2048, L"\"%ls\\esptool.exe\" %ls", g_dir, args);
  {
    wchar_t line[2100];
    swprintf(line, 2100, L"\n> esptool %ls\n", args);
    post_log(line);
  }

  SECURITY_ATTRIBUTES sa = {sizeof(sa), NULL, TRUE};
  HANDLE rd, wr;
  if (!CreatePipe(&rd, &wr, &sa, 0)) return 9999;
  SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
  STARTUPINFOW si = {0};
  si.cb = sizeof(si);
  si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
  si.wShowWindow = SW_HIDE;
  si.hStdOutput = wr;
  si.hStdError = wr;
  si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
  PROCESS_INFORMATION pi;
  if (!CreateProcessW(NULL, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, g_dir, &si, &pi)) {
    CloseHandle(rd);
    CloseHandle(wr);
    post_log(L"Không chạy được esptool.exe. Hãy giải nén cả thư mục rồi chạy lại.\n");
    return 9998;
  }
  CloseHandle(wr);

  char buf[1024];
  DWORD got;
  char pending[64] = {0};  // tail of the last read, to catch "(37 %)" split across reads
  while (ReadFile(rd, buf, sizeof(buf) - 1, &got, NULL) && got) {
    buf[got] = 0;
    // progress: esptool prints "Writing at 0x0001c000... (12 %)"
    char scan[1100];
    snprintf(scan, sizeof(scan), "%s%s", pending, buf);
    char* last = NULL;
    for (char* p = strstr(scan, "%)"); p; p = strstr(p + 1, "%)")) last = p;
    if (last) {
      char* open = last;
      while (open > scan && *open != '(') open--;
      if (*open == '(') PostMessageW(g_wnd, WM_APP_PROGRESS, (WPARAM)atoi(open + 1), 0);
    }
    size_t sl = strlen(scan);
    strncpy(pending, scan + (sl > 32 ? sl - 32 : 0), sizeof(pending) - 1);

    wchar_t wbuf[1100];
    int wn = MultiByteToWideChar(CP_UTF8, 0, buf, -1, wbuf, 1100);
    if (wn > 0) post_log(wbuf);
  }
  CloseHandle(rd);
  WaitForSingleObject(pi.hProcess, INFINITE);
  DWORD code = 1;
  GetExitCodeProcess(pi.hProcess, &code);
  CloseHandle(pi.hProcess);
  CloseHandle(pi.hThread);
  return code;
}

static DWORD WINAPI flash_thread(LPVOID arg) {
  Job* job = (Job*)arg;
  const Board* b = &BOARDS[job->board];
  wchar_t args[1024];
  DWORD code = 0;

  if (job->erase) {
    swprintf(args, 1024, L"--chip %ls --port %ls --baud 921600 erase_flash", b->chip, job->port);
    code = run_esptool(args);
  }
  if (code == 0) {
    swprintf(args, 1024,
             L"--chip %ls --port %ls --baud 921600 --before default_reset --after hard_reset write_flash -z 0x0 "
             L"\"firmware\\%ls\\firmware.factory.bin\"",
             b->chip, job->port, b->folder);
    code = run_esptool(args);
  }
  PostMessageW(g_wnd, WM_APP_DONE, (WPARAM)code, 0);
  free(job);
  return 0;
}

static void start_flash(void) {
  if (InterlockedCompareExchange(&g_busy, 1, 0)) return;
  Job* job = (Job*)calloc(1, sizeof(Job));
  int sel = (int)SendMessageW(g_port, CB_GETCURSEL, 0, 0);
  if (sel < 0) {
    MessageBoxW(g_wnd,
                L"Chưa thấy cổng COM nào.\n\nCắm mạch vào máy tính bằng cáp USB (cáp có dây dữ liệu), "
                L"đợi vài giây rồi bấm \"Tìm lại\".\nNếu vẫn không thấy: cài driver CH340/CH9102 hoặc "
                L"giữ nút BOOT trên mạch khi cắm cáp.",
                L"INSOLAR", MB_ICONINFORMATION);
    free(job);
    g_busy = 0;
    return;
  }
  SendMessageW(g_port, CB_GETLBTEXT, sel, (LPARAM)job->port);
  job->board = (int)SendMessageW(g_board, CB_GETCURSEL, 0, 0);
  if (job->board < 0) job->board = 0;
  job->erase = SendMessageW(g_erase, BM_GETCHECK, 0, 0) == BST_CHECKED;

  wchar_t fw[MAX_PATH * 2];
  swprintf(fw, MAX_PATH * 2, L"%ls\\firmware\\%ls\\firmware.factory.bin", g_dir, BOARDS[job->board].folder);
  if (GetFileAttributesW(fw) == INVALID_FILE_ATTRIBUTES) {
    MessageBoxW(g_wnd, L"Không thấy file firmware cạnh chương trình.\nHãy giải nén cả thư mục rồi chạy lại.",
                L"INSOLAR", MB_ICONERROR);
    free(job);
    g_busy = 0;
    return;
  }
  if (job->erase &&
      MessageBoxW(g_wnd,
                  L"Xoá sạch bộ nhớ sẽ mất toàn bộ cài đặt đã lưu trên mạch (Wi-Fi, loại pin, biến tần...).\n\n"
                  L"Tiếp tục?",
                  L"INSOLAR", MB_ICONWARNING | MB_YESNO) != IDYES) {
    free(job);
    g_busy = 0;
    return;
  }

  EnableWindow(g_flash, FALSE);
  EnableWindow(g_port, FALSE);
  EnableWindow(g_board, FALSE);
  EnableWindow(g_erase, FALSE);
  EnableWindow(g_refresh, FALSE);
  SendMessageW(g_progress, PBM_SETPOS, 0, 0);
  set_status(L"Đang nạp... không rút cáp.");
  CloseHandle(CreateThread(NULL, 0, flash_thread, job, 0, NULL));
}

static void finish_flash(DWORD code) {
  EnableWindow(g_flash, TRUE);
  EnableWindow(g_port, TRUE);
  EnableWindow(g_board, TRUE);
  EnableWindow(g_erase, TRUE);
  EnableWindow(g_refresh, TRUE);
  g_busy = 0;
  if (code == 0) {
    SendMessageW(g_progress, PBM_SETPOS, 100, 0);
    set_status(L"Nạp xong. Mạch đã khởi động lại.");
    log_text(L"\nXONG. Kết nối Wi-Fi \"battery-emulator-xxxx\" (mật khẩu 123456789) rồi mở http://192.168.4.1\n");
    MessageBoxW(g_wnd,
                L"Nạp firmware thành công.\n\nKết nối điện thoại/máy tính vào Wi-Fi \"battery-emulator-xxxx\" "
                L"(mật khẩu 123456789) rồi mở trình duyệt vào 192.168.4.1 để xem bảng điều khiển INSOLAR.",
                L"INSOLAR", MB_ICONINFORMATION);
  } else {
    set_status(L"Nạp không thành công. Xem chi tiết bên dưới.");
    MessageBoxW(g_wnd,
                L"Nạp không thành công.\n\nThử lần lượt:\n"
                L"1. Chọn đúng cổng COM và đúng loại mạch.\n"
                L"2. Đóng các phần mềm khác đang dùng cổng COM (Arduino, PuTTY...).\n"
                L"3. Giữ nút BOOT trên mạch, bấm Nạp, nhả BOOT khi thấy \"Connecting...\".\n"
                L"4. Đổi cáp USB khác (cáp có dây dữ liệu).",
                L"INSOLAR", MB_ICONERROR);
  }
}

// ---------------------------------------------------------------- window

static HWND make(const wchar_t* cls, const wchar_t* text, DWORD style, int x, int y, int w, int h, int id,
                 HFONT font) {
  HWND h_ = CreateWindowExW(0, cls, text, WS_CHILD | WS_VISIBLE | style, x, y, w, h, g_wnd,
                            (HMENU)(INT_PTR)id, GetModuleHandleW(NULL), NULL);
  SendMessageW(h_, WM_SETFONT, (WPARAM)font, TRUE);
  return h_;
}

static void build_ui(void) {
  g_font = CreateFontW(-15, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
  g_font_big = CreateFontW(-22, 0, 0, 0, FW_BOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
  HFONT mono = CreateFontW(-13, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Consolas");

  make(L"STATIC", L"Cổng USB của mạch", 0, 24, 92, 200, 20, 0, g_font);
  g_port = make(L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_TABSTOP | WS_VSCROLL, 24, 114, 200, 200, ID_PORT, g_font);
  g_refresh = make(L"BUTTON", L"Tìm lại", BS_PUSHBUTTON | WS_TABSTOP, 232, 113, 90, 28, ID_REFRESH, g_font);

  make(L"STATIC", L"Loại mạch", 0, 340, 92, 300, 20, 0, g_font);
  g_board = make(L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_TABSTOP, 340, 114, 316, 200, ID_BOARD, g_font);
  for (size_t i = 0; i < sizeof(BOARDS) / sizeof(BOARDS[0]); i++)
    SendMessageW(g_board, CB_ADDSTRING, 0, (LPARAM)BOARDS[i].name);
  SendMessageW(g_board, CB_SETCURSEL, 0, 0);

  g_erase = make(L"BUTTON", L"Xoá sạch bộ nhớ trước khi nạp (mất cài đặt cũ)", BS_AUTOCHECKBOX | WS_TABSTOP, 24, 156,
                 420, 24, ID_ERASE, g_font);

  g_flash = make(L"BUTTON", L"Nạp firmware", BS_DEFPUSHBUTTON | WS_TABSTOP, 24, 194, 632, 46, ID_FLASH, g_font_big);
  g_progress = make(PROGRESS_CLASSW, L"", PBS_SMOOTH, 24, 252, 632, 10, ID_PROGRESS, g_font);
  SendMessageW(g_progress, PBM_SETRANGE, 0, MAKELPARAM(0, 100));
  SendMessageW(g_progress, PBM_SETBARCOLOR, 0, RGB(18, 87, 198));
  g_status = make(L"STATIC", L"Cắm mạch vào máy tính bằng cáp USB, chọn cổng rồi bấm Nạp firmware.", 0, 24, 270,
                  632, 22, ID_STATUS, g_font);
  g_log = make(L"EDIT", L"", ES_MULTILINE | ES_AUTOVSCROLL | ES_READONLY | WS_VSCROLL | WS_BORDER, 24, 298, 632, 190,
               ID_LOG, mono);

  if (fill_ports() == 0) set_status(L"Chưa thấy cổng COM. Cắm mạch bằng cáp USB rồi bấm Tìm lại.");
}

static LRESULT CALLBACK wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
  switch (msg) {
    case WM_CREATE:
      g_wnd = hwnd;
      build_ui();
      return 0;
    case WM_COMMAND:
      if (LOWORD(wp) == ID_FLASH) start_flash();
      if (LOWORD(wp) == ID_REFRESH) {
        int n = fill_ports();
        set_status(n ? L"Đã tìm thấy cổng. Chọn đúng cổng rồi bấm Nạp firmware."
                     : L"Chưa thấy cổng COM. Cắm mạch bằng cáp USB rồi bấm Tìm lại.");
      }
      return 0;
    case WM_DEVICECHANGE:
      if (!g_busy) fill_ports();
      return TRUE;
    case WM_APP_LOG: {
      wchar_t* text = (wchar_t*)lp;
      log_text(text);
      free(text);
      return 0;
    }
    case WM_APP_PROGRESS:
      SendMessageW(g_progress, PBM_SETPOS, wp, 0);
      return 0;
    case WM_APP_DONE:
      finish_flash((DWORD)wp);
      return 0;
    case WM_CTLCOLORSTATIC: {
      HDC dc = (HDC)wp;
      SetBkMode(dc, TRANSPARENT);
      SetTextColor(dc, RGB(11, 37, 69));
      if ((HWND)lp == g_log) return (LRESULT)GetStockObject(WHITE_BRUSH);
      return (LRESULT)g_brush_bg;
    }
    case WM_PAINT: {
      PAINTSTRUCT ps;
      HDC dc = BeginPaint(hwnd, &ps);
      RECT rc;
      GetClientRect(hwnd, &rc);
      RECT head = {0, 0, rc.right, 72};
      // header: navy to blue gradient
      TRIVERTEX v[2] = {{0, 0, 0x0600, 0x1a00, 0x3600, 0}, {rc.right, 72, 0x1200, 0x5700, 0xc600, 0}};
      GRADIENT_RECT gr = {0, 1};
      GradientFill(dc, v, 2, &gr, 1, GRADIENT_FILL_RECT_H);
      // sun mark
      HBRUSH sun = CreateSolidBrush(RGB(255, 201, 64));
      HPEN pen = CreatePen(PS_SOLID, 3, RGB(255, 201, 64));
      HGDIOBJ ob = SelectObject(dc, sun), op = SelectObject(dc, pen);
      Ellipse(dc, 30, 27, 48, 45);
      int cx = 39, cy = 36;
      int rays[8][4] = {{0, -16, 0, -12}, {0, 12, 0, 16}, {-16, 0, -12, 0}, {12, 0, 16, 0},
                        {-11, -11, -9, -9}, {9, 9, 11, 11}, {11, -11, 9, -9}, {-9, 9, -11, 11}};
      for (int i = 0; i < 8; i++) {
        MoveToEx(dc, cx + rays[i][0], cy + rays[i][1], NULL);
        LineTo(dc, cx + rays[i][2], cy + rays[i][3]);
      }
      SelectObject(dc, ob);
      SelectObject(dc, op);
      DeleteObject(sun);
      DeleteObject(pen);
      SetBkMode(dc, TRANSPARENT);
      SetTextColor(dc, RGB(255, 255, 255));
      SelectObject(dc, g_font_big);
      RECT t = {64, 14, rc.right, 44};
      DrawTextW(dc, L"INSOLAR", -1, &t, DT_LEFT | DT_SINGLELINE);
      SelectObject(dc, g_font);
      SetTextColor(dc, RGB(190, 214, 245));
      RECT t2 = {64, 42, rc.right, 64};
      DrawTextW(dc, L"Nạp firmware INSOLAR BMS cho mạch pin lưu trữ", -1, &t2, DT_LEFT | DT_SINGLELINE);
      (void)head;
      EndPaint(hwnd, &ps);
      return 0;
    }
    case WM_CLOSE:
      if (g_busy && MessageBoxW(hwnd, L"Đang nạp firmware. Thoát lúc này có thể làm mạch không khởi động được.\n\nVẫn thoát?",
                                L"INSOLAR", MB_ICONWARNING | MB_YESNO) != IDYES)
        return 0;
      DestroyWindow(hwnd);
      return 0;
    case WM_DESTROY:
      PostQuitMessage(0);
      return 0;
  }
  return DefWindowProcW(hwnd, msg, wp, lp);
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmd, int show) {
  (void)prev;
  (void)cmd;
  INITCOMMONCONTROLSEX icc = {sizeof(icc), ICC_PROGRESS_CLASS | ICC_STANDARD_CLASSES};
  InitCommonControlsEx(&icc);
  exe_dir();
  g_brush_bg = CreateSolidBrush(RGB(244, 247, 251));
  g_brush_head = CreateSolidBrush(RGB(11, 37, 69));

  WNDCLASSEXW wc = {sizeof(wc)};
  wc.lpfnWndProc = wnd_proc;
  wc.hInstance = inst;
  wc.hCursor = LoadCursor(NULL, IDC_ARROW);
  wc.hbrBackground = g_brush_bg;
  wc.lpszClassName = L"InsolarFlasher";
  wc.hIcon = LoadIconW(inst, MAKEINTRESOURCEW(1));
  wc.hIconSm = wc.hIcon;
  RegisterClassExW(&wc);

  RECT r = {0, 0, 680, 510};
  DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
  AdjustWindowRect(&r, style, FALSE);
  HWND hwnd = CreateWindowExW(0, wc.lpszClassName, L"INSOLAR - Nạp firmware", style, CW_USEDEFAULT, CW_USEDEFAULT,
                              r.right - r.left, r.bottom - r.top, NULL, NULL, inst, NULL);
  ShowWindow(hwnd, show);
  UpdateWindow(hwnd);

  MSG m;
  while (GetMessageW(&m, NULL, 0, 0)) {
    if (!IsDialogMessageW(hwnd, &m)) {
      TranslateMessage(&m);
      DispatchMessageW(&m);
    }
  }
  return 0;
}
