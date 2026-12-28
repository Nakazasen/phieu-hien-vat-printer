"""Kaizen Improvement Proposal & Clarifications Tab for end users."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import customtkinter as ctk
from PIL import Image, ImageGrab

from core.access_control import DEPT_CTLK, DEPT_KTCT, detect_os_machine_name, detect_os_windows_username
from core.kaizen_feedback import (
    ALLOWED_IMAGE_SUFFIXES,
    DEFAULT_FEEDBACK_RECIPIENT,
    KAIZEN_CATEGORIES,
    KANBAN_STATUS_CLARIFY,
    KANBAN_STATUS_LABELS,
    analyze_proposal_clarity,
    build_clarification_email_thread,
    open_outlook_draft_or_eml,
)
from ui.app_controller import AppController


class FeedbackTabPanel(ctk.CTkFrame):
    """Tab 💡 Đề xuất Cải tiến: nhập hiện trạng + đề xuất + ảnh, phát vé PC0575 & theo dõi trạng thái."""

    def __init__(self, master, controller: AppController, **kwargs):
        super().__init__(master, **kwargs)
        self.controller = controller
        self.app_state = controller.app_state
        self._attached_images: list[Path] = []
        self._selected_ticket_id: str | None = None
        self._build()
        self.refresh_tickets()

    def _default_user_email(self) -> str:
        prof = getattr(self.app_state, "current_user_profile", None) or {}
        return str(prof.get("email", "") or "")

    def _default_user_dept(self) -> str:
        prof = getattr(self.app_state, "current_user_profile", None) or {}
        dept = str(prof.get("department", "") or DEPT_CTLK)
        return dept if dept in (DEPT_KTCT, DEPT_CTLK) else DEPT_CTLK

    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=58, uniform="fb_cols")
        self.grid_columnconfigure(1, weight=42, uniform="fb_cols")
        self.grid_rowconfigure(0, weight=1)

        # LEFT PANEL: Proposal Form
        left = ctk.CTkScrollableFrame(self, corner_radius=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(10, 5), pady=10)
        left.grid_columnconfigure(1, weight=1)
        left.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            left,
            text="💡 Gửi Ghi nhận / Đề xuất Cải tiến Phần mềm",
            font=ctk.CTkFont(size=15, weight="bold"),
        ).grid(row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(10, 4))
        ctk.CTkLabel(
            left,
            text=(
                "Mô tả rõ hiện trạng + đính kèm ảnh màn hình / mẫu in PDF sẽ giúp Kỹ thuật chế tạo (PC0575) xử lý nhanh.\n"
                "Vé sẽ được đẩy về hàng đợi LAN & phát vé cho PC0575 đồng thời dựng sẵn email gửi anh Vinh."
            ),
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray65"),
            justify="left",
            wraplength=440,
        ).grid(row=1, column=0, columnspan=4, sticky="w", padx=12, pady=(0, 8))

        self.sender_email_var = ctk.StringVar(master=self, value=self._default_user_email())
        self.to_email_var = ctk.StringVar(master=self, value=DEFAULT_FEEDBACK_RECIPIENT)
        self.dept_var = ctk.StringVar(master=self, value=self._default_user_dept())
        self.category_var = ctk.StringVar(master=self, value=KAIZEN_CATEGORIES[0])
        self.title_var = ctk.StringVar(master=self, value="")
        self.open_outlook_var = ctk.BooleanVar(master=self, value=True)

        ctk.CTkLabel(left, text="Email của bạn (*):", font=ctk.CTkFont(size=11, weight="bold")).grid(row=2, column=0, sticky="w", padx=(12, 4), pady=4)
        self.ent_sender_email = ctk.CTkEntry(left, textvariable=self.sender_email_var, placeholder_text="ten.cua.ban@dtvn.kyocera.com", height=30)
        self.ent_sender_email.grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=4)

        ctk.CTkLabel(left, text="Gửi tới (To):", font=ctk.CTkFont(size=11, weight="bold")).grid(row=2, column=2, sticky="w", padx=(4, 4), pady=4)
        self.ent_to_email = ctk.CTkEntry(left, textvariable=self.to_email_var, height=30)
        self.ent_to_email.grid(row=2, column=3, sticky="ew", padx=(0, 12), pady=4)

        ctk.CTkLabel(left, text="Bộ phận:", font=ctk.CTkFont(size=11, weight="bold")).grid(row=3, column=0, sticky="w", padx=(12, 4), pady=4)
        ctk.CTkOptionMenu(left, values=[DEPT_CTLK, DEPT_KTCT], variable=self.dept_var, height=28).grid(row=3, column=1, sticky="ew", padx=(0, 8), pady=4)

        ctk.CTkLabel(left, text="Hạng mục:", font=ctk.CTkFont(size=11, weight="bold")).grid(row=3, column=2, sticky="w", padx=(4, 4), pady=4)
        ctk.CTkOptionMenu(left, values=KAIZEN_CATEGORIES, variable=self.category_var, height=28).grid(row=3, column=3, sticky="ew", padx=(0, 12), pady=4)

        ctk.CTkLabel(left, text="Tiêu đề (*):", font=ctk.CTkFont(size=11, weight="bold")).grid(row=4, column=0, sticky="w", padx=(12, 4), pady=4)
        self.ent_title = ctk.CTkEntry(left, textvariable=self.title_var, placeholder_text="VD: Giãn khoảng cắt giữa 2 hàng tem A4 khi cắt máy bàn", height=30)
        self.ent_title.grid(row=4, column=1, columnspan=3, sticky="ew", padx=(0, 12), pady=4)

        ctk.CTkLabel(left, text="1. Mô tả Hiện trạng thực tế (*):", font=ctk.CTkFont(size=11, weight="bold")).grid(row=5, column=0, columnspan=4, sticky="w", padx=12, pady=(6, 2))
        self.txt_current = ctk.CTkTextbox(left, height=110, font=ctk.CTkFont(size=12))
        self.txt_current.grid(row=6, column=0, columnspan=4, sticky="ew", padx=12, pady=(0, 6))

        ctk.CTkLabel(left, text="2. Đề xuất cải tiến mong muốn (*):", font=ctk.CTkFont(size=11, weight="bold")).grid(row=7, column=0, columnspan=4, sticky="w", padx=12, pady=(4, 2))
        self.txt_proposed = ctk.CTkTextbox(left, height=95, font=ctk.CTkFont(size=12))
        self.txt_proposed.grid(row=8, column=0, columnspan=4, sticky="ew", padx=12, pady=(0, 6))

        # Image attachment bar
        img_bar = ctk.CTkFrame(left, corner_radius=8)
        img_bar.grid(row=9, column=0, columnspan=4, sticky="ew", padx=12, pady=4)
        img_bar.grid_columnconfigure(0, weight=1)

        img_btns = ctk.CTkFrame(img_bar, fg_color="transparent")
        img_btns.pack(fill="x", padx=8, pady=(6, 2))
        ctk.CTkButton(img_btns, text="🖼️ Chọn ảnh...", width=110, height=28, command=self._pick_images).pack(side="left", padx=(0, 4))
        ctk.CTkButton(img_btns, text="📸 Chụp cửa sổ App", width=140, height=28, command=self._capture_app_window).pack(side="left", padx=4)
        ctk.CTkButton(img_btns, text="📋 Dán ảnh Clipboard", width=140, height=28, command=self._paste_clipboard_image).pack(side="left", padx=4)
        ctk.CTkButton(img_btns, text="🗑️ Xóa ảnh", width=85, height=28, fg_color="gray55", command=self._clear_images).pack(side="right")

        self.lbl_attachments = ctk.CTkLabel(
            img_bar,
            text="Chưa đính kèm ảnh nào (Khuyến khích gửi kèm ảnh để PC0575 xử lý nhanh).",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray65"),
            wraplength=540,
            justify="left",
        )
        self.lbl_attachments.pack(anchor="w", padx=8, pady=(2, 6))

        ctk.CTkCheckBox(
            left,
            text="Mở sẵn Outlook gửi thư tới vinh.bd@dtvn.kyocera.com ngay sau khi phát vé",
            variable=self.open_outlook_var,
            font=ctk.CTkFont(size=11),
        ).grid(row=10, column=0, columnspan=4, sticky="w", padx=12, pady=(6, 6))

        btn_row = ctk.CTkFrame(left, fg_color="transparent")
        btn_row.grid(row=11, column=0, columnspan=4, sticky="ew", padx=12, pady=(2, 12))
        btn_row.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(
            btn_row,
            text="🔎 Kiểm tra độ rõ ràng",
            width=165,
            height=36,
            fg_color=("gray80", "gray30"),
            text_color=("black", "white"),
            command=self._preview_clarity_check,
        ).grid(row=0, column=0, padx=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="🚀 Gửi Đề xuất & Phát vé PC0575",
            height=36,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10B981",
            hover_color="#059669",
            command=self._submit_feedback,
        ).grid(row=0, column=1, sticky="ew")

        # RIGHT PANEL: Ticket Tracking & Clarification Responses
        right = ctk.CTkFrame(self, corner_radius=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 10), pady=10)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        right.grid_rowconfigure(3, weight=1)

        top_r = ctk.CTkFrame(right, fg_color="transparent")
        top_r.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 4))
        top_r.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(top_r, text="📋 Danh sách Đề xuất & Trạng thái", font=ctk.CTkFont(size=14, weight="bold")).grid(
            row=0, column=0, sticky="w"
        )
        ctk.CTkButton(top_r, text="🔄 Làm mới", width=85, height=26, command=self.refresh_tickets).grid(row=0, column=1, sticky="e")

        cols = ("ticket_id", "title", "status", "sender")
        self.ticket_tree = ttk.Treeview(right, columns=cols, show="headings", selectmode="browse")
        self.ticket_tree.heading("ticket_id", text="Mã vé")
        self.ticket_tree.heading("title", text="Tiêu đề")
        self.ticket_tree.heading("status", text="Trạng thái")
        self.ticket_tree.heading("sender", text="Máy / Bộ phận")
        self.ticket_tree.column("ticket_id", width=130)
        self.ticket_tree.column("title", width=180)
        self.ticket_tree.column("status", width=105, anchor="center")
        self.ticket_tree.column("sender", width=105, anchor="center")
        self.ticket_tree.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 6))
        self.ticket_tree.bind("<<TreeviewSelect>>", self._on_ticket_selected)

        ctk.CTkLabel(right, text="💬 Chi tiết phản hồi / Câu hỏi cần làm rõ từ KTCT (PC0575):", font=ctk.CTkFont(size=11, weight="bold")).grid(
            row=2, column=0, sticky="w", padx=12, pady=(4, 2)
        )
        self.txt_ticket_view = ctk.CTkTextbox(right, font=ctk.CTkFont(size=11))
        self.txt_ticket_view.grid(row=3, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.txt_ticket_view.configure(state="disabled")

    def sync_sender_defaults(self) -> None:
        if not self.sender_email_var.get().strip():
            self.sender_email_var.set(self._default_user_email())
        self.dept_var.set(self._default_user_dept())

    def _pick_images(self) -> None:
        files = filedialog.askopenfilenames(
            title="Chọn ảnh mô tả hiện trạng / lỗi",
            filetypes=[("Hình ảnh", "*.png *.jpg *.jpeg *.bmp *.webp")],
            parent=self,
        )
        for f in files:
            p = Path(f)
            if p.suffix.casefold() in ALLOWED_IMAGE_SUFFIXES and p not in self._attached_images:
                self._attached_images.append(p)
        self._refresh_attachments_label()

    def _capture_app_window(self) -> None:
        try:
            root = self.winfo_toplevel()
            root.update_idletasks()
            x = root.winfo_rootx()
            y = root.winfo_rooty()
            w = root.winfo_width()
            h = root.winfo_height()
            shot = ImageGrab.grab(bbox=(x, y, x + max(100, w), y + max(100, h)))
            out_dir = self.app_state.paths.data_dir / "feedback" / "_tmp_captures"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"app_capture_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            shot.save(out_path)
            self._attached_images.append(out_path)
            self._refresh_attachments_label()
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning("Chụp màn hình", f"Không thể chụp cửa sổ tự động: {exc}", parent=self)

    def _paste_clipboard_image(self) -> None:
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:
            clip = None
        if isinstance(clip, Image.Image):
            out_dir = self.app_state.paths.data_dir / "feedback" / "_tmp_captures"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"clipboard_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            clip.save(out_path)
            self._attached_images.append(out_path)
            self._refresh_attachments_label()
            return
        if isinstance(clip, list):
            added = 0
            for item in clip:
                p = Path(str(item))
                if p.is_file() and p.suffix.casefold() in ALLOWED_IMAGE_SUFFIXES and p not in self._attached_images:
                    self._attached_images.append(p)
                    added += 1
            if added:
                self._refresh_attachments_label()
                return
        messagebox.showinfo("Clipboard trống", "Trong Clipboard hiện không có hình ảnh (Hãy bấm PrintScreen hoặc Alt+PrintScreen rồi dán).", parent=self)

    def _clear_images(self) -> None:
        self._attached_images.clear()
        self._refresh_attachments_label()

    def _refresh_attachments_label(self) -> None:
        if not self._attached_images:
            self.lbl_attachments.configure(text="Chưa đính kèm ảnh nào (Khuyến khích gửi kèm ảnh để PC0575 xử lý nhanh).")
        else:
            self.lbl_attachments.configure(
                text=f"📎 Đã đính kèm {len(self._attached_images)} ảnh: " + ", ".join(p.name for p in self._attached_images)
            )

    def _preview_clarity_check(self) -> None:
        cur = self.txt_current.get("1.0", "end").strip()
        prop = self.txt_proposed.get("1.0", "end").strip()
        report = analyze_proposal_clarity(
            title=self.title_var.get(),
            current_situation=cur,
            proposed_improvement=prop,
            category=self.category_var.get(),
            attachments_count=len(self._attached_images),
        )
        qs = "\n".join(f"  {i}. {q}" for i, q in enumerate(report["clarification_questions"], start=1))
        if report["is_clear"]:
            messagebox.showinfo(
                "Độ rõ ràng Đạt chuẩn",
                f"✅ {report['ai_summary']}\n\nBạn có thể bấm Gửi Đề xuất ngay.",
                parent=self,
            )
        else:
            messagebox.showwarning(
                "Gợi ý bổ sung chi tiết",
                f"⚠️ {report['ai_summary']}\n\nNên bổ sung thêm để tránh phải hỏi lại qua email:\n{qs}",
                parent=self,
            )

    def _submit_feedback(self) -> None:
        cur = self.txt_current.get("1.0", "end").strip()
        prop = self.txt_proposed.get("1.0", "end").strip()
        prof = getattr(self.app_state, "current_user_profile", None) or {}
        username = str(prof.get("windows_username") or detect_os_windows_username())
        disp_name = str(prof.get("vn_name") or prof.get("display_name") or username)
        machine = detect_os_machine_name()

        clarity = analyze_proposal_clarity(
            title=self.title_var.get(),
            current_situation=cur,
            proposed_improvement=prop,
            category=self.category_var.get(),
            attachments_count=len(self._attached_images),
        )
        if not clarity["is_clear"]:
            qs = "\n".join(f"• {q}" for q in clarity["clarification_questions"][:3])
            proceed = messagebox.askyesno(
                "Mô tả còn thiếu thông tin — Bạn vẫn muốn gửi?",
                f"⚠️ AI nhận thấy đề xuất cần làm rõ thêm ({clarity['score']}/100):\n{qs}\n\n"
                "👉 Chọn YES để gửi ngay (vé sẽ tự gắn cờ 'Chờ làm rõ' gửi PC0575 dựng thư hỏi lại).\n"
                "👉 Chọn NO để quay lại bổ sung chi tiết rồi gửi.",
                parent=self,
            )
            if not proceed:
                return

        try:
            ticket = self.app_state.kaizen_store.submit_kaizen_ticket(
                title=self.title_var.get(),
                current_situation=cur,
                proposed_improvement=prop,
                sender_email=self.sender_email_var.get(),
                to_email=self.to_email_var.get(),
                department=self.dept_var.get(),
                category=self.category_var.get(),
                sender_username=username,
                sender_display_name=disp_name,
                sender_machine=machine,
                image_paths=list(self._attached_images),
            )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Không thể gửi đề xuất", str(exc), parent=self)
            return

        # Dispatch immediately if running on PC0575
        if self.app_state.pc0575_dispatcher.is_pc0575_station():
            self.app_state.pc0575_dispatcher.dispatch_pending()

        mail_note = ""
        if self.open_outlook_var.get():
            spec = build_clarification_email_thread(ticket, mode="initial_submit")
            res = open_outlook_draft_or_eml(
                spec,
                drafts_dir=self.app_state.paths.data_dir / "feedback_drafts",
                ticket_id=ticket["ticket_id"],
                attachments=self.app_state.kaizen_store.resolve_attachment_paths(ticket),
                open_ui=True,
            )
            mail_note = f"\n- Đã mở sẵn thư gửi {spec['to']} ({res['method']})."

        # Reset inputs cleanly
        self.title_var.set("")
        self.txt_current.delete("1.0", "end")
        self.txt_proposed.delete("1.0", "end")
        self._clear_images()
        self.refresh_tickets(select_id=ticket["ticket_id"])
        messagebox.showinfo(
            "Đã phát vé Cải tiến",
            f"🎉 Đã ghi nhận đề xuất [{ticket['ticket_id']}]!\n"
            f"- Trạng thái: {KANBAN_STATUS_LABELS.get(ticket['kanban_status'], '')}\n"
            f"- Kênh đích: Kanban PC0575 (Kỹ thuật chế tạo){mail_note}",
            parent=self,
        )

    def refresh_tickets(self, select_id: str | None = None) -> None:
        for row in self.ticket_tree.get_children():
            self.ticket_tree.delete(row)
        tickets = self.app_state.kaizen_store.load_all_tickets()
        for t in tickets:
            tid = t["ticket_id"]
            st_lbl = KANBAN_STATUS_LABELS.get(t.get("kanban_status", ""), t.get("kanban_status", ""))
            self.ticket_tree.insert(
                "",
                "end",
                iid=tid,
                values=(tid, t.get("title", ""), st_lbl, f"{t.get('sender_machine', '')} / {t.get('department', '')}"),
            )
        target = select_id or (tickets[0]["ticket_id"] if tickets else None)
        if target and target in self.ticket_tree.get_children():
            self.ticket_tree.selection_set(target)
            self.ticket_tree.focus(target)
            self._on_ticket_selected()

    def _on_ticket_selected(self, _event=None) -> None:
        sel = self.ticket_tree.selection()
        if not sel:
            return
        tid = sel[0]
        ticket = self.app_state.kaizen_store.get_ticket(tid)
        if not ticket:
            return
        clarity = ticket.get("clarity_report") or {}
        qs = "\n".join(f"  {i}. {q}" for i, q in enumerate(clarity.get("clarification_questions") or [], start=1))
        clarify_banner = ""
        if ticket.get("kanban_status") == KANBAN_STATUS_CLARIFY or not clarity.get("is_clear", True):
            clarify_banner = (
                f"⚠️ CẦN BỔ SUNG / LÀM RÕ THÔNG TIN:\n"
                f"{clarity.get('ai_summary', '')}\n"
                f"{qs}\n\n"
            )
        txt = (
            f"Mã vé: {tid} | Trạng thái: {KANBAN_STATUS_LABELS.get(ticket.get('kanban_status', ''), '')}\n"
            f"Người gửi: {ticket.get('sender_email', '')} -> {ticket.get('to_email', '')}\n\n"
            f"{clarify_banner}"
            f"Hiện trạng:\n{ticket.get('current_situation', '')}\n\n"
            f"Đề xuất:\n{ticket.get('proposed_improvement', '')}\n"
            + (f"\nGhi chú KTCT:\n{ticket.get('admin_notes', '')}\n" if ticket.get("admin_notes") else "")
        )
        self.txt_ticket_view.configure(state="normal")
        self.txt_ticket_view.delete("1.0", "end")
        self.txt_ticket_view.insert("1.0", txt)
        self.txt_ticket_view.configure(state="disabled")
