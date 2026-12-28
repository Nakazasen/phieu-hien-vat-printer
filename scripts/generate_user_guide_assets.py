"""Generate real user visual guide assets (annotated real UI screenshots, HTML manual, and PDF manual).

Launches the actual SlipPrinterApp in an isolated runtime environment with real production
sample data (302YJ03340, 302YJ12010, 302NR25651, real QR payloads, Split CAV, duplicate rows,
A4 6-slip sheet renders, KTCT/CTLK RBAC Kanban, and Kaizen feedback tickets), captures real
screenshots of each workflow screen, overlays pixel-accurate numbered callouts (1, 2, 3, 4...)
using live widget coordinates, and compiles:
- assets/user_guide/ch01_excel_import.png
- assets/user_guide/ch02_manual_cav.png
- assets/user_guide/ch03_qr_scan.png
- assets/user_guide/ch04_pdf_export.png
- assets/user_guide/ch05_layout_history.png
- assets/user_guide/ch06_rbac_admin.png
- assets/user_guide/ch07_kaizen_feedback.png
- assets/user_guide/ch08_troubleshooting_delta.png
- assets/user_guide/huong_dan_su_dung.html
- assets/user_guide/Huong_Dan_Su_Dung_InPhieuHienVat.pdf
"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

import fitz
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageGrab

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

ASSETS_DIR = REPO_ROOT / "assets" / "user_guide"


def _enable_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\malgunbd.ttf",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\malgun.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _capture_window_image(root) -> Image.Image:
    """Capture the exact rendered window pixels of `root` on Windows."""
    if hasattr(root, "_apply_splitter_width"):
        root._apply_splitter_width()
    root.update_idletasks()
    root.update()
    time.sleep(0.18)
    if hasattr(root, "_apply_splitter_width"):
        root._apply_splitter_width()
    root.lift()
    root.attributes("-topmost", True)
    root.update_idletasks()
    root.update()
    time.sleep(0.15)

    hwnd = int(root.winfo_id())
    img = ImageGrab.grab(window=hwnd)
    root.attributes("-topmost", False)
    return img.convert("RGB")


def _widget_rel_box(root, widget, pad: int = 4) -> tuple[int, int, int, int]:
    """Return (x1, y1, x2, y2) of `widget` relative to `root`'s client area."""
    root.update_idletasks()
    rx = root.winfo_rootx()
    ry = root.winfo_rooty()
    rw = root.winfo_width()
    rh = root.winfo_height()

    target = getattr(widget, "_canvas", widget)
    wx = target.winfo_rootx() - rx
    wy = target.winfo_rooty() - ry
    ww = target.winfo_width()
    wh = target.winfo_height()

    x1 = min(max(2, wx - pad), max(2, rw - 24))
    y1 = min(max(2, wy - pad), max(2, rh - 24))
    x2 = max(x1 + 20, min(rw - 2, wx + ww + pad))
    y2 = max(y1 + 20, min(rh - 2, wy + wh + pad))
    return (int(x1), int(y1), int(x2), int(y2))


def _draw_arrow(
    draw: ImageDraw.ImageDraw,
    start: tuple[int, int],
    end: tuple[int, int],
    color: tuple[int, int, int],
    width: int = 4,
) -> None:
    """Draw a thick line with an arrowhead pointing at `end`."""
    draw.line([start, end], fill=color, width=width)
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    angle = math.atan2(dy, dx)
    head_len = 14
    head_angle = math.pi / 6
    p1 = (
        int(end[0] - head_len * math.cos(angle - head_angle)),
        int(end[1] - head_len * math.sin(angle - head_angle)),
    )
    p2 = (
        int(end[0] - head_len * math.cos(angle + head_angle)),
        int(end[1] - head_len * math.sin(angle + head_angle)),
    )
    draw.polygon([end, p1, p2], fill=color)


