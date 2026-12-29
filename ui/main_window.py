from __future__ import annotations

import errno
import json
import os
import queue
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

import customtkinter as ctk

import sv_ttk

from core.po_registry import PORegistry
from core.runtime_paths import prepare_runtime_paths
from core.access_control import (
    ROLE_SEMI_ADMIN_CTLK,
    ROLE_SUPER_ADMIN,
    admin_role_for_machine,
)
from core.error_logger import log_error_event
from core.kaizen_feedback import KANBAN_STATUS_CLARIFY
from core.slip_printer_engine import (
    SlipRecord,
    calculate_a4_page_count,
    ensure_layout_config_file,
    generate_preview_image,
    generate_sheet_preview_image,
    load_layout_config,
)
from ui.app_controller import APP_TITLE, AppController
from ui.app_state import AppState
from ui.components.admin_kanban_dialog import verify_and_open_admin_kanban
from ui.components.data_tab import DataTabPanel
from ui.components.deferred_splitter import DeferredSplitter
from ui.components.feedback_tab import FeedbackTabPanel
from ui.components.history_tab import HistoryTabPanel
from ui.components.layout_tab import LayoutTabPanel
from ui.components.part_master_tab import PartMasterTabPanel
from ui.components.qr_scan_tab import QRScanTabPanel
from ui.components.sidebar import SidebarPanel
from ui.preview_renderer import AsyncPreviewRenderer

ctk.set_default_color_theme("green")

# Tên thuộc tính -> (tiêu đề, lớp giao diện), đúng thứ tự hiển thị sau tab dữ liệu.
_LAZY_TABS = {
    "layout_tab": ("Chỉnh sửa Layout PDF", LayoutTabPanel),
    "history_tab": ("📊 Lịch sử Đăng ký EDI", HistoryTabPanel),
    "qr_tab": ("📷 Quét QR", QRScanTabPanel),
    "part_master_tab": ("📋 Master Linh Kiện", PartMasterTabPanel),
    "feedback_tab": ("💡 Đề xuất Cải tiến", FeedbackTabPanel),
}


