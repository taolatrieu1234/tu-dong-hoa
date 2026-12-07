import ctypes
import time
import tkinter as tk

from core import win32_input

_PHASE_COLORS = {
    "PLAN": "#38bdf8",
    "OBSERVE": "#60a5fa",
    "THINK": "#a78bfa",
    "ACT": "#10b981",
    "WATCH": "#f59e0b",
    "VERIFY": "#fbbf24",
    "CONFIRM": "#fb923c",
    "PAINT": "#ec4899",
    "DONE": "#22c55e",
    "STOPPED": "#ef4444",
}

_SPINNER_FRAMES = ("●", "◉", "○", "◉")


class FloatingProgressHUD:
    """
    Bang tien do noi goc man hinh (Always-On-Top, Click-Through, No-Activate,
    an khoi Screen Capture Win10/11) giup nguoi dung biet AI dang chay toi dau
    ma khong can bam chuyen tab hay lam gian doan chuot/focus.
    """

    def __init__(self, root: tk.Tk):
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.configure(bg="#0f172a", highlightbackground="#38bdf8", highlightthickness=1)
        try:
            self.win.attributes("-topmost", True)
            self.win.attributes("-alpha", 0.90)
        except Exception:
            pass

        self._hwnd: int | None = None
        self._styled = False
        self._visible = False
        self._start_ts = 0.0
        self._tick_idx = 0
        self._tick_job = None
        self._phase = "PLAN"
        self._title = "taolatrieu1234 • Đang chạy"

        self._build_widgets()

    def _build_widgets(self):
        wrap = tk.Frame(self.win, bg="#0f172a", padx=10, pady=8)
        wrap.pack(fill="both", expand=True)

        top = tk.Frame(wrap, bg="#0f172a")
        top.pack(fill="x")
        self.dot_lbl = tk.Label(
            top, text="●", bg="#0f172a", fg="#38bdf8", font=("Segoe UI", 10, "bold")
        )
        self.dot_lbl.pack(side="left", padx=(0, 5))
        self.header_lbl = tk.Label(
            top,
            text="taolatrieu1234 • PLAN",
            bg="#0f172a",
            fg="#f8fafc",
            font=("Segoe UI", 9, "bold"),
        )
        self.header_lbl.pack(side="left")

        self.timer_lbl = tk.Label(
            top, text="00:00", bg="#0f172a", fg="#94a3b8", font=("Consolas", 9, "bold")
        )
        self.timer_lbl.pack(side="right")

        self.step_lbl = tk.Label(
            wrap,
            text="Bước 0/15 • Khởi tạo...",
            bg="#0f172a",
            fg="#7dd3fc",
            anchor="w",
            font=("Segoe UI", 8, "bold"),
        )
        self.step_lbl.pack(fill="x", pady=(3, 1))

        self.ms_lbl = tk.Label(
            wrap,
            text="Cột mốc: Đang lập kế hoạch...",
            bg="#0f172a",
            fg="#cbd5e1",
            anchor="w",
            font=("Segoe UI", 8),
        )
        self.ms_lbl.pack(fill="x")

        self.detail_lbl = tk.Label(
            wrap,
            text="Đang chuẩn bị...",
            bg="#0f172a",
            fg="#a7f3d0",
            anchor="w",
            justify="left",
            wraplength=372,
            font=("Segoe UI", 8),
        )
        self.detail_lbl.pack(fill="x", pady=(2, 2))

        self.hint_lbl = tk.Label(
            wrap,
            text="Xuyên chuột • Không cướp focus • Nhấn giữ Esc để dừng",
            bg="#0f172a",
            fg="#64748b",
            anchor="w",
            font=("Segoe UI", 7),
        )
        self.hint_lbl.pack(fill="x")

    def get_hwnd(self) -> int | None:
        if not win32_input.IS_WINDOWS:
            return None
        try:
            wid = self.win.winfo_id()
            top = ctypes.windll.user32.GetAncestor(wid, 2)
            self._hwnd = int(top or wid)
            return self._hwnd
        except Exception:
            return self._hwnd

    def _position_corner(self):
        w, h = 396, 122
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            x = max(12, sw - w - 18)
            y = max(12, sh - h - 56)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            self.win.geometry(f"{w}x{h}+20+20")

    def show(self, title: str = "taolatrieu1234"):
        def _apply():
            self._title = title
            self._start_ts = time.monotonic()
            self._tick_idx = 0
            self._position_corner()
            self.win.update_idletasks()
            hwnd = self.get_hwnd()
            if hwnd and not self._styled:
                self._styled = win32_input.configure_hud_overlay_window(hwnd)
            if win32_input.IS_WINDOWS and hwnd:
                win32_input.show_window_no_activate(hwnd)
            else:
                self.win.deiconify()
            self._visible = True
            self._schedule_tick()

        self.root.after(0, _apply)

    def hide(self):
        def _apply():
            self._visible = False
            if self._tick_job is not None:
                try:
                    self.root.after_cancel(self._tick_job)
                except Exception:
                    pass
                self._tick_job = None
            try:
                self.win.withdraw()
            except Exception:
                pass

        self.root.after(0, _apply)

    def update_status(self, status: dict):
        def _apply():
            if not self._visible:
                return
            phase = str(status.get("phase") or "RUN").upper()
            self._phase = phase
            color = _PHASE_COLORS.get(phase, "#38bdf8")
            try:
                self.win.configure(highlightbackground=color)
            except Exception:
                pass
            self.dot_lbl.configure(fg=color)
            self.header_lbl.configure(text=f"{self._title} • {phase}")

            step = int(status.get("step") or 0)
            max_steps = int(status.get("max_steps") or 0)
            model = str(status.get("model") or "").strip()
            step_txt = f"Bước {step}/{max_steps}" if max_steps else "Đang chạy"
            if model:
                step_txt += f" • {model}"
            self.step_lbl.configure(text=step_txt)

            ms = str(status.get("milestone") or "").strip()
            if ms:
                self.ms_lbl.configure(text=f"Cột mốc: {ms[:58]}")

            detail = str(status.get("detail") or "").strip()
            if detail:
                self.detail_lbl.configure(text=detail[:115])

        self.root.after(0, _apply)

    def _schedule_tick(self):
        if self._tick_job is not None:
            try:
                self.root.after_cancel(self._tick_job)
            except Exception:
                pass
        self._tick_job = self.root.after(450, self._on_tick)

    def _on_tick(self):
        if not self._visible:
            return
        self._tick_idx = (self._tick_idx + 1) % len(_SPINNER_FRAMES)
        self.dot_lbl.configure(text=_SPINNER_FRAMES[self._tick_idx])
        elapsed = max(0, int(time.monotonic() - self._start_ts))
        mins, secs = divmod(elapsed, 60)
        self.timer_lbl.configure(text=f"{mins:02d}:{secs:02d}")
        self._schedule_tick()