def _annotate_image(
    base_img: Image.Image,
    banner_title: str,
    banner_subtitle: str,
    callouts: list[dict[str, Any]],
) -> Image.Image:
    """Render a top context banner and numbered callout boxes + badges + labels onto `base_img`."""
    banner_h = 68
    w, h = base_img.size
    canvas = Image.new("RGB", (w, h + banner_h), (15, 23, 42))
    canvas.paste(base_img, (0, banner_h))

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # Top header banner
    odraw.rectangle([0, 0, w, banner_h], fill=(15, 23, 42, 255))
    odraw.line([(0, banner_h - 2), (w, banner_h - 2)], fill=(16, 185, 129, 255), width=3)

    title_font = _load_font(20, bold=True)
    sub_font = _load_font(13, bold=False)
    badge_font = _load_font(16, bold=True)
    label_font = _load_font(13, bold=True)

    odraw.text((20, 10), banner_title, font=title_font, fill=(255, 255, 255, 255))
    odraw.text((20, 39), banner_subtitle, font=sub_font, fill=(148, 163, 184, 255))

    placed_rects: list[tuple[int, int, int, int]] = []

    def _overlaps(r1: tuple[int, int, int, int], r2: tuple[int, int, int, int], pad: int = 6) -> bool:
        return not (
            r1[2] + pad < r2[0]
            or r1[0] - pad > r2[2]
            or r1[3] + pad < r2[1]
            or r1[1] - pad > r2[3]
        )

    # Pass 1: Draw all highlight boxes and numbered badges first
    badge_infos: list[tuple[int, int]] = []
    for item in callouts:
        num = str(item["num"])
        bx1, by1, bx2, by2 = item["box"]
        y1 = by1 + banner_h
        y2 = by2 + banner_h
        x1, x2 = bx1, bx2
        color = item.get("color", (239, 68, 68))

        odraw.rounded_rectangle(
            [x1, y1, x2, y2],
            radius=8,
            fill=(color[0], color[1], color[2], 26),
            outline=(color[0], color[1], color[2], 245),
            width=3,
        )

        r = 15
        cx = max(r + 4, min(w - r - 4, x1 + 4))
        cy = max(banner_h + r + 2, min(h + banner_h - r - 2, y1 + 4))
        odraw.ellipse(
            [cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2],
            fill=(255, 255, 255, 255),
        )
        odraw.ellipse(
            [cx - r, cy - r, cx + r, cy + r],
            fill=(color[0], color[1], color[2], 255),
        )
        bbox_num = odraw.textbbox((0, 0), num, font=badge_font)
        nw = bbox_num[2] - bbox_num[0]
        nh = bbox_num[3] - bbox_num[1]
        odraw.text(
            (cx - nw // 2, cy - nh // 2 - 2),
            num,
            font=badge_font,
            fill=(255, 255, 255, 255),
        )
        placed_rects.append((cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4))
        badge_infos.append((cx, cy))

    # Pass 2: Draw callout pills with automatic collision avoidance
    for item in callouts:
        num = str(item["num"])
        bx1, by1, bx2, by2 = item["box"]
        y1 = by1 + banner_h
        y2 = by2 + banner_h
        x1, x2 = bx1, bx2
        color = item.get("color", (239, 68, 68))
        label = item.get("label", "")
        label_pos = item.get("label_pos", "top")

        if label:
            tb = odraw.textbbox((0, 0), f"({num}) {label}", font=label_font)
            tw = (tb[2] - tb[0]) + 18
            th = (tb[3] - tb[1]) + 12

            if label_pos == "bottom":
                lx = max(8, min(w - tw - 8, (x1 + x2) // 2 - tw // 2))
                ly = min(h + banner_h - th - 6, y2 + 12)
            elif label_pos == "right":
                lx = min(w - tw - 8, x2 + 16)
                ly = max(banner_h + 6, min(h + banner_h - th - 6, (y1 + y2) // 2 - th // 2))
            elif label_pos == "left":
                lx = max(8, x1 - tw - 16)
                ly = max(banner_h + 6, min(h + banner_h - th - 6, (y1 + y2) // 2 - th // 2))
            else:  # top
                lx = max(8, min(w - tw - 8, (x1 + x2) // 2 - tw // 2))
                ly = max(banner_h + 6, y1 - th - 12)

            # Shift vertically if overlapping any previously placed badge or label
            for _attempt in range(16):
                cand = (lx, ly, lx + tw, ly + th)
                if not any(_overlaps(cand, prev) for prev in placed_rects):
                    break
                if label_pos == "top":
                    ly = max(banner_h + 6, ly - (th + 8))
                else:
                    ly = min(h + banner_h - th - 6, ly + (th + 8))

            placed_rects.append((lx, ly, lx + tw, ly + th))

            if label_pos == "bottom":
                arrow_start = (lx + tw // 2, ly)
                arrow_end = (max(x1 + 10, min(x2 - 10, lx + tw // 2)), y2 + 2)
            elif label_pos == "right":
                arrow_start = (lx, ly + th // 2)
                arrow_end = (x2 + 2, (y1 + y2) // 2)
            elif label_pos == "left":
                arrow_start = (lx + tw, ly + th // 2)
                arrow_end = (x1 - 2, (y1 + y2) // 2)
            else:
                arrow_start = (lx + tw // 2, ly + th)
                arrow_end = (max(x1 + 10, min(x2 - 10, lx + tw // 2)), y1 - 2)

            _draw_arrow(odraw, arrow_start, arrow_end, (color[0], color[1], color[2]), width=3)
            odraw.rounded_rectangle(
                [lx, ly, lx + tw, ly + th],
                radius=6,
                fill=(15, 23, 42, 242),
                outline=(color[0], color[1], color[2], 255),
                width=2,
            )
            odraw.text(
                (lx + 9, ly + 4),
                f"({num}) {label}",
                font=label_font,
                fill=(255, 255, 255, 255),
            )

    return Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")


def generate_all_assets() -> dict[str, Path]:
    _enable_dpi_awareness()
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="inphieuhienvat-guide-gen-", ignore_cleanup_errors=True
    ) as tmp_dir:
        tmp_path = Path(tmp_dir)
        os.environ["LOCALAPPDATA"] = str(tmp_path)
        os.environ["INPHIEUHIENVAT_DISABLE_TUTORIAL_PROMPT"] = "1"
        os.environ["PYTEST_CURRENT_TEST"] = "guide_generator"
        os.environ["INPHIEUHIENVAT_ACCESS_REGISTRY_DIR"] = str(tmp_path / "admin_registry")
        os.environ["INPHIEUHIENVAT_FEEDBACK_QUEUE_DIR"] = str(tmp_path / "feedback_queue")
        os.environ["INPHIEUHIENVAT_PC0575_MAILBOX_DIR"] = str(tmp_path / "pc0575_mailbox")
        os.environ["INPHIEUHIENVAT_SIMULATED_USER"] = "tvn183660"
        os.environ["INPHIEUHIENVAT_SIMULATED_MACHINE"] = "PC0575"

        from core.access_control import (
            DEPT_CTLK,
            DEPT_KTCT,
            ROLE_OPERATOR,
            ROLE_SEMI_ADMIN_CTLK,
            STATUS_APPROVED,
            STATUS_DISABLED,
            STATUS_PENDING,
        )
        from core.po_registry import PORegistry
        from core.slip_printer_engine import (
            create_record,
            generate_pdf_from_records,
            generate_preview_image,
            generate_sheet_preview_image,
            get_default_layout_config,
        )
        from ui.components.admin_kanban_dialog import AdminKanbanWindow
        from ui.main_window import SlipPrinterApp

        fixture_csv_root = REPO_ROOT / "tests" / "fixtures" / "inspection_data"
        app = SlipPrinterApp()
        try:
            if hasattr(app, "_update_job"):
                app.after_cancel(app._update_job)
        except Exception:
            pass
        # Clean up any sample record from shared DB and switch to isolated temp DB for screenshot generation
        try:
            app.app_state.po_registry.delete_combo("1126000102", "00010", "+001", "002/003")
            app.app_state.po_registry.close()
        except Exception:
            pass
        app.app_state.po_registry = PORegistry(tmp_path / "guide_po_registry.db")

        app.geometry("1340x730+10+12")
        app._apply_theme_mode("Light", persist=False)
        app.app_state.inspection_root_var.set(str(fixture_csv_root))
        app.update_idletasks()
        app.update()
        time.sleep(0.25)

        # Register 1 duplicate PO in isolated temp DB so duplicate row highlighting is demonstrated in real life
        app.app_state.po_registry.register_combo("1126000102", "00010", "+001", "002/003")

        sample_records = [
            create_record(
                row_number=4,
                item_code="302YJ03340",
                item_name="BOTTLE WASTE",
                carton_qty=60,
                total_qty=180,
                po="1126000101",
                po_detail="00010",
                po_sub="+001",
                box="001/003",
                rev="02",
                lot="",
                cav_no="1, 2",
            ),
            create_record(
                row_number=5,
                item_code="302YJ03340",
                item_name="BOTTLE WASTE",
                carton_qty=60,
                total_qty=180,
                po="1126000102",
                po_detail="00010",
                po_sub="+001",
                box="002/003",
                rev="02",
                lot="",
                cav_no="1, 2",
            ),
            create_record(
                row_number=6,
                item_code="302YJ12010",
                item_name="FRAME DRUM",
                carton_qty=18,
                total_qty=36,
                po="1126000103",
                po_detail="00010",
                po_sub="+001",
                box="001/002",
                rev="08",
                lot="",
                cav_no="1, 2",
            ),
            create_record(
                row_number=7,
                item_code="302YJ14030",
                item_name="CASE DLP",
                carton_qty=30,
                total_qty=90,
                po="1126000104",
                po_detail="00010",
                po_sub="+001",
                box="001/003",
                rev="03",
                lot="",
                cav_no="1, 2",
            ),
        ]

        # Ensure synchronous preview rendering for crisp screenshot capture
        def _sync_preview() -> None:
            if not app.app_state.records:
                return
            idx = min(app.app_state.selected_record_index, len(app.app_state.records) - 1)
            rec = app.app_state.records[idx]
            img = generate_preview_image(rec, app.app_state.paths.template_path, app.app_state.layout_config)
            app.app_state.preview_source_image = img
            app.data_tab.update_preview_display()

        # =====================================================================
        # CHAPTER 1: EXCEL IMPORT & DUPLICATE EDI CHECK
        # =====================================================================
        app.notebook.select(0)
        app.set_records(sample_records, select_index=0, source="Đã nạp 4 dòng mẫu từ DummySlip.xlsx.")
        _sync_preview()
        app.update_idletasks()
        app.update()

        img_ch1_raw = _capture_window_image(app)
        ch1_callouts = [
            {
                "num": 1,
                "box": _widget_rel_box(app, app.sidebar.excel_import_button, pad=6),
                "color": (37, 99, 235),
                "label": "Bước 1: Chọn tệp Excel (.xlsx) & bấm 'Nhập từ Excel'",
                "label_pos": "right",
            },
            {
                "num": 2,
                "box": _widget_rel_box(app, app.data_tab.table_frame, pad=4),
                "color": (239, 68, 68),
                "label": "Bước 2: Bảng tự tô ĐỎ các dòng trùng mã PO/Box đã xuất",
                "label_pos": "top",
            },
            {
                "num": 3,
                "box": _widget_rel_box(app, app.data_tab.preview_frame, pad=4),
                "color": (16, 185, 129),
                "label": "Bước 3: Kiểm tra ảnh xem trước tem & chuỗi QR 129 ký tự",
                "label_pos": "left",
            },
            {
                "num": 4,
                "box": _widget_rel_box(app, app.data_tab.btn_clear_all_records, pad=6),
                "color": (245, 158, 11),
                "label": "Bước 4: Bấm nút 'Xóa tất cả' để làm trống toàn bộ bảng",
                "label_pos": "top",
            },
        ]
        ch1_path = ASSETS_DIR / "ch01_excel_import.png"
        _annotate_image(
            img_ch1_raw,
            "CHUYÊN ĐỀ 1: NHẬP DỮ LIỆU TỪ EXCEL & KIỂM TRA TRÙNG LẶP MÃ EDI",
            "Luồng thao tác chuẩn khi in hàng loạt từ file Excel sản xuất — Tự động phát hiện và tô đỏ dòng trùng PO + Box",
            ch1_callouts,
        ).save(ch1_path, quality=95)

        # =====================================================================
        # CHAPTER 2: MANUAL INPUT, AUTO CSV LOOKUP & SPLIT CAV
        # =====================================================================
        app.notebook.select(0)
        app.app_state.item_code_var.set("302YJ03340")
        app.controller.on_item_code_input_changed(force_reload=True)
        app.app_state.box_var.set("001/004")
        app.app_state.split_cav_var.set(True)
        app.controller.on_split_cav_toggled()
        app.controller.set_selected_cavs([1])
        _sync_preview()
        app.update_idletasks()
        app.update()

        img_ch2_raw = _capture_window_image(app)
        ch2_callouts = [
            {
                "num": 1,
                "box": _widget_rel_box(app, app.data_tab.item_code_entry, pad=6),
                "color": (37, 99, 235),
                "label": "Bước 1: Nhập Mã hàng rồi nhấn Enter -> Tự điền Tên, Rev, SL/thùng, CAV",
                "label_pos": "bottom",
            },
            {
                "num": 2,
                "box": _widget_rel_box(app, app.data_tab.sw_split_cav, pad=6),
                "color": (245, 158, 11),
                "label": "Bước 2: Bật 'Tách CAV' nếu muốn chọn riêng từng số khuôn (CAV)",
                "label_pos": "top",
            },
            {
                "num": 3,
                "box": _widget_rel_box(app, app.data_tab.cav_selector_frame, pad=6),
                "color": (16, 185, 129),
                "label": "Bước 3: Tích chọn các số CAV thực tế đóng trong thùng (VD: CAV 1)",
                "label_pos": "bottom",
            },
            {
                "num": 4,
                "box": _widget_rel_box(app, app.data_tab.get_add_button_widget(), pad=6),
                "color": (239, 68, 68),
                "label": "Bước 4: Bấm '+ Thêm mới' (Hệ thống tự cấp PO 10 số duy nhất trên LAN)",
                "label_pos": "bottom",
            },
        ]
        ch2_path = ASSETS_DIR / "ch02_manual_cav.png"
        _annotate_image(
            img_ch2_raw,
            "CHUYÊN ĐỀ 2: NHẬP THỦ CÔNG, TRA CỨU CSV TỰ ĐỘNG & CHẾ ĐỘ TÁCH CAV",
            "Tự động lấy dữ liệu chuẩn từ thư mục Inspection_data trên mạng LAN (\\10.170.178.1) & hỗ trợ tách lẻ từng CAV",
            ch2_callouts,
        ).save(ch2_path, quality=95)

        # Reset split_cav for subsequent chapters
        app.app_state.split_cav_var.set(False)
        app.controller.on_split_cav_toggled()
        _sync_preview()

        # =====================================================================
        # CHAPTER 3: QR SCANNER (SPLIT 分割 / RETURN 戻入 / REISSUE CẤP LẠI)
        # =====================================================================
        app.notebook.select(3)
        app.update_idletasks()
        app.update()
        panel = app.qr_tab.scan_panel
        sample_qr = sample_records[0].qr_payload
        panel.scan_input_var.set(sample_qr)
        panel.process_scanned_code()
        panel.carton_qty_var.set("20")
        panel._update_payload_preview()
        app.update_idletasks()
        app.update()

        img_ch3_raw = _capture_window_image(app)
        ch3_callouts = [
            {
                "num": 1,
                "box": _widget_rel_box(app, panel.scan_entry, pad=6),
                "color": (37, 99, 235),
                "label": "Bước 1: Đặt con trỏ vào ô Quét QR và bắn súng mã vạch (tự giải mã 129 ký tự)",
                "label_pos": "bottom",
            },
            {
                "num": 2,
                "box": _widget_rel_box(app, panel.mode_segment, pad=6),
                "color": (245, 158, 11),
                "label": "Bước 2: Chọn nghiệp vụ: Phân tách (Chia lẻ) / Hoàn kho (Trả kho) / In lại tem",
                "label_pos": "top",
            },
            {
                "num": 3,
                "box": _widget_rel_box(app, panel.form_frame, pad=4),
                "color": (16, 185, 129),
                "label": "Bước 3: Nhập số lượng tách mới (Hệ thống tự tính mã PO chi tiết 10010, 20010...)",
                "label_pos": "bottom",
            },
            {
                "num": 4,
                "box": _widget_rel_box(app, panel.payload_box, pad=6),
                "color": (239, 68, 68),
                "label": "Bước 4: Kiểm tra chuỗi QR 129 ký tự mới & Bấm '+ Thêm vào danh sách in'",
                "label_pos": "top",
            },
        ]
        ch3_path = ASSETS_DIR / "ch03_qr_scan.png"
        _annotate_image(
            img_ch3_raw,
            "CHUYÊN ĐỀ 3: QUÉT MÃ QR — PHÂN TÁCH (CHIA LẺ THÙNG), HOÀN KHO & CẤP LẠI PHIẾU",
            "Giải mã tức thì tem hiện vật 129 ký tự bằng súng bắn QR — Tự động cấp mã nhánh phân tách/hoàn kho chuẩn KDTVN",
            ch3_callouts,
        ).save(ch3_path, quality=95)

        # =====================================================================
        # CHAPTER 4: FULL-SHEET PREVIEW & A4 6-SLIP PDF EXPORT (BOLD + WIDE GAPS)
        # =====================================================================
        app.notebook.select(0)
        sheet_demo_records = sample_records + [
            create_record(
                row_number=8,
                item_code="302NR25651",
                item_name="GEAR DRIVE ASM",
                carton_qty=40,
                total_qty=80,
                po="1126000105",
                po_detail="00010",
                po_sub="+001",
                box="001/002",
                rev="04",
                lot="",
                cav_no="1, 2",
            ),
            create_record(
                row_number=9,
                item_code="302NR25651",
                item_name="GEAR DRIVE ASM",
                carton_qty=40,
                total_qty=80,
                po="1126000106",
                po_detail="00010",
                po_sub="+001",
                box="002/002",
                rev="04",
                lot="",
                cav_no="1, 2",
            ),
        ]
        app.set_records(sheet_demo_records, select_index=0)
        app.data_tab.preview_mode_seg.set("Cả tờ giấy")
        app.app_state.preview_mode_var.set("sheet")
        sheet_img = generate_sheet_preview_image(
            sheet_demo_records,
            app.app_state.paths.template_path,
            get_default_layout_config(),
            paper_size="A4",
            zoom=1.35,
        ).convert("RGB")
        app.app_state.preview_source_image = sheet_img
        app.data_tab.set_qr_payload_text(sheet_demo_records[0].qr_payload)
        app.data_tab.update_preview_display()
        app.update_idletasks()
        app.update()

        img_ch4_raw = _capture_window_image(app)
        slip_img = generate_preview_image(
            sheet_demo_records[0],
            app.app_state.paths.template_path,
            get_default_layout_config(),
            zoom=2.2,
        ).convert("RGB")
        sw, sh = slip_img.size
        seg_box = _widget_rel_box(app, app.data_tab.preview_mode_seg, pad=6)
        target_sw = 420
        target_sh = int(sh * (target_sw / sw))
        slip_resized = slip_img.resize((target_sw, target_sh), Image.Resampling.LANCZOS)

        ix = max(420, img_ch4_raw.width - target_sw - 22)
        iy = min(img_ch4_raw.height - target_sh - 56, seg_box[3] + 44)
        draw_ch4 = ImageDraw.Draw(img_ch4_raw)
        draw_ch4.rounded_rectangle(
            [ix - 8, iy - 34, ix + target_sw + 8, iy + target_sh + 8],
            radius=10,
            fill=(15, 23, 42),
            outline=(16, 185, 129),
            width=3,
        )
        draw_ch4.text(
            (ix + 6, iy - 26),
            "MẪU TEM A4 MỚI: MÃ/TÊN IN ĐẬM · CAO 90mm · KHE 8.5mm",
            font=_load_font(11, bold=True),
            fill=(110, 231, 183),
        )
        img_ch4_raw.paste(slip_resized, (ix, iy))

        ch4_callouts = [
            {
                "num": 1,
                "box": seg_box,
                "color": (245, 158, 11),
                "label": "Chuyển '1 tem' / 'Cả tờ giấy' xem trước khe cắt A4",
                "label_pos": "left",
            },
            {
                "num": 2,
                "box": _widget_rel_box(app, app.sidebar.paper_size_seg, pad=6),
                "color": (16, 185, 129),
                "label": "Chọn khổ A4 (6 tem · khe 8.5/8.0 mm) hoặc Letter",
                "label_pos": "right",
            },
            {
                "num": 3,
                "box": _widget_rel_box(app, app.sidebar.generate_button, pad=6),
                "color": (37, 99, 235),
                "label": "Bấm 'Tạo PDF' -> 'Mở PDF' & in Actual Size (100%)",
                "label_pos": "right",
            },
            {
                "num": 4,
                "box": (ix, iy, ix + target_sw, iy + target_sh),
                "color": (239, 68, 68),
                "label": "Tem A4 mới: Mã/Tên in đậm, QR 35.3mm, viền đáy liền 4px",
                "label_pos": "bottom",
            },
        ]
        ch4_path = ASSETS_DIR / "ch04_pdf_export.png"
        _annotate_image(
            img_ch4_raw,
            "CHUYÊN ĐỀ 4: XEM TRƯỚC CẢ TỜ GIẤY & XUẤT PDF A4 6 TEM (CHỮ ĐẬM, KHE CẮT RỘNG)",
            "Dàn 6 tem/trang với khe hàng 8.5 mm & khe cột 8.0 mm — Bắt buộc in Actual Size (100%) để không co lẹm chữ",
            ch4_callouts,
        ).save(ch4_path, quality=95)

        # Reset preview mode to single slip for subsequent chapters
        app.data_tab.preview_mode_seg.set("1 tem")
        app.app_state.preview_mode_var.set("single")
        app.set_records(sample_records, select_index=0)
        _sync_preview()

        # =====================================================================
        # CHAPTER 5: A4 CUTTING GAP PRESETS, LAYOUT CUSTOMIZATION & EDI HISTORY
        # =====================================================================
        app.notebook.select(1)
        app.update_idletasks()
        app.update()
        try:
            app.layout_tab.editor_frame._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass
        app.update_idletasks()
        app.update()

        img_ch5_raw = _capture_window_image(app)
        nb_box = _widget_rel_box(app, app.notebook, pad=0)
        ch5_callouts = [
            {
                "num": 1,
                "box": _widget_rel_box(app, app.layout_tab.a4_preset_menu.master, pad=4),
                "color": (16, 185, 129),
                "label": "Bước 1: Chọn Preset khe cắt A4 (8.5 / 10.0 / 17.3 mm), nét đứt căn dao & Lưu",
                "label_pos": "left",
            },
            {
                "num": 2,
                "box": _widget_rel_box(app, app.layout_tab.layout_tree, pad=4),
                "color": (37, 99, 235),
                "label": "Bước 2: Chọn trường cần chỉnh tọa độ (X, Y, Rộng, Cao) & Lưu vị trí",
                "label_pos": "top",
            },
            {
                "num": 3,
                "box": (
                    nb_box[0] + 280,
                    nb_box[1],
                    min(nb_box[2], nb_box[0] + 670),
                    nb_box[1] + 34,
                ),
                "color": (239, 68, 68),
                "label": "Bước 3: Tab 'Lịch sử Đăng ký EDI' & 'Master Linh Kiện' tra cứu PO đã xuất",
                "label_pos": "bottom",
            },
        ]
        ch5_path = ASSETS_DIR / "ch05_layout_history.png"
        _annotate_image(
            img_ch5_raw,
            "CHUYÊN ĐỀ 5: DÀN TRANG KHE CẮT A4 (8.5 / 10.0 mm), LAYOUT TEM & LỊCH SỬ EDI",
            "Chỉnh nhanh khoảng cách dao cắt bàn, ẩn/hiện thông tin trên tem và tra cứu thu hồi PO đã phát hành",
            ch5_callouts,
        ).save(ch5_path, quality=95)

        # =====================================================================
        # CHAPTER 6: RBAC ACCESS CONTROL (KTCT PC0575 / CTLK PC1097) & KANBAN
        # =====================================================================
        access_reg = app.app_state.access_registry
        actor = app.app_state.current_user_profile
        sample_users = [
            {
                "windows_username": "pc1097_ctlk",
                "display_name": "CTLK Line Lead",
                "vn_name": "Quản lý CTLK (PC1097)",
                "email": "ctlk.lead@dtvn.kyocera.com",
                "department": DEPT_CTLK,
                "assigned_pc": "PC1097",
                "role": ROLE_SEMI_ADMIN_CTLK,
                "status": STATUS_APPROVED,
                "permissions": {"can_print": True, "allow_manual_entry": False, "can_edit_layout": True, "can_submit_feedback": True},
                "notes": "Semi Admin bộ phận CTLK",
            },
            {
                "windows_username": "nguyen.van.a",
                "display_name": "Nguyen Van A",
                "vn_name": "Nguyễn Văn A",
                "email": "nguyen.a@dtvn.kyocera.com",
                "department": DEPT_CTLK,
                "assigned_pc": "PC1021",
                "role": ROLE_OPERATOR,
                "status": STATUS_APPROVED,
                "permissions": {"can_print": True, "allow_manual_entry": False, "can_edit_layout": False, "can_submit_feedback": True},
                "notes": "Vận hành line CTLK — chuẩn 5000PJ",
            },
            {
                "windows_username": "tran.thi.b",
                "display_name": "Tran Thi B",
                "vn_name": "Trần Thị B",
                "email": "tran.b@dtvn.kyocera.com",
                "department": DEPT_CTLK,
                "assigned_pc": "PC1022",
                "role": ROLE_OPERATOR,
                "status": STATUS_PENDING,
                "permissions": {"can_print": False, "allow_manual_entry": False, "can_edit_layout": False, "can_submit_feedback": True},
                "notes": "Máy mới mở lần đầu — chờ Admin duyệt",
            },
            {
                "windows_username": "le.van.c",
                "display_name": "Le Van C",
                "vn_name": "Lê Văn C",
                "email": "le.c@dtvn.kyocera.com",
                "department": DEPT_CTLK,
                "assigned_pc": "PC1023",
                "role": ROLE_OPERATOR,
                "status": STATUS_DISABLED,
                "permissions": {"can_print": False, "allow_manual_entry": False, "can_edit_layout": False, "can_submit_feedback": True},
                "notes": "Tạm khóa quyền in",
            },
            {
                "windows_username": "pham.ktct",
                "display_name": "Pham KTCT",
                "vn_name": "Phạm Minh D (KTCT)",
                "email": "pham.d@dtvn.kyocera.com",
                "department": DEPT_KTCT,
                "assigned_pc": "PC0576",
                "role": ROLE_OPERATOR,
                "status": STATUS_APPROVED,
                "permissions": {"can_print": True, "allow_manual_entry": True, "can_edit_layout": True, "can_submit_feedback": True},
                "notes": "Nhân viên KTCT — cho phép nhập tay khi mất 5000PJ",
            },
        ]
        for u in sample_users:
            access_reg.upsert_user(actor, **u)

        kaizen_store = app.app_state.kaizen_store
        sample_img_att = tmp_path / "sample_attach.png"
        sheet_img.resize((640, 440)).save(sample_img_att)
        t1 = kaizen_store.submit_kaizen_ticket(
            title="Giãn khe cắt hàng A4 lên 10mm cho dao bàn",
            current_situation="Khi chồng 15 tờ giấy A4 để cắt trên dao bàn ở line 2, khoảng trống 4mm làm lưỡi dao chạm viền chữ trên.",
            proposed_improvement="Bổ sung lựa chọn khe cắt hàng 8.5mm và 10mm kèm đường nét đứt căn dao cắt trên bản xem trước.",
            sender_email="hoang.qh@dtvn.kyocera.com",
            department="CTLK",
            category="Bố cục tem / Máy in",
            sender_username="hoang.qh",
            sender_display_name="Quản Hữu Hoàng",
            sender_machine="PC1097",
            image_paths=[sample_img_att],
        )
        t2 = kaizen_store.submit_kaizen_ticket(
            title="Bổ sung tem in bị lỗi font nhẹ",
            current_situation="Đôi lúc in ra bị mờ.",
            proposed_improvement="Sửa lại cho nét hơn.",
            sender_email="operator01@dtvn.kyocera.com",
            department="CTLK",
            category="Bố cục tem / Máy in",
            sender_username="nguyen.van.a",
            sender_display_name="Nguyễn Văn A",
            sender_machine="PC1021",
        )

        kanban_win = AdminKanbanWindow(
            app,
            registry=access_reg,
            kaizen_store=kaizen_store,
            actor_profile=actor,
            initial_tab="users",
        )
        kanban_win.geometry("1240x710+45+20")
        kanban_win.update_idletasks()
        kanban_win.update()
        img_ch6_raw = _capture_window_image(kanban_win)
        users_toolbar = kanban_win.users_tab_frame.winfo_children()[0]
        pending_cards = kanban_win._kanban_cols[STATUS_PENDING].winfo_children()
        pending_target = pending_cards[0] if pending_cards else kanban_win.user_kanban_frame
        kb_nb_box = _widget_rel_box(kanban_win, kanban_win.notebook, pad=0)
        ch6_callouts = [
            {
                "num": 1,
                "box": _widget_rel_box(kanban_win, kanban_win.lbl_lan_status, pad=6),
                "color": (37, 99, 235),
                "label": "Vai trò trạm: PC0575 (Super Admin KTCT) / PC1097 (Semi Admin CTLK)",
                "label_pos": "left",
            },
            {
                "num": 2,
                "box": (kb_nb_box[0], kb_nb_box[1], min(kb_nb_box[2], kb_nb_box[0] + 640), kb_nb_box[1] + 32),
                "color": (239, 68, 68),
                "label": "Tab 'Vé Đề xuất Cải tiến (PC0575)' & 'Nhật ký Truy cập Bảo mật'",
                "label_pos": "right",
            },
            {
                "num": 3,
                "box": _widget_rel_box(kanban_win, users_toolbar, pad=3),
                "color": (16, 185, 129),
                "label": "Thanh công cụ: Thêm/Duyệt/Khóa user, tra AD, Đổi/Reset PIN & Chế độ Bảng",
                "label_pos": "bottom",
            },
            {
                "num": 4,
                "box": _widget_rel_box(kanban_win, pending_target, pad=4),
                "color": (245, 158, 11),
                "label": "Thẻ Kanban 3 cột (Chờ duyệt / Đã duyệt / Đã khóa): Bấm Chọn / Sửa / Duyệt",
                "label_pos": "bottom",
            },
        ]
        ch6_path = ASSETS_DIR / "ch06_rbac_admin.png"
        _annotate_image(
            img_ch6_raw,
            "CHUYÊN ĐỀ 6: PHÂN QUYỀN KTCT / CTLK (PC0575 & PC1097) & MENU KANBAN QUẢN TRỊ",
            "Kiểm soát người dùng mở app, duyệt PC được phép in, cấp quyền nhập tay ngoài 5000PJ & bảo vệ bằng PIN",
            ch6_callouts,
        ).save(ch6_path, quality=95)
        kanban_win.destroy()
        app.update_idletasks()
        app.update()

        # =====================================================================
        # CHAPTER 7: KAIZEN FEEDBACK TAB, PC0575 DISPATCH & CLARIFICATION THREAD
        # =====================================================================
        app.notebook.select(5)
        fb = app.feedback_tab
        fb.sender_email_var.set("nguyen.van.a@dtvn.kyocera.com")
        fb.title_var.set("Bổ sung nút tự động nhớ khay in mặc định cho chuyền CTLK-02")
        fb.txt_current.delete("1.0", "end")
        fb.txt_current.insert(
            "1.0",
            "Hiện tại khi chuyển từ máy in tem A4 sang máy Letter ở line CTLK-02, nhân viên đôi lúc quên chọn lại khổ A4.",
        )
        fb.txt_proposed.delete("1.0", "end")
        fb.txt_proposed.insert(
            "1.0",
            "Đề xuất hiển thị cảnh báo màu vàng nổi bật nếu khổ giấy khác mặc định của trạm PC đó và cho phép gắn kèm ảnh.",
        )
        fb._attached_images = [sample_img_att]
        fb._refresh_attachments_label()
        fb.refresh_tickets(select_id=t2["ticket_id"])
        if t2["ticket_id"] in fb.ticket_tree.get_children():
            fb.ticket_tree.selection_set(t2["ticket_id"])
            fb.ticket_tree.focus(t2["ticket_id"])
            fb._on_ticket_selected()
        try:
            fb.txt_current.master._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass
        app.update_idletasks()
        app.update()

        img_ch7_raw = _capture_window_image(app)
        ch7_callouts = [
            {
                "num": 1,
                "box": _widget_rel_box(app, fb.txt_current, pad=4),
                "color": (16, 185, 129),
                "label": "Mô tả Hiện trạng thực tế & Đề xuất cải tiến mong muốn",
                "label_pos": "top",
            },
            {
                "num": 2,
                "box": _widget_rel_box(app, fb.lbl_attachments, pad=6),
                "color": (245, 158, 11),
                "label": "Đính kèm ảnh / Chụp App / Dán Clipboard & Kiểm tra độ rõ ràng",
                "label_pos": "top",
            },
            {
                "num": 3,
                "box": _widget_rel_box(app, fb.lbl_attachments.master, pad=2),
                "color": (37, 99, 235),
                "label": "Bấm 'Gửi Đề xuất & Phát vé PC0575' (tự dựng Email Re: tới anh Vinh)",
                "label_pos": "bottom",
            },
            {
                "num": 4,
                "box": _widget_rel_box(app, fb.txt_ticket_view, pad=4),
                "color": (239, 68, 68),
                "label": "Theo dõi trạng thái vé & câu hỏi làm rõ từ KTCT (Re: [PM-InTem])",
                "label_pos": "top",
            },
        ]
        ch7_path = ASSETS_DIR / "ch07_kaizen_feedback.png"
        _annotate_image(
            img_ch7_raw,
            "CHUYÊN ĐỀ 7: GỬI ĐỀ XUẤT CẢI TIẾN (KAIZEN), PHÁT VÉ PC0575 & THƯ HỎI ĐÁP",
            "Gửi kèm ảnh màn hình / mẫu in từ line, AI chấm độ rõ ràng và tự dựng sẵn luồng email Re: tới PC0575",
            ch7_callouts,
        ).save(ch7_path, quality=95)

        # =====================================================================
        # CHAPTER 8: TROUBLESHOOTING, OFFLINE PO & DELTA AUTO-UPDATE
        # =====================================================================
        app.notebook.select(0)
        app.update_idletasks()
        app.update()

        img_ch8_raw = _capture_window_image(app)
        ch8_callouts = [
            {
                "num": 1,
                "box": _widget_rel_box(app, app.db_status_badge, pad=6),
                "color": (16, 185, 129),
                "label": "Đèn LAN DB: Xanh = Chống trùng LAN OK; Đỏ = Tự chuyển sang chế độ Offline",
                "label_pos": "bottom",
            },
            {
                "num": 2,
                "box": _widget_rel_box(app, app.data_tab.btn_unlock_po, pad=8),
                "color": (245, 158, 11),
                "label": "Nút Khóa/Mở khóa PO: Mở khóa nhập số PO chỉ định khi mất mạng LAN",
                "label_pos": "bottom",
            },
            {
                "num": 3,
                "box": _widget_rel_box(app, app.data_tab.cav_entry, pad=6),
                "color": (37, 99, 235),
                "label": "Ô CAV No. & Nạp lại CSV: Tự tra 5000PJ hoặc bấm nạp lại khi QC mới cập nhật",
                "label_pos": "bottom",
            },
            {
                "num": 4,
                "box": _widget_rel_box(app, app.update_btn, pad=6),
                "color": (239, 68, 68),
                "label": "Cập nhật Delta Auto-Update (từ v0.1.19+): chỉ tải phần thay đổi siêu nhẹ",
                "label_pos": "left",
            },
        ]
        ch8_path = ASSETS_DIR / "ch08_troubleshooting_delta.png"
        _annotate_image(
            img_ch8_raw,
            "CHUYÊN ĐỀ 8: XỬ LÝ SỰ CỐ LAN/CSV & CẬP NHẬT DELTA AUTO-UPDATE SIÊU NHẸ",
            "Mở khóa PO khi mất mạng, dọn log 500 MB và cập nhật tự động bằng Delta CAS (tự fallback .phieuupdate)",
            ch8_callouts,
        ).save(ch8_path, quality=95)

        app.destroy()

    # Remove legacy unused ch06 screenshot filename so bundle stays clean
    legacy_ch6 = ASSETS_DIR / "ch06_troubleshooting.png"
    if legacy_ch6.is_file():
        legacy_ch6.unlink()

    # Build standalone HTML & PDF manuals from all 8 chapters
    from ui.components.user_guide_content import USER_GUIDE_CHAPTERS

    html_path = _build_html_manual(USER_GUIDE_CHAPTERS)
    pdf_path = _build_pdf_manual(USER_GUIDE_CHAPTERS)
    return {
        "ch01": ch1_path,
        "ch02": ch2_path,
        "ch03": ch3_path,
        "ch04": ch4_path,
        "ch05": ch5_path,
        "ch06": ch6_path,
        "ch07": ch7_path,
        "ch08": ch8_path,
        "html": html_path,
        "pdf": pdf_path,
    }


def _read_app_version() -> str:
    try:
        data = json.loads((REPO_ROOT / "release.json").read_text(encoding="utf-8-sig"))
        return str(data.get("version", "0.1.20"))
    except Exception:
        return "0.1.20"


def _escape_html(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _build_html_manual(chapters: list[dict[str, Any]]) -> Path:
    """Create a rich standalone interactive HTML manual with embedded base64 images and lightbox zoom."""
    app_version = _read_app_version()
    sections_html = []
    nav_html = []

    for idx, ch in enumerate(chapters):
        img_path = ASSETS_DIR / ch["image_filename"]
        b64_data = ""
        if img_path.is_file():
            b64_data = base64.b64encode(img_path.read_bytes()).decode("ascii")

        nav_title = ch["short_title"].split(". ", 1)[-1]
        nav_html.append(
            f'<a href="#{ch["id"]}" class="nav-item"><span class="badge">{idx + 1}</span> {_escape_html(nav_title)}</a>'
        )

        steps_cards = []
        for step in ch["steps"]:
            detail_html = _escape_html(step["detail"]).replace("\n", "<br/>")
            steps_cards.append(
                f"""
                <div class="step-card">
                    <div class="step-num" style="background:{step.get('color', '#2563EB')}">{step['num']}</div>
                    <div class="step-body">
                        <h4>{_escape_html(step['title'])}</h4>
                        <p>{detail_html}</p>
                    </div>
                </div>
                """
            )

        tips_list = "".join(f"<li>{_escape_html(tip)}</li>" for tip in ch.get("tips", []))
        title_js = _escape_html(ch["title"]).replace("'", "\\'")
        sections_html.append(
            f"""
            <section id="{ch['id']}" class="chapter-card">
                <div class="chapter-header">
                    <span class="chapter-tag">CHUYÊN ĐỀ {idx + 1} / {len(chapters)}</span>
                    <h2>{_escape_html(ch['title'])}</h2>
                    <p class="chapter-summary">{_escape_html(ch['summary'])}</p>
                </div>
                <div class="screenshot-box">
                    <img src="data:image/png;base64,{b64_data}" alt="{_escape_html(ch['title'])}" onclick="openLightbox(this.src, '{title_js}')" />
                    <div class="zoom-hint">🔍 Bấm vào hình ảnh để phóng to toàn màn hình</div>
                </div>
                <div class="steps-grid">
                    {''.join(steps_cards)}
                </div>
                <div class="tips-box">
                    <strong>💡 Lưu ý quan trọng tại xưởng:</strong>
                    <ul>{tips_list}</ul>
                </div>
            </section>
            """
        )

    html_content = f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Cẩm Nang Hướng Dẫn Sử Dụng v{app_version} — In Phiếu Hiện Vật (KDTVN)</title>
<style>
:root {{
    --bg: #0f172a;
    --card: #1e293b;
    --text: #f8fafc;
    --muted: #94a3b8;
    --accent: #10b981;
    --blue: #2563eb;
    --border: #334155;
}}
* {{ box-sizing: border-box; }}
body {{
    margin: 0;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.55;
}}
.layout {{
    display: grid;
    grid-template-columns: 290px 1fr;
    min-height: 100vh;
}}
.sidebar {{
    background: #0b1120;
    border-right: 1px solid var(--border);
    padding: 24px 16px;
    position: sticky;
    top: 0;
    height: 100vh;
    overflow-y: auto;
}}
.brand {{
    font-size: 18px;
    font-weight: 700;
    color: #fff;
    margin-bottom: 6px;
}}
.brand-sub {{
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 18px;
}}
.search-box {{
    width: 100%;
    padding: 10px 12px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--card);
    color: #fff;
    margin-bottom: 16px;
}}
.nav-item {{
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 12px;
    color: #cbd5e1;
    text-decoration: none;
    border-radius: 8px;
    margin-bottom: 6px;
    font-size: 14px;
    font-weight: 600;
}}
.nav-item:hover {{
    background: var(--card);
    color: #fff;
}}
.badge {{
    background: var(--blue);
    color: #fff;
    border-radius: 50%;
    width: 24px;
    height: 24px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-size: 12px;
    flex-shrink: 0;
}}
.content {{
    padding: 32px 40px;
    max-width: 1280px;
}}
.chapter-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 28px;
    margin-bottom: 36px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.25);
}}
.chapter-tag {{
    display: inline-block;
    background: rgba(16,185,129,0.15);
    color: #34d399;
    font-size: 12px;
    font-weight: 700;
    padding: 4px 10px;
    border-radius: 999px;
}}
.chapter-header h2 {{
    margin: 10px 0 6px;
    font-size: 22px;
}}
.chapter-summary {{
    color: var(--muted);
    margin-top: 0;
}}
.screenshot-box {{
    margin: 18px 0 22px;
    background: #090d16;
    border: 2px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
    text-align: center;
}}
.screenshot-box img {{
    width: 100%;
    height: auto;
    display: block;
    cursor: zoom-in;
}}
.zoom-hint {{
    padding: 8px;
    font-size: 12px;
    color: #38bdf8;
    background: rgba(15,23,42,0.9);
}}
.steps-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 14px;
    margin-bottom: 18px;
}}
.step-card {{
    display: flex;
    gap: 14px;
    background: rgba(15,23,42,0.65);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
}}
.step-num {{
    width: 32px;
    height: 32px;
    border-radius: 50%;
    color: #fff;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}}
.step-body h4 {{
    margin: 0 0 4px;
    font-size: 15px;
}}
.step-body p {{
    margin: 0;
    font-size: 13.5px;
    color: #cbd5e1;
}}
.tips-box {{
    background: rgba(245,158,11,0.12);
    border-left: 4px solid #f59e0b;
    padding: 14px 18px;
    border-radius: 8px;
    font-size: 13.5px;
}}
.tips-box ul {{
    margin: 6px 0 0;
    padding-left: 20px;
}}
#lightbox {{
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0,0,0,0.92);
    z-index: 9999;
    align-items: center;
    justify-content: center;
    flex-direction: column;
    padding: 20px;
}}
#lightbox img {{
    max-width: 96vw;
    max-height: 88vh;
    border-radius: 8px;
    border: 2px solid #10b981;
}}
#lightbox-caption {{
    margin-top: 10px;
    color: #fff;
    font-weight: 600;
}}
@media print {{
    .sidebar {{ display: none; }}
    .layout {{ display: block; }}
    body {{ background: #fff; color: #000; }}
    .chapter-card {{ break-inside: avoid; border: 1px solid #ccc; background: #fff; box-shadow: none; }}
}}
</style>
</head>
<body>
<div class="layout">
    <aside class="sidebar">
        <div class="brand">📖 In Phiếu Hiện Vật <span style="font-size:12px;background:#10b981;color:#052e16;padding:2px 7px;border-radius:999px;vertical-align:middle;">v{app_version}</span></div>
        <div class="brand-sub">Cẩm nang Trực quan Người dùng Thật (KDTVN) · {len(chapters)} Chuyên đề</div>
        <input type="search" id="searchInput" class="search-box" placeholder="🔍 Tìm (A4 8.5mm, Kanban, Cải tiến, Delta)..." oninput="filterChapters(this.value)" />
        <nav>
            {''.join(nav_html)}
        </nav>
    </aside>
    <main class="content">
        {''.join(sections_html)}
    </main>
</div>
<div id="lightbox" onclick="this.style.display='none'">
    <img id="lightbox-img" src="" alt="Zoom" />
    <div id="lightbox-caption"></div>
</div>
<script>
function openLightbox(src, title) {{
    document.getElementById('lightbox-img').src = src;
    document.getElementById('lightbox-caption').textContent = title + ' (Bấm bất kỳ đâu hoặc nhấn Esc để đóng)';
    document.getElementById('lightbox').style.display = 'flex';
}}
document.addEventListener('keydown', function(e) {{
    if (e.key === 'Escape') document.getElementById('lightbox').style.display = 'none';
}});
function filterChapters(q) {{
    const norm = (q || '').toLowerCase().trim();
    document.querySelectorAll('.chapter-card').forEach(sec => {{
        const txt = sec.innerText.toLowerCase();
        sec.style.display = (!norm || txt.includes(norm)) ? 'block' : 'none';
    }});
}}
</script>
</body>
</html>
"""
    out_html = ASSETS_DIR / "huong_dan_su_dung.html"
    out_html.write_text(html_content, encoding="utf-8")
    return out_html


_PDF_FONT_PROBE: fitz.Font | None = None


def _get_pdf_font_probe() -> fitz.Font | None:
    global _PDF_FONT_PROBE
    if _PDF_FONT_PROBE is None:
        font_path = r"C:\Windows\Fonts\segoeui.ttf"
        if os.path.exists(font_path):
            try:
                _PDF_FONT_PROBE = fitz.Font(fontfile=font_path)
            except Exception:
                _PDF_FONT_PROBE = None
    return _PDF_FONT_PROBE


def _strip_unsupported_pdf_glyphs(text: str) -> str:
    """Remove emojis and symbols unsupported by Segoe UI TTF in PyMuPDF (prevents tofu boxes)."""
    font_probe = _get_pdf_font_probe()
    lines: list[str] = []
    for raw_line in str(text).splitlines():
        chars: list[str] = []
        for ch in raw_line:
            cp = ord(ch)
            if cp > 0xFFFF or cp in (0xFE0F, 0xFE0E, 0x200D):
                continue
            if cp >= 0x20:
                if font_probe is not None and not ch.isspace() and not font_probe.has_glyph(cp):
                    continue
                chars.append(ch)
        line = "".join(chars)
        while "  " in line:
            line = line.replace("  ", " ")
        lines.append(line.strip())
    return "\n".join(lines).strip()


def _fit_pdf_textbox(
    page: fitz.Page,
    probe_doc: fitz.Document,
    rect: fitz.Rect,
    text: str,
    *,
    max_fontsize: float,
    min_fontsize: float,
    fontfile: str | None,
    fontname: str,
    color: tuple[float, float, float],
) -> None:
    """Shrink font slightly inside a scratch page when needed so PDF text never truncates."""
    selected_size = min_fontsize
    candidate_size = max_fontsize
    while candidate_size >= min_fontsize - 1e-6:
        probe_page = probe_doc.new_page(width=842, height=595)
        rc = probe_page.insert_textbox(
            rect,
            text,
            fontsize=candidate_size,
            fontfile=fontfile,
            fontname=fontname,
            color=color,
        )
        probe_doc.delete_page(-1)
        if rc >= 0:
            selected_size = candidate_size
            break
        candidate_size = round(candidate_size - 0.5, 2)
    page.insert_textbox(
        rect,
        text,
        fontsize=selected_size,
        fontfile=fontfile,
        fontname=fontname,
        color=color,
    )


def _build_pdf_manual(chapters: list[dict[str, Any]]) -> Path:
    """Create a multi-page printable A4 landscape PDF manual with the annotated screenshots and steps."""
    app_version = _read_app_version()
    doc = fitz.open()
    probe_doc = fitz.open()
    font_path = r"C:\Windows\Fonts\segoeui.ttf"
    font_bold_path = r"C:\Windows\Fonts\segoeuib.ttf"
    bold_file = font_bold_path if os.path.exists(font_bold_path) else None
    reg_file = font_path if os.path.exists(font_path) else None
    bold_name = "F0" if bold_file else "helv"
    reg_name = "F1" if reg_file else "helv"

    for idx, ch in enumerate(chapters):
        # Landscape A4: 842 x 595 pt
        page = doc.new_page(width=842, height=595)
        page.draw_rect(fitz.Rect(0, 0, 842, 60), color=(0.06, 0.09, 0.16), fill=(0.06, 0.09, 0.16))
        _fit_pdf_textbox(
            page,
            probe_doc,
            fitz.Rect(22, 8, 820, 29),
            _strip_unsupported_pdf_glyphs(
                f"CẨM NANG SỬ DỤNG v{app_version}: IN PHIẾU HIỆN VẬT — CHUYÊN ĐỀ {idx + 1}/{len(chapters)}: {ch['title'].upper()}"
            ),
            max_fontsize=12.5,
            min_fontsize=9.5,
            fontfile=bold_file,
            fontname=bold_name,
            color=(1, 1, 1),
        )
        _fit_pdf_textbox(
            page,
            probe_doc,
            fitz.Rect(22, 29, 820, 58),
            _strip_unsupported_pdf_glyphs(ch["summary"]),
            max_fontsize=9.0,
            min_fontsize=7.0,
            fontfile=reg_file,
            fontname=reg_name,
            color=(0.75, 0.82, 0.92),
        )

        img_path = ASSETS_DIR / ch["image_filename"]
        if img_path.is_file():
            page.insert_image(fitz.Rect(20, 68, 542, 424), filename=str(img_path), keep_proportion=True)

        # Right column: 4 generously sized step cards without overflow
        step_count = max(1, len(ch["steps"]))
        avail_h = 576.0 - 68.0
        gap_h = 6.0
        card_h = min(122.0, (avail_h - gap_h * (step_count - 1)) / step_count)
        y_cursor = 68.0
        for step in ch["steps"]:
            box_rect = fitz.Rect(552, y_cursor, 824, y_cursor + card_h)
            page.draw_rect(box_rect, color=(0.82, 0.86, 0.92), fill=(0.96, 0.98, 1.0), width=1)
            _fit_pdf_textbox(
                page,
                probe_doc,
                fitz.Rect(560, y_cursor + 5, 816, y_cursor + 32),
                _strip_unsupported_pdf_glyphs(f"Bước ({step['num']}): {step['title']}"),
                max_fontsize=9.2,
                min_fontsize=7.2,
                fontfile=bold_file,
                fontname=bold_name,
                color=(0.08, 0.15, 0.32),
            )
            _fit_pdf_textbox(
                page,
                probe_doc,
                fitz.Rect(560, y_cursor + 32, 816, y_cursor + card_h - 4),
                _strip_unsupported_pdf_glyphs(step["detail"]),
                max_fontsize=8.2,
                min_fontsize=6.5,
                fontfile=reg_file,
                fontname=reg_name,
                color=(0.2, 0.25, 0.33),
            )
            y_cursor += card_h + gap_h

        # Bottom tips bar
        tips_rect = fitz.Rect(20, 432, 542, 578)
        page.draw_rect(tips_rect, color=(0.96, 0.62, 0.04), fill=(1.0, 0.98, 0.92), width=1.2)
        tips_text = "LƯU Ý QUAN TRỌNG TẠI XƯỞNG:\n" + "\n".join(
            f"• {_strip_unsupported_pdf_glyphs(t)}" for t in ch.get("tips", [])
        )
        _fit_pdf_textbox(
            page,
            probe_doc,
            fitz.Rect(28, 438, 534, 572),
            tips_text,
            max_fontsize=8.6,
            min_fontsize=6.8,
            fontfile=reg_file,
            fontname=reg_name,
            color=(0.35, 0.2, 0.02),
        )

    probe_doc.close()
    out_pdf = ASSETS_DIR / "Huong_Dan_Su_Dung_InPhieuHienVat.pdf"
    doc.save(str(out_pdf))
    doc.close()
    return out_pdf


if __name__ == "__main__":
    generated = generate_all_assets()
    for k, p in generated.items():
        print(f"[OK] {k}: {p} ({p.stat().st_size:,} bytes)")
