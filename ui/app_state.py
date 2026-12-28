from __future__ import annotations

import os
import queue
from datetime import datetime
from pathlib import Path
from typing import Any

import customtkinter as ctk
from PIL import Image

from core.access_control import UserAccessRegistry
from core.kaizen_feedback import KaizenFeedbackStore, PC0575FeedbackDispatcher
from core.part_master import PartMasterRegistry
from core.po_registry import PORegistry
from core.runtime_paths import RuntimePaths, prepare_runtime_paths
from core.slip_printer_engine import SlipRecord, load_layout_config


class AppState:
    def __init__(self, root: ctk.CTk | None = None, paths: RuntimePaths | None = None):
        self.root = root

        # Backend paths and registry
        self.paths: RuntimePaths = paths if paths is not None else prepare_runtime_paths()
        self.bundle_dir = self.paths.bundle_dir
        self.runtime_dir = self.paths.data_dir
        self.layout_path = self.paths.layout_path
        self.template_path = self.paths.template_path
        self.layout_config = load_layout_config(self.layout_path)
        self.po_registry = PORegistry(self.paths.registry_path, is_offline_fallback=self.paths.is_offline_fallback)
        self.part_master_path = self.paths.data_dir / "part_master.db"
        self.part_master = PartMasterRegistry(self.part_master_path)
        self.manual_po_override: bool = self.paths.is_offline_fallback

        # In-memory data
        self.records: list[SlipRecord] = []
        self.preview_index_map: list[int] = []
        self.selected_record_index: int = 0
        self.preview_source_image: Image.Image | None = None
        self.current_preview_image: ctk.CTkImage | None = None

        # App flow state
        self.event_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.generated_output_path: Path | None = None
        self.update_check_running: bool = False

        # Tkinter Variables (Bound to UI)
        self.excel_var = ctk.StringVar(master=self.root, value=self._default_excel_path())
        self.template_var = ctk.StringVar(master=self.root, value=str(self.template_path) if self.template_path.exists() else "")
        self.output_dir_var = ctk.StringVar(master=self.root, value=str(self.paths.output_dir))
        self.output_name_var = ctk.StringVar(master=self.root, value=self._default_output_name())
        self.status_var = ctk.StringVar(master=self.root, value="Sẵn sàng")
        self.summary_var = ctk.StringVar(master=self.root, value="Chưa có dữ liệu")
        self.preview_limit_var = ctk.StringVar(master=self.root, value="50")
        self.form_mode_var = ctk.StringVar(master=self.root, value="Đang tạo dòng mới")
        self.paper_size_var = ctk.StringVar(master=self.root, value="A4")

        # Form fields
        self.item_code_var = ctk.StringVar(master=self.root)
        self.item_name_var = ctk.StringVar(master=self.root)
        self.carton_qty_var = ctk.StringVar(master=self.root)
        self.total_qty_var = ctk.StringVar(master=self.root)
        self.po_var = ctk.StringVar(master=self.root)
        self.po_detail_var = ctk.StringVar(master=self.root)
        self.po_sub_var = ctk.StringVar(master=self.root)
        self.box_var = ctk.StringVar(master=self.root)
        self.rev_var = ctk.StringVar(master=self.root)
        self.lot_var = ctk.StringVar(master=self.root)
        self.cav_var = ctk.StringVar(master=self.root, value="")
        self.split_cav_var = ctk.BooleanVar(master=self.root, value=False)
        self.valid_cavs: list[int] = []
        self.selected_cavs: list[int] = []
        self.cav_source: str = "none"
        self.inspection_root_var = ctk.StringVar(master=self.root, value="")

        # Layout editor fields
        self.layout_choice_var = ctk.StringVar(master=self.root, value="")
        self.layout_label_var = ctk.StringVar(master=self.root, value="")
        self.layout_field_var = ctk.StringVar(master=self.root, value="")
        self.x_var = ctk.StringVar(master=self.root, value="")
        self.y_var = ctk.StringVar(master=self.root, value="")
        self.width_var = ctk.StringVar(master=self.root, value="")
        self.height_var = ctk.StringVar(master=self.root, value="")

        # History fields
        self.history_search_var = ctk.StringVar(master=self.root, value="")
        self.history_total_var = ctk.StringVar(master=self.root, value="0")
        self.history_today_var = ctk.StringVar(master=self.root, value="0")
        self.history_next_po_var = ctk.StringVar(master=self.root, value="--")
        self.history_status_var = ctk.StringVar(master=self.root, value="")

        # Part Master fields
        self.master_item_code_var = ctk.StringVar(master=self.root, value="")
        self.master_item_name_var = ctk.StringVar(master=self.root, value="")
        self.master_rev_var = ctk.StringVar(master=self.root, value="01")
        self.master_cav_var = ctk.StringVar(master=self.root, value="")
        self.master_search_var = ctk.StringVar(master=self.root, value="")
        self.master_status_var = ctk.StringVar(master=self.root, value="")
        self.master_count_var = ctk.StringVar(master=self.root, value="0")

        # Layout display options (BooleanVars)
        layout_opts = self.layout_config.get("options", {})
        self.opt_hide_total_qty_var = ctk.BooleanVar(master=self.root, value=bool(layout_opts.get("hide_total_qty_on_slip", True)))
        self.opt_hide_package_qty_var = ctk.BooleanVar(master=self.root, value=bool(layout_opts.get("hide_package_qty_box", True)))

        page_layout = self.layout_config.get("page_layout", {})
        self.a4_preset_var = ctk.StringVar(master=self.root, value=str(page_layout.get("a4_preset", "balanced_cut")))
        self.a4_top_margin_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("a4_top_margin_mm", 5.0)))
        self.a4_row_gap_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("a4_row_gap_mm", 8.5)))
        self.a4_left_margin_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("a4_left_margin_mm", 4.65)))
        self.a4_column_gap_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("a4_column_gap_mm", 8.0)))
        self.letter_preset_var = ctk.StringVar(master=self.root, value=str(page_layout.get("letter_preset", "balanced_cut")))
        self.letter_top_margin_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("letter_top_margin_mm", 39.7)))
        self.letter_row_gap_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("letter_row_gap_mm", 20.0)))
        self.letter_left_margin_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("letter_left_margin_mm", 5.1)))
        self.letter_column_gap_mm_var = ctk.StringVar(master=self.root, value=str(page_layout.get("letter_column_gap_mm", 13.0)))
        self.draw_cut_guides_var = ctk.BooleanVar(master=self.root, value=bool(page_layout.get("draw_cut_guides", True)))
        self.preview_mode_var = ctk.StringVar(master=self.root, value="single")

        self.access_registry = UserAccessRegistry(self.paths)
        self.kaizen_store = KaizenFeedbackStore(self.paths)
        self.pc0575_dispatcher = PC0575FeedbackDispatcher(self.kaizen_store)
        self.current_user_profile: dict[str, Any] | None = None
        self.startup_access_decision: Any = None
        self.enforce_access_control: bool = (
            (not bool(os.environ.get("PYTEST_CURRENT_TEST")))
            or (os.environ.get("INPHIEUHIENVAT_ENFORCE_ACCESS") == "1")
        )

    def _default_excel_path(self) -> str:
        default_path = self.bundle_dir / "DummySlip.xlsx"
        return str(default_path) if default_path.exists() else ""

    def _default_output_name(self) -> str:
        return datetime.now().strftime("%y%m%d_%H%M%S") + ".pdf"
