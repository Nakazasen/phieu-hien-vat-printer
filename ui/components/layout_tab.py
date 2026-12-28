from tkinter import ttk

import customtkinter as ctk

from core.slip_printer_engine import (
    A4_PAGE_LAYOUT_PRESETS,
    EDI_LABEL_HEIGHT,
    EDI_LABEL_WIDTH,
    FIELD_LABELS,
    LETTER_PAGE_LAYOUT_PRESETS,
    PT_PER_MM,
    list_layout_items,
    validate_a4_page_layout,
    validate_letter_page_layout,
)
from ui.app_controller import AppController


class LayoutTabPanel(ctk.CTkFrame):
    def __init__(self, master, controller: AppController, **kwargs):
        super().__init__(master, **kwargs)
        self.controller = controller
        self.app_state = controller.app_state
        self.step_size_var = ctk.StringVar(value="5")
        self._build()

    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=4, uniform="layout_cols")
        self.grid_columnconfigure(1, weight=6, uniform="layout_cols")
        self.grid_rowconfigure(0, weight=1)

        # --- CỘT TRÁI: DANH SÁCH PHẦN TỬ ---
        self.list_frame = ctk.CTkFrame(self, corner_radius=12)
        list_frame = self.list_frame
        list_frame.grid(row=0, column=0, sticky="nsew", padx=(10, 5), pady=10)
        list_frame.grid_rowconfigure(1, weight=1)
        list_frame.grid_columnconfigure(0, weight=1)

        header_left = ctk.CTkFrame(list_frame, fg_color="transparent")
        header_left.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(10, 4))
        ctk.CTkLabel(header_left, text="📋 Danh sách phần tử trên phiếu", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=0, column=0, sticky="w"
        )
        ctk.CTkLabel(
            header_left,
            text="Bấm vào một dòng bên dưới để bắt đầu căn chỉnh vị trí",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray60"),
        ).grid(row=1, column=0, sticky="w", pady=(1, 0))

        columns = ("label", "field", "x", "y")
        self.layout_tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=6)
        self.layout_tree.heading("label", text="Vị trí trên phiếu")
        self.layout_tree.heading("field", text="Loại nội dung")
        self.layout_tree.heading("x", text="Cách mép trái (X)")
        self.layout_tree.heading("y", text="Cách mép trên (Y)")
        self.layout_tree.column("label", width=170, anchor="w")
        self.layout_tree.column("field", width=110, anchor="w")
        self.layout_tree.column("x", width=90, anchor="center")
        self.layout_tree.column("y", width=90, anchor="center")
        self.layout_tree.grid(row=1, column=0, sticky="nsew", padx=(10, 0), pady=(0, 0))

        layout_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.layout_tree.yview)
        layout_scroll.grid(row=1, column=1, sticky="ns", padx=(0, 10), pady=(0, 0))

        tree_scroll_x = ttk.Scrollbar(list_frame, orient="horizontal", command=self.layout_tree.xview)
        tree_scroll_x.grid(row=2, column=0, sticky="ew", padx=(10, 0), pady=(0, 10))

        self.layout_tree.configure(yscrollcommand=layout_scroll.set, xscrollcommand=tree_scroll_x.set)
        tree_scroll_x.configure(command=self.layout_tree.xview)
        self.layout_tree.bind("<<TreeviewSelect>>", self._on_tree_selected)

        # --- CỘT PHẢI: BẢNG ĐIỀU KHIỂN TRỰC QUAN (CUỘN MƯỢT, KHÔNG BỊ KHUẤT NÚT) ---
        self.editor_frame = ctk.CTkScrollableFrame(self, corner_radius=12)
        editor = self.editor_frame
        editor.grid(row=0, column=1, sticky="nsew", padx=(5, 10), pady=10)
        editor.grid_columnconfigure(0, weight=1)

        # Tiêu đề & Phần tử đang chọn
        header_right = ctk.CTkFrame(editor, fg_color="transparent")
        header_right.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        ctk.CTkLabel(header_right, text="🎮 Bảng điều hướng vị trí", font=ctk.CTkFont(size=16, weight="bold")).grid(
            row=0, column=0, sticky="w"
        )

        active_card = ctk.CTkFrame(editor, corner_radius=8, fg_color=("gray90", "gray20"))
        active_card.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        active_card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(active_card, text="Đang chọn:", font=ctk.CTkFont(size=12, weight="bold")).grid(row=0, column=0, padx=(10, 4), pady=6)
        self.active_label_display = ctk.CTkLabel(
            active_card, textvariable=self.app_state.layout_label_var, font=ctk.CTkFont(size=13, weight="bold"), text_color="#10B981"
        )
        self.active_label_display.grid(row=0, column=1, sticky="w", padx=(0, 10), pady=6)

        # ========================================================
        # KHỐI TÙY CHỌN HIỂN THỊ TEM IN THÔNG MINH (SMART UX/UI)
        # ========================================================
        self.options_card = ctk.CTkFrame(
            editor, corner_radius=10, fg_color=("gray94", "gray18"), border_width=1, border_color=("gray80", "gray28")
        )
        options_card = self.options_card
        options_card.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 8))
        options_card.grid_columnconfigure(0, weight=1)

        # Header của Card tùy chọn
        opt_header = ctk.CTkFrame(options_card, fg_color="transparent")
        opt_header.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        opt_header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            opt_header,
            text="🎛️ Tùy chọn hiển thị tem in",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            opt_header,
            text="Thiết kế mới 2026",
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("#10B981", "#047857"),
            text_color="white",
            corner_radius=6,
            padx=8,
            pady=2,
        ).grid(row=0, column=1, sticky="e")

        # Switch 1: Ẩn tổng số lượng / Chỉ in số lượng thùng
        s1_frame = ctk.CTkFrame(options_card, corner_radius=8, fg_color=("white", "gray22"))
        s1_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        s1_frame.grid_columnconfigure(0, weight=1)

        s1_top = ctk.CTkFrame(s1_frame, fg_color="transparent")
        s1_top.grid(row=0, column=0, sticky="ew", padx=10, pady=(6, 2))
        s1_top.grid_columnconfigure(0, weight=1)

        self.sw_hide_total = ctk.CTkSwitch(
            s1_top,
            text="Ẩn tổng số lượng (Chỉ in SL thùng)",
            font=ctk.CTkFont(size=12, weight="bold"),
            variable=self.app_state.opt_hide_total_qty_var,
            progress_color=("#10B981", "#059669"),
            command=self._on_switch_toggle,
        )
        self.sw_hide_total.grid(row=0, column=0, sticky="w")

        self.lbl_total_status = ctk.CTkLabel(
            s1_top,
            text="[Chỉ in 20]" if self.app_state.opt_hide_total_qty_var.get() else "[In 20 / 60]",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=("#059669", "#34D399") if self.app_state.opt_hide_total_qty_var.get() else ("gray50", "gray50"),
        )
        self.lbl_total_status.grid(row=0, column=1, sticky="e")

        ctk.CTkLabel(
            s1_frame,
            text="• BẬT: Chỉ in số lượng 1 thùng (ví dụ: 20) căn giữa ô hàng giao.\n• TẮT: In theo dạng cũ kèm gạch chéo (ví dụ: 20 / 60).",
            font=ctk.CTkFont(size=11),
            text_color=("#475569", "#94A3B8"),
            justify="left",
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 6))

        # Switch 2: Ẩn số thùng tại ô PACKAGE QTY
        s2_frame = ctk.CTkFrame(options_card, corner_radius=8, fg_color=("white", "gray22"))
        s2_frame.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 6))
        s2_frame.grid_columnconfigure(0, weight=1)

        s2_top = ctk.CTkFrame(s2_frame, fg_color="transparent")
        s2_top.grid(row=0, column=0, sticky="ew", padx=10, pady=(6, 2))
        s2_top.grid_columnconfigure(0, weight=1)

        self.sw_hide_package = ctk.CTkSwitch(
            s2_top,
            text="Ẩn số thùng tại ô PACKAGE QTY",
            font=ctk.CTkFont(size=12, weight="bold"),
            variable=self.app_state.opt_hide_package_qty_var,
            progress_color=("#10B981", "#059669"),
            command=self._on_switch_toggle,
        )
        self.sw_hide_package.grid(row=0, column=0, sticky="w")

        self.lbl_pkg_status = ctk.CTkLabel(
            s2_top,
            text="[Ô trống]" if self.app_state.opt_hide_package_qty_var.get() else "[In 001/003]",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=("#059669", "#34D399") if self.app_state.opt_hide_package_qty_var.get() else ("gray50", "gray50"),
        )
        self.lbl_pkg_status.grid(row=0, column=1, sticky="e")

        ctk.CTkLabel(
            s2_frame,
            text="• BẬT: Để trống ô cạnh mã vạch PACKAGE QTY theo thiết kế mới.\n• TẮT: In số thứ tự thùng (ví dụ: 001/003) vào ô này.",
            font=ctk.CTkFont(size=11),
            text_color=("#475569", "#94A3B8"),
            justify="left",
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 6))

        # Lưu ý về các ô đóng dấu / ghi tay
        note_frame = ctk.CTkFrame(options_card, corner_radius=6, fg_color=("#EFF6FF", "#1E293B"))
        note_frame.grid(row=3, column=0, sticky="ew", padx=10, pady=(2, 6))
        ctk.CTkLabel(
            note_frame,
            text="✍️ Các ô Line QC, Part QC, PD, Ca/Đổi khuôn, Box No. & CAV No. là ô trắng để ghi tay hoặc đóng dấu thực tế tại xưởng.",
            font=ctk.CTkFont(size=11),
            text_color=("#1E40AF", "#93C5FD"),
            wraplength=310,
            justify="left",
        ).pack(padx=8, pady=6)

        # Cam kết toàn vẹn mã QR
        ctk.CTkLabel(
            options_card,
            text="🔒 Chuỗi mã QR (129 ký tự) luôn lưu đầy đủ 100% dữ liệu gốc bất kể tùy chọn hiển thị tem ở trên.",
            font=ctk.CTkFont(size=11, slant="italic"),
            text_color=("#475569", "#94A3B8"),
            wraplength=310,
            justify="left",
        ).grid(row=4, column=0, sticky="w", padx=12, pady=(0, 8))

        # 1. BƯỚC NHẢY (STEP SELECTOR)
        step_row = ctk.CTkFrame(editor, fg_color="transparent")
        step_row.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 6))
        ctk.CTkLabel(step_row, text="Mức dịch chuyển:", font=ctk.CTkFont(size=11, weight="bold")).pack(side="left", padx=(0, 8))
        for step_val, label in (("1", "1 mm (Tinh chỉnh)"), ("5", "5 mm (Chuẩn)"), ("15", "15 mm (Nhanh)")):
            ctk.CTkRadioButton(
                step_row, text=label, value=step_val, variable=self.step_size_var, font=ctk.CTkFont(size=11)
            ).pack(side="left", padx=6)

        # 2. CỤM NÚT ĐIỀU HƯỚNG D-PAD
        dpad_frame = ctk.CTkFrame(editor, corner_radius=8, fg_color=("gray92", "gray17"))
        dpad_frame.grid(row=4, column=0, sticky="ew", padx=10, pady=(0, 6))
        dpad_frame.grid_columnconfigure((0, 1, 2), weight=1)

        ctk.CTkButton(
            dpad_frame, text="⬆️ Lên trên", height=32, font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._nudge(0, -1)
        ).grid(row=0, column=1, padx=4, pady=(6, 2), sticky="ew")

        ctk.CTkButton(
            dpad_frame, text="⬅️ Sang trái", height=32, font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._nudge(-1, 0)
        ).grid(row=1, column=0, padx=(8, 2), pady=2, sticky="ew")

        ctk.CTkLabel(dpad_frame, text="🎯", font=ctk.CTkFont(size=16)).grid(row=1, column=1, pady=2)

        ctk.CTkButton(
            dpad_frame, text="➡️ Sang phải", height=32, font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._nudge(1, 0)
        ).grid(row=1, column=2, padx=(2, 8), pady=2, sticky="ew")

        ctk.CTkButton(
            dpad_frame, text="⬇️ Xuống dưới", height=32, font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._nudge(0, 1)
        ).grid(row=2, column=1, padx=4, pady=(2, 6), sticky="ew")

        # 3. CỤM THAY ĐỔI KÍCH THƯỚC (DÀNH CHO QR & Ô IN)
        size_frame = ctk.CTkFrame(editor, corner_radius=8, fg_color=("gray92", "gray17"))
        size_frame.grid(row=5, column=0, sticky="ew", padx=10, pady=(0, 6))
        size_frame.grid_columnconfigure((0, 1, 2, 3), weight=1)

        ctk.CTkLabel(size_frame, text="📐 Kích thước:", font=ctk.CTkFont(size=11, weight="bold")).grid(
            row=0, column=0, columnspan=4, sticky="w", padx=8, pady=(4, 2)
        )
        ctk.CTkButton(size_frame, text="➕ Rộng hơn", height=28, font=ctk.CTkFont(size=11), command=lambda: self._resize(1, 0)).grid(
            row=1, column=0, padx=(8, 2), pady=(0, 6), sticky="ew"
        )
        ctk.CTkButton(size_frame, text="➖ Hẹp hơn", height=28, font=ctk.CTkFont(size=11), command=lambda: self._resize(-1, 0)).grid(
            row=1, column=1, padx=2, pady=(0, 6), sticky="ew"
        )
        ctk.CTkButton(size_frame, text="➕ Cao hơn", height=28, font=ctk.CTkFont(size=11), command=lambda: self._resize(0, 1)).grid(
            row=1, column=2, padx=2, pady=(0, 6), sticky="ew"
        )
        ctk.CTkButton(size_frame, text="➖ Thấp hơn", height=28, font=ctk.CTkFont(size=11), command=lambda: self._resize(0, -1)).grid(
            row=1, column=3, padx=(2, 8), pady=(0, 6), sticky="ew"
        )

        # 4. CÁC NÚT LƯU & KHÔI PHỤC HÀNH ĐỘNG
        actions_frame = ctk.CTkFrame(editor, fg_color="transparent")
        actions_frame.grid(row=6, column=0, sticky="ew", padx=10, pady=(2, 6))
        actions_frame.grid_columnconfigure((0, 1, 2), weight=1)

        ctk.CTkButton(
            actions_frame,
            text="💾 Lưu vị trí này",
            height=36,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10B981",
            hover_color="#059669",
            text_color="white",
            command=self.controller.save_layout_config_to_disk,
        ).grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 6))

        ctk.CTkButton(
            actions_frame, text="🔄 Hủy chỉnh sửa", height=30, font=ctk.CTkFont(size=11), command=self.controller.reload_layout_config,
            fg_color=("gray75", "gray35"), hover_color=("gray65", "gray45"), text_color=("black", "white")
        ).grid(row=1, column=0, columnspan=2, sticky="ew", padx=(0, 3))

        ctk.CTkButton(
            actions_frame, text="⚙️ Khôi phục gốc", height=30, font=ctk.CTkFont(size=11), command=self.controller.reset_layout_config,
            fg_color="transparent", border_width=1, border_color=("gray60", "gray40"),
            text_color=("gray30", "gray70"), hover_color=("gray85", "gray25")
        ).grid(row=1, column=2, sticky="ew", padx=(3, 0))

        # Ghi chú hướng dẫn ngắn
        ctk.CTkLabel(
            editor,
            text="💡 Mẹo: Khi bấm các nút điều hướng trên, hình mẫu xem trước bên tab dữ liệu sẽ cập nhật vị trí ngay lập tức.",
            wraplength=320,
            justify="left",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray60"),
        ).grid(row=7, column=0, sticky="w", padx=10, pady=(2, 8))

        self._build_a4_page_layout_card(editor)

    def _build_a4_page_layout_card(self, parent) -> None:
        card = ctk.CTkFrame(parent, corner_radius=10, border_width=1, border_color=("gray75", "gray30"))
        self.page_layout_card = card
        card.grid(row=8, column=0, sticky="ew", padx=10, pady=(4, 12))
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card,
            text="📏 Dàn trang (A4 6 tem / Letter 4 tem) & Khe dao cắt (mm)",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 4))

        self._paper_target_map = {
            "A4 (6 tem)": "A4",
            "Letter (4 tem)": "Letter",
        }
        cur_paper = (
            self.app_state.paper_size_var.get()
            if hasattr(self.app_state, "paper_size_var")
            else "A4"
        )
        self._active_page_paper = "Letter" if str(cur_paper).strip().lower() == "letter" else "A4"

        self.paper_target_segment = ctk.CTkSegmentedButton(
            card,
            values=list(self._paper_target_map.keys()),
            height=26,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_page_target_selected,
        )
        self.paper_target_segment.grid(row=1, column=0, columnspan=2, sticky="ew", padx=10, pady=(2, 4))
        self.paper_target_segment.set("Letter (4 tem)" if self._active_page_paper == "Letter" else "A4 (6 tem)")

        self._preset_choices_by_paper = {
            "A4": {
                **{v["label"]: k for k, v in A4_PAGE_LAYOUT_PRESETS.items()},
                "Tùy chỉnh thông số (mm)": "custom",
            },
            "Letter": {
                **{v["label"]: k for k, v in LETTER_PAGE_LAYOUT_PRESETS.items()},
                "Tùy chỉnh thông số (mm)": "custom",
            },
        }
        self._preset_labels_by_paper = {
            paper: {v: k for k, v in mapping.items()}
            for paper, mapping in self._preset_choices_by_paper.items()
        }
        # Preserve legacy dict aliases for external callers/tests
        self._a4_preset_choices = self._preset_choices_by_paper["A4"]
        self._a4_preset_labels = self._preset_labels_by_paper["A4"]

        ctk.CTkLabel(card, text="Chế độ:", font=ctk.CTkFont(size=11, weight="bold")).grid(
            row=2, column=0, sticky="w", padx=(10, 6), pady=4
        )
        self.a4_preset_menu = ctk.CTkOptionMenu(
            card,
            values=list(self._preset_choices_by_paper[self._active_page_paper].keys()),
            height=28,
            font=ctk.CTkFont(size=11),
            command=self._on_a4_preset_selected,
        )
        self.a4_preset_menu.grid(row=2, column=1, sticky="ew", padx=(0, 10), pady=4)

        self._a4_inputs_frame, a4_entries = self._build_margin_entries_frame(
            card,
            self.app_state.a4_top_margin_mm_var,
            self.app_state.a4_row_gap_mm_var,
            self.app_state.a4_left_margin_mm_var,
            self.app_state.a4_column_gap_mm_var,
        )
        self.ent_a4_top, self.ent_a4_row_gap, self.ent_a4_left, self.ent_a4_col_gap = a4_entries

        self._letter_inputs_frame, letter_entries = self._build_margin_entries_frame(
            card,
            self.app_state.letter_top_margin_mm_var,
            self.app_state.letter_row_gap_mm_var,
            self.app_state.letter_left_margin_mm_var,
            self.app_state.letter_column_gap_mm_var,
        )
        self.ent_letter_top, self.ent_letter_row_gap, self.ent_letter_left, self.ent_letter_col_gap = letter_entries

        self.sw_cut_guides = ctk.CTkSwitch(
            card,
            text="In đường nét đứt căn dao cắt giữa khe",
            font=ctk.CTkFont(size=11),
            variable=self.app_state.draw_cut_guides_var,
            progress_color=("#10B981", "#059669"),
        )
        self.sw_cut_guides.grid(row=4, column=0, columnspan=2, sticky="w", padx=10, pady=(4, 4))

        self.lbl_a4_summary = ctk.CTkLabel(
            card,
            text="",
            font=ctk.CTkFont(size=10),
            text_color=("gray40", "gray60"),
            justify="left",
            wraplength=310,
        )
        self.lbl_a4_summary.grid(row=5, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 6))

        self.btn_apply_a4_layout = ctk.CTkButton(
            card,
            text="📐 Áp dụng & Lưu dàn trang A4",
            height=30,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color=("#2563EB", "#1D4ED8"),
            hover_color=("#1D4ED8", "#1E40AF"),
            text_color="white",
            command=self._on_apply_a4_page_layout,
        )
        self.btn_apply_a4_layout.grid(row=6, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 10))
        self._sync_page_layout_card_ui()

    def _build_margin_entries_frame(
        self,
        parent,
        top_var: ctk.StringVar,
        row_gap_var: ctk.StringVar,
        left_var: ctk.StringVar,
        col_gap_var: ctk.StringVar,
    ) -> tuple[ctk.CTkFrame, tuple[ctk.CTkEntry, ctk.CTkEntry, ctk.CTkEntry, ctk.CTkEntry]]:
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid_columnconfigure((1, 3), weight=1)

        ctk.CTkLabel(frame, text="Lề trên:", font=ctk.CTkFont(size=11)).grid(row=0, column=0, sticky="w", padx=(0, 4), pady=3)
        ent_top = ctk.CTkEntry(frame, textvariable=top_var, height=26, font=ctk.CTkFont(size=11))
        ent_top.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=3)

        ctk.CTkLabel(frame, text="Khe hàng:", font=ctk.CTkFont(size=11)).grid(row=0, column=2, sticky="w", padx=(4, 4), pady=3)
        ent_row_gap = ctk.CTkEntry(frame, textvariable=row_gap_var, height=26, font=ctk.CTkFont(size=11))
        ent_row_gap.grid(row=0, column=3, sticky="ew", padx=0, pady=3)

        ctk.CTkLabel(frame, text="Lề trái:", font=ctk.CTkFont(size=11)).grid(row=1, column=0, sticky="w", padx=(0, 4), pady=3)
        ent_left = ctk.CTkEntry(frame, textvariable=left_var, height=26, font=ctk.CTkFont(size=11))
        ent_left.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=3)

        ctk.CTkLabel(frame, text="Khe cột:", font=ctk.CTkFont(size=11)).grid(row=1, column=2, sticky="w", padx=(4, 4), pady=3)
        ent_col_gap = ctk.CTkEntry(frame, textvariable=col_gap_var, height=26, font=ctk.CTkFont(size=11))
        ent_col_gap.grid(row=1, column=3, sticky="ew", padx=0, pady=3)

        for entry in (ent_top, ent_row_gap, ent_left, ent_col_gap):
            entry.bind("<FocusOut>", lambda _e: self._sync_a4_summary_label(), add="+")
            entry.bind("<Return>", lambda _e: self._on_apply_a4_page_layout(), add="+")

        return frame, (ent_top, ent_row_gap, ent_left, ent_col_gap)

    def _on_page_target_selected(self, label: str) -> None:
        self._active_page_paper = self._paper_target_map.get(label, "A4")
        self._sync_page_layout_card_ui()

    def sync_paper_target_ui(self, paper_size: str) -> None:
        """Align the page-layout card editor tab with the selected paper size (A4 or Letter)."""
        target = "Letter" if str(paper_size).strip().lower() == "letter" else "A4"
        self._active_page_paper = target
        if hasattr(self, "paper_target_segment"):
            self.paper_target_segment.set("Letter (4 tem)" if target == "Letter" else "A4 (6 tem)")
        self._sync_page_layout_card_ui()

    def _sync_page_layout_card_ui(self) -> None:
        paper = getattr(self, "_active_page_paper", "A4")
        if hasattr(self, "_a4_inputs_frame") and hasattr(self, "_letter_inputs_frame"):
            if paper == "Letter":
                self._a4_inputs_frame.grid_remove()
                self._letter_inputs_frame.grid(row=3, column=0, columnspan=2, sticky="ew", padx=10, pady=2)
            else:
                self._letter_inputs_frame.grid_remove()
                self._a4_inputs_frame.grid(row=3, column=0, columnspan=2, sticky="ew", padx=10, pady=2)

        if hasattr(self, "a4_preset_menu") and hasattr(self, "_preset_choices_by_paper"):
            choices = list(self._preset_choices_by_paper[paper].keys())
            self.a4_preset_menu.configure(values=choices)
            preset_var = self.app_state.letter_preset_var if paper == "Letter" else self.app_state.a4_preset_var
            cur_preset = preset_var.get()
            label_map = self._preset_labels_by_paper[paper]
            self.a4_preset_menu.set(label_map.get(cur_preset, "Tùy chỉnh thông số (mm)"))

        if hasattr(self, "btn_apply_a4_layout"):
            btn_text = "📐 Áp dụng & Lưu dàn trang Letter" if paper == "Letter" else "📐 Áp dụng & Lưu dàn trang A4"
            self.btn_apply_a4_layout.configure(text=btn_text)

        self._sync_a4_summary_label()

    def _on_a4_preset_selected(self, label: str) -> None:
        paper = getattr(self, "_active_page_paper", "A4")
        preset_key = self._preset_choices_by_paper[paper].get(label, "custom")
        if paper == "Letter":
            self.app_state.letter_preset_var.set(preset_key)
            if preset_key in LETTER_PAGE_LAYOUT_PRESETS:
                preset = LETTER_PAGE_LAYOUT_PRESETS[preset_key]
                self.app_state.letter_top_margin_mm_var.set(str(preset["letter_top_margin_mm"]))
                self.app_state.letter_row_gap_mm_var.set(str(preset["letter_row_gap_mm"]))
                self.app_state.letter_left_margin_mm_var.set(str(preset["letter_left_margin_mm"]))
                self.app_state.letter_column_gap_mm_var.set(str(preset["letter_column_gap_mm"]))
        else:
            self.app_state.a4_preset_var.set(preset_key)
            if preset_key in A4_PAGE_LAYOUT_PRESETS:
                preset = A4_PAGE_LAYOUT_PRESETS[preset_key]
                self.app_state.a4_top_margin_mm_var.set(str(preset["a4_top_margin_mm"]))
                self.app_state.a4_row_gap_mm_var.set(str(preset["a4_row_gap_mm"]))
                self.app_state.a4_left_margin_mm_var.set(str(preset["a4_left_margin_mm"]))
                self.app_state.a4_column_gap_mm_var.set(str(preset["a4_column_gap_mm"]))
        self._sync_a4_summary_label()
        if preset_key != "custom":
            self._on_apply_a4_page_layout()

    def _sync_a4_summary_label(self) -> None:
        if not hasattr(self, "lbl_a4_summary"):
            return
        slip_w_mm = EDI_LABEL_WIDTH / PT_PER_MM
        slip_h_mm = EDI_LABEL_HEIGHT / PT_PER_MM
        paper = getattr(self, "_active_page_paper", "A4")
        try:
            if paper == "Letter":
                checked = validate_letter_page_layout(
                    {
                        "letter_top_margin_mm": self.app_state.letter_top_margin_mm_var.get(),
                        "letter_row_gap_mm": self.app_state.letter_row_gap_mm_var.get(),
                        "letter_left_margin_mm": self.app_state.letter_left_margin_mm_var.get(),
                        "letter_column_gap_mm": self.app_state.letter_column_gap_mm_var.get(),
                    }
                )
                bottom_mm = checked["letter_bottom_margin_mm"]
                right_mm = checked["letter_right_margin_mm"]
                paper_desc = "Letter 4 tem (2×2)"
            else:
                checked = validate_a4_page_layout(
                    {
                        "a4_top_margin_mm": self.app_state.a4_top_margin_mm_var.get(),
                        "a4_row_gap_mm": self.app_state.a4_row_gap_mm_var.get(),
                        "a4_left_margin_mm": self.app_state.a4_left_margin_mm_var.get(),
                        "a4_column_gap_mm": self.app_state.a4_column_gap_mm_var.get(),
                    }
                )
                bottom_mm = checked["a4_bottom_margin_mm"]
                right_mm = checked["a4_right_margin_mm"]
                paper_desc = "A4 6 tem (2×3)"
            self.lbl_a4_summary.configure(
                text=(
                    f"{paper_desc} · Cỡ tem: {slip_w_mm:.1f} × {slip_h_mm:.1f} mm (QR giữ nguyên 35.3 mm).\n"
                    f"Lề dưới còn: {bottom_mm:.2f} mm · Lề phải còn: {right_mm:.2f} mm."
                ),
                text_color=("gray40", "gray60"),
            )
        except ValueError as exc:
            self.lbl_a4_summary.configure(text=f"⚠️ {exc}", text_color=("#DC2626", "#FCA5A5"))

    def _on_apply_a4_page_layout(self) -> None:
        if hasattr(self.controller, "apply_page_layout_settings"):
            self.controller.apply_page_layout_settings(paper_size=getattr(self, "_active_page_paper", "A4"))
        self._sync_a4_summary_label()

    def _nudge(self, x_dir: int, y_dir: int) -> None:
        try:
            step = float(self.step_size_var.get())
        except ValueError:
            step = 5.0
        self.controller.nudge_layout(x_dir * step, y_dir * step)

    def _resize(self, w_dir: int, h_dir: int) -> None:
        try:
            step = float(self.step_size_var.get())
        except ValueError:
            step = 5.0
        self.controller.resize_layout(w_dir * step, h_dir * step)

    def refresh_tree(self, select_id: str | None = None) -> None:
        for item in self.layout_tree.get_children():
            self.layout_tree.delete(item)

        items = list_layout_items(self.app_state.layout_config)
        for item in items:
            field_label = FIELD_LABELS.get(item["field"], item["field"])
            self.layout_tree.insert(
                "", "end", iid=item["id"], values=(item["label"], field_label, f"{item['x']} pt", f"{item['y']} pt")
            )

        if items:
            target_id = select_id if select_id in [i["id"] for i in items] else items[0]["id"]
            self.layout_tree.selection_set(target_id)
            self.layout_tree.focus(target_id)
            self._load_editor(target_id)

    def _on_tree_selected(self, _event=None) -> None:
        selected = self.layout_tree.selection()
        if selected:
            self._load_editor(selected[0])

    def _load_editor(self, item_id: str) -> None:
        for item in list_layout_items(self.app_state.layout_config):
            if item["id"] == item_id:
                self.app_state.layout_choice_var.set(item_id)
                self.app_state.layout_label_var.set(item["label"])
                self.app_state.layout_field_var.set(FIELD_LABELS.get(item["field"], item["field"]))
                self.app_state.x_var.set(str(item["x"]))
                self.app_state.y_var.set(str(item["y"]))
                self.app_state.width_var.set("" if item["width"] is None else str(item["width"]))
                self.app_state.height_var.set("" if item["height"] is None else str(item["height"]))
                return

    def _on_switch_toggle(self) -> None:
        self.sync_option_ui()
        self.controller.on_layout_option_changed()

    def sync_option_ui(self) -> None:
        if hasattr(self, "lbl_total_status"):
            is_hide_total = self.app_state.opt_hide_total_qty_var.get()
            self.lbl_total_status.configure(
                text="[Chỉ in 20]" if is_hide_total else "[In 20 / 60]",
                text_color=("#059669", "#34D399") if is_hide_total else ("gray50", "gray50"),
            )
        if hasattr(self, "lbl_pkg_status"):
            is_hide_pkg = self.app_state.opt_hide_package_qty_var.get()
            self.lbl_pkg_status.configure(
                text="[Ô trống]" if is_hide_pkg else "[In 001/003]",
                text_color=("#059669", "#34D399") if is_hide_pkg else ("gray50", "gray50"),
            )
        self._sync_page_layout_card_ui()
