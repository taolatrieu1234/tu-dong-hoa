import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from agents.general_orchestrator import GeneralTaskOrchestrator
from agents.orchestrator import PaintMultiAgentOrchestrator
from core import win32_input
from core.desktop_adapter import DesktopObserver
from core.gemini_client import GeminiFallbackClient
from core.icon_gen import generate_app_ico
from core.paint_adapter import CanvasBox, PaintController
from core.progress_hud import FloatingProgressHUD
from core.safety_guard import POLICY_MODES
from core.ui_memory import UIMemoryStore

CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
TOOL_CACHE_PATH = os.path.join(BASE_DIR, "tool_cache.json")
ICON_PATH = os.path.join(BASE_DIR, "assets", "app.ico")
SHORTCUT_SCRIPT = os.path.join(BASE_DIR, "create_shortcut.ps1")

GOAL_PRESETS = {
    "Tìm Google & Giải thích": (
        "Mở Google tìm kiếm thông tin mới nhất về trí tuệ nhân tạo đa tác nhân (Multi-Agent AI), "
        "mở trang uy tín đọc nội dung chính rồi giải thích ngắn gọn bằng tiếng Việt."
    ),
    "Giám sát IDE tạo/test app": (
        "Mở và theo dõi cửa sổ IDE đang mở (Antigravity / VS Code), trả lời các câu hỏi xác nhận kỹ thuật "
        "để hoàn thiện game/ứng dụng, sau đó chạy kiểm tra đến khi ứng dụng chạy được thực sự."
    ),
    "Đọc & Tổng hợp file": (
        "Liệt kê các file trong thư mục hiện tại e:\\A n8n\\desktop-automation, "
        "đọc README.md và tóm tắt cấu trúc dự án cùng hướng dẫn sử dụng."
    ),
}


def load_config() -> dict:
    defaults = {
        "geminiApiKey": "",
        "groqApiKey": "",
        "referenceImage": "",
        "lastGoal": GOAL_PRESETS["Tìm Google & Giải thích"],
        "policyMode": "safe_confirm",
        "maxSteps": 15,
        "autoMinimize": True,
        "showHud": True,
        "lazyVision": True,
    }
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                defaults.update(loaded)
        except Exception:
            pass
    return defaults


def save_config(data: dict):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


class DesktopStudioApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("taolatrieu1234 — AI Desktop Automation Studio")
        self.root.geometry("820x875")
        self.root.minsize(700, 700)
        self.root.configure(bg="#0b1120")

        if os.path.isfile(ICON_PATH):
            try:
                self.root.iconbitmap(ICON_PATH)
            except Exception:
                pass

        self.config = load_config()
        self.paint = PaintController()
        self.gemini = GeminiFallbackClient(groq_api_key=self.config.get("groqApiKey", ""))
        self.ui_memory = UIMemoryStore(gemini_client=self.gemini)
        self.paint_orchestrator = PaintMultiAgentOrchestrator(
            gemini_client=self.gemini,
            paint_controller=self.paint,
            cache_path=TOOL_CACHE_PATH,
        )
        self.general_orchestrator = GeneralTaskOrchestrator(
            gemini_client=self.gemini,
            observer=DesktopObserver(ui_memory=self.ui_memory),
        )
        # Giu thuoc tinh cu de tuong thich nguoc neu co script ngoai goi
        self.orchestrator = self.paint_orchestrator

        self.paint_hwnd: int | None = None
        self.canvas_box: CanvasBox | None = None
        self.preview_photo = None
        self._busy = False
        self._stop_event = threading.Event()
        self.hud = FloatingProgressHUD(self.root)
        self._hud_mode: str | None = None

        self._setup_styles()
        self._build_ui()

    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background="#0b1120")
        style.configure(
            "TLabel", background="#162033", foreground="#e2e8f0", font=("Segoe UI", 10)
        )
        style.configure(
            "Header.TLabel",
            background="#0b1120",
            foreground="#f8fafc",
            font=("Segoe UI", 14, "bold"),
        )
        style.configure(
            "Sub.TLabel",
            background="#0b1120",
            foreground="#94a3b8",
            font=("Segoe UI", 9),
        )
        style.configure(
            "Title.TLabel",
            background="#162033",
            foreground="#38bdf8",
            font=("Segoe UI", 10, "bold"),
        )
        style.configure("Dark.TNotebook", background="#0b1120", borderwidth=0)
        style.configure(
            "Dark.TNotebook.Tab",
            background="#1e293b",
            foreground="#cbd5e1",
            padding=(14, 7),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", "#0284c7"), ("active", "#334155")],
            foreground=[("selected", "#ffffff")],
        )

    def _get_top_hwnd(self) -> int | None:
        if not win32_input.IS_WINDOWS:
            return None
        try:
            wid = self.root.winfo_id()
            # GA_ROOT = 2
            top_hwnd = ctypes.windll.user32.GetAncestor(wid, 2)
            return int(top_hwnd or wid)
        except Exception:
            return None

    def _make_card(self, parent, pady=(0, 8)):
        card = tk.Frame(
            parent,
            bg="#162033",
            padx=12,
            pady=9,
            highlightbackground="#26344d",
            highlightthickness=1,
        )
        card.pack(fill="x", pady=pady)
        return card

    def _build_ui(self):
        outer = tk.Frame(self.root, bg="#0b1120", padx=14, pady=10)
        outer.pack(fill="both", expand=True)

        # Header
        header = tk.Frame(outer, bg="#0b1120")
        header.pack(fill="x", pady=(0, 6))
        ttk.Label(
            header,
            text="taolatrieu1234 — AI Desktop Automation Studio",
            style="Header.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            header,
            text="Đa Agent Tự động hóa Đa tác vụ (Planner • Desktop UIA/SoM • ReAct • Safety Gate) + Paint Studio",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        # Shared Card: Multi-Provider API Keys (Gemini + Groq 0đ)
        card_api = self._make_card(outer)
        ttk.Label(
            card_api,
            text="Cấu hình API Key 0đ (Groq Text 1K/ngày + Gemini Vision 500/ngày)",
            style="Title.TLabel",
        ).pack(anchor="w", pady=(0, 5))

        api_row = tk.Frame(card_api, bg="#162033")
        api_row.pack(fill="x", pady=(0, 5))
        tk.Label(
            api_row,
            text="Gemini Key:",
            width=10,
            anchor="w",
            bg="#162033",
            fg="#cbd5e1",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(0, 4))
        self.api_var = tk.StringVar(value=self.config.get("geminiApiKey", ""))
        self.api_entry = tk.Entry(
            api_row,
            textvariable=self.api_var,
            show="*",
            bg="#0d1526",
            fg="#f1f5f9",
            insertbackground="#38bdf8",
            relief="flat",
            font=("Consolas", 10),
        )
        self.api_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        self._make_btn(api_row, "Hiện", self._toggle_key, bg="#334155").pack(side="left", padx=(0, 6))
        self._make_btn(api_row, "Lưu", self._save_api_key, bg="#0284c7").pack(side="left", padx=(0, 6))
        self._make_btn(api_row, "Kiểm tra Gemini", self._test_api, bg="#334155").pack(side="left", padx=(0, 6))
        self._make_btn(api_row, "Shortcut Desktop", self._create_desktop_shortcut, bg="#6366f1").pack(side="left")

        groq_row = tk.Frame(card_api, bg="#162033")
        groq_row.pack(fill="x")
        tk.Label(
            groq_row,
            text="Groq Key:",
            width=10,
            anchor="w",
            bg="#162033",
            fg="#34d399",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(0, 4))
        self.groq_var = tk.StringVar(value=self.config.get("groqApiKey", ""))
        self.groq_entry = tk.Entry(
            groq_row,
            textvariable=self.groq_var,
            show="*",
            bg="#0d1526",
            fg="#f1f5f9",
            insertbackground="#34d399",
            relief="flat",
            font=("Consolas", 10),
        )
        self.groq_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        self._make_btn(groq_row, "Hiện", self._toggle_groq_key, bg="#334155").pack(side="left", padx=(0, 6))
        self._make_btn(groq_row, "Lưu", self._save_api_key, bg="#0284c7").pack(side="left", padx=(0, 6))
        self._make_btn(groq_row, "Kiểm tra Groq", self._test_groq_api, bg="#0f766e").pack(side="left", padx=(0, 8))
        tk.Label(
            groq_row,
            text="Text: gpt-oss-120b • Vision: flash-lite/qwen3.8",
            bg="#162033",
            fg="#94a3b8",
            font=("Segoe UI", 8),
        ).pack(side="left")

        # Notebook 2 Tabs
        self.notebook = ttk.Notebook(outer, style="Dark.TNotebook")
        self.notebook.pack(fill="both", expand=False, pady=(0, 8))

        self.tab_general = tk.Frame(self.notebook, bg="#0b1120", padx=2, pady=6)
        self.tab_paint = tk.Frame(self.notebook, bg="#0b1120", padx=2, pady=6)
        self.notebook.add(self.tab_general, text="  Trợ lý Đa năng (Multi-Agent)  ")
        self.notebook.add(self.tab_paint, text="  Paint Studio (Vẽ tự động)  ")

        self._build_general_tab(self.tab_general)
        self._build_paint_tab(self.tab_paint)

        # Shared Bottom Log Panel
        card_log = tk.Frame(
            outer,
            bg="#162033",
            padx=12,
            pady=8,
            highlightbackground="#26344d",
            highlightthickness=1,
        )
        card_log.pack(fill="both", expand=True)
        log_hdr = tk.Frame(card_log, bg="#162033")
        log_hdr.pack(fill="x", pady=(0, 4))
        ttk.Label(log_hdr, text="Nhật ký hoạt động Multi-Agent", style="Title.TLabel").pack(side="left")
        self._make_btn(log_hdr, "Xóa nhật ký", self._clear_log, bg="#334155", pady=2).pack(side="right")

        self.log_text = tk.Text(
            card_log,
            bg="#0d1526",
            fg="#e2e8f0",
            relief="flat",
            font=("Consolas", 9),
            state="disabled",
            wrap="word",
            height=9,
        )
        self.log_text.pack(fill="both", expand=True)
        self.log("Sẵn sàng. Nhập yêu cầu ở Tab 'Trợ lý Đa năng' hoặc chuyển sang 'Paint Studio'.")

    def _build_general_tab(self, parent):
        # Card 1: Nhap yeu cau tu do + Preset
        card_goal = self._make_card(parent)
        goal_hdr = tk.Frame(card_goal, bg="#162033")
        goal_hdr.pack(fill="x", pady=(0, 5))
        ttk.Label(goal_hdr, text="1. Yêu cầu công việc tự do cho AI", style="Title.TLabel").pack(side="left")

        preset_row = tk.Frame(goal_hdr, bg="#162033")
        preset_row.pack(side="right")
        for label, prompt_txt in GOAL_PRESETS.items():
            self._make_btn(
                preset_row,
                label,
                lambda txt=prompt_txt: self._set_goal_text(txt),
                bg="#1e293b",
                fg="#7dd3fc",
                padx=7,
                pady=2,
            ).pack(side="left", padx=(4, 0))

        self.goal_text = tk.Text(
            card_goal,
            bg="#0d1526",
            fg="#f8fafc",
            insertbackground="#38bdf8",
            relief="flat",
            font=("Segoe UI", 10),
            height=3,
            wrap="word",
        )
        self.goal_text.pack(fill="x", pady=(0, 7))
        self.goal_text.insert("1.0", self.config.get("lastGoal", ""))

        # Control Bar (2 hang gon gang tranh tran ngang)
        opts_row = tk.Frame(card_goal, bg="#162033")
        opts_row.pack(fill="x", pady=(0, 4))

        tk.Label(opts_row, text="Chế độ an toàn:", bg="#162033", fg="#cbd5e1", font=("Segoe UI", 9)).pack(
            side="left", padx=(0, 4)
        )
        self.policy_var = tk.StringVar(value=self.config.get("policyMode", "safe_confirm"))
        ttk.Combobox(
            opts_row,
            textvariable=self.policy_var,
            values=POLICY_MODES,
            state="readonly",
            width=16,
        ).pack(side="left", padx=(0, 12))

        tk.Label(opts_row, text="Số bước tối đa:", bg="#162033", fg="#cbd5e1", font=("Segoe UI", 9)).pack(
            side="left", padx=(0, 4)
        )
        self.max_steps_var = tk.IntVar(value=int(self.config.get("maxSteps", 15)))
        tk.Spinbox(
            opts_row,
            from_=1,
            to=35,
            textvariable=self.max_steps_var,
            width=4,
            bg="#0d1526",
            fg="#f1f5f9",
            buttonbackground="#334155",
            relief="flat",
        ).pack(side="left")

        self.lazy_vision_var = tk.BooleanVar(value=bool(self.config.get("lazyVision", True)))
        tk.Checkbutton(
            opts_row,
            text="Tiết kiệm Vision (Groq Text + JPEG)",
            variable=self.lazy_vision_var,
            bg="#162033",
            fg="#34d399",
            selectcolor="#0d1526",
            activebackground="#162033",
            activeforeground="#34d399",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(14, 0))

        chk_row = tk.Frame(card_goal, bg="#162033")
        chk_row.pack(fill="x", pady=(0, 7))

        self.auto_minimize_var = tk.BooleanVar(value=bool(self.config.get("autoMinimize", True)))
        tk.Checkbutton(
            chk_row,
            text="Tự thu nhỏ app khi AI thao tác",
            variable=self.auto_minimize_var,
            bg="#162033",
            fg="#e2e8f0",
            selectcolor="#0d1526",
            activebackground="#162033",
            activeforeground="#e2e8f0",
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 14))

        self.show_hud_var = tk.BooleanVar(value=bool(self.config.get("showHud", True)))
        tk.Checkbutton(
            chk_row,
            text="Hiện bảng tiến độ nổi góc màn hình (không cướp focus)",
            variable=self.show_hud_var,
            bg="#162033",
            fg="#7dd3fc",
            selectcolor="#0d1526",
            activebackground="#162033",
            activeforeground="#7dd3fc",
            font=("Segoe UI", 9),
        ).pack(side="left")

        btn_row = tk.Frame(card_goal, bg="#162033")
        btn_row.pack(fill="x")
        self._make_btn(
            btn_row,
            "▶ Bắt đầu Thực thi Đa năng",
            self._run_general_agent,
            bg="#10b981",
            fg="#022c22",
        ).pack(side="left", padx=(0, 8))
        self._make_btn(
            btn_row,
            "■ Dừng khẩn cấp (hoặc nhấn Esc)",
            self._stop_ai,
            bg="#ef4444",
            fg="#ffffff",
        ).pack(side="left")

        # UI Memory Atlas Bar
        atlas_row = tk.Frame(card_goal, bg="#162033")
        atlas_row.pack(fill="x", pady=(7, 0))
        tk.Label(
            atlas_row,
            text="Bộ nhớ Giao diện (Ảnh mẫu):",
            bg="#162033",
            fg="#fbbf24",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(0, 6))
        self.atlas_var = tk.StringVar(value="")
        self.atlas_combo = ttk.Combobox(
            atlas_row,
            textvariable=self.atlas_var,
            state="readonly",
            width=22,
        )
        self.atlas_combo.pack(side="left", padx=(0, 6))
        self._atlas_id_map: dict[str, str] = {}
        self._make_btn(
            atlas_row,
            "Học từ Ảnh mẫu...",
            self._learn_ui_reference_dialog,
            bg="#0284c7",
            padx=8,
            pady=3,
        ).pack(side="left", padx=(0, 5))
        self._make_btn(
            atlas_row,
            "Xóa mẫu",
            self._delete_ui_memory_profile,
            bg="#475569",
            padx=8,
            pady=3,
        ).pack(side="left")
        self._refresh_atlas_combo()

        # Card 2: Milestones + Answer split
        card_out = tk.Frame(
            parent,
            bg="#162033",
            padx=12,
            pady=9,
            highlightbackground="#26344d",
            highlightthickness=1,
        )
        card_out.pack(fill="both", expand=True)

        split = tk.Frame(card_out, bg="#162033")
        split.pack(fill="both", expand=True)

        left_col = tk.Frame(split, bg="#162033")
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 6))
        ttk.Label(left_col, text="2. Cột mốc tiến độ (Planner)", style="Title.TLabel").pack(anchor="w", pady=(0, 4))
        self.milestones_text = tk.Text(
            left_col,
            bg="#0d1526",
            fg="#cbd5e1",
            relief="flat",
            font=("Segoe UI", 9),
            width=30,
            height=6,
            wrap="word",
            state="disabled",
        )
        self.milestones_text.pack(fill="both", expand=True)

        right_col = tk.Frame(split, bg="#162033")
        right_col.pack(side="left", fill="both", expand=True, padx=(6, 0))
        ans_hdr = tk.Frame(right_col, bg="#162033")
        ans_hdr.pack(fill="x", pady=(0, 4))
        ttk.Label(ans_hdr, text="3. Kết quả / Giải thích từ AI", style="Title.TLabel").pack(side="left")
        self._make_btn(
            ans_hdr,
            "Copy kết quả",
            self._copy_answer,
            bg="#334155",
            padx=8,
            pady=2,
        ).pack(side="right")
        self.answer_text = tk.Text(
            right_col,
            bg="#0d1526",
            fg="#a7f3d0",
            relief="flat",
            font=("Segoe UI", 9),
            width=36,
            height=6,
            wrap="word",
            state="disabled",
        )
        self.answer_text.pack(fill="both", expand=True)

    def _build_paint_tab(self, parent):
        # Card 1: Anh mau
        card_img = self._make_card(parent)
        ttk.Label(card_img, text="1. Ảnh mẫu muốn vẽ (Reference Image)", style="Title.TLabel").pack(
            anchor="w", pady=(0, 5)
        )
        img_row = tk.Frame(card_img, bg="#162033")
        img_row.pack(fill="x")
        self.img_path_var = tk.StringVar(value=self.config.get("referenceImage", ""))
        tk.Entry(
            img_row,
            textvariable=self.img_path_var,
            bg="#0d1526",
            fg="#cbd5e1",
            relief="flat",
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))
        self._make_btn(img_row, "Chọn ảnh...", self._pick_image, bg="#334155").pack(side="left")

        self.preview_label = tk.Label(
            card_img,
            text="Chưa chọn ảnh mẫu (hỗ trợ mọi định dạng PNG/JPG/BMP khi AI chạy)",
            bg="#0d1526",
            fg="#94a3b8",
            height=3,
        )
        self.preview_label.pack(fill="x", pady=(6, 0))
        if self.img_path_var.get():
            self._load_preview(self.img_path_var.get())

        # Card 2: Multi-Agent Paint
        card_ai = self._make_card(parent)
        ttk.Label(card_ai, text="2. Multi-Agent Tự động vẽ theo Ảnh mẫu", style="Title.TLabel").pack(
            anchor="w", pady=(0, 6)
        )
        opts_row = tk.Frame(card_ai, bg="#162033")
        opts_row.pack(fill="x", pady=(0, 8))

        tk.Label(opts_row, text="Chế độ:", bg="#162033", fg="#cbd5e1", font=("Segoe UI", 9)).pack(
            side="left", padx=(0, 4)
        )
        self.detail_var = tk.StringVar(value="hybrid_cv")
        ttk.Combobox(
            opts_row,
            textvariable=self.detail_var,
            values=("hybrid_cv", "detailed", "ai_sketch"),
            state="readonly",
            width=10,
        ).pack(side="left", padx=(0, 10))

        tk.Label(opts_row, text="Vòng kiểm chứng:", bg="#162033", fg="#cbd5e1", font=("Segoe UI", 9)).pack(
            side="left", padx=(0, 4)
        )
        self.refine_var = tk.IntVar(value=3)
        tk.Spinbox(
            opts_row,
            from_=0,
            to=5,
            textvariable=self.refine_var,
            width=3,
            bg="#0d1526",
            fg="#f1f5f9",
            buttonbackground="#334155",
            relief="flat",
        ).pack(side="left", padx=(0, 10))

        self.critic_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opts_row,
            text="Tự kiểm chứng & vẽ bù",
            variable=self.critic_var,
            bg="#162033",
            fg="#e2e8f0",
            selectcolor="#0d1526",
            activebackground="#162033",
            activeforeground="#e2e8f0",
            font=("Segoe UI", 9),
        ).pack(side="left")

        ai_btn_row = tk.Frame(card_ai, bg="#162033")
        ai_btn_row.pack(fill="x")
        self._make_btn(
            ai_btn_row,
            "▶ Bắt đầu AI Vẽ trên Paint",
            self._run_multi_agent_paint,
            bg="#10b981",
            fg="#022c22",
        ).pack(side="left", padx=(0, 8))
        self._make_btn(
            ai_btn_row,
            "■ Dừng AI (hoặc nhấn Esc)",
            self._stop_ai,
            bg="#ef4444",
            fg="#ffffff",
        ).pack(side="left")

        # Card 3: Hieu chuan Paint
        card_ctrl = self._make_card(parent, pady=(0, 0))
        ttk.Label(card_ctrl, text="3. Hiệu chuẩn & Tiện ích Paint", style="Title.TLabel").pack(
            anchor="w", pady=(0, 6)
        )
        btn_row = tk.Frame(card_ctrl, bg="#162033")
        btn_row.pack(fill="x")
        self._make_btn(
            btn_row, "Mở Paint & Đo Canvas", self._run_calibrate, bg="#38bdf8", fg="#082f49"
        ).pack(side="left", padx=(0, 6))
        self._make_btn(btn_row, "Vẽ thử kiểm chuẩn", self._run_test_draw, bg="#334155").pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(btn_row, "Undo (Ctrl+Z)", self._run_undo, bg="#475569").pack(side="left")

        self.canvas_info_var = tk.StringVar(value="Canvas: Chưa đo")
        tk.Label(
            card_ctrl,
            textvariable=self.canvas_info_var,
            bg="#162033",
            fg="#94a3b8",
            anchor="w",
            font=("Consolas", 9),
        ).pack(fill="x", pady=(6, 0))

    def _make_btn(self, parent, text, cmd, bg="#334155", fg="#f8fafc", padx=10, pady=5):
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=fg,
            activebackground=bg,
            activeforeground=fg,
            relief="flat",
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
            padx=padx,
            pady=pady,
        )

    def _set_goal_text(self, text: str):
        self.goal_text.delete("1.0", "end")
        self.goal_text.insert("1.0", text)

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        if self._busy and self._hud_mode == "paint":
            self.hud.update_status(
                {
                    "phase": "PAINT",
                    "milestone": "Paint Studio đang thực thi...",
                    "detail": msg,
                }
            )

        def _append():
            self.log_text.configure(state="normal")
            self.log_text.insert("1.0", f"[{ts}] {msg}\n")
            self.log_text.configure(state="disabled")

        self.root.after(0, _append)

    def _update_milestones_ui(self, milestones: list[dict], active_idx: int, completed_set: set[int]):
        lines = []
        for idx, m in enumerate(milestones):
            if idx in completed_set:
                mark = "✓"
            elif idx == active_idx:
                mark = "▶"
            else:
                mark = "○"
            lines.append(f"[{mark}] {idx + 1}. {m.get('title', '')}")

        def _apply():
            self.milestones_text.configure(state="normal")
            self.milestones_text.delete("1.0", "end")
            self.milestones_text.insert("1.0", "\n".join(lines))
            self.milestones_text.configure(state="disabled")

        self.root.after(0, _apply)

    def _update_answer_ui(self, text: str):
        def _apply():
            self.answer_text.configure(state="normal")
            self.answer_text.delete("1.0", "end")
            self.answer_text.insert("1.0", text or "")
            self.answer_text.configure(state="disabled")

        self.root.after(0, _apply)

    def _copy_answer(self):
        content = self.answer_text.get("1.0", "end").strip()
        if not content:
            self.log("Chưa có nội dung kết quả để copy.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self.log("Đã copy kết quả vào Clipboard.")

    def _refresh_atlas_combo(self):
        profiles = self.ui_memory.list_profiles()
        self._atlas_id_map = {}
        labels = []
        for p in profiles:
            disp = f"{p['appName']} [{p['windowKeyword']}] ({p['elementsCount']} nút)"
            labels.append(disp)
            self._atlas_id_map[disp] = p["id"]
        self.atlas_combo["values"] = labels if labels else ["(Chưa học app nào)"]
        if labels:
            self.atlas_var.set(labels[0])
        else:
            self.atlas_var.set("(Chưa học app nào)")

    def _learn_ui_reference_dialog(self):
        key = self.api_var.get().strip()
        groq_key = self.groq_var.get().strip()
        if not key and not groq_key:
            messagebox.showwarning("Thiếu API Key", "Vui lòng nhập ít nhất 1 API Key (Gemini hoặc Groq) trước.")
            return
        img_path = filedialog.askopenfilename(
            title="Chọn ảnh giao diện mẫu của ứng dụng (Zalo, Messenger...)",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.bmp"), ("All files", "*.*")],
        )
        if not img_path:
            return
        base_guess = os.path.splitext(os.path.basename(img_path))[0].split("_")[0]
        kw = simpledialog.askstring(
            "Nhận diện cửa sổ ứng dụng",
            "Nhập từ khóa tiêu đề cửa sổ ứng dụng (VD: Zalo, Messenger, CapCut):",
            initialvalue=base_guess if base_guess.isalpha() else "Zalo",
            parent=self.root,
        )
        if not kw or not kw.strip():
            return
        kw_clean = kw.strip()
        self._save_api_key()
        self.log(f"Đang phân tích ảnh giao diện mẫu cho '{kw_clean}'...")

        def _task():
            res = self.ui_memory.learn_from_reference_image(
                api_key=key,
                image_path=img_path,
                window_keyword=kw_clean,
                app_name=kw_clean,
            )
            self.root.after(0, self._refresh_atlas_combo)
            self.log(
                f"Đã học xong giao diện '{res['profile']['appName']}' ({res['model_used']}): "
                f"lưu {res['elements_count']} vùng/nút vào ui_atlas.json!"
            )

        self._run_in_thread(_task)

    def _delete_ui_memory_profile(self):
        sel = self.atlas_var.get()
        pid = self._atlas_id_map.get(sel)
        if not pid:
            self.log("Chưa có hồ sơ UI mẫu nào để xóa.")
            return
        if self.ui_memory.delete_profile(pid):
            self._refresh_atlas_combo()
            self.log(f"Đã xóa hồ sơ UI Memory: {sel}")

    def _confirm_on_ui_thread(
        self, reason: str, action: dict, re_minimize: bool, reshow_hud: bool = False
    ) -> bool:
        ev = threading.Event()
        holder = {"approved": False}

        def _prompt():
            if reshow_hud:
                self.hud.hide()
            try:
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            except Exception:
                pass
            detail = (
                f"Hành động: {action.get('action')}\n"
                f"Mục tiêu: {action.get('target') or action.get('command') or action.get('path') or action.get('note') or '(trên màn hình)'}\n\n"
                f"Lý do cảnh báo: {reason}\n\n"
                "Bạn có cho phép AI thực hiện thao tác này không?"
            )
            holder["approved"] = bool(messagebox.askyesno("Safety Gate — Xác nhận hành động", detail))
            if holder["approved"] and re_minimize:
                try:
                    self.root.iconify()
                except Exception:
                    pass
            if holder["approved"] and reshow_hud:
                self.hud.show(title="taolatrieu1234 • Đa năng")
            ev.set()

        self.root.after(0, _prompt)
        ev.wait()
        if holder["approved"] and re_minimize:
            time.sleep(0.35)
        return holder["approved"]

    def _toggle_key(self):
        self.api_entry.configure(show="" if self.api_entry.cget("show") == "*" else "*")

    def _toggle_groq_key(self):
        self.groq_entry.configure(show="" if self.groq_entry.cget("show") == "*" else "*")

    def _save_api_key(self):
        gemini_key = self.api_var.get().strip()
        groq_key = self.groq_var.get().strip()
        self.config["geminiApiKey"] = gemini_key
        self.config["groqApiKey"] = groq_key
        save_config(self.config)
        self.gemini.set_groq_api_key(groq_key)
        self.log("Đã lưu API Key (Gemini & Groq) vào config.json.")

    def _test_api(self):
        key = self.api_var.get().strip()
        if not key:
            messagebox.showwarning("Thiếu API Key", "Vui lòng nhập Gemini API Key trước.")
            return
        self._save_api_key()
        self.log("Đang kiểm tra kết nối Gemini API (bản nhẹ Flash Lite)...")

        def _worker():
            try:
                res = self.gemini.test_connection(key, lightweight=True)
                self.log(f"Kết nối Gemini thành công (model: {res['model_used']}).")
            except Exception as exc:
                self.log(f"Lỗi Gemini API: {exc}")

        threading.Thread(target=_worker, daemon=True).start()

    def _test_groq_api(self):
        groq_key = self.groq_var.get().strip()
        if not groq_key:
            messagebox.showwarning("Thiếu API Key", "Vui lòng nhập Groq API Key trước.")
            return
        self._save_api_key()
        self.log("Đang kiểm tra 3 model Groq (gpt-oss-120b, gpt-oss-20b, qwen3.8-27b)...")

        def _worker():
            try:
                res = self.gemini.check_groq_models(groq_key)
                parts = [
                    f"{r['model']}={'OK' if r['ok'] else r['detail']}"
                    for r in res["results"]
                ]
                self.log(
                    f"Kết quả kiểm tra Groq ({res['ok_count']}/{res['total']} OK): "
                    + " | ".join(parts)
                )
            except Exception as exc:
                self.log(f"Lỗi Groq API: {exc}")

        threading.Thread(target=_worker, daemon=True).start()

    def _run_in_thread(self, fn, restore_window: bool = False):
        if self._busy:
            self.log("Đang có tác vụ khác chạy, vui lòng đợi hoặc nhấn Dừng...")
            return
        self._busy = True
        self._stop_event.clear()

        def _wrap():
            try:
                fn()
            except Exception as exc:
                self.log(f"Lỗi: {exc}")
            finally:
                self._busy = False
                self._hud_mode = None
                self.hud.hide()
                if restore_window:
                    def _restore():
                        try:
                            self.root.deiconify()
                            self.root.lift()
                        except Exception:
                            pass

                    self.root.after(0, _restore)

        threading.Thread(target=_wrap, daemon=True).start()

    def _stop_ai(self):
        self._stop_event.set()
        self.log("Đã gửi tín hiệu dừng khẩn cấp (Stop Event)...")

    def _run_general_agent(self):
        key = self.api_var.get().strip()
        groq_key = self.groq_var.get().strip()
        goal = self.goal_text.get("1.0", "end").strip()
        if not key and not groq_key:
            messagebox.showwarning("Thiếu API Key", "Vui lòng nhập ít nhất 1 API Key (Gemini hoặc Groq) trước.")
            return
        if not goal:
            messagebox.showwarning("Thiếu yêu cầu", "Vui lòng nhập nội dung yêu cầu cho AI.")
            return

        policy_mode = self.policy_var.get()
        try:
            max_steps = max(1, min(35, int(self.max_steps_var.get())))
        except Exception:
            max_steps = 15
        auto_minimize = bool(self.auto_minimize_var.get())
        show_hud = bool(self.show_hud_var.get())
        lazy_vision = bool(self.lazy_vision_var.get())

        self.config["geminiApiKey"] = key
        self.config["groqApiKey"] = groq_key
        self.config["lastGoal"] = goal
        self.config["policyMode"] = policy_mode
        self.config["maxSteps"] = max_steps
        self.config["autoMinimize"] = auto_minimize
        self.config["showHud"] = show_hud
        self.config["lazyVision"] = lazy_vision
        save_config(self.config)
        self.gemini.set_groq_api_key(groq_key)

        self._update_answer_ui("Đang xử lý...")
        if show_hud and not self._busy:
            self._hud_mode = "general"
            self.hud.show(title="taolatrieu1234 • Đa năng")

        excluded_hwnds = [h for h in (self._get_top_hwnd(), self.hud.get_hwnd()) if h]
        if auto_minimize and policy_mode != "dry_run":
            self.root.iconify()

        def _task():
            if auto_minimize and policy_mode != "dry_run":
                time.sleep(0.4)
            res = self.general_orchestrator.run(
                api_key=key,
                user_goal=goal,
                policy_mode=policy_mode,
                max_steps=max_steps,
                exclude_hwnd=excluded_hwnds,
                stop_event=self._stop_event,
                log_fn=self.log,
                on_milestones=self._update_milestones_ui,
                on_answer=self._update_answer_ui,
                on_status=self.hud.update_status if show_hud else None,
                confirm_fn=lambda reason, act: self._confirm_on_ui_thread(
                    reason,
                    act,
                    re_minimize=(auto_minimize and policy_mode != "dry_run"),
                    reshow_hud=show_hud,
                ),
                lazy_vision=lazy_vision,
            )
            final_txt = res.get("answer") or res.get("finalReply") or "(Đã xong)"
            if res.get("finalReply") and res.get("answer") and res["finalReply"] not in res["answer"]:
                final_txt = f"{res['answer']}\n\n--- Kết luận ---\n{res['finalReply']}"
            self._update_answer_ui(final_txt)
            self.log(f"Kết thúc tác vụ ({res.get('steps_executed', 0)} bước): {res.get('finalReply', '')}")

        self._run_in_thread(_task, restore_window=auto_minimize)

    # ---- Tab 2: Paint Studio (Giu nguyen chuc nang cu) ----
    def _pick_image(self):
        path = filedialog.askopenfilename(
            title="Chọn ảnh mẫu",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.bmp *.gif"), ("All files", "*.*")],
        )
        if not path:
            return
        self.img_path_var.set(path)
        self.config["referenceImage"] = path
        save_config(self.config)
        self._load_preview(path)
        self.log(f"Đã chọn ảnh mẫu: {os.path.basename(path)}")

    def _load_preview(self, path: str):
        if not os.path.isfile(path):
            return
        try:
            photo = tk.PhotoImage(file=path)
            w, h = photo.width(), photo.height()
            factor = max(1, max(w // 220, h // 90))
            if factor > 1:
                photo = photo.subsample(factor, factor)
            self.preview_photo = photo
            self.preview_label.configure(image=photo, text="", height=0)
        except Exception:
            self.preview_photo = None
            self.preview_label.configure(
                image="",
                text=f"Đã chọn: {os.path.basename(path)} (xem trước cần PNG/GIF; khi chạy AI hỗ trợ cả JPG/BMP)",
                height=3,
            )

    def _run_multi_agent_paint(self):
        key = self.api_var.get().strip()
        groq_key = self.groq_var.get().strip()
        img_path = self.img_path_var.get().strip()
        if not key and not groq_key:
            messagebox.showwarning("Thiếu API Key", "Vui lòng nhập ít nhất 1 API Key (Gemini hoặc Groq) trước.")
            return
        if not img_path or not os.path.isfile(img_path):
            messagebox.showwarning("Thiếu ảnh mẫu", "Vui lòng chọn file ảnh mẫu hợp lệ.")
            return
        self._save_api_key()
        self.config["referenceImage"] = img_path
        save_config(self.config)

        detail_mode = self.detail_var.get()
        enable_critic = self.critic_var.get()
        try:
            max_refine = max(0, min(5, int(self.refine_var.get())))
        except Exception:
            max_refine = 3

        def _on_cal(hwnd, box, method):
            self.paint_hwnd = hwnd
            self.canvas_box = box
            self.root.after(
                0,
                lambda: self.canvas_info_var.set(
                    f"Canvas ({method}): left={box.left}, top={box.top}, {box.width}x{box.height}"
                ),
            )

        def _task():
            self.paint_orchestrator.run(
                api_key=key,
                reference_image_path=img_path,
                detail_mode=detail_mode,
                enable_critic=enable_critic,
                max_refine_rounds=max_refine,
                stop_event=self._stop_event,
                log_fn=self.log,
                on_canvas_calibrated=_on_cal,
            )

        if bool(self.show_hud_var.get()) and not self._busy:
            self._hud_mode = "paint"
            self.hud.show(title="taolatrieu1234 • Paint Studio")
        self._run_in_thread(_task)

    def _run_calibrate(self):
        def _task():
            self.log("Đang mở Microsoft Paint và đo vùng Canvas...")
            hwnd, box, method = self.paint.open_and_calibrate()
            self.paint_hwnd = hwnd
            self.canvas_box = box
            info = (
                f"Canvas ({method}): left={box.left}, top={box.top}, "
                f"width={box.width}, height={box.height}"
            )
            self.root.after(0, lambda: self.canvas_info_var.set(info))
            self.log(f"Hiệu chuẩn thành công! {info}")

        self._run_in_thread(_task)

    def _run_test_draw(self):
        def _task():
            if not self.paint_hwnd or not self.canvas_box:
                self.log("Chưa có Canvas, tự động mở Paint và đo trước...")
                hwnd, box, method = self.paint.open_and_calibrate()
                self.paint_hwnd = hwnd
                self.canvas_box = box
                self.root.after(
                    0,
                    lambda: self.canvas_info_var.set(
                        f"Canvas ({method}): {box.width}x{box.height}"
                    ),
                )
            self.log("Bắt đầu vẽ thử khung kiểm chuẩn + ngôi nhà...")
            self.paint.draw_calibration_pattern(
                self.paint_hwnd, self.canvas_box, log_fn=self.log
            )
            self.log("Hoàn tất vẽ thử kiểm chuẩn trên MS Paint!")

        self._run_in_thread(_task)

    def _run_undo(self):
        def _task():
            win = self.paint.find_paint_window()
            if not win:
                self.log("Không tìm thấy cửa sổ Paint để Undo.")
                return
            self.paint.undo(win["hwnd"])
            self.log("Đã gửi lệnh Undo (Ctrl+Z) tới Paint.")

        self._run_in_thread(_task)

    def _create_desktop_shortcut(self):
        try:
            generate_app_ico(ICON_PATH)
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    SHORTCUT_SCRIPT,
                ],
                capture_output=True,
                text=True,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.log(res.stdout.strip() or "Đã tạo shortcut trên Desktop!")
            messagebox.showinfo("Thành công", "Đã tạo biểu tượng app trên màn hình Desktop!")
        except Exception as exc:
            self.log(f"Không tạo được shortcut: {exc}")
            messagebox.showerror("Lỗi", f"Không tạo được shortcut:\n{exc}")


def main():
    if "--check" in sys.argv:
        print("DesktopStudioApp check OK")
        return

    win32_input.enable_dpi_awareness()
    if not os.path.isfile(ICON_PATH):
        generate_app_ico(ICON_PATH)

    root = tk.Tk()
    DesktopStudioApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