class SlipPrinterApp(ctk.CTk):
    # _drain_event_queue() nhận kết quả tra cứu nền từ AppController / HistoryTabPanel
    supports_background_lookup = True

    def __init__(self):
        super().__init__()
        self.access_blocked = False
        self.title(APP_TITLE)
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        target_w = min(1400, max(1000, screen_w - 60))
        target_h = min(900, max(700, screen_h - 80))
        pos_x = max(0, (screen_w - target_w) // 2)
        pos_y = max(0, (screen_h - target_h) // 2)
        self.geometry(f"{target_w}x{target_h}+{pos_x}+{pos_y}")
        self.minsize(1000, 700)

        # 1. Khởi tạo State & Controller
        self.app_state = AppState(self)
        self.controller = AppController(self.app_state)
        self.controller.set_view(self)
        self.title(f"{APP_TITLE} — {self.controller.version_label()}")

        # 1.1 Cổng kiểm soát truy cập ban đầu (Chặn mở UI nếu user chưa đăng ký/bị khóa)
        if getattr(self.app_state, "enforce_access_control", False):
            decision = self.app_state.access_registry.check_startup_access()
            self.app_state.startup_access_decision = decision
            self.app_state.current_user_profile = decision.profile
            if not decision.allowed:
                self.access_blocked = True
                try:
                    self.withdraw()
                except Exception:  # noqa: BLE001
                    pass
                messagebox.showerror(
                    f"{APP_TITLE} — Từ chối truy cập",
                    decision.reason,
                    parent=self,
                )
                return
        else:
            self.app_state.current_user_profile = self.app_state.access_registry.resolve_user()

        # 2. Tải và áp dụng cấu hình giao diện người dùng đã lưu
        self._init_theme_mode()

        icon_path = self.app_state.paths.bundle_dir / "app_icon.ico"
        if icon_path.exists():
            try:
                self.iconbitmap(str(icon_path))
            except Exception:  # noqa: BLE001
                pass

        self.sidebar_width = 360

        # 2. Xây dựng UI
        self._build_layout()

        # 2.1. Bộ kết xuất xem trước bất đồng bộ (debounce + cache + background thread)
        # Giữ UI thread luôn rảnh → không còn giật/vỡ hình trên máy yếu.
        self._preview_renderer = AsyncPreviewRenderer(
            self,
            generate_preview_image,
            sheet_render_fn=generate_sheet_preview_image,
            zoom=1.45,
            on_error=self._on_preview_error,
        )

        # Cờ "bẩn" cho tab Lịch sử: chỉ truy vấn DB khi dữ liệu thực sự thay đổi
        self._history_dirty = True

        # 3. Setup sau khi render
        self.protocol("WM_DELETE_WINDOW", self.controller.on_close)
        self._drain_job = self.after(150, self._drain_event_queue)
        self._update_job = self.after(1200, lambda: self.controller.check_for_update(automatic=True))
        self._prune_job = (
            self.after(2500, self._schedule_background_prune)
            if not os.environ.get("PYTEST_CURRENT_TEST")
            else None
        )
        self._integrity_job = (
            self.after(5000, self._schedule_registry_integrity_check)
            if not os.environ.get("PYTEST_CURRENT_TEST")
            else None
        )
        self.after(600, self._dispatch_pc0575_feedback_background)
        # Chỉ mở Cẩm nang Hướng dẫn Trực quan khi người dùng bấm nút '💡 Hướng dẫn' hoặc nhấn phím F1
        self._tutorial_prompt_job = None
        self._user_guide_window = None
        self.bind("<F1>", lambda _e: self.open_user_guide())

    def destroy(self) -> None:
        if getattr(self, "_is_destroyed", False):
            return
        self._is_destroyed = True
        try:
            if hasattr(self, "_drain_job"):
                self.after_cancel(self._drain_job)
            if hasattr(self, "_update_job"):
                self.after_cancel(self._update_job)
            if getattr(self, "_prune_job", None):
                self.after_cancel(self._prune_job)
            if getattr(self, "_integrity_job", None):
                self.after_cancel(self._integrity_job)
            if hasattr(self, "_tutorial_prompt_job") and self._tutorial_prompt_job:
                self.after_cancel(self._tutorial_prompt_job)
            if hasattr(self, "_user_guide_window") and self._user_guide_window is not None:
                try:
                    self._user_guide_window.destroy()
                except Exception:
                    pass
                self._user_guide_window = None
            if hasattr(self, "_tutorial_overlay") and self._tutorial_overlay is not None:
                try:
                    self._tutorial_overlay.destroy()
                except Exception:
                    pass
                self._tutorial_overlay = None
            if hasattr(self, "_preview_renderer") and self._preview_renderer is not None:
                try:
                    self._preview_renderer.cancel()
                except Exception:
                    pass
            if hasattr(self, "app_state") and hasattr(self.app_state, "po_registry"):
                self.app_state.po_registry.close()
            if hasattr(self, "app_state") and hasattr(self.app_state, "part_master"):
                self.app_state.part_master.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            super().destroy()
        except Exception:
            pass


    def _build_layout(self) -> None:
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.splitter = DeferredSplitter(self)
        self.splitter.grid(row=0, column=0, sticky="nsew", padx=16, pady=12)

        sidebar_host = ctk.CTkFrame(self.splitter, corner_radius=14, fg_color=("gray94", "gray14"))
        sidebar_host.grid_rowconfigure(0, weight=1)
        sidebar_host.grid_columnconfigure(0, weight=1)
        self.sidebar = SidebarPanel(sidebar_host, self.controller, corner_radius=14, fg_color=("gray94", "gray14"))
        self.sidebar.grid(row=0, column=0, sticky="nsew")

        content = ctk.CTkFrame(self.splitter, corner_radius=14)

        self.splitter.add(sidebar_host, weight=0)
        self.splitter.add(content, weight=1)

        self._build_content(content)
        self.after(120, self._apply_splitter_width)

    def _build_content(self, parent: ctk.CTkFrame) -> None:
        parent.grid_rowconfigure(1, weight=1)
        parent.grid_columnconfigure(0, weight=1)

        # Header
        header = ctk.CTkFrame(parent, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(10, 4))
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(header, textvariable=self.app_state.summary_var, font=ctk.CTkFont(size=20, weight="bold")).grid(
            row=0, column=0, sticky="w"
        )
        status_row = ctk.CTkFrame(header, fg_color="transparent")
        status_row.grid(row=1, column=0, sticky="w", pady=(3, 0))

        is_offline = getattr(self.app_state.paths, "is_offline_fallback", False)
        db_badge_text = "🔴 Mất kết nối LAN (Khóa tự sinh PO)" if is_offline else "🟢 LAN DB Đã kết nối"
        db_badge_fg = ("#FEE2E2", "#7F1D1D") if is_offline else ("#D1FAE5", "#064E3B")
        db_badge_text_color = ("#DC2626", "#FCA5A5") if is_offline else ("#059669", "#6EE7B7")
        self.db_status_badge = ctk.CTkLabel(
            status_row,
            text=db_badge_text,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=db_badge_fg,
            text_color=db_badge_text_color,
            corner_radius=4,
            padx=6,
            pady=1,
        )
        self.db_status_badge.pack(side="left", padx=(0, 8))

        ctk.CTkLabel(status_row, textvariable=self.app_state.status_var, font=ctk.CTkFont(size=12), text_color=("gray40", "gray60")).pack(
            side="left"
        )

        preview_controls = ctk.CTkFrame(header, fg_color="transparent")
        preview_controls.grid(row=0, column=1, rowspan=2, sticky="e")

        ctk.CTkLabel(preview_controls, text="Giao diện:", font=ctk.CTkFont(size=12)).grid(row=0, column=0, padx=(0, 4))
        self.theme_menu = ctk.CTkOptionMenu(
            preview_controls,
            values=["Tối 🌙", "Sáng ☀️", "Hệ thống 🖥️"],
            width=115,
            height=28,
            font=ctk.CTkFont(size=12),
            command=self._on_theme_changed,
        )
        self.theme_menu.grid(row=0, column=1, padx=(0, 10))
        self.theme_menu.set(self._get_display_theme_label(self._current_theme_mode))

        ctk.CTkLabel(preview_controls, text="Số dòng:", font=ctk.CTkFont(size=12)).grid(row=0, column=2, padx=(0, 4))
        ctk.CTkComboBox(
            preview_controls,
            values=["20", "50", "100", "200"],
            variable=self.app_state.preview_limit_var,
            width=75,
            height=28,
            command=lambda _value: self.set_records(self.app_state.records, self.app_state.selected_record_index),
        ).grid(row=0, column=3)
        self.tutorial_btn = ctk.CTkButton(
            preview_controls,
            text="💡 Hướng dẫn",
            width=120,
            height=28,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color=("#F59E0B", "#D97706"),
            hover_color=("#D97706", "#B45309"),
            text_color=("#FFFFFF", "#FFFFFF"),
            command=self.open_user_guide,
        )
        self.tutorial_btn.grid(row=1, column=0, columnspan=2, sticky="e", padx=(0, 8), pady=(4, 0))

        self.update_btn = ctk.CTkButton(
            preview_controls,
            text="Kiểm tra bản cập nhật",
            width=150,
            height=28,
            font=ctk.CTkFont(size=12),
            command=self.controller.check_for_update,
        )
        self.update_btn.grid(row=1, column=2, columnspan=2, sticky="e", pady=(4, 0))

        self._build_access_header_controls(preview_controls)

        # Notebook
        self.notebook = ttk.Notebook(parent)
        self.notebook.grid(row=1, column=0, sticky="nsew", padx=10, pady=(2, 6))

        # Tab Data
        self.data_tab = DataTabPanel(self.notebook, self.controller, corner_radius=0)
        self.notebook.add(self.data_tab, text="Dữ liệu và xem trước")
        self.data_tab.set_records(select_index=None)

        # Các tab còn lại chỉ dựng khi mở lần đầu (hoặc khi có code truy cập self.<tên tab>).
        # Lịch sử cũng chỉ nạp dữ liệu khi mở tab vì phải đọc cả bảng PO trên LAN.
        self._history_dirty = True
        self._tab_panels: dict[str, ctk.CTkFrame] = {}
        self._tab_placeholders: dict[str, ttk.Frame] = {}
        for name, (title, _panel_class) in _LAZY_TABS.items():
            placeholder = ttk.Frame(self.notebook)
            ttk.Label(placeholder, text="⏳ Đang mở...").place(relx=0.5, rely=0.5, anchor="center")
            self._tab_placeholders[name] = placeholder
            self.notebook.add(placeholder, text=title)

        # Tự động nạp lại khi chuyển tab
        self.notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed)

        # Footer
        footer = ctk.CTkFrame(parent, corner_radius=12)
        footer.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 6))
        footer.grid_columnconfigure(0, weight=1)

        self.progress = ctk.CTkProgressBar(footer, height=10)
        self.progress.grid(row=0, column=0, sticky="ew", padx=14, pady=(6, 3))
        self.progress.set(0)

        self.log_box = ctk.CTkTextbox(footer, height=45, font=ctk.CTkFont(size=11))
        self.log_box.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 6))
        self.log_box.insert("1.0", "Ứng dụng đã khởi động.\n")
        self.log_box.configure(state="disabled")

    # --- TAB DỰNG KHI CẦN ---

    def built_tab(self, name: str) -> ctk.CTkFrame | None:
        """Return the tab panel if it has been built, without building it."""
        return self._tab_panels.get(name)

    def _ensure_tab(self, name: str) -> ctk.CTkFrame:
        panel = self._tab_panels.get(name)
        if panel is not None:
            return panel
        title, panel_class = _LAZY_TABS[name]
        placeholder = self._tab_placeholders[name]
        panel = panel_class(self.notebook, self.controller, corner_radius=0)
        self._tab_panels[name] = panel
        if name == "layout_tab":
            panel.refresh_tree()
            panel.sync_option_ui()
            panel.sync_paper_target_ui(self.app_state.paper_size_var.get())

        was_selected = self.notebook.select() == str(placeholder)
        self.notebook.insert(self.notebook.index(placeholder), panel, text=title)
        if was_selected:
            self.notebook.select(panel)
        self.notebook.forget(placeholder)
        del self._tab_placeholders[name]
        placeholder.destroy()
        return panel

    layout_tab = property(lambda self: self._ensure_tab("layout_tab"))
    history_tab = property(lambda self: self._ensure_tab("history_tab"))
    qr_tab = property(lambda self: self._ensure_tab("qr_tab"))
    part_master_tab = property(lambda self: self._ensure_tab("part_master_tab"))
    feedback_tab = property(lambda self: self._ensure_tab("feedback_tab"))

    def _apply_splitter_width(self) -> None:
        try:
            # Trước khi cửa sổ có kích thước thật, Tk ép thanh chia về 0 và không trả lại sau đó.
            if not self.splitter.winfo_ismapped() or self.splitter.winfo_width() <= self.sidebar_width:
                self.after(50, self._apply_splitter_width)
                return
            self.splitter.sashpos(0, self.sidebar_width)
        except Exception:  # noqa: BLE001, S110
            pass

    # --- MAIN VIEW PROTOCOL (AppController -> View) ---

    def append_log(self, message: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", message.rstrip() + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def set_records(self, records: list[SlipRecord], select_index: int | None = None, source: str | None = None) -> None:
        self.app_state.records = list(records)
        self.app_state.selected_record_index = 0 if not self.app_state.records else min(select_index or 0, len(self.app_state.records) - 1)
        if source:
            self.append_log(source)
        self.data_tab.set_records(select_index=self.app_state.selected_record_index if self.app_state.records else None)

    def refresh_preview_image(self) -> None:
        # Async pipeline: heavy PDF render runs off the UI thread (see AsyncPreviewRenderer).
        # Cached results apply instantly; fresh renders are debounced and applied when done.
        if hasattr(self.app_state, "split_cav_var") and self.app_state.split_cav_var.get() and not self.app_state.selected_cavs:
            self.app_state.preview_source_image = None
            self.data_tab.reset_preview_display()
            self.data_tab.preview_image_label.configure(
                text="⚠️ Đang bật 'Tách CAV' nhưng chưa chọn CAV nào.\nVui lòng chọn ít nhất một CAV hợp lệ để xem trước tem."
            )
            self.data_tab.set_qr_payload_text("")
            return

        if not self.app_state.records:
            self.app_state.preview_source_image = None
            self.data_tab.reset_preview_display()
            self.data_tab.preview_image_label.configure(text="Chưa có dữ liệu để xem trước")
            self.data_tab.set_qr_payload_text("")
            return

        template_path = Path(self.app_state.template_var.get())
        if not template_path.is_file():
            self.app_state.preview_source_image = None
            self.data_tab.reset_preview_display()
            self.data_tab.preview_image_label.configure(text="Chưa chọn PDF mẫu hợp lệ")
            return

        record_index = min(self.app_state.selected_record_index, len(self.app_state.records) - 1)
        record = self.app_state.records[record_index]
        active_cav = self.app_state.cav_var.get().strip() if hasattr(self.app_state, "cav_var") else record.cav_no
        if record.item_code.strip() == self.app_state.item_code_var.get().strip() and active_cav != record.cav_no:
            preview_record = replace(record, cav_no=active_cav)
        else:
            preview_record = record

        def _on_ready(image, _rec=record, _prev_rec=preview_record, _idx=record_index) -> None:
            # Stale guard: drop results for a selection that has since changed
            records = self.app_state.records
            if _idx >= len(records) or records[_idx] is not _rec:
                return
            self.app_state.preview_source_image = image
            self.data_tab.set_qr_payload_text(_prev_rec.qr_payload)
            self.update_preview_display()

        renderer = getattr(self, "_preview_renderer", None)
        if renderer is None:
            renderer = AsyncPreviewRenderer(
                self,
                generate_preview_image,
                sheet_render_fn=generate_sheet_preview_image,
                zoom=1.45,
                on_error=self._on_preview_error,
            )
            self._preview_renderer = renderer

        preview_mode = self.app_state.preview_mode_var.get() if hasattr(self.app_state, "preview_mode_var") else "single"
        paper_size = self.app_state.paper_size_var.get() if hasattr(self.app_state, "paper_size_var") else "A4"
        renderer.request(
            preview_record,
            template_path,
            self.app_state.layout_config,
            on_ready=_on_ready,
            preview_mode=preview_mode,
            paper_size=paper_size,
            sheet_records=list(self.app_state.records) or [preview_record],
        )

    def _on_preview_error(self, message: str) -> None:
        self.app_state.preview_source_image = None
        self.data_tab.reset_preview_display()
        self.data_tab.preview_image_label.configure(text=f"Lỗi render preview:\n{message}")
        self.append_log(f"Lỗi preview: {message}")

    def update_preview_display(self) -> None:
        self.data_tab.update_preview_display()

    def refresh_layout_tree(self, select_id: str | None = None) -> None:
        layout_tab = self.built_tab("layout_tab")
        if layout_tab is not None:
            layout_tab.refresh_tree(select_id)

    def refresh_history(self) -> None:
        self.history_tab.refresh_history()
        self._history_dirty = False

    def _on_notebook_tab_changed(self, event) -> None:
        try:
            selected_path = event.widget.select()
            for name, placeholder in self._tab_placeholders.items():
                if str(placeholder) == selected_path:
                    self.update_idletasks()  # vẽ dòng "Đang mở..." trước khi dựng tab
                    self._ensure_tab(name)
                    return  # thay tab tạm bằng tab thật sẽ phát lại sự kiện này
            selected_tab = event.widget.tab(selected_path, "text")
            if "Lịch sử" in selected_tab:
                # Chỉ truy vấn DB khi dữ liệu thực sự thay đổi (dirty flag)
                # → chuyển tab luôn mượt, không lag ngay cả trên máy yếu.
                if getattr(self, "_history_dirty", True):
                    self.refresh_history()
            elif "Quét QR" in selected_tab:
                overlay = getattr(self, "_tutorial_overlay", None)
                if not (overlay is not None and getattr(overlay, "is_active", False)):
                    self.qr_tab.focus_scan_entry()
                else:
                    overlay._raise_and_focus_overlay()
            elif "Master" in selected_tab:
                if hasattr(self, "part_master_tab"):
                    self.part_master_tab.refresh_table()
            elif "Cải tiến" in selected_tab:
                if hasattr(self, "feedback_tab"):
                    self.feedback_tab.refresh_tickets()
        except Exception as exc:  # noqa: BLE001
            self.append_log(f"Lỗi khi mở tab: {exc}")
            log_error_event("TAB_OPEN_ERROR", str(exc), error=exc)

    def _build_access_header_controls(self, preview_controls: ctk.CTkFrame) -> None:
        profile = getattr(self.app_state, "current_user_profile", None) or {}
        machine_role = admin_role_for_machine(None)
        prof_role = profile.get("role", "")
        dept = profile.get("department", "")
        disp = profile.get("vn_name") or profile.get("display_name") or profile.get("windows_username") or "Khách"

        if prof_role == ROLE_SUPER_ADMIN:
            badge_txt = f"👑 Super Admin KTCT ({profile.get('windows_username', '')})"
        elif prof_role == ROLE_SEMI_ADMIN_CTLK:
            badge_txt = f"🛡️ Semi Admin CTLK ({profile.get('windows_username', '')})"
        else:
            badge_txt = f"👤 {disp} · {dept}" if dept else f"👤 {disp}"

        self.user_role_badge = ctk.CTkLabel(
            preview_controls,
            text=badge_txt,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("gray88", "gray22"),
            corner_radius=6,
            padx=8,
            pady=2,
        )
        self.user_role_badge.grid(row=2, column=0, columnspan=2, sticky="e", padx=(0, 8), pady=(4, 0))

        is_admin = (machine_role in (ROLE_SUPER_ADMIN, ROLE_SEMI_ADMIN_CTLK)) and (
            prof_role in (ROLE_SUPER_ADMIN, ROLE_SEMI_ADMIN_CTLK)
        )
        if is_admin:
            self.admin_kanban_btn = ctk.CTkButton(
                preview_controls,
                text="🛡️ Quản trị (Kanban)",
                width=150,
                height=28,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=("#2563EB", "#1D4ED8"),
                hover_color=("#1D4ED8", "#1E40AF"),
                text_color="white",
                command=lambda: self.open_admin_kanban(initial_tab="users"),
            )
            self.admin_kanban_btn.grid(row=2, column=2, columnspan=2, sticky="e", pady=(4, 0))

        self.kaizen_clarify_alert_btn = ctk.CTkButton(
            preview_controls,
            text="",
            width=190,
            height=26,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("#F59E0B", "#B45309"),
            hover_color=("#D97706", "#92400E"),
            text_color="white",
            command=lambda: self.open_admin_kanban(initial_tab="kaizen"),
        )
        # Shown dynamically only on PC0575 when unclear tickets await clarification

    def open_admin_kanban(self, *, initial_tab: str = "users", ticket_id: str | None = None) -> None:
        profile = self.controller._current_user_profile()
        verify_and_open_admin_kanban(
            self,
            self.app_state.access_registry,
            self.app_state.kaizen_store,
            profile,
            on_users_changed=self._on_admin_users_changed,
            initial_tab=initial_tab,
            highlight_ticket_id=ticket_id,
        )

    def _on_admin_users_changed(self) -> None:
        self.app_state.current_user_profile = self.app_state.access_registry.resolve_user()
        self.controller.request_item_lookup()

    def _dispatch_pc0575_feedback_background(self) -> None:
        if getattr(self, "_is_destroyed", False) or getattr(self, "access_blocked", False):
            return
        dispatcher = getattr(self.app_state, "pc0575_dispatcher", None)
        if dispatcher is None or not dispatcher.is_pc0575_station():
            return
        try:
            newly_dispatched = dispatcher.dispatch_pending()
            tickets = self.app_state.kaizen_store.load_all_tickets()
            unclear = [t for t in tickets if t.get("kanban_status") == KANBAN_STATUS_CLARIFY]
            if hasattr(self, "kaizen_clarify_alert_btn"):
                if unclear:
                    self.kaizen_clarify_alert_btn.configure(
                        text=f"⚠️ {len(unclear)} Đề xuất cần hỏi làm rõ"
                    )
                    self.kaizen_clarify_alert_btn.grid(row=3, column=0, columnspan=4, sticky="e", pady=(4, 0))
                else:
                    self.kaizen_clarify_alert_btn.grid_remove()
            newly_unclear = [t for t in newly_dispatched if t.get("kanban_status") == KANBAN_STATUS_CLARIFY]
            if newly_unclear and not getattr(self, "_pc0575_clarify_notified", False):
                self._pc0575_clarify_notified = True
                titles = "\n".join(f"• [{t['ticket_id']}] {t['title']} ({t['sender_email']})" for t in newly_unclear[:3])
                messagebox.showwarning(
                    f"{APP_TITLE} — Thông báo PC0575",
                    f"Có {len(newly_unclear)} Đề xuất Cải tiến mới cần AI/Admin xác nhận thêm thông tin:\n\n"
                    f"{titles}\n\n"
                    "👉 Mở '🛡️ Quản trị (Kanban) -> Vé Đề xuất Cải tiến' để xem câu hỏi & dựng sẵn thư hỏi đáp Re: gửi người dùng.",
                    parent=self,
                )
        except Exception:  # noqa: BLE001
            pass

    def _schedule_background_prune(self) -> None:
        """Prune old app/backup folders off the UI thread after startup instead of blocking update restarts."""
        if getattr(self, "_is_destroyed", False) or getattr(self, "access_blocked", False):
            return
        paths = self.app_state.paths

        def _worker() -> None:
            try:
                from updater.app_updates import ApplicationUpdateError, application_install_root, prune_old_versions

                app_root = application_install_root(paths.installation_dir)
                prune_old_versions(app_root, paths)
            except (ApplicationUpdateError, OSError):
                pass
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_worker, daemon=True, name="inphieuhienvat-bg-prune").start()

    def _schedule_registry_integrity_check(self) -> None:
        """Scan the shared PO database off the UI thread, at most once per day on each machine.

        The scan holds a read lock that delays writers on every other machine, hence the daily cap.
        """
        if getattr(self, "_is_destroyed", False) or getattr(self, "access_blocked", False):
            return
        registry = self.app_state.po_registry
        if not registry.is_network:
            return
        marker = self.app_state.paths.data_dir / "registry_integrity_ok.txt"
        today = datetime.now().date().isoformat()
        event_queue = self.app_state.event_queue

        def _worker() -> None:
            try:
                if marker.is_file() and marker.read_text(encoding="utf-8").strip() == today:
                    return
                for _attempt in range(3):
                    verdict = registry.check_integrity()
                    if verdict is True:
                        marker.write_text(today, encoding="utf-8")
                        return
                    if verdict is False:
                        event_queue.put(("registry_corrupt", None))
                        return
                    if getattr(self, "_is_destroyed", False):
                        return
                    time.sleep(60)
            except Exception as exc:  # noqa: BLE001
                log_error_event("REGISTRY_INTEGRITY_CHECK_ERROR", str(exc), error=exc)

        threading.Thread(target=_worker, daemon=True, name="po-registry-integrity").start()

    def on_generation_start(self) -> None:
        self.sidebar.set_generate_button_state("disabled")
        self.progress.set(0)
        self.app_state.status_var.set("Đang tạo PDF...")

    def confirm_export_new_only(
        self,
        *,
        previously_exported: int,
        repeated_in_list: int,
        new_count: int,
    ) -> bool:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Một số tem đã được xuất")
        dialog.transient(self)
        dialog.resizable(False, False)
        dialog.grab_set()

        width, height = 520, 270
        x = self.winfo_rootx() + (self.winfo_width() - width) // 2
        y = self.winfo_rooty() + (self.winfo_height() - height) // 2
        dialog.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        dialog.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            dialog,
            text="Có dòng trùng với tem đã xuất",
            font=ctk.CTkFont(size=18, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=22, pady=(20, 8))
        ctk.CTkLabel(
            dialog,
            text=(
                f"Phát hiện {previously_exported} tem đã xuất trước đó (tô đỏ) và "
                f"{repeated_in_list} dòng bị lặp trong danh sách hiện tại.\n\n"
                f"👉 Bấm nút màu xanh 'Chỉ xuất {new_count} tem mới' để phần mềm tự động "
                f"bỏ qua các dòng cũ và chỉ tạo file PDF cho đúng {new_count} tem mới."
            ),
            justify="left",
            anchor="w",
            wraplength=470,
        ).grid(row=1, column=0, sticky="ew", padx=22, pady=(0, 16))

        result = {"export": False}
        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.grid(row=2, column=0, sticky="e", padx=22, pady=(0, 18))
        ctk.CTkButton(
            buttons,
            text="Hủy",
            width=90,
            fg_color="gray65",
            hover_color="gray55",
            command=dialog.destroy,
        ).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            buttons,
            text=f"Chỉ xuất {new_count} tem mới",
            width=190,
            command=lambda: (result.update(export=True), dialog.destroy()),
        ).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        self.wait_window(dialog)
        return result["export"]

    def show_duplicate_export_info(self, message: str) -> None:
        messagebox.showinfo("Không có tem mới", message, parent=self)

    def auto_commit_form(self) -> bool:
        return self.data_tab.auto_commit_form()

    def _drain_event_queue(self) -> None:
        while True:
            try:
                event_type, payload = self.app_state.event_queue.get_nowait()
            except queue.Empty:
                break

            if event_type == "progress":
                current, total, message = payload
                ratio = 0 if total <= 0 else min(max(current / total, 0), 1)
                self.progress.set(ratio)
                self.app_state.status_var.set(message)
                self.append_log(message)
            elif event_type == "success":
                if isinstance(payload, tuple) and len(payload) >= 3:
                    output_path, record_count, exported_records = payload[0], payload[1], payload[2]
                else:
                    output_path, record_count = payload
                    exported_records = None
                paper_size = self.app_state.paper_size_var.get() if hasattr(self.app_state, "paper_size_var") else "A4"
                page_count = calculate_a4_page_count(record_count, paper_size=paper_size)
                self.app_state.generated_output_path = Path(output_path)
                self.progress.set(1)
                self.app_state.status_var.set(f"Hoàn tất. Đã tạo {record_count} tem trên {page_count} trang {paper_size}.")
                self.app_state.output_name_var.set(self.app_state._default_output_name())
                self.append_log(f"Hoàn tất: {output_path} ({page_count} trang {paper_size})")
                self._history_dirty = True
                try:
                    self.controller.on_pdf_export_completed(
                        exported_records=exported_records,
                        output_path=Path(output_path),
                        record_count=int(record_count),
                        page_count=int(page_count),
                        paper_size=str(paper_size),
                    )
                except Exception:  # noqa: BLE001
                    pass
                messagebox.showinfo(
                    APP_TITLE,
                    f"🎉 TẠO FILE PDF THÀNH CÔNG!\n\n"
                    f"- Số lượng tem: {record_count} tem\n"
                    f"- Quy cách in: {page_count} trang {paper_size}\n"
                    f"- Vị trí lưu: {output_path}\n\n"
                    "👉 Các dòng tem vừa xuất đã được tự động dọn khỏi bảng chờ in.\n"
                    "Bạn có thể nhấn nút 'Mở PDF vừa tạo' ở thanh bên trái để xem hoặc in trực tiếp.",
                )
                self.sidebar.set_generate_button_state("normal")
            elif event_type == "error":
                self.progress.set(0)
                self.app_state.status_var.set("Tạo PDF thất bại")
                self.append_log(f"Lỗi: {payload}")
                messagebox.showerror(
                    APP_TITLE,
                    f"❌ Quá trình tạo file PDF thất bại:\n{payload}\n\n"
                    "👉 Hướng dẫn khắc phục:\n"
                    "1. Đóng file PDF đích nếu đang mở trong Adobe Acrobat / trình duyệt.\n"
                    "2. Kiểm tra quyền ghi dữ liệu vào thư mục đầu ra.\n"
                    "3. Đảm bảo file PDF mẫu hợp lệ và không bị hỏng.",
                )
                self.sidebar.set_generate_button_state("normal")
            elif event_type == "inspection_ready":
                # Chạy ngoài vòng lặp này: xử lý có thể mở hộp thoại và không được chặn các sự kiện khác
                self.after(1, lambda p=payload: self.controller.on_inspection_ready(p))
            elif event_type == "history_ready":
                if not self.history_tab.on_history_ready(payload):
                    self._history_dirty = True
            elif event_type == "registry_corrupt":
                self.app_state.status_var.set("❌ Cơ sở dữ liệu PO trên LAN bị lỗi. Đã khóa sinh PO và xuất PDF.")
                self.append_log("Kiểm tra nền phát hiện cơ sở dữ liệu PO trên LAN bị lỗi. Đã khóa mọi thao tác ghi.")
                self.after(
                    1,
                    lambda: messagebox.showerror(
                        APP_TITLE,
                        "Cơ sở dữ liệu PO dùng chung trên LAN bị lỗi.\n\n"
                        "Phần mềm đã khóa sinh PO và xuất PDF để tránh trùng số.\n"
                        "👉 Vui lòng báo quản trị viên, không tự xóa tệp dữ liệu.",
                        parent=self,
                    ),
                )
            elif event_type == "duplicate_race":
                self.progress.set(0)
                self.app_state.status_var.set("Có tem vừa được xuất trên máy khác")
                self.append_log(f"Tem vừa được đăng ký từ máy khác: {payload}")
                messagebox.showinfo(
                    "Tem vừa được xuất trên máy khác",
                    "Một máy khác đã xuất một trong các tem này sau khi bạn kiểm tra.\n\n"
                    "Chưa tạo PDF. Bấm Tạo PDF lần nữa để kiểm tra lại; ứng dụng sẽ bỏ qua tem đã xuất.\n\n"
                    f"Chi tiết: {payload}",
                    parent=self,
                )
                self.sidebar.set_generate_button_state("normal")
            elif event_type == "update_available":
                candidate, app_root, automatic = payload
                self.app_state.update_check_running = False
                if candidate is None:
                    self.app_state.status_var.set("Bạn đang dùng phiên bản mới nhất.")
                    if not automatic:
                        messagebox.showinfo(
                            APP_TITLE,
                            "Bạn đang sử dụng phiên bản mới nhất của phần mềm.\n\nHiện tại không có bản cập nhật nào mới hơn.",
                        )
                elif messagebox.askyesno(
                    "Phát hiện bản cập nhật mới",
                    f"Đã có phiên bản mới ({candidate.version}) sẵn sàng cài đặt!\n\n"
                    f"📋 Nội dung cập nhật:\n{candidate.notes or 'Không có ghi chú phát hành.'}\n\n"
                    "👉 Bạn có muốn tự động tải về và nâng cấp ứng dụng ngay bây giờ không?",
                ):
                    self.app_state.update_check_running = True
                    self.controller.start_update_install(candidate, app_root)
            elif event_type == "update_success":
                if isinstance(payload, tuple) and len(payload) >= 3:
                    state, app_root, stats = payload[0], payload[1], payload[2]
                else:
                    state, app_root = payload
                    stats = {}
                self.app_state.update_check_running = False
                if isinstance(stats, dict) and stats.get("mode") == "delta":
                    dl_kb = stats.get("downloaded_bytes", 0) / 1024.0
                    reused = stats.get("reused_files", 0)
                    total = stats.get("total_files", 0)
                    self.append_log(f"Delta Update: tái sử dụng {reused}/{total} file cục bộ, tải {dl_kb:.1f} KiB.")
                self.app_state.status_var.set(f"Đã kích hoạt bản {state['version']}. Đang khởi động lại...")
                from updater.app_updates import launch_activated_update
                try:
                    launch_activated_update(app_root, current_pid=os.getpid())
                    self.controller.on_close()
                    try:
                        if sys.stdout:
                            sys.stdout.flush()
                        if sys.stderr:
                            sys.stderr.flush()
                    except Exception:  # noqa: BLE001
                        pass
                    if not os.environ.get("PYTEST_CURRENT_TEST"):
                        os._exit(0)
                    return
                except Exception as exc:  # noqa: BLE001
                    messagebox.showerror(
                        APP_TITLE,
                        f"Đã cài đặt bản cập nhật thành công nhưng phần mềm chưa thể tự động khởi động lại:\n{exc}\n\n"
                        "👉 Hướng dẫn: Vui lòng đóng ứng dụng và mở lại phần mềm thủ công.",
                    )
            elif event_type == "update_error":
                detail, automatic = payload
                self.app_state.update_check_running = False
                self.app_state.status_var.set("Kiểm tra/cài cập nhật không thành công.")
                self.append_log(f"Lỗi cập nhật: {detail}")
                if not automatic:
                    messagebox.showerror(
                        APP_TITLE,
                        f"Quá trình tải hoặc cài đặt bản cập nhật thất bại:\n{detail}\n\n"
                        "👉 Hướng dẫn: Vui lòng kiểm tra lại kết nối mạng nội bộ hoặc liên hệ kỹ thuật viên hỗ trợ.",
                    )

        self.after(150, self._drain_event_queue)

    def _init_theme_mode(self) -> None:
        saved_mode = self._load_theme_setting()
        self._current_theme_mode = saved_mode
        self._apply_theme_mode(saved_mode, persist=False)

    def _get_display_theme_label(self, mode: str) -> str:
        mapping = {
            "Dark": "Tối 🌙",
            "Light": "Sáng ☀️",
            "System": "Hệ thống 🖥️",
        }
        return mapping.get(mode, "Hệ thống 🖥️")

    def _on_theme_changed(self, choice: str) -> None:
        mapping = {
            "Tối 🌙": "Dark",
            "Sáng ☀️": "Light",
            "Hệ thống 🖥️": "System",
            "Dark": "Dark",
            "Light": "Light",
            "System": "System",
        }
        mode = mapping.get(choice, "System")
        self._current_theme_mode = mode
        self._apply_theme_mode(mode, persist=True)

    def _apply_theme_mode(self, mode: str, persist: bool = True) -> None:
        ctk.set_appearance_mode(mode)
        try:
            active_mode = ctk.get_appearance_mode().lower()
            if active_mode == "light":
                sv_ttk.use_light_theme()
            else:
                sv_ttk.use_dark_theme()
        except Exception:  # noqa: BLE001
            pass
        data_tab = self.__dict__.get("data_tab")
        if data_tab is not None and hasattr(data_tab, "apply_theme_tags"):
            try:
                data_tab.apply_theme_tags()
            except Exception:  # noqa: BLE001
                pass
        if persist:
            self._save_theme_setting(mode)

    # --- USER SETTINGS PERSISTENCE (THEME & TUTORIAL) ---

    def _get_settings_path(self) -> Path:
        """Return the resolved Path to user_settings.json."""
        if hasattr(self, "app_state") and hasattr(self.app_state, "paths"):
            return self.app_state.paths.data_dir / "user_settings.json"
        from core.runtime_paths import prepare_runtime_paths
        return prepare_runtime_paths().data_dir / "user_settings.json"

    def _load_user_settings(self) -> dict[str, Any]:
        """Load full user settings dictionary with robust default fallbacks."""
        defaults: dict[str, Any] = {
            "appearance_mode": "System",
            "has_seen_tutorial": False,
            "auto_suggest_tutorial": True,
        }
        try:
            settings_path = self._get_settings_path()
            if settings_path.is_file():
                raw = settings_path.read_text(encoding="utf-8-sig")
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    defaults.update(loaded)
        except Exception:  # noqa: BLE001
            pass
        return defaults

    def _save_user_settings(self, updates: dict[str, Any]) -> None:
        """Atomically merge and persist updates into user_settings.json."""
        try:
            settings_path = self._get_settings_path()
            current = self._load_user_settings()
            current.update(updates)
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(current, indent=2, ensure_ascii=False) + "\n"
            temp_path = settings_path.with_suffix(".json.tmp")
            temp_path.write_text(payload, encoding="utf-8")
            try:
                os.replace(temp_path, settings_path)
            except OSError:
                settings_path.write_text(payload, encoding="utf-8")
                temp_path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    def _load_theme_setting(self) -> str:
        """Load appearance theme mode ('Dark', 'Light', 'System')."""
        settings = self._load_user_settings()
        mode = str(settings.get("appearance_mode", "System"))
        return mode if mode in ("Dark", "Light", "System") else "System"

    def _save_theme_setting(self, mode: str) -> None:
        """Save appearance theme mode to user_settings.json."""
        self._save_user_settings({"appearance_mode": mode})

    def _load_paper_size_setting(self) -> str:
        """Load paper size preference ('A4' or 'Letter') from user_settings.json."""
        settings = self._load_user_settings()
        size = str(settings.get("paper_size", "A4")).strip()
        return "Letter" if size.lower() == "letter" else "A4"

    def _save_paper_size_setting(self, size: str) -> None:
        """Save paper size preference ('A4' or 'Letter') to user_settings.json."""
        normalized = "Letter" if str(size).strip().lower() == "letter" else "A4"
        self._save_user_settings({"paper_size": normalized})

    def _load_tutorial_seen_setting(self) -> bool:
        """Load tutorial completion flag from user_settings.json."""
        settings = self._load_user_settings()
        return bool(settings.get("has_seen_tutorial", False))

    def _save_tutorial_seen_setting(self, seen: bool = True) -> None:
        """Save tutorial completion flag to user_settings.json."""
        self._save_user_settings({"has_seen_tutorial": bool(seen)})

    def _should_prompt_first_launch_tutorial(self) -> bool:
        """Check whether the first-launch tutorial prompt should be presented."""
        settings = self._load_user_settings()
        has_seen = bool(settings.get("has_seen_tutorial", False))
        auto_suggest = bool(settings.get("auto_suggest_tutorial", True))
        return (not has_seen) and auto_suggest

    def _check_first_launch_tutorial(self) -> None:
        """Timer callback to display the first-launch onboarding prompt dialog."""
        if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("INPHIEUHIENVAT_DISABLE_TUTORIAL_PROMPT"):
            return
        if not self._should_prompt_first_launch_tutorial():
            return
        try:
            prompt_msg = (
                "👋 Chào mừng bạn đến với Phần mềm In Phiếu Hiện Vật!\n\n"
                "👉 Bạn có muốn xem hướng dẫn tương tác nhanh (4 bước thao tác: Import Excel, Quét QR, Tạo Auto PO, Xuất PDF) không?"
            )
            if messagebox.askyesno(APP_TITLE, prompt_msg, parent=self):
                self.start_tutorial()
        except Exception:  # noqa: BLE001
            pass

    def _check_first_run_tutorial(self) -> None:
        """Alias for _check_first_launch_tutorial."""
        self._check_first_launch_tutorial()

    # --- USER GUIDE & TUTORIAL ENGINE INTEGRATION ---

    def open_user_guide(self, initial_chapter: int = 0):
        """Open the 8-chapter Real-User Visual Guide window (replaces spotlight overlay)."""
        existing = getattr(self, "_user_guide_window", None)
        if existing is not None and getattr(existing, "is_active", False) and existing.winfo_exists():
            existing.select_chapter(initial_chapter)
            existing.lift()
            existing.focus_force()
            self._tutorial_overlay = existing
            return existing

        from ui.components.user_guide_dialog import VisualUserGuideWindow

        guide_win = VisualUserGuideWindow(self, initial_chapter=initial_chapter)
        self._user_guide_window = guide_win
        self._tutorial_overlay = guide_win
        self._save_tutorial_seen_setting(True)
        self.append_log("Đã mở Cẩm nang Hướng dẫn Sử dụng Trực quan.")
        return guide_win

    def get_tutorial_steps(self=None):
        """Constructs and returns the 4-step tutorial script."""
        from ui.components.tutorial_script import build_tutorial_steps
        return build_tutorial_steps(self)

    def start_tutorial(self):
        """Launch the interactive tutorial overlay over the main window."""
        existing = getattr(self, "_tutorial_overlay", None)
        if existing is not None and getattr(existing, "is_active", False):
            existing.start(0)
            return existing

        from ui.components.tutorial_overlay import InteractiveTutorialOverlay
        from ui.components.tutorial_script import build_tutorial_steps

        def _on_finish():
            self._save_tutorial_seen_setting(True)
            self.append_log("Đã hoàn tất xem hướng dẫn sử dụng.")

        overlay = InteractiveTutorialOverlay(
            self,
            notebook=getattr(self, "notebook", None),
            on_finish=_on_finish,
        )
        steps = build_tutorial_steps(self)
        overlay.register_steps(steps)
        overlay.start(0)
        self._tutorial_overlay = overlay
        return overlay



