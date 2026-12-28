"""Admin Kanban & RBAC Management Window (PC0575 Super Admin / PC1097 Semi Admin)."""

from __future__ import annotations

import os
from tkinter import messagebox, ttk
from typing import Any, Callable

import customtkinter as ctk

from core.access_control import (
    DEPARTMENT_LABELS,
    DEPT_CTLK,
    DEPT_KTCT,
    ROLE_LABELS,
    ROLE_OPERATOR,
    ROLE_SEMI_ADMIN_CTLK,
    ROLE_SUPER_ADMIN,
    ROLE_VIEWER,
    STATUS_APPROVED,
    STATUS_DISABLED,
    STATUS_LABELS,
    STATUS_PENDING,
    AdminPinError,
    UserAccessRegistry,
    admin_role_for_machine,
    detect_os_machine_name,
    lookup_windows_account_profile,
)
from core.kaizen_feedback import (
    KANBAN_STATUS_CLARIFY,
    KANBAN_STATUS_DONE,
    KANBAN_STATUS_IN_PROGRESS,
    KANBAN_STATUS_LABELS,
    KANBAN_STATUS_NEW,
    KaizenFeedbackStore,
    build_clarification_email_thread,
    open_outlook_draft_or_eml,
)


def _prompt_pin_setup(parent, registry: UserAccessRegistry, actor_name: str) -> bool:
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Thiết lập Mã PIN Quản trị viên (Lần đầu)")
    dialog.transient(parent)
    dialog.grab_set()
    dialog.resizable(False, False)
    w, h = 420, 270
    x = parent.winfo_rootx() + max(20, (parent.winfo_width() - w) // 2)
    y = parent.winfo_rooty() + max(20, (parent.winfo_height() - h) // 2)
    dialog.geometry(f"{w}x{h}+{x}+{y}")

    ctk.CTkLabel(
        dialog,
        text="🔐 Tạo Mã PIN Bảo vệ Quản trị viên",
        font=ctk.CTkFont(size=15, weight="bold"),
    ).pack(anchor="w", padx=20, pady=(16, 4))
    ctk.CTkLabel(
        dialog,
        text="Nhập mã PIN mới gồm 4–12 chữ số (2 lần giống nhau).\nKhông sử dụng PIN mặc định; tối đa 3 lần nhập sai.",
        font=ctk.CTkFont(size=11),
        text_color=("gray35", "gray70"),
        justify="left",
    ).pack(anchor="w", padx=20, pady=(0, 10))

    p1_var = ctk.StringVar(master=dialog)
    p2_var = ctk.StringVar(master=dialog)
    err_var = ctk.StringVar(master=dialog)

    e1 = ctk.CTkEntry(dialog, textvariable=p1_var, show="●", placeholder_text="Nhập PIN mới (4–12 chữ số)", height=32)
    e1.pack(fill="x", padx=20, pady=4)
    e2 = ctk.CTkEntry(dialog, textvariable=p2_var, show="●", placeholder_text="Nhập lại PIN để xác nhận", height=32)
    e2.pack(fill="x", padx=20, pady=4)
    ctk.CTkLabel(dialog, textvariable=err_var, text_color=("#DC2626", "#FCA5A5"), font=ctk.CTkFont(size=11)).pack(
        anchor="w", padx=20, pady=(2, 6)
    )

    ok_flag = {"ok": False}

    def submit(_event=None) -> None:
        v1 = p1_var.get().strip()
        v2 = p2_var.get().strip()
        if v1 != v2:
            err_var.set("Hai lần nhập PIN không khớp nhau.")
            return
        try:
            registry.pin_vault.set_pin(v1, updated_by=actor_name)
        except AdminPinError as exc:
            err_var.set(str(exc))
            return
        registry.append_audit(
            "PIN_SET",
            actor_username=actor_name,
            actor_machine=detect_os_machine_name(),
            detail="Thiết lập mã PIN Admin cục bộ",
        )
        ok_flag["ok"] = True
        dialog.destroy()

    btns = ctk.CTkFrame(dialog, fg_color="transparent")
    btns.pack(fill="x", padx=20, pady=(4, 14))
    ctk.CTkButton(btns, text="Hủy", width=90, fg_color="gray60", command=dialog.destroy).pack(side="right", padx=(8, 0))
    ctk.CTkButton(btns, text="✅ Lưu PIN & Mở Kanban", width=170, command=submit).pack(side="right")
    e2.bind("<Return>", submit)
    dialog.after(60, e1.focus_set)
    parent.wait_window(dialog)
    return ok_flag["ok"]


def _prompt_pin_verify(parent, registry: UserAccessRegistry, actor_name: str) -> bool:
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Xác thực Mã PIN Quản trị viên")
    dialog.transient(parent)
    dialog.grab_set()
    dialog.resizable(False, False)
    w, h = 400, 220
    x = parent.winfo_rootx() + max(20, (parent.winfo_width() - w) // 2)
    y = parent.winfo_rooty() + max(20, (parent.winfo_height() - h) // 2)
    dialog.geometry(f"{w}x{h}+{x}+{y}")

    ctk.CTkLabel(
        dialog,
        text="🛡️ Nhập Mã PIN Quản trị viên",
        font=ctk.CTkFont(size=15, weight="bold"),
    ).pack(anchor="w", padx=20, pady=(16, 4))
    ctk.CTkLabel(
        dialog,
        text="Vui lòng nhập PIN bảo mật trạm Admin (khóa 5 phút nếu sai 3 lần).",
        font=ctk.CTkFont(size=11),
        text_color=("gray35", "gray70"),
    ).pack(anchor="w", padx=20, pady=(0, 8))

    pin_var = ctk.StringVar(master=dialog)
    err_var = ctk.StringVar(master=dialog)
    entry = ctk.CTkEntry(dialog, textvariable=pin_var, show="●", placeholder_text="Mã PIN...", height=34)
    entry.pack(fill="x", padx=20, pady=4)
    ctk.CTkLabel(dialog, textvariable=err_var, text_color=("#DC2626", "#FCA5A5"), font=ctk.CTkFont(size=11), wraplength=360).pack(
        anchor="w", padx=20, pady=4
    )

    ok_flag = {"ok": False}

    def submit(_event=None) -> None:
        valid, msg = registry.pin_vault.verify_pin(pin_var.get())
        if valid:
            ok_flag["ok"] = True
            dialog.destroy()
        else:
            err_var.set(msg)
            pin_var.set("")
            registry.append_audit(
                "ADMIN_LOGIN_FAIL",
                actor_username=actor_name,
                actor_machine=detect_os_machine_name(),
                detail=msg,
            )

    btns = ctk.CTkFrame(dialog, fg_color="transparent")
    btns.pack(fill="x", padx=20, pady=(4, 14))
    ctk.CTkButton(btns, text="Hủy", width=90, fg_color="gray60", command=dialog.destroy).pack(side="right", padx=(8, 0))
    ctk.CTkButton(btns, text="🔓 Mở khóa Kanban", width=150, command=submit).pack(side="right")
    entry.bind("<Return>", submit)
    dialog.after(60, entry.focus_set)
    parent.wait_window(dialog)
    return ok_flag["ok"]


def verify_and_open_admin_kanban(
    parent,
    registry: UserAccessRegistry,
    kaizen_store: KaizenFeedbackStore,
    actor_profile: dict[str, Any] | None,
    *,
    on_users_changed: Callable[[], None] | None = None,
    initial_tab: str = "users",
    highlight_ticket_id: str | None = None,
) -> AdminKanbanWindow | None:
    machine_role = admin_role_for_machine(None)
    if machine_role is None or not actor_profile or actor_profile.get("role") not in (ROLE_SUPER_ADMIN, ROLE_SEMI_ADMIN_CTLK):
        messagebox.showwarning(
            "Không có quyền Quản trị",
            "Menu Kanban Quản trị viên chỉ mở được trên máy Admin được cấp phép:\n"
            "- PC0575 (Super Admin — Kỹ thuật chế tạo)\n"
            "- PC1097 (Semi Admin — Chế tạo linh kiện)",
            parent=parent,
        )
        return None

    actor_name = str(actor_profile.get("windows_username", ""))
    registry.consume_pin_reset_if_requested()
    if not registry.pin_vault.is_configured():
        if not _prompt_pin_setup(parent, registry, actor_name):
            return None
    else:
        if not _prompt_pin_verify(parent, registry, actor_name):
            return None

    registry.append_audit(
        "ADMIN_LOGIN_OK",
        actor_username=actor_name,
        actor_machine=detect_os_machine_name(),
        department=str(actor_profile.get("department", "")),
        detail=f"Mở Kanban Quản trị ({actor_profile.get('role')})",
    )
    return AdminKanbanWindow(
        parent,
        registry=registry,
        kaizen_store=kaizen_store,
        actor_profile=actor_profile,
        on_users_changed=on_users_changed,
        initial_tab=initial_tab,
        highlight_ticket_id=highlight_ticket_id,
    )


class AdminKanbanWindow(ctk.CTkToplevel):
    """Full RBAC User Kanban (Super/Semi Admin scoped) + PC0575 Kaizen Ticket Kanban + Audit Log."""

    def __init__(
        self,
        parent,
        *,
        registry: UserAccessRegistry,
        kaizen_store: KaizenFeedbackStore,
        actor_profile: dict[str, Any],
        on_users_changed: Callable[[], None] | None = None,
        initial_tab: str = "users",
        highlight_ticket_id: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.kaizen_store = kaizen_store
        self.actor_profile = actor_profile
        self.on_users_changed = on_users_changed
        self.is_super_admin = actor_profile.get("role") == ROLE_SUPER_ADMIN
        self._selected_account_key: str | None = None
        self._selected_ticket_id: str | None = highlight_ticket_id

        title_role = "SUPER ADMIN KTCT (PC0575)" if self.is_super_admin else "SEMI ADMIN CTLK (PC1097)"
        self.title(f"🛡️ Menu Kanban Quản trị viên — {title_role}")
        self.geometry("1240x780")
        self.minsize(1040, 660)
        self.transient(parent)

        self._dept_filter_var = ctk.StringVar(master=self, value="ALL" if self.is_super_admin else DEPT_CTLK)
        self._view_mode_var = ctk.StringVar(master=self, value="kanban")

        self._build_ui()
        self.refresh_all()

        if initial_tab == "kaizen" and self.is_super_admin and hasattr(self, "kaizen_tab_frame"):
            self.notebook.select(self.kaizen_tab_frame)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header
        header = ctk.CTkFrame(self, corner_radius=10)
        header.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        header.grid_columnconfigure(0, weight=1)

        role_badge = (
            "👑 SUPER ADMIN — KỸ THUẬT CHẾ TẠO (PC0575) · Quản trị cả KTCT & CTLK + Vé Cải tiến"
            if self.is_super_admin
            else "🛡️ SEMI ADMIN — CHẾ TẠO LINH KIỆN (PC1097) · Chỉ quản lý nhân sự bộ phận CTLK"
        )
        ctk.CTkLabel(header, text=role_badge, font=ctk.CTkFont(size=14, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=14, pady=(8, 2)
        )
        lan_txt = "🟢 Đồng bộ LAN OK" if self.registry.lan_connected else "🟠 Đang dùng bộ nhớ cục bộ (Mất LAN)"
        self.lbl_lan_status = ctk.CTkLabel(header, text=lan_txt, font=ctk.CTkFont(size=11))
        self.lbl_lan_status.grid(row=0, column=1, sticky="e", padx=14, pady=(8, 2))

        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 10))

        self.users_tab_frame = ctk.CTkFrame(self.notebook, corner_radius=0)
        self.notebook.add(self.users_tab_frame, text="👥 Nhân sự & Phân quyền (Kanban / Bảng)")
        self._build_users_tab(self.users_tab_frame)

        if self.is_super_admin:
            self.kaizen_tab_frame = ctk.CTkFrame(self.notebook, corner_radius=0)
            self.notebook.add(self.kaizen_tab_frame, text="💡 Vé Đề xuất Cải tiến (PC0575)")
            self._build_kaizen_tab(self.kaizen_tab_frame)

        self.audit_tab_frame = ctk.CTkFrame(self.notebook, corner_radius=0)
        self.notebook.add(self.audit_tab_frame, text="🩺 Nhật ký Truy cập & Bảo mật")
        self._build_audit_tab(self.audit_tab_frame)

    def _build_users_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        # Toolbar
        toolbar = ctk.CTkFrame(parent, corner_radius=8)
        toolbar.grid(row=0, column=0, sticky="ew", padx=10, pady=8)

        ctk.CTkButton(toolbar, text="➕ Thêm nhân sự", width=120, fg_color="#10B981", hover_color="#059669", command=self._open_add_user).pack(side="left", padx=(8, 4), pady=6)
        ctk.CTkButton(toolbar, text="✏️ Sửa / Quyền", width=110, command=self._open_edit_selected_user).pack(side="left", padx=4, pady=6)
        ctk.CTkButton(toolbar, text="✅ Duyệt", width=85, fg_color="#2563EB", hover_color="#1D4ED8", command=lambda: self._change_selected_status(STATUS_APPROVED)).pack(side="left", padx=4, pady=6)
        ctk.CTkButton(toolbar, text="⛔ Khóa", width=85, fg_color="#EF4444", hover_color="#DC2626", command=lambda: self._change_selected_status(STATUS_DISABLED)).pack(side="left", padx=4, pady=6)
        ctk.CTkButton(toolbar, text="🗑️ Xóa", width=75, fg_color="gray55", hover_color="gray45", command=self._delete_selected_user).pack(side="left", padx=4, pady=6)
        ctk.CTkButton(toolbar, text="🔄 Đồng bộ & AD", width=120, command=self.refresh_all).pack(side="left", padx=4, pady=6)
        ctk.CTkButton(toolbar, text="🔑 Đổi PIN", width=90, fg_color="gray45", command=lambda: _prompt_pin_setup(self, self.registry, str(self.actor_profile.get("windows_username", "")))).pack(side="left", padx=4, pady=6)
        if self.is_super_admin:
            ctk.CTkButton(
                toolbar,
                text="🔓 Reset PIN PC1097",
                width=130,
                fg_color=("#D97706", "#B45309"),
                command=self._issue_pc1097_pin_reset,
            ).pack(side="left", padx=4, pady=6)

        # Right side view toggle + department filter
        view_seg = ctk.CTkSegmentedButton(
            toolbar,
            values=["🗂️ Kanban", "📋 Bảng chi tiết"],
            height=28,
            command=self._on_view_mode_toggle,
        )
        view_seg.pack(side="right", padx=8, pady=6)
        view_seg.set("🗂️ Kanban")

        if self.is_super_admin:
            dept_menu = ctk.CTkOptionMenu(
                toolbar,
                values=["Tất cả bộ phận", "Kỹ thuật chế tạo (KTCT)", "Chế tạo linh kiện (CTLK)"],
                width=190,
                height=28,
                command=self._on_dept_filter_changed,
            )
            dept_menu.pack(side="right", padx=4, pady=6)
            dept_menu.set("Tất cả bộ phận")

        # Main host switching Kanban vs Table
        self.user_body = ctk.CTkFrame(parent, fg_color="transparent")
        self.user_body.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
        self.user_body.grid_columnconfigure(0, weight=1)
        self.user_body.grid_rowconfigure(0, weight=1)

        # Kanban frame (3 columns)
        self.user_kanban_frame = ctk.CTkFrame(self.user_body, fg_color="transparent")
        self.user_kanban_frame.grid(row=0, column=0, sticky="nsew")
        self.user_kanban_frame.grid_columnconfigure((0, 1, 2), weight=1, uniform="uk_cols")
        self.user_kanban_frame.grid_rowconfigure(0, weight=1)

        self._kanban_cols: dict[str, ctk.CTkScrollableFrame] = {}
        col_specs = [
            (STATUS_PENDING, "⏳ Chờ duyệt (Pending)", ("#FEF3C7", "#78350F")),
            (STATUS_APPROVED, "✅ Đã duyệt (Approved)", ("#D1FAE5", "#064E3B")),
            (STATUS_DISABLED, "⛔ Đã khóa (Disabled)", ("#FEE2E2", "#7F1D1D")),
        ]
        for idx, (st_key, title_txt, hdr_color) in enumerate(col_specs):
            col_box = ctk.CTkFrame(self.user_kanban_frame, corner_radius=10)
            col_box.grid(row=0, column=idx, sticky="nsew", padx=5)
            col_box.grid_rowconfigure(1, weight=1)
            col_box.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                col_box,
                text=title_txt,
                font=ctk.CTkFont(size=13, weight="bold"),
                fg_color=hdr_color,
                corner_radius=8,
                height=34,
            ).grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 4))
            scroll = ctk.CTkScrollableFrame(col_box, corner_radius=6)
            scroll.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
            scroll.grid_columnconfigure(0, weight=1)
            self._kanban_cols[st_key] = scroll

        # Table frame
        self.user_table_frame = ctk.CTkFrame(self.user_body, corner_radius=8)
        self.user_table_frame.grid(row=0, column=0, sticky="nsew")
        self.user_table_frame.grid_rowconfigure(0, weight=1)
        self.user_table_frame.grid_columnconfigure(0, weight=1)

        cols = ("user", "ad_name", "vn_name", "email", "pc", "dept", "role", "manual", "status", "prints", "last")
        self.user_tree = ttk.Treeview(self.user_table_frame, columns=cols, show="headings", selectmode="browse")
        headers = {
            "user": ("Tài khoản", 95),
            "ad_name": ("Tên AD", 130),
            "vn_name": ("Tên tiếng Việt", 140),
            "email": ("Email", 170),
            "pc": ("PC cấp phép", 95),
            "dept": ("Bộ phận", 75),
            "role": ("Quyền", 130),
            "manual": ("Nhập tay ngoài 5000PJ", 115),
            "status": ("Trạng thái", 90),
            "prints": ("SL tem", 60),
            "last": ("Lần cuối", 125),
        }
        for k, (h_txt, width) in headers.items():
            self.user_tree.heading(k, text=h_txt)
            self.user_tree.column(k, width=width, anchor="center" if k in ("pc", "dept", "manual", "status", "prints") else "w")
        self.user_tree.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.user_tree.bind("<<TreeviewSelect>>", self._on_user_tree_select)
        self.user_tree.bind("<Double-Button-1>", lambda _e: self._open_edit_selected_user())

        self.user_table_frame.grid_remove()

    def _on_view_mode_toggle(self, choice: str) -> None:
        if "Bảng" in choice:
            self._view_mode_var.set("table")
            self.user_kanban_frame.grid_remove()
            self.user_table_frame.grid()
        else:
            self._view_mode_var.set("kanban")
            self.user_table_frame.grid_remove()
            self.user_kanban_frame.grid()

    def _on_dept_filter_changed(self, choice: str) -> None:
        if "KTCT" in choice:
            self._dept_filter_var.set(DEPT_KTCT)
        elif "CTLK" in choice:
            self._dept_filter_var.set(DEPT_CTLK)
        else:
            self._dept_filter_var.set("ALL")
        self._refresh_users_ui()

    def _on_user_tree_select(self, _event=None) -> None:
        sel = self.user_tree.selection()
        if sel:
            self._selected_account_key = sel[0]

    def _select_user_card(self, key: str) -> None:
        self._selected_account_key = key
        if key in self.user_tree.get_children():
            self.user_tree.selection_set(key)
        self._refresh_users_ui()

    def _refresh_users_ui(self) -> None:
        dept_filter = None if self._dept_filter_var.get() == "ALL" else self._dept_filter_var.get()
        users = self.registry.list_users_for_actor(self.actor_profile, department_filter=dept_filter)

        lan_txt = "🟢 Đồng bộ LAN OK" if self.registry.lan_connected else "🟠 Bộ nhớ cục bộ (Mất LAN)"
        self.lbl_lan_status.configure(text=lan_txt)

        # Populate Kanban columns
        for col_scroll in self._kanban_cols.values():
            for child in col_scroll.winfo_children():
                child.destroy()

        for row in self.user_tree.get_children():
            self.user_tree.delete(row)

        for u in users:
            key = u["account_key"]
            perms = u.get("permissions") or {}
            manual_txt = "Cho phép" if (u.get("role") == ROLE_SUPER_ADMIN or perms.get("allow_manual_entry")) else "Chỉ 5000PJ"
            self.user_tree.insert(
                "",
                "end",
                iid=key,
                values=(
                    u.get("windows_username", ""),
                    u.get("display_name", ""),
                    u.get("vn_name", ""),
                    u.get("email", ""),
                    u.get("assigned_pc", "*"),
                    u.get("department", ""),
                    ROLE_LABELS.get(u.get("role", ""), u.get("role", "")),
                    manual_txt,
                    STATUS_LABELS.get(u.get("status", ""), u.get("status", "")),
                    u.get("printed_count", 0),
                    u.get("last_used_at", "")[:16].replace("T", " "),
                ),
            )

            col_parent = self._kanban_cols.get(u.get("status", STATUS_PENDING), self._kanban_cols[STATUS_PENDING])
            is_sel = key == self._selected_account_key
            card = ctk.CTkFrame(
                col_parent,
                corner_radius=8,
                border_width=2 if is_sel else 1,
                border_color=("#2563EB", "#60A5FA") if is_sel else ("gray75", "gray30"),
            )
            card.pack(fill="x", padx=2, pady=4)
            display_title = u.get("vn_name") or u.get("display_name") or u.get("windows_username")
            hdr_lbl = ctk.CTkLabel(
                card,
                text=f"👤 {display_title} ({u.get('windows_username')})",
                font=ctk.CTkFont(size=12, weight="bold"),
                anchor="w",
            )
            hdr_lbl.pack(fill="x", padx=8, pady=(6, 0))
            meta_txt = (
                f"PC: {u.get('assigned_pc', '*')} · {u.get('department', '')} · {ROLE_LABELS.get(u.get('role', ''), '')}\n"
                f"Mail: {u.get('email') or '(chưa nhập)'} | Nhập tay: {manual_txt} | SL: {u.get('printed_count', 0)}"
            )
            meta_lbl = ctk.CTkLabel(card, text=meta_txt, font=ctk.CTkFont(size=10), justify="left", anchor="w")
            meta_lbl.pack(fill="x", padx=8, pady=(2, 4))

            qbtns = ctk.CTkFrame(card, fg_color="transparent")
            qbtns.pack(fill="x", padx=6, pady=(0, 6))
            ctk.CTkButton(qbtns, text="Chọn", width=54, height=24, font=ctk.CTkFont(size=10), command=lambda k=key: self._select_user_card(k)).pack(side="left", padx=2)
            ctk.CTkButton(qbtns, text="✏️ Sửa", width=58, height=24, font=ctk.CTkFont(size=10), command=lambda uobj=u: self._open_user_editor(uobj)).pack(side="left", padx=2)
            if u.get("status") != STATUS_APPROVED:
                ctk.CTkButton(qbtns, text="✅ Duyệt", width=65, height=24, fg_color="#10B981", font=ctk.CTkFont(size=10), command=lambda k=key: self._set_status_direct(k, STATUS_APPROVED)).pack(side="right", padx=2)
            elif u.get("role") != ROLE_SUPER_ADMIN:
                ctk.CTkButton(qbtns, text="⛔ Khóa", width=65, height=24, fg_color="#EF4444", font=ctk.CTkFont(size=10), command=lambda k=key: self._set_status_direct(k, STATUS_DISABLED)).pack(side="right", padx=2)

            for w in (card, hdr_lbl, meta_lbl):
                w.bind("<Button-1>", lambda _e, k=key: self._select_user_card(k))

    def _set_status_direct(self, key: str, new_status: str) -> None:
        try:
            self.registry.set_user_status(self.actor_profile, key, new_status)
            self._selected_account_key = key
            self.refresh_all()
            if self.on_users_changed:
                self.on_users_changed()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Lỗi phân quyền", str(exc), parent=self)

    def _change_selected_status(self, new_status: str) -> None:
        if not self._selected_account_key:
            messagebox.showinfo("Chọn tài khoản", "Vui lòng bấm chọn một tài khoản trước.", parent=self)
            return
        self._set_status_direct(self._selected_account_key, new_status)

    def _delete_selected_user(self) -> None:
        if not self._selected_account_key:
            messagebox.showinfo("Chọn tài khoản", "Vui lòng chọn một tài khoản để xóa.", parent=self)
            return
        if not messagebox.askyesno("Xác nhận xóa", f"Bạn chắc chắn muốn xóa tài khoản '{self._selected_account_key}'?", parent=self):
            return
        try:
            self.registry.delete_user(self.actor_profile, self._selected_account_key)
            self._selected_account_key = None
            self.refresh_all()
            if self.on_users_changed:
                self.on_users_changed()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Không thể xóa", str(exc), parent=self)

    def _issue_pc1097_pin_reset(self) -> None:
        if not messagebox.askyesno(
            "Reset PIN PC1097",
            "Cấp phép cho trạm Semi Admin CTLK (PC1097) đặt lại mã PIN Admin mới trong lần mở Kanban tiếp theo?",
            parent=self,
        ):
            return
        try:
            self.registry.request_machine_pin_reset(self.actor_profile, "PC1097")
            messagebox.showinfo("Thành công", "Đã phát lệnh đặt lại PIN cho máy PC1097.", parent=self)
            self._refresh_audit_ui()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Lỗi", str(exc), parent=self)

    def _open_add_user(self) -> None:
        self._open_user_editor(None)

    def _open_edit_selected_user(self) -> None:
        if not self._selected_account_key:
            messagebox.showinfo("Chọn tài khoản", "Vui lòng chọn một tài khoản để chỉnh sửa.", parent=self)
            return
        users = {u["account_key"]: u for u in self.registry.list_users_for_actor(self.actor_profile)}
        target = users.get(self._selected_account_key)
        if not target:
            messagebox.showwarning("Không truy cập được", "Tài khoản không thuộc phạm vi quản lý của bạn.", parent=self)
            return
        self._open_user_editor(target)

    def _open_user_editor(self, existing: dict[str, Any] | None) -> None:
        dlg = ctk.CTkToplevel(self)
        dlg.title("✏️ Sửa nhân sự & Phân quyền" if existing else "➕ Thêm nhân sự mới")
        dlg.transient(self)
        dlg.grab_set()
        dlg.geometry("500x520")
        dlg.grid_columnconfigure(1, weight=1)

        user_var = ctk.StringVar(master=dlg, value=(existing or {}).get("windows_username", ""))
        ad_var = ctk.StringVar(master=dlg, value=(existing or {}).get("display_name", ""))
        vn_var = ctk.StringVar(master=dlg, value=(existing or {}).get("vn_name", ""))
        mail_var = ctk.StringVar(master=dlg, value=(existing or {}).get("email", ""))
        pc_var = ctk.StringVar(master=dlg, value=(existing or {}).get("assigned_pc", "*"))
        dept_default = (existing or {}).get("department", DEPT_KTCT if self.is_super_admin else DEPT_CTLK)
        dept_var = ctk.StringVar(master=dlg, value=dept_default)
        role_var = ctk.StringVar(master=dlg, value=(existing or {}).get("role", ROLE_OPERATOR))
        status_var = ctk.StringVar(master=dlg, value=(existing or {}).get("status", STATUS_APPROVED))
        notes_var = ctk.StringVar(master=dlg, value=(existing or {}).get("notes", ""))

        perms = (existing or {}).get("permissions") or {}
        can_print_var = ctk.BooleanVar(master=dlg, value=bool(perms.get("can_print", True)))
        manual_var = ctk.BooleanVar(master=dlg, value=bool(perms.get("allow_manual_entry", False)))
        layout_var = ctk.BooleanVar(master=dlg, value=bool(perms.get("can_edit_layout", False)))

        def add_row(r: int, lbl: str, var: ctk.StringVar, readonly: bool = False):
            ctk.CTkLabel(dlg, text=lbl, font=ctk.CTkFont(size=11, weight="bold")).grid(row=r, column=0, sticky="w", padx=16, pady=4)
            e = ctk.CTkEntry(dlg, textvariable=var, height=28)
            e.grid(row=r, column=1, sticky="ew", padx=(4, 16), pady=4)
            if readonly:
                e.configure(state="readonly")
            return e

        add_row(0, "Tài khoản Windows (*):", user_var, readonly=bool(existing))
        ctk.CTkButton(
            dlg,
            text="🔎 Tra cứu tên AD từ Windows",
            height=26,
            font=ctk.CTkFont(size=11),
            command=lambda: ad_var.set(lookup_windows_account_profile(user_var.get()).get("display_name", "") or ad_var.get()),
        ).grid(row=1, column=1, sticky="w", padx=4, pady=2)
        add_row(2, "Tên AD (Active Directory):", ad_var)
        add_row(3, "Tên tiếng Việt:", vn_var)
        add_row(4, "Email (@dtvn.kyocera.com):", mail_var)
        add_row(5, "PC cấp phép (* = mọi PC):", pc_var)

        ctk.CTkLabel(dlg, text="Bộ phận:", font=ctk.CTkFont(size=11, weight="bold")).grid(row=6, column=0, sticky="w", padx=16, pady=4)
        dept_choices = [DEPT_KTCT, DEPT_CTLK] if self.is_super_admin else [DEPT_CTLK]
        dept_menu = ctk.CTkOptionMenu(dlg, values=dept_choices, variable=dept_var, height=28)
        dept_menu.grid(row=6, column=1, sticky="ew", padx=(4, 16), pady=4)
        if not self.is_super_admin:
            dept_menu.configure(state="disabled")

        ctk.CTkLabel(dlg, text="Vai trò:", font=ctk.CTkFont(size=11, weight="bold")).grid(row=7, column=0, sticky="w", padx=16, pady=4)
        role_choices = [ROLE_OPERATOR, ROLE_VIEWER, ROLE_SEMI_ADMIN_CTLK, ROLE_SUPER_ADMIN] if self.is_super_admin else [ROLE_OPERATOR, ROLE_VIEWER, ROLE_SEMI_ADMIN_CTLK]
        ctk.CTkOptionMenu(dlg, values=role_choices, variable=role_var, height=28).grid(row=7, column=1, sticky="ew", padx=(4, 16), pady=4)

        ctk.CTkLabel(dlg, text="Trạng thái:", font=ctk.CTkFont(size=11, weight="bold")).grid(row=8, column=0, sticky="w", padx=16, pady=4)
        ctk.CTkOptionMenu(dlg, values=[STATUS_APPROVED, STATUS_PENDING, STATUS_DISABLED], variable=status_var, height=28).grid(row=8, column=1, sticky="ew", padx=(4, 16), pady=4)

        ctk.CTkCheckBox(dlg, text="Được phép in tem (Xuất PDF)", variable=can_print_var).grid(row=9, column=1, sticky="w", padx=4, pady=3)
        ctk.CTkCheckBox(dlg, text="Cho phép tự nhập tay (Khi không có 5000PJ)", variable=manual_var).grid(row=10, column=1, sticky="w", padx=4, pady=3)
        ctk.CTkCheckBox(dlg, text="Được phép chỉnh sửa Layout tem", variable=layout_var).grid(row=11, column=1, sticky="w", padx=4, pady=3)

        add_row(12, "Ghi chú:", notes_var)

        def save_user() -> None:
            try:
                saved = self.registry.upsert_user(
                    self.actor_profile,
                    account_key=(existing or {}).get("account_key"),
                    windows_username=user_var.get(),
                    display_name=ad_var.get(),
                    vn_name=vn_var.get(),
                    email=mail_var.get(),
                    department=dept_var.get(),
                    assigned_pc=pc_var.get(),
                    role=role_var.get(),
                    status=status_var.get(),
                    permissions={
                        "can_print": can_print_var.get(),
                        "allow_manual_entry": manual_var.get(),
                        "can_edit_layout": layout_var.get(),
                        "can_submit_feedback": True,
                    },
                    notes=notes_var.get(),
                )
                self._selected_account_key = saved["account_key"]
                dlg.destroy()
                self.refresh_all()
                if self.on_users_changed:
                    self.on_users_changed()
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Không thể lưu", str(exc), parent=dlg)

        btns = ctk.CTkFrame(dlg, fg_color="transparent")
        btns.grid(row=13, column=0, columnspan=2, sticky="ew", padx=16, pady=12)
        ctk.CTkButton(btns, text="Hủy", width=90, fg_color="gray60", command=dlg.destroy).pack(side="right", padx=(8, 0))
        ctk.CTkButton(btns, text="💾 Lưu thông tin", width=150, fg_color="#10B981", command=save_user).pack(side="right")

    # ------------------------------------------------------------------ KAIZEN TAB (PC0575 ONLY)

    def _build_kaizen_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=62, uniform="kz_cols")
        parent.grid_columnconfigure(1, weight=38, uniform="kz_cols")
        parent.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(parent, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(8, 4), pady=8)
        left.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="kz_kcols")
        left.grid_rowconfigure(0, weight=1)

        self._kaizen_cols: dict[str, ctk.CTkScrollableFrame] = {}
        kz_specs = [
            (KANBAN_STATUS_NEW, "🆕 Mới", ("#DBEAFE", "#1E3A8A")),
            (KANBAN_STATUS_CLARIFY, "❓ Chờ làm rõ", ("#FEF3C7", "#78350F")),
            (KANBAN_STATUS_IN_PROGRESS, "🔧 Đang xử lý", ("#E0E7FF", "#312E81")),
            (KANBAN_STATUS_DONE, "✅ Hoàn thành", ("#D1FAE5", "#064E3B")),
        ]
        for idx, (st_key, hdr_txt, hdr_color) in enumerate(kz_specs):
            box = ctk.CTkFrame(left, corner_radius=8)
            box.grid(row=0, column=idx, sticky="nsew", padx=3)
            box.grid_rowconfigure(1, weight=1)
            box.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(box, text=hdr_txt, font=ctk.CTkFont(size=12, weight="bold"), fg_color=hdr_color, corner_radius=6, height=30).grid(
                row=0, column=0, sticky="ew", padx=4, pady=(4, 2)
            )
            scr = ctk.CTkScrollableFrame(box, corner_radius=6)
            scr.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
            scr.grid_columnconfigure(0, weight=1)
            self._kaizen_cols[st_key] = scr

        # Right detail + thread builder
        detail = ctk.CTkFrame(parent, corner_radius=10)
        detail.grid(row=0, column=1, sticky="nsew", padx=(4, 8), pady=8)
        detail.grid_columnconfigure(0, weight=1)
        detail.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(detail, text="📄 Chi tiết Vé & Thư Hỏi đáp", font=ctk.CTkFont(size=14, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 4)
        )
        self.lbl_kz_meta = ctk.CTkLabel(detail, text="Chọn một vé cải tiến bên trái để xem.", font=ctk.CTkFont(size=11), justify="left", wraplength=410)
        self.lbl_kz_meta.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))

        self.txt_kz_detail = ctk.CTkTextbox(detail, font=ctk.CTkFont(size=11))
        self.txt_kz_detail.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 6))

        self.lbl_kz_attachments = ctk.CTkLabel(detail, text="", font=ctk.CTkFont(size=11), text_color=("#2563EB", "#60A5FA"), justify="left", wraplength=410)
        self.lbl_kz_attachments.grid(row=3, column=0, sticky="w", padx=12, pady=(0, 4))

        ctk.CTkLabel(detail, text="Câu hỏi bổ sung của AI / Admin (tùy chọn):", font=ctk.CTkFont(size=11, weight="bold")).grid(
            row=4, column=0, sticky="w", padx=12, pady=(2, 2)
        )
        self.ent_extra_question = ctk.CTkEntry(detail, placeholder_text="VD: Cho hỏi thêm bạn đang in ở máy in line nào?")
        self.ent_extra_question.grid(row=5, column=0, sticky="ew", padx=12, pady=(0, 6))

        kz_btns = ctk.CTkFrame(detail, fg_color="transparent")
        kz_btns.grid(row=6, column=0, sticky="ew", padx=12, pady=(0, 10))
        kz_btns.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            kz_btns,
            text="📧 Dựng & Mở Thư Hỏi Đáp (Re:)",
            fg_color="#F59E0B",
            hover_color="#D97706",
            text_color="white",
            command=self._open_clarification_email,
        ).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        ctk.CTkButton(kz_btns, text="🖼️ Mở ảnh đính kèm", command=self._open_selected_ticket_images).grid(row=1, column=0, sticky="ew", padx=(0, 3), pady=2)
        ctk.CTkButton(kz_btns, text="🔧 Đang xử lý", fg_color="#2563EB", command=lambda: self._move_ticket_status(KANBAN_STATUS_IN_PROGRESS)).grid(row=1, column=1, sticky="ew", padx=(3, 0), pady=2)
        ctk.CTkButton(kz_btns, text="❓ Cần làm rõ", fg_color="#D97706", command=lambda: self._move_ticket_status(KANBAN_STATUS_CLARIFY)).grid(row=2, column=0, sticky="ew", padx=(0, 3), pady=2)
        ctk.CTkButton(kz_btns, text="✅ Hoàn thành", fg_color="#10B981", command=lambda: self._move_ticket_status(KANBAN_STATUS_DONE)).grid(row=2, column=1, sticky="ew", padx=(3, 0), pady=2)

    def _refresh_kaizen_ui(self) -> None:
        if not self.is_super_admin or not hasattr(self, "_kaizen_cols"):
            return
        for col in self._kaizen_cols.values():
            for child in col.winfo_children():
                child.destroy()

        tickets = self.kaizen_store.load_all_tickets()
        by_id = {t["ticket_id"]: t for t in tickets}
        for t in tickets:
            tid = t["ticket_id"]
            st = t.get("kanban_status", KANBAN_STATUS_NEW)
            col = self._kaizen_cols.get(st, self._kaizen_cols[KANBAN_STATUS_NEW])
            is_sel = tid == self._selected_ticket_id
            card = ctk.CTkFrame(
                col,
                corner_radius=6,
                border_width=2 if is_sel else 1,
                border_color=("#2563EB", "#60A5FA") if is_sel else ("gray75", "gray30"),
            )
            card.pack(fill="x", padx=2, pady=3)
            clarity = t.get("clarity_report") or {}
            badge = "⚠️ " if not clarity.get("is_clear", True) else ""
            lbl_t = ctk.CTkLabel(card, text=f"{badge}{t.get('title', tid)}", font=ctk.CTkFont(size=11, weight="bold"), anchor="w", wraplength=150, justify="left")
            lbl_t.pack(fill="x", padx=6, pady=(5, 1))
            lbl_m = ctk.CTkLabel(card, text=f"{t.get('department', '')} · {t.get('sender_machine', '')}\n{tid}", font=ctk.CTkFont(size=9), anchor="w", justify="left")
            lbl_m.pack(fill="x", padx=6, pady=(0, 5))
            for w in (card, lbl_t, lbl_m):
                w.bind("<Button-1>", lambda _e, k=tid: self._select_kaizen_ticket(k))

        if self._selected_ticket_id and self._selected_ticket_id in by_id:
            self._render_ticket_detail(by_id[self._selected_ticket_id])
        elif tickets:
            self._select_kaizen_ticket(tickets[0]["ticket_id"])

    def _select_kaizen_ticket(self, ticket_id: str) -> None:
        self._selected_ticket_id = ticket_id
        ticket = self.kaizen_store.get_ticket(ticket_id)
        if ticket:
            self._render_ticket_detail(ticket)
        self._refresh_kaizen_cards_selection_only()

    def _refresh_kaizen_cards_selection_only(self) -> None:
        # Lightweight visual update via full refresh when ticket count is moderate
        tickets = self.kaizen_store.load_all_tickets()
        for t in tickets:
            if t["ticket_id"] == self._selected_ticket_id:
                self._render_ticket_detail(t)
                break

    def _render_ticket_detail(self, ticket: dict[str, Any]) -> None:
        clarity = ticket.get("clarity_report") or {}
        atts = self.kaizen_store.resolve_attachment_paths(ticket)
        self.lbl_kz_meta.configure(
            text=(
                f"Mã vé: {ticket.get('ticket_id')} | Trạng thái: {KANBAN_STATUS_LABELS.get(ticket.get('kanban_status', ''), '')}\n"
                f"Người gửi: {ticket.get('sender_display_name', '')} <{ticket.get('sender_email', '')}> ({ticket.get('sender_machine', '')} · {ticket.get('department', '')})"
            )
        )
        questions_txt = "\n".join(f"  {i}. {q}" for i, q in enumerate(clarity.get("clarification_questions") or [], start=1))
        draft = build_clarification_email_thread(ticket, mode="clarify")
        content = (
            f"=== ĐÁNH GIÁ ĐỘ RÕ RÀNG ({clarity.get('score', 0)}/100) ===\n"
            f"{clarity.get('ai_summary', '')}\n"
            + (f"Câu hỏi đề xuất:\n{questions_txt}\n\n" if questions_txt else "\n")
            + f"=== HIỆN TRẠNG ===\n{ticket.get('current_situation', '')}\n\n"
            + f"=== ĐỀ XUẤT CẢI TIẾN ===\n{ticket.get('proposed_improvement', '')}\n\n"
            + f"=== BẢN NHÁP THƯ HỎI ĐÁP DỰNG SẴN ===\n"
            + f"To: {draft['to']}\nSubject: {draft['subject']}\n\n{draft['body']}"
        )
        self.txt_kz_detail.configure(state="normal")
        self.txt_kz_detail.delete("1.0", "end")
        self.txt_kz_detail.insert("1.0", content)
        self.txt_kz_detail.configure(state="disabled")
        self.lbl_kz_attachments.configure(text=f"📎 Ảnh đính kèm ({len(atts)}): " + ", ".join(p.name for p in atts) if atts else "📎 Không có ảnh đính kèm")

    def _open_selected_ticket_images(self) -> None:
        if not self._selected_ticket_id:
            return
        ticket = self.kaizen_store.get_ticket(self._selected_ticket_id)
        if not ticket:
            return
        atts = self.kaizen_store.resolve_attachment_paths(ticket)
        if not atts:
            messagebox.showinfo("Ảnh đính kèm", "Vé này không có hình ảnh đính kèm.", parent=self)
            return
        for img in atts:
            if os.name == "nt":
                try:
                    os.startfile(str(img))  # noqa: S606
                except OSError:
                    pass

    def _open_clarification_email(self) -> None:
        if not self._selected_ticket_id:
            return
        extra = self.ent_extra_question.get().strip()
        if extra:
            self.kaizen_store.flag_ticket_for_clarification(self._selected_ticket_id, [extra])
            self.ent_extra_question.delete(0, "end")
        ticket = self.kaizen_store.get_ticket(self._selected_ticket_id)
        if not ticket:
            return
        spec = build_clarification_email_thread(ticket, mode="clarify")
        res = open_outlook_draft_or_eml(
            spec,
            drafts_dir=self.kaizen_store.paths.data_dir / "feedback_drafts",
            ticket_id=ticket["ticket_id"],
            attachments=self.kaizen_store.resolve_attachment_paths(ticket),
            open_ui=True,
        )
        self.kaizen_store.update_ticket_status(ticket["ticket_id"], KANBAN_STATUS_CLARIFY)
        self._refresh_kaizen_ui()
        messagebox.showinfo(
            "Đã dựng thư Hỏi đáp",
            f"Đã mở bản nháp thư trả lời đúng luồng [{ticket['ticket_id']}] tới {spec['to']} ({res['method']}).",
            parent=self,
        )

    def _move_ticket_status(self, new_status: str) -> None:
        if not self._selected_ticket_id:
            return
        try:
            self.kaizen_store.update_ticket_status(self._selected_ticket_id, new_status)
            self._refresh_kaizen_ui()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Lỗi cập nhật vé", str(exc), parent=self)

    # ------------------------------------------------------------------ AUDIT TAB

    def _build_audit_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)
        cols = ("time", "event", "actor", "pc", "dept", "target", "detail")
        self.audit_tree = ttk.Treeview(parent, columns=cols, show="headings", selectmode="browse")
        for k, h_txt, w in (
            ("time", "Thời gian", 150),
            ("event", "Sự kiện", 160),
            ("actor", "Người thao tác", 100),
            ("pc", "Máy", 95),
            ("dept", "Bộ phận", 70),
            ("target", "Đối tượng", 110),
            ("detail", "Chi tiết", 420),
        ):
            self.audit_tree.heading(k, text=h_txt)
            self.audit_tree.column(k, width=w, anchor="w")
        self.audit_tree.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)

    def _refresh_audit_ui(self) -> None:
        if not hasattr(self, "audit_tree"):
            return
        for row in self.audit_tree.get_children():
            self.audit_tree.delete(row)
        for item in self.registry.read_audit_logs(actor_profile=self.actor_profile, limit=200):
            self.audit_tree.insert(
                "",
                "end",
                values=(
                    str(item.get("timestamp", ""))[:19].replace("T", " "),
                    item.get("event", ""),
                    item.get("actor_username", ""),
                    item.get("actor_machine", ""),
                    item.get("department", ""),
                    item.get("target_account", ""),
                    item.get("detail", ""),
                ),
            )

    def refresh_all(self) -> None:
        self._refresh_users_ui()
        if self.is_super_admin:
            self._refresh_kaizen_ui()
        self._refresh_audit_ui()