def run_health_check() -> None:
    """Validate bundled assets and writable user state without starting the GUI."""
    import core.access_control  # noqa: F401
    import core.kaizen_feedback  # noqa: F401
    import ui.components.admin_kanban_dialog  # noqa: F401
    import ui.components.feedback_tab  # noqa: F401

    paths = prepare_runtime_paths()
    ensure_layout_config_file(paths.layout_path)
    load_layout_config(paths.layout_path)
    registry = PORegistry(paths.registry_path)
    registry.close()
    try:
        if sys.stdout:
            sys.stdout.write(f"Kiem tra he thong thanh cong: {paths.template_path}\n")
            sys.stdout.flush()
    except Exception:
        pass


def _is_pid_alive(pid: int) -> bool:
    """Check if a process with given PID is still active without crashing on Win32 handle errors."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            SYNCHRONIZE = 0x00100000
            WAIT_TIMEOUT = 0x00000102
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
            if not handle:
                return False
            try:
                wait_res = kernel32.WaitForSingleObject(handle, 0)
                return wait_res == WAIT_TIMEOUT
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            pass

    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        # Process exists but caller lacks permission to signal it
        return True
    except ProcessLookupError:
        return False
    except OSError as exc:
        winerror = getattr(exc, "winerror", None)
        if winerror in (6, 87) or exc.errno in (errno.ESRCH, errno.EINVAL):
            return False
        return False


def _wait_for_process_exit(pid: int, timeout_seconds: float = 120.0) -> None:
    """Wait until the target process exits, safely handling Windows handle closure."""
    if pid <= 0:
        raise ValueError("PID cần chờ phải lớn hơn 0.")
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not _is_pid_alive(pid):
            return
        time.sleep(0.2)
    raise TimeoutError(f"Tiến trình {pid} chưa thoát sau {timeout_seconds:.0f} giây.")
