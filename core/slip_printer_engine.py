from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.po_registry import FIXED_PO_DETAIL, FIXED_PO_SUB
if TYPE_CHECKING:
    from core.po_registry import PORegistry

import fitz
import qrcode
from PIL import Image
from PyPDF2 import PageObject, PdfReader, PdfWriter
from reportlab.graphics.barcode import code39
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.pagesizes import A4, landscape, letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ProgressCallback = Callable[[int, int, str], None]

# Standard Code 39 character set: 0-9, A-Z, space, and symbols: - . $ / + %
VALID_CODE39_CHARS = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-. $/+%")


def validate_code39_text(raw_code: str) -> str:
    """Validate that raw_code only contains valid Standard Code 39 characters.

    Slices to first 10 characters and converts to uppercase.
    Raises ValueError if unsupported characters (such as underscore '_') are found,
    preventing silent character dropping by ReportLab Standard39.
    """
    if not raw_code:
        return ""
    code_text = str(raw_code).strip().upper()[:10]
    unsupported = [c for c in code_text if c not in VALID_CODE39_CHARS]
    if unsupported:
        unique_unsupported = "".join(sorted(set(unsupported)))
        raise ValueError(
            f"Mã linh kiện '{raw_code}' chứa ký tự '{unique_unsupported}' không hợp lệ đối với mã vạch 1D Code 39. "
            f"Code 39 chỉ hỗ trợ ký tự chữ in hoa A-Z, chữ số 0-9 và các ký tự: - . $ / + % và khoảng trắng."
        )
    return code_text

# Exact outer black border of compacted EDI slip: width = 273.12 pt (96.35 mm), height = 255.12 pt (90.00 mm).
# 100% Original Scale (No shrinking).
PT_PER_MM = 72.0 / 25.4
TEMPLATE_LAYOUT_VERSION = 2

EDI_TEMPLATE_CROP = fitz.Rect(563.64, 3.96, 836.76, 259.08)
EDI_LABEL_WIDTH = 273.12   # 96.35 mm — giữ nguyên tỷ lệ 100% không co
EDI_LABEL_HEIGHT = 255.12  # 90.00 mm — thu gọn vùng trống đáy tem để giãn khe dao cắt A4

# Default A4 6-Slip Layout (2 columns x 3 rows) with generous guillotine cutting margins
EDI_COLUMNS = 2
EDI_ROWS = 3
EDI_PER_A4_PAGE = EDI_COLUMNS * EDI_ROWS
EDI_COLUMN_GAP = 22.674    # 8.00 mm khe hở giữa 2 cột (4.00 mm mỗi bên đường cắt dọc)
EDI_ROW_GAP = 24.092       # 8.50 mm khe hở giữa các hàng (4.25 mm mỗi bên đường cắt ngang)
EDI_LEFT_MARGIN = 13.181   # 4.65 mm lề trái/phải cân đối A4
EDI_TOP_MARGIN = 14.173    # 5.00 mm lề trên/dưới cân đối A4

A4_PAGE_LAYOUT_PRESETS: dict[str, dict[str, Any]] = {
    "balanced_cut": {
        "label": "Cân bằng dao cắt bàn (Khe hàng 8.5 mm · Cột 8.0 mm)",
        "a4_top_margin_mm": 5.0,
        "a4_row_gap_mm": 8.5,
        "a4_left_margin_mm": 4.65,
        "a4_column_gap_mm": 8.0,
    },
    "max_row_gap": {
        "label": "Khe hàng tối đa 10.0 mm (Lề trên 3.5 mm · Cột 8.0 mm)",
        "a4_top_margin_mm": 3.5,
        "a4_row_gap_mm": 10.0,
        "a4_left_margin_mm": 4.65,
        "a4_column_gap_mm": 8.0,
    },
    "wide_col_gap": {
        "label": "Khe cột rộng 17.3 mm (Lề trái 0 mm · Khe hàng 8.5 mm)",
        "a4_top_margin_mm": 5.0,
        "a4_row_gap_mm": 8.5,
        "a4_left_margin_mm": 0.0,
        "a4_column_gap_mm": 17.3,
    },
}

LETTER_PAGE_LAYOUT_PRESETS: dict[str, dict[str, Any]] = {
    "balanced_cut": {
        "label": "Cân bằng cắt giữa tờ (Khe hàng 20.0 mm · Cột 13.0 mm)",
        "letter_top_margin_mm": 39.7,
        "letter_row_gap_mm": 20.0,
        "letter_left_margin_mm": 5.1,
        "letter_column_gap_mm": 13.0,
    },
    "wide_gaps": {
        "label": "Khe cực rộng (Khe hàng 30.0 mm · Cột 14.0 mm)",
        "letter_top_margin_mm": 34.7,
        "letter_row_gap_mm": 30.0,
        "letter_left_margin_mm": 4.6,
        "letter_column_gap_mm": 14.0,
    },
    "wide_col_gap": {
        "label": "Khe cột tối đa 23.2 mm (Lề trái 0 mm · Khe hàng 20.0 mm)",
        "letter_top_margin_mm": 39.7,
        "letter_row_gap_mm": 20.0,
        "letter_left_margin_mm": 0.0,
        "letter_column_gap_mm": 23.2,
    },
    "top_aligned_cut": {
        "label": "Sát mép trên 8.0 mm (Khe hàng 20.0 mm · Cột 13.0 mm)",
        "letter_top_margin_mm": 8.0,
        "letter_row_gap_mm": 20.0,
        "letter_left_margin_mm": 5.1,
        "letter_column_gap_mm": 13.0,
    },
}


def _validate_grid_page_layout(
    page_layout: dict[str, Any],
    *,
    paper_name: str,
    page_width_pt: float,
    page_height_pt: float,
    columns: int,
    rows: int,
    key_prefix: str,
    defaults: dict[str, float],
) -> dict[str, float]:
    """Validate grid margins and cutting gaps (mm) against printable paper dimensions."""
    page_width_mm = page_width_pt / PT_PER_MM
    page_height_mm = page_height_pt / PT_PER_MM
    label_w_mm = EDI_LABEL_WIDTH / PT_PER_MM
    label_h_mm = EDI_LABEL_HEIGHT / PT_PER_MM

    top_key = f"{key_prefix}_top_margin_mm"
    row_gap_key = f"{key_prefix}_row_gap_mm"
    left_key = f"{key_prefix}_left_margin_mm"
    col_gap_key = f"{key_prefix}_column_gap_mm"

    try:
        top_mm = round(float(page_layout.get(top_key, defaults[top_key])), 3)
        row_gap_mm = round(float(page_layout.get(row_gap_key, defaults[row_gap_key])), 3)
        left_mm = round(float(page_layout.get(left_key, defaults[left_key])), 3)
        col_gap_mm = round(float(page_layout.get(col_gap_key, defaults[col_gap_key])), 3)
    except (TypeError, ValueError) as exc:
        raise ValueError("Thông số lề / khe cắt phải là số hợp lệ (mm).") from exc

    if min(top_mm, row_gap_mm, left_mm, col_gap_mm) < 0:
        raise ValueError("Lề và khe dao cắt không được nhỏ hơn 0 mm.")

    used_w_mm = left_mm + columns * label_w_mm + max(0, columns - 1) * col_gap_mm
    used_h_mm = top_mm + rows * label_h_mm + max(0, rows - 1) * row_gap_mm
    right_mm = round(page_width_mm - used_w_mm, 2)
    bottom_mm = round(page_height_mm - used_h_mm, 2)

    if right_mm < -0.05:
        max_col_extra = page_width_mm - columns * label_w_mm
        raise ValueError(
            f"Tổng chiều ngang ({used_w_mm:.2f} mm) vượt khổ giấy {paper_name} ({page_width_mm:.2f} mm). "
            f"Hãy giảm Lề trái + Khe cột xuống <= {max_col_extra:.2f} mm."
        )
    if bottom_mm < -0.05:
        max_row_extra = page_height_mm - rows * label_h_mm
        gap_count = max(1, rows - 1)
        gap_hint = f"{gap_count} × Khe hàng" if gap_count > 1 else "Khe hàng"
        raise ValueError(
            f"Tổng chiều dọc ({used_h_mm:.2f} mm) vượt khổ giấy {paper_name} ({page_height_mm:.2f} mm). "
            f"Hãy giảm Lề trên + {gap_hint} xuống <= {max_row_extra:.2f} mm."
        )

    return {
        top_key: top_mm,
        row_gap_key: row_gap_mm,
        left_key: left_mm,
        col_gap_key: col_gap_mm,
        f"{key_prefix}_right_margin_mm": max(0.0, right_mm),
        f"{key_prefix}_bottom_margin_mm": max(0.0, bottom_mm),
    }


def validate_a4_page_layout(page_layout: dict[str, Any]) -> dict[str, float]:
    """Validate custom/preset A4 (210 x 297 mm, 2x3) cutting gaps and margins."""
    return _validate_grid_page_layout(
        page_layout,
        paper_name="A4",
        page_width_pt=A4[0],
        page_height_pt=A4[1],
        columns=EDI_COLUMNS,
        rows=EDI_ROWS,
        key_prefix="a4",
        defaults=A4_PAGE_LAYOUT_PRESETS["balanced_cut"],
    )


def validate_letter_page_layout(page_layout: dict[str, Any]) -> dict[str, float]:
    """Validate custom/preset Letter (215.9 x 279.4 mm, 2x2) cutting gaps and margins."""
    return _validate_grid_page_layout(
        page_layout,
        paper_name="Letter",
        page_width_pt=letter[0],
        page_height_pt=letter[1],
        columns=2,
        rows=2,
        key_prefix="letter",
        defaults=LETTER_PAGE_LAYOUT_PRESETS["balanced_cut"],
    )


@dataclass(frozen=True)
class PaperLayout:
    name: str
    page_width: float
    page_height: float
    columns: int
    rows: int
    per_page: int
    label_width: float
    label_height: float
    left_margin: float
    top_margin: float
    column_gap: float
    row_gap: float
    midline_x: float
    draw_cut_guides: bool = True


def get_paper_layout(
    paper_size: str = "A4",
    layout_config: dict[str, Any] | None = None,
) -> PaperLayout:
    """Resolve 100% unscaled paper layout for A4 (6 slips) or Letter (4 slips)."""
    page_cfg = (layout_config or {}).get("page_layout") if isinstance(layout_config, dict) else None
    draw_guides = bool(page_cfg.get("draw_cut_guides", True)) if isinstance(page_cfg, dict) else True

    norm = str(paper_size or "").strip().lower()
    if norm in ("letter", "us-letter", "usletter"):
        letter_cfg = page_cfg if isinstance(page_cfg, dict) else LETTER_PAGE_LAYOUT_PRESETS["balanced_cut"]
        validated_letter = validate_letter_page_layout(letter_cfg)
        left_pt = round(validated_letter["letter_left_margin_mm"] * PT_PER_MM, 3)
        top_pt = round(validated_letter["letter_top_margin_mm"] * PT_PER_MM, 3)
        col_gap_pt = round(validated_letter["letter_column_gap_mm"] * PT_PER_MM, 3)
        row_gap_pt = round(validated_letter["letter_row_gap_mm"] * PT_PER_MM, 3)
        letter_midline_x = round(left_pt + EDI_LABEL_WIDTH + col_gap_pt / 2.0, 3)
        return PaperLayout(
            name="Letter",
            page_width=letter[0],
            page_height=letter[1],
            columns=2,
            rows=2,
            per_page=4,
            label_width=EDI_LABEL_WIDTH,
            label_height=EDI_LABEL_HEIGHT,
            left_margin=left_pt,
            top_margin=top_pt,
            column_gap=col_gap_pt,
            row_gap=row_gap_pt,
            midline_x=letter_midline_x,
            draw_cut_guides=draw_guides,
        )

    if isinstance(page_cfg, dict):
        validated = validate_a4_page_layout(page_cfg)
        top_mm = validated["a4_top_margin_mm"]
        row_gap_mm = validated["a4_row_gap_mm"]
        left_mm = validated["a4_left_margin_mm"]
        col_gap_mm = validated["a4_column_gap_mm"]
        if (top_mm, row_gap_mm, left_mm, col_gap_mm) == (5.0, 8.5, 4.65, 8.0):
            left_pt = EDI_LEFT_MARGIN
            top_pt = EDI_TOP_MARGIN
            col_gap_pt = EDI_COLUMN_GAP
            row_gap_pt = EDI_ROW_GAP
        else:
            left_pt = round(left_mm * PT_PER_MM, 3)
            top_pt = round(top_mm * PT_PER_MM, 3)
            col_gap_pt = round(col_gap_mm * PT_PER_MM, 3)
            row_gap_pt = round(row_gap_mm * PT_PER_MM, 3)
    else:
        left_pt = EDI_LEFT_MARGIN
        top_pt = EDI_TOP_MARGIN
        col_gap_pt = EDI_COLUMN_GAP
        row_gap_pt = EDI_ROW_GAP

    midline_x = round(left_pt + EDI_LABEL_WIDTH + col_gap_pt / 2.0, 3)
    return PaperLayout(
        name="A4",
        page_width=A4[0],
        page_height=A4[1],
        columns=2,
        rows=3,
        per_page=6,
        label_width=EDI_LABEL_WIDTH,
        label_height=EDI_LABEL_HEIGHT,
        left_margin=left_pt,
        top_margin=top_pt,
        column_gap=col_gap_pt,
        row_gap=row_gap_pt,
        midline_x=midline_x,
        draw_cut_guides=draw_guides,
    )


def _draw_cut_guides(output_page: fitz.Page, layout: PaperLayout) -> None:
    """Draw subtle dashed cutting guidelines down gap centers for guillotine cutter alignment."""
    cut_color = (0.75, 0.75, 0.75)  # Light subtle gray
    # Vertical cut guide line down center of column gap
    mid_x = layout.left_margin + layout.label_width + layout.column_gap / 2.0
    output_page.draw_line(
        fitz.Point(mid_x, 0),
        fitz.Point(mid_x, layout.page_height),
        color=cut_color,
        width=0.5,
        dashes="[2 2] 0",
    )
    # Horizontal cut guide lines down center of row gaps
    for r in range(layout.rows - 1):
        y_gap_center = layout.top_margin + (r + 1) * layout.label_height + (r + 0.5) * layout.row_gap
        output_page.draw_line(
            fitz.Point(0, y_gap_center),
            fitz.Point(layout.page_width, y_gap_center),
            color=cut_color,
            width=0.5,
            dashes="[2 2] 0",
        )


REV_PATTERN = re.compile(r"^(?:0[1-9]|[1-9][0-9])$")

START_ROW = 28
MAX_COL = 10
EMPTY_STREAK_STOP = 200
BATCH_SIZE = 500
DEFAULT_LOT_TEXT = " " * 10
SPREADSHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
XML_NS = f"{{{SPREADSHEET_NS}}}"

FIELD_LABELS = {
    "item_code": "Mã hàng",
    "item_name": "Tên hàng",
    "qty": "Số lượng in",
    "carton_qty": "Số lượng thùng",
    "total_qty": "Tổng số lượng",
    "blank": "Để trống",
    "po": "PO",
    "po_detail": "PO chi tiết",
    "po_sub": "PO phụ",
    "box": "Số box",
    "rev": "Rev",
    "lot": "Ngày/Lot",
    "cav_no": "CAV No.",
    "barcode_item_code": "Mã vạch 1D linh kiện (Code 39)",
}

DEFAULT_LAYOUT_CONFIG: dict[str, Any] = {
    "font": {"name": "Helvetica", "size": 10},
    "qr_positions": {
        "qr_122": {"label": "QR 122 ký tự", "x": 200, "y": 150, "width": 100, "height": 100},
        "qr_full": {"label": "QR đầy đủ", "x": 710, "y": 256, "width": 100, "height": 100},
    },
    "barcode_positions": {
        "barcode_item_code": {
            "label": "Mã vạch 1D linh kiện (Code 39)",
            "field": "item_code",
            "x": 711,
            "y": 152,
            "width": 0.65,
            "height": 28.0,
            "barWidth": 0.65,
            "barHeight": 28.0,
            "checksum": 0,
            "humanReadable": False,
        }
    },
    "text_positions": [
        {"id": "po_top", "label": "PO trên trái", "field": "po", "x": 400, "y": 180},
        {"id": "po_detail_top", "label": "PO chi tiết trên trái", "field": "po_detail", "x": 460, "y": 180},
        {"id": "po_sub_top", "label": "PO phụ trên trái", "field": "po_sub", "x": 500, "y": 180},
        {"id": "item_code_left_1", "label": "Mã hàng trái 1", "field": "item_code", "x": 20, "y": 200},
        {"id": "rev_left_1", "label": "Rev trái 1", "field": "rev", "x": 100, "y": 200},
        {"id": "item_name_left_1", "label": "Tên hàng trái 1", "field": "item_name", "x": 220, "y": 200},
        {"id": "qty_left_1", "label": "SL trái 1", "field": "qty", "x": 50, "y": 240},
        {"id": "po_left_1", "label": "PO trái 1", "field": "po", "x": 130, "y": 240},
        {"id": "po_detail_left_1", "label": "PO chi tiết trái 1", "field": "po_detail", "x": 200, "y": 240},
        {"id": "lot_left_1", "label": "Lot trái 1", "field": "lot", "x": 260, "y": 240},
        {"id": "item_code_right_1", "label": "Mã hàng phải 1", "field": "item_code", "x": 600, "y": 50},
        {"id": "rev_right_1", "label": "Rev phải 1", "field": "rev", "x": 670, "y": 50},
        {"id": "po_right_1", "label": "PO phải 1", "field": "po", "x": 620, "y": 70},
        {"id": "po_detail_right_1", "label": "PO chi tiết phải 1", "field": "po_detail", "x": 680, "y": 70},
        {"id": "po_sub_right_1", "label": "PO phụ phải 1", "field": "po_sub", "x": 710, "y": 70},
        {"id": "box_right_1", "label": "Box phải 1", "field": "box", "x": 780, "y": 70},
        {"id": "item_name_right_1", "label": "Tên hàng phải 1", "field": "item_name", "x": 650, "y": 85},
        {"id": "qty_right_1", "label": "SL phải 1", "field": "carton_qty", "x": 670, "y": 100},
        {"id": "qty_right_2", "label": "SL phải 2", "field": "total_qty", "x": 750, "y": 100},
        {"id": "lot_right_1", "label": "Lot phải 1", "field": "lot", "x": 610, "y": 150},
        {"id": "cav_right_1", "label": "CAV No. phải 1", "field": "cav_no", "x": 684, "y": 249},
        {"id": "po_bottom", "label": "PO dưới", "field": "po", "x": 380, "y": 380},
        {"id": "po_detail_bottom", "label": "PO chi tiết dưới", "field": "po_detail", "x": 440, "y": 380},
        {"id": "po_sub_bottom", "label": "PO phụ dưới", "field": "po_sub", "x": 480, "y": 380},
        {"id": "item_code_bottom", "label": "Mã hàng dưới", "field": "item_code", "x": 30, "y": 410},
        {"id": "rev_bottom", "label": "Rev dưới", "field": "rev", "x": 100, "y": 410},
        {"id": "item_name_bottom", "label": "Tên hàng dưới", "field": "item_name", "x": 190, "y": 410},
        {"id": "qty_bottom", "label": "SL dưới", "field": "qty", "x": 400, "y": 410},
    ],
    "template_layout_version": TEMPLATE_LAYOUT_VERSION,
    "page_layout": {
        "a4_preset": "balanced_cut",
        "a4_top_margin_mm": 5.0,
        "a4_row_gap_mm": 8.5,
        "a4_left_margin_mm": 4.65,
        "a4_column_gap_mm": 8.0,
        "letter_preset": "balanced_cut",
        "letter_top_margin_mm": 39.7,
        "letter_row_gap_mm": 20.0,
        "letter_left_margin_mm": 5.1,
        "letter_column_gap_mm": 13.0,
        "draw_cut_guides": True,
    },
    "options": {
        "hide_total_qty_on_slip": True,
        "hide_package_qty_box": True,
    },
}


@dataclass(slots=True)
class SlipRecord:
    row_number: int
    item_code: str
    item_name: str
    carton_qty: str
    total_qty: str
    po: str
    po_detail: str
    po_sub: str
    box: str
    rev: str
    lot: str
    qr_payload: str = ""
    cav_no: str = ""

    def with_payload(self) -> SlipRecord:
        return replace(self, qr_payload=build_qr_payload(self))

    @property
    def qty_display(self) -> str:
        total = self.total_qty.strip()
        carton = self.carton_qty.strip()
        if total and total != carton:
            return f"{carton}/{total}"
        return carton

    @property
    def display_values(self) -> tuple[str, ...]:
        return (
            str(self.row_number),
            self.item_code,
            self.item_name,
            self.carton_qty,
            self.total_qty,
            self.po,
            self.po_detail,
            self.po_sub,
            self.box,
            self.rev,
            self.lot,
        )

    def as_field_map(self) -> dict[str, str]:
        return {
            "item_code": self.item_code,
            "item_name": self.item_name,
            "qty": self.qty_display,
            "carton_qty": self.carton_qty,
            "total_qty": self.total_qty,
            "po": self.po,
            "po_detail": self.po_detail,
            "po_sub": self.po_sub,
            "box": self.box,
            "rev": self.rev,
            "lot": self.lot,
            "cav_no": self.cav_no,
        }


def normalize_lot(value: object | None) -> str:
    if value is None or str(value) == "":
        return DEFAULT_LOT_TEXT
    return str(value)


def normalize_box(box_value: object) -> str:
    """Normalize a box value into 7-character XXX/YYY standard format.

    Examples:
    - "1" or 1 -> "001/001"
    - "3" or 3 -> "001/003"
    - "001/003" -> "001/003"
    - "2/3" -> "002/003"
    """
    text = _string_value(box_value).strip()
    if not text:
        return ""
    if "/" in text:
        parts = text.split("/", 1)
        try:
            curr = int(parts[0].strip())
            total = int(parts[1].strip())
            return f"{curr:03d}/{total:03d}"
        except ValueError:
            return text
    try:
        n = int(text)
        if n <= 0:
            return text
        if n == 1:
            return "001/001"
        return f"001/{n:03d}"
    except ValueError:
        return text


def expand_box_sequence(box_value: object) -> list[str]:
    """Expand a box count integer or formatted string into a list of box strings.

    Examples:
    - 3 or "3" or "003" -> ["001/003", "002/003", "003/003"]
    - 1 or "1" -> ["001/001"]
    - "001/003" -> ["001/003"]
    - "002/003" -> ["002/003"]
    - "2/5" -> ["002/005"]
    """
    text = _string_value(box_value).strip()
    if not text:
        raise ValueError("Số box không được để trống.")

    if "/" in text:
        parts = text.split("/", 1)
        try:
            curr = int(parts[0].strip())
            total = int(parts[1].strip())
            if curr <= 0 or total <= 0:
                raise ValueError("Số box phải lớn hơn 0.")
            if curr > total:
                raise ValueError(f"Số thứ tự box ({curr}) không được lớn hơn tổng số box ({total}).")
            return [f"{curr:03d}/{total:03d}"]
        except ValueError as exc:
            if "không được lớn hơn" in str(exc) or "phải lớn hơn 0" in str(exc):
                raise
            raise ValueError("Số box theo dạng 001/003 phải chứa các số hợp lệ.") from exc

    try:
        n = int(text)
    except ValueError as exc:
        raise ValueError("Số box phải là số nguyên dương (ví dụ: 3) hoặc theo dạng 001/003.") from exc

    if n <= 0:
        raise ValueError("Số box phải lớn hơn 0.")

    return [f"{i:03d}/{n:03d}" for i in range(1, n + 1)]


def calculate_total_qty(carton_qty: object, box: object) -> str:
    """Calculate total quantity from carton quantity and the final Box segment.

    A Box value of ``001/003`` represents three boxes, so the multiplier is
    the segment after the last slash. A plain numeric Box value is also valid.
    """
    carton_text = _string_value(carton_qty).strip().replace(",", "")
    box_text = _string_value(box).strip()
    multiplier_text = box_text.rsplit("/", 1)[-1].strip()

    if not carton_text:
        raise ValueError("Số lượng thùng không được để trống.")
    if not box_text or not multiplier_text:
        raise ValueError("Số box phải là số hoặc theo dạng 001/003.")

    try:
        carton_value = Decimal(carton_text)
        box_count = Decimal(multiplier_text)
    except InvalidOperation as exc:
        raise ValueError("Số lượng thùng và số box phải là giá trị số hợp lệ.") from exc

    if carton_value <= 0 or box_count <= 0:
        raise ValueError("Số lượng thùng và số box phải lớn hơn 0.")

    total = carton_value * box_count
    if total == total.to_integral_value():
        return str(int(total))
    return format(total.normalize(), "f").rstrip("0").rstrip(".")


def create_record(
    *,
    row_number: int,
    item_code: object,
    item_name: object,
    carton_qty: object,
    total_qty: object | None,
    po: object,
    po_detail: object,
    po_sub: object,
    box: object,
    rev: object,
    lot: object | None = None,
    cav_no: object | None = None,
) -> SlipRecord:
    # Normalize once at the record boundary so pasted/manual, Excel and QR data
    # all produce the same printable EDI values.
    item_code_text = _string_value(item_code).strip().upper()
    item_name_text = _string_value(item_name).strip().upper()
    carton_qty_text = _string_value(carton_qty).strip().replace(",", "")
    normalized_box = normalize_box(_string_value(box).strip())
    total_qty_text = calculate_total_qty(carton_qty_text, normalized_box)
    cav_no_text = _string_value(cav_no).strip()
    record = SlipRecord(
        row_number=row_number,
        item_code=item_code_text,
        item_name=item_name_text,
        carton_qty=carton_qty_text,
        total_qty=total_qty_text,
        po=_string_value(po).strip(),
        po_detail=_string_value(po_detail).strip(),
        po_sub=_string_value(po_sub).strip(),
        box=normalized_box,
        rev=_string_value(rev).strip(),
        lot=normalize_lot(_string_value(lot).strip()),
        cav_no=cav_no_text,
    )
    return record.with_payload()


def validate_revision(value: object) -> str:
    """Return a valid two-digit revision, or raise a user-facing error.

    Revisions are printed as part of the EDI label and must retain their
    leading zero.  Accept 01 through 99 only; values such as 1, 001, 00 or
    text are rejected consistently for manual entry, Excel imports and PDF
    generation.
    """
    revision = _string_value(value).strip()
    if not REV_PATTERN.fullmatch(revision):
        raise ValueError("Rev phải có 2 chữ số từ 01 đến 99 (ví dụ: 01, 02).")
    return revision


def get_default_layout_config() -> dict[str, Any]:
    return deepcopy(DEFAULT_LAYOUT_CONFIG)


def ensure_layout_config_file(config_path: str | Path) -> Path:
    path = Path(config_path)
    if not path.exists():
        save_layout_config(get_default_layout_config(), path)
    return path


def _migrate_v1_layout_if_needed(data: dict[str, Any]) -> bool:
    """Upgrade legacy v1 slip coordinates to compacted 90 mm v2 template coordinates."""
    try:
        current_ver = int(data.get("template_layout_version", 1) or 1)
    except (TypeError, ValueError):
        current_ver = 1
    if current_ver >= TEMPLATE_LAYOUT_VERSION:
        return False

    qr_pos = data.get("qr_positions")
    if isinstance(qr_pos, dict) and isinstance(qr_pos.get("qr_full"), dict):
        qr_full = qr_pos["qr_full"]
        if qr_full.get("y") == 270 or (isinstance(qr_full.get("y"), (int, float)) and qr_full["y"] > 259):
            qr_full["y"] = 256

    bc_pos = data.get("barcode_positions")
    if isinstance(bc_pos, dict) and isinstance(bc_pos.get("barcode_item_code"), dict):
        bc_item = bc_pos["barcode_item_code"]
        if bc_item.get("y") == 162:
            bc_item["y"] = 152

    text_pos = data.get("text_positions")
    if isinstance(text_pos, list):
        for item in text_pos:
            if isinstance(item, dict) and item.get("id") == "cav_right_1" and item.get("y") == 258:
                item["y"] = 249

    data["template_layout_version"] = TEMPLATE_LAYOUT_VERSION
    return True


def load_layout_config(config_path: str | Path) -> dict[str, Any]:
    path = ensure_layout_config_file(config_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    default_cfg = get_default_layout_config()
    dirty = _migrate_v1_layout_if_needed(data)
    for k, v in default_cfg.items():
        if k not in data:
            data[k] = deepcopy(v)
            dirty = True
        elif isinstance(v, dict):
            for sub_k, sub_v in v.items():
                if sub_k not in data[k]:
                    data[k][sub_k] = deepcopy(sub_v)
                    dirty = True
        elif k == "text_positions" and isinstance(v, list) and isinstance(data.get(k), list):
            existing_ids = {item.get("id") for item in data[k] if isinstance(item, dict)}
            for default_item in v:
                if default_item.get("id") not in existing_ids:
                    data[k].append(deepcopy(default_item))
                    dirty = True
    if dirty:
        save_layout_config(data, path)
    return data


def save_layout_config(config: dict[str, Any], config_path: str | Path) -> None:
    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def list_layout_items(config: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key, value in config.get("qr_positions", {}).items():
        items.append(
            {
                "kind": "qr",
                "id": key,
                "label": value.get("label", key),
                "field": key,
                "x": value["x"],
                "y": value["y"],
                "width": value["width"],
                "height": value["height"],
            }
        )
    for key, value in config.get("barcode_positions", {}).items():
        items.append(
            {
                "kind": "barcode",
                "id": key,
                "label": value.get("label", key),
                "field": value.get("field", "item_code"),
                "x": value["x"],
                "y": value["y"],
                "width": value.get("barWidth", value.get("width")),
                "height": value.get("barHeight", value.get("height")),
            }
        )
    for value in config.get("text_positions", []):
        items.append(
            {
                "kind": "text",
                "id": value["id"],
                "label": value.get("label", value["id"]),
                "field": value["field"],
                "x": value["x"],
                "y": value["y"],
                "width": None,
                "height": None,
            }
        )
    return items


def update_layout_item(
    config: dict[str, Any],
    item_id: str,
    *,
    x: float,
    y: float,
    width: float | None = None,
    height: float | None = None,
) -> dict[str, Any]:
    updated = deepcopy(config)
    if item_id in updated.get("qr_positions", {}):
        updated["qr_positions"][item_id]["x"] = x
        updated["qr_positions"][item_id]["y"] = y
        if width is not None:
            updated["qr_positions"][item_id]["width"] = width
        if height is not None:
            updated["qr_positions"][item_id]["height"] = height
        return updated

    if item_id in updated.get("barcode_positions", {}):
        barcode = updated["barcode_positions"][item_id]
        barcode["x"] = x
        barcode["y"] = y
        if width is not None:
            barcode["width"] = width
            barcode["barWidth"] = width
        if height is not None:
            barcode["height"] = height
            barcode["barHeight"] = height
        return updated

    for item in updated.get("text_positions", []):
        if item["id"] == item_id:
            item["x"] = x
            item["y"] = y
            return updated

    raise KeyError(f"Không tìm thấy phần tử layout: {item_id}")


def format_string_qty(value: object) -> str:
    """Format quantity as the 12-character fixed-point (9.3) field used by Kyocera EDI QR.

    Values are scaled by 1000 and padded with leading zeros to 12 digits:
    f"{int(round(float(value) * 1000)):012d}".
    Example: 2400 -> "000002400000", 4800 -> "000004800000",
             90 -> "000000090000", 900 -> "000000900000", 1 -> "000000001000".
    """
    if value is None:
        numeric = 0.0
    else:
        text = str(value).strip().replace(",", "")
        if not text:
            numeric = 0.0
        else:
            numeric = float(text)
    scaled = int(round(numeric * 1000))
    if scaled < 0:
        raise ValueError(f"Số lượng không được âm: {value}")
    if scaled >= 10**12:
        raise ValueError(f"Số lượng vượt quá giới hạn 12 chữ số (tối đa 999,999,999.999): {value}")
    return f"{scaled:012d}"


def format_string_part(item_code: object, rev_value: object) -> str:
    combined_string = f"{_string_value(item_code).strip()} {_string_value(rev_value).strip()}"
    return f"{combined_string:<25}"[:25]


def format_string_lot(lot_value: object) -> str:
    combined_string = _string_value(lot_value)
    return f"{combined_string:<25}"[:25]


def format_string_po(po: object, po_detail: object, po_sub: object) -> str:
    po_str = _string_value(po).strip()
    detail_str = _string_value(po_detail).strip()
    sub_str = _string_value(po_sub).strip()
    return f"{po_str:<10}"[:10] + f"{detail_str:<5}"[:5] + f"{sub_str:<4}"[:4]


def format_string_box(box_value: object) -> str:
    norm = normalize_box(box_value)
    return f"{norm:>7}"[:7]


def build_qr_payload(record: SlipRecord) -> str:
    """Build standardized 129-character QR payload for Kyocera EDI label.

    Structure (129 chars total):
    - 19 chars: PO (10) + PO detail (5) + PO sub (4)
    - 4 chars: Space (4)
    - 12 chars: Total Qty (fixed-point 9.3: value * 1000, 12 digits zero-padded)
    - 25 chars: Item code & Rev (padded to 25)
    - 12 chars: Carton Qty (fixed-point 9.3: value * 1000, 12 digits zero-padded)
    - 25 chars: Lot (padded to 25, matching Opcenter/DummySlip MANUFACTUAL_LOT)
    - 25 chars: Space (25)
    - 7 chars: Box (001/003)
    Prefix: 122 chars. Total: 129 chars.
    """
    po_field = format_string_po(record.po, record.po_detail, record.po_sub)
    space_4 = " " * 4
    formatted_total_qty = format_string_qty(record.total_qty)
    formatted_part = format_string_part(record.item_code, record.rev)
    formatted_carton_qty = format_string_qty(record.carton_qty)
    formatted_lot = format_string_lot(record.lot)
    space_25 = " " * 25
    formatted_box = format_string_box(record.box)

    return (
        f"{po_field}{space_4}{formatted_total_qty}{formatted_part}"
        f"{formatted_carton_qty}{formatted_lot}{space_25}{formatted_box}"
    )


@dataclass(slots=True)
class QRParsedData:
    po: str
    po_detail: str
    po_sub: str
    total_qty: str
    item_code: str
    rev: str
    lot: str
    box: str
    carton_qty: str
    raw_payload: str


def _parse_scaled_qty(segment: str) -> str | None:
    """Parse a 12-char fixed-point (9.3) quantity segment scaled by 1000."""
    clean = segment.strip().replace(",", "")
    if not clean:
        return None
    try:
        val = Decimal(int(clean)) / Decimal(1000)
        if val <= 0:
            return None
        if val == val.to_integral_value():
            return str(int(val))
        return format(val.normalize(), "f").rstrip("0").rstrip(".")
    except Exception:
        return None


def parse_qr_payload(payload: str) -> QRParsedData:
    """Parse and extract structured fields from a 122+ or 129-char QR code payload."""
    clean_payload = payload.strip("\r\n")
    if len(clean_payload) < 122:
        raise ValueError(
            f"Mã QR không đúng định dạng (độ dài {len(clean_payload)} < 122 ký tự tiêu chuẩn)."
        )

    po = clean_payload[0:10].strip()
    po_detail = clean_payload[10:15].strip() or FIXED_PO_DETAIL
    po_sub = clean_payload[15:19].strip() or FIXED_PO_SUB

    # Total quantity at 23..35 (12 chars: fixed-point 9.3 scaled by 1000)
    qty_segment = clean_payload[23:35]
    raw_total_qty = _parse_scaled_qty(qty_segment)

    # Item code and Rev at 35..60 (25 chars)
    part_rev_str = clean_payload[35:60].strip()
    if " " in part_rev_str:
        item_code, rev = part_rev_str.rsplit(" ", 1)
        item_code = item_code.strip()
        rev = rev.strip()
    else:
        item_code = part_rev_str
        rev = "01"

    if not (len(rev) == 2 and rev.isdigit() and int(rev) > 0):
        rev = "01"

    # Carton quantity at 60..72 (12 chars: fixed-point 9.3 scaled by 1000)
    carton_segment = clean_payload[60:72]
    raw_carton_qty = _parse_scaled_qty(carton_segment)

    # Lot at 72..97 (25 chars, matching Opcenter/DummySlip MANUFACTUAL_LOT)
    lot_segment = clean_payload[72:97].strip()
    lot = lot_segment if lot_segment else ""

    # Box at 122.. (remaining chars, e.g. 7 chars)
    box_segment = clean_payload[122:].strip()
    if not box_segment:
        # Check if box is placed in trailing space region (e.g. 122-char legacy with shorter space padding before box)
        trailer = clean_payload[97:].strip()
        if trailer:
            match = re.search(r"(\d{1,3}/\d{1,3})", trailer)
            if match:
                box_segment = match.group(1)
            elif trailer.isdigit() and int(trailer) > 0:
                box_segment = trailer

    if not box_segment:
        box = "001/001"
    else:
        norm = normalize_box(box_segment)
        try:
            expand_box_sequence(norm)
            box = norm
        except Exception:
            box = "001/001"

    # Resolve carton_qty and total_qty with robust fallback and legacy reconciliation
    multiplier = 1
    if "/" in box:
        try:
            multiplier = int(box.rsplit("/", 1)[-1])
        except Exception:
            multiplier = 1

    if raw_carton_qty is not None and raw_total_qty is not None:
        total_qty = raw_total_qty
        # Legacy compatibility: if an older QR repeated total_qty in the carton_qty slot for multi-box
        if multiplier > 1 and raw_carton_qty == raw_total_qty:
            try:
                carton_val = Decimal(total_qty) / Decimal(multiplier)
                if carton_val == carton_val.to_integral_value():
                    carton_qty = str(int(carton_val))
                else:
                    carton_qty = format(carton_val.normalize(), "f").rstrip("0").rstrip(".")
            except Exception:
                carton_qty = raw_carton_qty
        else:
            carton_qty = raw_carton_qty
    elif raw_carton_qty is None and raw_total_qty is not None:
        total_qty = raw_total_qty
        try:
            if multiplier > 1:
                carton_val = Decimal(total_qty) / Decimal(multiplier)
                if carton_val == carton_val.to_integral_value():
                    carton_qty = str(int(carton_val))
                else:
                    carton_qty = format(carton_val.normalize(), "f").rstrip("0").rstrip(".")
            else:
                carton_qty = total_qty
        except Exception:
            carton_qty = total_qty
    elif raw_total_qty is None and raw_carton_qty is not None:
        carton_qty = raw_carton_qty
        try:
            total_qty = calculate_total_qty(carton_qty, box)
        except Exception:
            total_qty = carton_qty
    else:
        # Both fields missing/invalid: default to 1 carton unit, compute total_qty from box
        carton_qty = "1"
        try:
            total_qty = calculate_total_qty(carton_qty, box)
        except Exception:
            total_qty = "1"

    return QRParsedData(
        po=po,
        po_detail=po_detail,
        po_sub=po_sub,
        total_qty=total_qty,
        item_code=item_code,
        rev=rev,
        lot=lot,
        box=box,
        carton_qty=carton_qty,
        raw_payload=clean_payload,
    )


def _string_value(value: object | None) -> str:
    if value is None:
        return ""
    return str(value)


def _load_shared_strings(workbook_zip: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in workbook_zip.namelist():
        return []

    shared_strings: list[str] = []
    with workbook_zip.open("xl/sharedStrings.xml") as handle:
        for _event, elem in ET.iterparse(handle, events=("end",)):
            if elem.tag == f"{XML_NS}si":
                parts = [node.text or "" for node in elem.iter(f"{XML_NS}t")]
                shared_strings.append("".join(parts))
                elem.clear()
    return shared_strings


def _resolve_active_sheet_path(workbook_zip: zipfile.ZipFile) -> str:
    workbook_root = ET.fromstring(workbook_zip.read("xl/workbook.xml"))
    namespaces = {"main": SPREADSHEET_NS, "rel": REL_NS}
    active_tab = 0
    workbook_view = workbook_root.find("main:bookViews/main:workbookView", namespaces)
    if workbook_view is not None:
        active_tab = int(workbook_view.attrib.get("activeTab", "0"))

    sheets = workbook_root.find("main:sheets", namespaces)
    if sheets is None or not list(sheets):
        raise ValueError("File Excel không chứa bất kỳ trang tính nào.")

    active_sheet = list(sheets)[min(active_tab, len(list(sheets)) - 1)]
    relationship_id = active_sheet.attrib.get(f"{{{REL_NS}}}id")
    if not relationship_id:
        raise ValueError("Không thể xác định liên kết trang tính đang hoạt động.")

    rel_root = ET.fromstring(workbook_zip.read("xl/_rels/workbook.xml.rels"))
    rel_namespaces = {"rel": PKG_REL_NS}
    for rel in rel_root.findall("rel:Relationship", rel_namespaces):
        if rel.attrib.get("Id") == relationship_id:
            target = rel.attrib["Target"].replace("\\", "/")
            if target.startswith("/"):
                target = target.lstrip("/")
            if target.startswith("xl/"):
                return target
            return f"xl/{target}"

    raise ValueError("Không thể xác định đường dẫn trang tính đang hoạt động.")


def _column_index_from_ref(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    index = 0
    for char in letters:
        index = index * 26 + (ord(char.upper()) - 64)
    return index


def _extract_cell_value(cell: ET.Element, shared_strings: list[str]) -> object | None:
    cell_type = cell.attrib.get("t")
    if cell_type == "inlineStr":
        return "".join(node.text or "" for node in cell.iter(f"{XML_NS}t"))

    value_node = cell.find(f"{XML_NS}v")
    if value_node is None or value_node.text is None:
        return None

    value = value_node.text
    if cell_type == "s":
        return shared_strings[int(value)]
    if cell_type == "b":
        return value == "1"
    if cell_type == "str":
        return value

    try:
        numeric_value = float(value)
    except ValueError:
        return value
    return int(numeric_value) if numeric_value.is_integer() else numeric_value


def _iter_sheet_rows(excel_file: str | Path):
    with zipfile.ZipFile(excel_file) as workbook_zip:
        shared_strings = _load_shared_strings(workbook_zip)
        sheet_path = _resolve_active_sheet_path(workbook_zip)

        with workbook_zip.open(sheet_path) as handle:
            for _event, elem in ET.iterparse(handle, events=("end",)):
                if elem.tag != f"{XML_NS}row":
                    continue
                row_number = int(elem.attrib.get("r", "0"))
                if row_number < START_ROW:
                    elem.clear()
                    continue

                values: list[object | None] = [None] * MAX_COL
                for cell in elem.findall(f"{XML_NS}c"):
                    ref = cell.attrib.get("r", "")
                    column_index = _column_index_from_ref(ref)
                    if 1 <= column_index <= MAX_COL:
                        values[column_index - 1] = _extract_cell_value(cell, shared_strings)
                yield row_number, tuple(values)
                elem.clear()


def generate_qr_code(data: str) -> Image.Image:
    qr = qrcode.make(data)
    return qr.get_image()

def read_records(excel_file: str | Path) -> list[SlipRecord]:
    records: list[SlipRecord] = []
    empty_streak = 0
    found_data = False

    for row_number, row in _iter_sheet_rows(excel_file):
        leading_cells = row[:9]
        if all(value is None for value in leading_cells):
            empty_streak += 1
            if found_data and empty_streak >= EMPTY_STREAK_STOP:
                break
        else:
            empty_streak = 0

        if row[0] is None or row[1] is None:
            continue

        found_data = True
        total_qty = row[2] if row[2] not in (None, "") else row[3]
        records.append(
            create_record(
                row_number=row_number,
                item_code=row[0],
                item_name=row[1],
                carton_qty=row[3],
                total_qty=total_qty,
                po=row[4],
                po_detail=row[5],
                po_sub=row[6],
                box=row[7],
                rev=row[8],
                lot=row[9],
            )
        )
    return records


def validate_records(
    records: Iterable[SlipRecord],
    *,
    registry: PORegistry | None = None,
) -> list[SlipRecord]:
    validated: list[SlipRecord] = []
    for index, record in enumerate(records, start=1):
        if not record.item_code.strip():
            raise ValueError(f"Dòng {index}: thiếu mã hàng.")
        try:
            validate_code39_text(record.item_code)
        except ValueError as exc:
            raise ValueError(f"Dòng {index}: {exc}") from exc
        if not record.item_name.strip():
            raise ValueError(f"Dòng {index}: thiếu tên hàng.")
        if not record.carton_qty.strip():
            raise ValueError(f"Dòng {index}: thiếu số lượng thùng.")
        if not record.box.strip():
            raise ValueError(f"Dòng {index}: thiếu số box.")
        try:
            revision = validate_revision(record.rev)
        except ValueError as exc:
            raise ValueError(f"Dòng {index}: {exc}") from exc
        norm_box = normalize_box(record.box)
        calculated_total_qty = calculate_total_qty(record.carton_qty, norm_box)
        norm_detail = record.po_detail.strip() or FIXED_PO_DETAIL
        norm_sub = record.po_sub.strip() or FIXED_PO_SUB
        validated.append(
            replace(
                record,
                po_detail=norm_detail,
                po_sub=norm_sub,
                box=norm_box,
                rev=revision,
                total_qty=calculated_total_qty,
            ).with_payload()
        )

    if registry is not None:
        combos = [
            (r.po, r.po_detail, r.po_sub, r.box)
            for r in validated
            if r.po.strip()
        ]
        if combos:
            registry.register_combos(combos)

    return validated


def auto_fill_po(
    records: list[SlipRecord],
    registry: PORegistry,
) -> list[SlipRecord]:
    """Fill empty PO fields with auto-generated PO numbers.

    Records that already have a non-empty PO are returned unchanged.
    Records with an empty PO get an auto-generated PO, fixed PO detail
    (``00010``), and fixed PO sub (``+001``).
    Multi-box batches with empty PO sharing the same series use the same PO.

    Returns a new list with updated records.
    """
    result: list[SlipRecord] = []
    i = 0
    while i < len(records):
        record = records[i]
        if record.po.strip():
            result.append(record)
            i += 1
            continue

        new_po = registry.generate_po()
        box_str = record.box.strip()
        is_box_series = False
        total_boxes = 1
        if "/" in box_str:
            parts = box_str.split("/", 1)
            try:
                curr_box = int(parts[0])
                total_boxes = int(parts[1])
                if curr_box == 1 and total_boxes > 1:
                    is_box_series = True
            except ValueError:
                pass

        updated = replace(
            record,
            po=new_po,
            po_detail=record.po_detail.strip() or FIXED_PO_DETAIL,
            po_sub=record.po_sub.strip() or FIXED_PO_SUB,
        )
        result.append(updated.with_payload())
        i += 1

        if is_box_series:
            expected_next = 2
            while i < len(records) and expected_next <= total_boxes:
                next_record = records[i]
                if next_record.po.strip():
                    break
                next_box = next_record.box.strip()
                if "/" not in next_box:
                    break
                next_parts = next_box.split("/", 1)
                try:
                    next_curr = int(next_parts[0])
                    next_tot = int(next_parts[1])
                    if (
                        next_curr == expected_next
                        and next_tot == total_boxes
                        and next_record.item_code.strip() == record.item_code.strip()
                    ):
                        next_updated = replace(
                            next_record,
                            po=new_po,
                            po_detail=next_record.po_detail.strip() or FIXED_PO_DETAIL,
                            po_sub=next_record.po_sub.strip() or FIXED_PO_SUB,
                        )
                        result.append(next_updated.with_payload())
                        expected_next += 1
                        i += 1
                    else:
                        break
                except ValueError:
                    break

    return result


# PDF phải tự mang theo font. Helvetica của ReportLab không được nhúng, nên Acrobat/driver
# máy in tự tìm font thay thế và có máy in ra ô vuông "?" dù màn hình vẫn đúng.
SLIP_FONT = "SlipArial"
SLIP_FONT_BOLD = "SlipArial-Bold"
_SLIP_FONT_FILES = {SLIP_FONT: "arial.ttf", SLIP_FONT_BOLD: "arialbd.ttf"}


def _ensure_slip_fonts() -> None:
    """Register the Windows Arial faces; stop rather than emit a PDF without embedded fonts."""
    registered = pdfmetrics.getRegisteredFontNames()
    for name, file_name in _SLIP_FONT_FILES.items():
        if name in registered:
            continue
        path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / file_name
        try:
            pdfmetrics.registerFont(TTFont(name, str(path)))
        except Exception as exc:
            raise RuntimeError(
                f"Không nạp được font '{path}' để nhúng vào PDF. "
                "Vui lòng cài lại font Arial của Windows rồi tạo lại PDF."
            ) from exc


def _extra_font_characters(records: Iterable[SlipRecord]) -> str:
    """Non-ASCII characters used by records (ReportLab always embeds all of ASCII)."""
    return "".join(
        sorted({ch for record in records for value in record.as_field_map().values() for ch in str(value) if ord(ch) > 127})
    )


def create_overlay_pdf(
    records: list[SlipRecord],
    layout_config: dict[str, Any],
    *,
    font_characters: str | None = None,
) -> BytesIO:
    """Draw one overlay page per record.

    ``font_characters`` must be identical for every batch merged into one file: subsets
    share a font name, and printers may cache a font by name.
    """
    _ensure_slip_fonts()
    if font_characters is None:
        font_characters = _extra_font_characters(records)
    buffer = BytesIO()
    pdf_canvas = canvas.Canvas(buffer, pagesize=landscape(A4), initialFontName=SLIP_FONT)
    for name in _SLIP_FONT_FILES:
        pdfmetrics.getFont(name).splitString(font_characters, pdf_canvas._doc)
    for record in records:
        _draw_record_page(pdf_canvas, record, layout_config)
    pdf_canvas.save()
    buffer.seek(0)
    return buffer


def _wrap_cav_lines(
    pdf_canvas: canvas.Canvas,
    cav_text: str,
    font_name: str,
    font_size: float,
    max_width: float,
) -> list[str]:
    """Wrap a comma-separated CAV string so each line fits within `max_width`."""
    raw_parts = [p.strip() for p in cav_text.split(",") if p.strip()]
    if not raw_parts:
        return [cav_text]

    tokens = [
        f"{part}," if idx < len(raw_parts) - 1 else part
        for idx, part in enumerate(raw_parts)
    ]
    lines: list[str] = []
    current = ""
    for tok in tokens:
        candidate = f"{current} {tok}".strip() if current else tok
        if pdf_canvas.stringWidth(candidate, font_name, font_size) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = tok
    if current:
        lines.append(current)
    return lines


def _draw_cav_text_in_box(
    pdf_canvas: canvas.Canvas,
    cav_text: str,
    item_x: float,
    item_y: float,
    page_height: float,
    font_name: str,
    base_font_size: float,
) -> None:
    """Draw CAV No. inside the dedicated template cell (x: 659.76..708.00, y: 241.83..280.08).

    Automatically wraps lines or adjusts font size down to a readable minimum (6.5 pt)
    so long CAV lists (e.g. 1..16) never overflow into neighboring boxes.
    """
    clean_text = str(cav_text or "").strip()
    if not clean_text:
        return

    max_box_width = 44.0   # Usable inner width inside the 48.24 pt CAV No. column
    max_box_height = 20.5  # Usable inner height inside the compacted 23.25 pt CAV No. value cell

    chosen_size = float(base_font_size)
    chosen_lines = [clean_text]

    candidate_sizes = [float(base_font_size), 9.0, 8.5, 8.0, 7.5, 7.0, 6.5]
    for fsize in candidate_sizes:
        if fsize > float(base_font_size):
            continue
        lines = _wrap_cav_lines(pdf_canvas, clean_text, font_name, fsize, max_box_width)
        line_h = fsize * 1.15
        fits_width = all(pdf_canvas.stringWidth(line, font_name, fsize) <= max_box_width for line in lines)
        fits_height = (len(lines) * line_h) <= max_box_height
        chosen_size = fsize
        chosen_lines = lines
        if fits_width and fits_height:
            break

    pdf_canvas.setFont(font_name, chosen_size)
    try:
        if len(chosen_lines) == 1:
            pdf_canvas.drawCentredString(item_x, page_height - item_y, chosen_lines[0])
        else:
            line_h = chosen_size * 1.15
            # Center multi-line block around vertical middle of compacted CAV cell
            total_span = (len(chosen_lines) - 1) * line_h
            center_baseline_y = item_y + 0.5
            start_y = center_baseline_y - (total_span / 2.0)
            for idx, line_str in enumerate(chosen_lines):
                y_pos = start_y + idx * line_h
                pdf_canvas.drawCentredString(item_x, page_height - y_pos, line_str)
    finally:
        pdf_canvas.setFont(font_name, base_font_size)


def _draw_record_page(pdf_canvas: canvas.Canvas, record: SlipRecord, layout_config: dict[str, Any]) -> None:
    _, height = landscape(A4)
    qr_image_full = generate_qr_code(record.qr_payload)
    qr_image_122 = generate_qr_code(record.qr_payload[:122])

    qr_positions = layout_config["qr_positions"]
    qr_122 = qr_positions["qr_122"]
    qr_full = qr_positions["qr_full"]
    pdf_canvas.drawInlineImage(
        qr_image_122,
        qr_122["x"],
        height - qr_122["y"],
        width=qr_122["width"],
        height=qr_122["height"],
    )
    pdf_canvas.drawInlineImage(
        qr_image_full,
        qr_full["x"],
        height - qr_full["y"],
        width=qr_full["width"],
        height=qr_full["height"],
    )

    # 1D Barcode Code 39 (Mã vạch linh kiện đặt ngay phía trên mã QR, không hiện text chân)
    barcode_positions = layout_config.get("barcode_positions", {})
    for bc_item in barcode_positions.values():
        field_name = bc_item.get("field", "item_code")
        raw_code = getattr(record, field_name, "") if hasattr(record, field_name) else ""
        if not raw_code:
            values_map = record.as_field_map()
            raw_code = values_map.get(field_name, "")
        code_text = validate_code39_text(str(raw_code or ""))
        if code_text:
            bar_width = float(bc_item.get("barWidth", bc_item.get("width", 0.65)))
            bar_height = float(bc_item.get("barHeight", bc_item.get("height", 28.0)))
            checksum = int(bc_item.get("checksum", 0))
            lquiet = float(bc_item.get("lquiet", 6.0))
            rquiet = float(bc_item.get("rquiet", 6.0))
            bc = code39.Standard39(
                code_text,
                checksum=checksum,
                barWidth=bar_width,
                barHeight=bar_height,
                lquiet=lquiet,
                rquiet=rquiet,
                humanReadable=False,
            )
            bc.validate()
            if not getattr(bc, "valid", 1) or getattr(bc, "validated", None) != code_text:
                raise ValueError(
                    f"Mã linh kiện '{raw_code}' không thể mã hóa nguyên vẹn bằng Code 39. "
                    f"Mã sau khi lọc: '{getattr(bc, 'validated', '')}' != '{code_text}'"
                )
            bc.drawOn(pdf_canvas, bc_item["x"], height - bc_item["y"])

    font = layout_config["font"]
    # Tên font trong layout_config (Helvetica ở các máy đã cài) được in bằng Arial nhúng, cùng độ rộng chữ.
    font_name = SLIP_FONT_BOLD if str(font["name"]).endswith("Bold") else SLIP_FONT
    pdf_canvas.setFont(font_name, font["size"])
    values = record.as_field_map()

    options = layout_config.get("options", {})
    hide_total_qty = options.get("hide_total_qty_on_slip", True)
    hide_package_qty = options.get("hide_package_qty_box", True)

    for item in layout_config["text_positions"]:
        item_id = item.get("id", "")

        # 1. Option: Hide total quantity and slash in Delivery QTY
        if item_id == "qty_right_2" and hide_total_qty:
            continue
        if item_id == "qty_right_1":
            if hide_total_qty:
                target_x = 705 if item["x"] == 670 else item["x"]
                pdf_canvas.drawCentredString(target_x, height - item["y"], str(record.carton_qty))
                continue
            else:
                left_x = 670 if item["x"] == 705 else item["x"]
                pdf_canvas.drawString(left_x, height - item["y"], str(record.carton_qty))
                pdf_canvas.drawCentredString(710, height - item["y"], "/")
                continue

        # 2. Option: Hide box in PACKAGE QTY
        if item_id == "box_right_1" and hide_package_qty:
            continue

        # 3. CAV No. cell rendering (auto-wrap & auto-fit inside CAV No. box)
        if item.get("field") == "cav_no" or item_id == "cav_right_1":
            cav_val = values.get("cav_no", "")
            _draw_cav_text_in_box(
                pdf_canvas,
                cav_val,
                float(item["x"]),
                float(item["y"]),
                height,
                font_name,
                float(font["size"]),
            )
            continue

        text = values.get(item["field"], "")
        field_name = item.get("field", "")
        is_bold = item.get("bold")
        if is_bold is None:
            is_bold = field_name in ("item_code", "item_name")

        if is_bold:
            bold_font = SLIP_FONT_BOLD
            target_size = float(font["size"]) + (1.0 if field_name in ("item_code", "item_name") else 0.0)
            max_w: float | None = None
            if field_name == "item_name":
                if str(item_id).startswith("item_name_right") or float(item["x"]) >= EDI_TEMPLATE_CROP.x0:
                    max_w = max(40.0, 832.0 - float(item["x"]))
                elif float(item["x"]) < EDI_TEMPLATE_CROP.x0:
                    max_w = max(40.0, EDI_TEMPLATE_CROP.x0 - 8.0 - float(item["x"]))
            elif field_name == "item_code" and str(item_id).startswith("item_code_right"):
                max_w = max(40.0, 666.0 - float(item["x"]))

            if max_w is not None:
                for candidate_sz in (target_size, 10.5, 10.0, 9.5, 9.0, 8.5, 8.0, 7.5, 7.0):
                    if candidate_sz <= target_size and pdf_canvas.stringWidth(text, bold_font, candidate_sz) <= max_w:
                        target_size = candidate_sz
                        break
                    target_size = candidate_sz
                pdf_canvas.setFont(bold_font, target_size)
                actual_w = pdf_canvas.stringWidth(text, bold_font, target_size)
                if actual_w > max_w and actual_w > 0:
                    x_scale = max_w / actual_w
                    pdf_canvas.saveState()
                    pdf_canvas.translate(float(item["x"]), height - float(item["y"]))
                    pdf_canvas.scale(x_scale, 1.0)
                    pdf_canvas.drawString(0, 0, text)
                    pdf_canvas.restoreState()
                else:
                    pdf_canvas.drawString(item["x"], height - item["y"], text)
            else:
                pdf_canvas.setFont(bold_font, target_size)
                pdf_canvas.drawString(item["x"], height - item["y"], text)
            pdf_canvas.setFont(font_name, font["size"])
        else:
            pdf_canvas.drawString(item["x"], height - item["y"], text)
    pdf_canvas.showPage()


def _merge_overlay_with_template_pages(overlay_pdf_stream: BytesIO, template_pdf_path: str | Path) -> bytes:
    overlay_pdf = PdfReader(overlay_pdf_stream)
    template_pdf = PdfReader(str(template_pdf_path))
    output_pdf = PdfWriter()
    for overlay_page in overlay_pdf.pages:
        template_page = template_pdf.pages[0]
        template_page_copy = PageObject.create_blank_page(
            width=template_page.mediabox.width,
            height=template_page.mediabox.height,
        )
        template_page_copy.merge_page(template_page)
        template_page_copy.merge_page(overlay_page)
        output_pdf.add_page(template_page_copy)

    output_buffer = BytesIO()
    output_pdf.write(output_buffer)
    return output_buffer.getvalue()


def _compose_edi_labels_on_a4(
    merged_label_pdf_bytes: bytes,
    paper_size: str = "A4",
    layout_config: dict[str, Any] | None = None,
) -> bytes:
    """Crop one EDI label per record and place labels on A4 (2x3=6) or Letter (2x2=4) at 100% scale."""
    layout = get_paper_layout(paper_size, layout_config=layout_config)
    source = fitz.open(stream=merged_label_pdf_bytes, filetype="pdf")
    output = fitz.open()
    try:
        for first_label_index in range(0, source.page_count, layout.per_page):
            output_page = output.new_page(width=layout.page_width, height=layout.page_height)
            labels_on_page = min(layout.per_page, source.page_count - first_label_index)
            for position in range(labels_on_page):
                column = position % layout.columns
                row = position // layout.columns
                x0 = layout.left_margin + column * (layout.label_width + layout.column_gap)
                y0 = layout.top_margin + row * (layout.label_height + layout.row_gap)
                destination = fitz.Rect(x0, y0, x0 + layout.label_width, y0 + layout.label_height)
                output_page.show_pdf_page(
                    destination,
                    source,
                    first_label_index + position,
                    clip=EDI_TEMPLATE_CROP,
                    keep_proportion=True,
                    overlay=True,
                )
            if layout.draw_cut_guides:
                _draw_cut_guides(output_page, layout)
        return output.tobytes(garbage=4, deflate=True)
    finally:
        output.close()
        source.close()


_compose_edi_labels_on_page = _compose_edi_labels_on_a4


def calculate_a4_page_count(
    record_count: int,
    paper_size: str = "A4",
    layout_config: dict[str, Any] | None = None,
) -> int:
    """Calculate the number of pages required for record_count slips (A4: 6/page, Letter: 4/page)."""
    if record_count <= 0:
        return 0
    layout = get_paper_layout(paper_size, layout_config=layout_config)
    return (record_count + layout.per_page - 1) // layout.per_page


calculate_page_count = calculate_a4_page_count


def merge_overlay_with_template_bytes(
    overlay_pdf_stream: BytesIO,
    template_pdf_path: str | Path,
    paper_size: str = "A4",
    layout_config: dict[str, Any] | None = None,
) -> bytes:
    merged_labels = _merge_overlay_with_template_pages(overlay_pdf_stream, template_pdf_path)
    return _compose_edi_labels_on_a4(merged_labels, paper_size=paper_size, layout_config=layout_config)

# Đã thay thế merge_overlay_with_template bằng logic chia lô (batching) trong generate_pdf_from_records.


def generate_preview_image(
    record: SlipRecord,
    template_pdf_path: str | Path,
    layout_config: dict[str, Any],
    *,
    zoom: float = 1.35,
    clip: fitz.Rect | None = EDI_TEMPLATE_CROP,
) -> Image.Image:
    """Render a preview of the printed EDI label for one record.

    By default only the actual EDI label region (EDI_TEMPLATE_CROP — the exact
    rectangle that gets cropped and tiled per-A4/Letter by the print pipeline) is
    rendered, so the preview shows readable label content instead of a tiny
    label floating on a full A4 page. Pass ``clip=None`` to render the full page.
    """
    overlay_buffer = create_overlay_pdf([record.with_payload()], layout_config)
    area = tuple(clip) if clip is not None else None
    background = _template_background(str(template_pdf_path), _file_version(template_pdf_path), zoom, area)
    overlay = fitz.open(stream=overlay_buffer.getvalue(), filetype="pdf")
    try:
        layer = overlay[0].get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=True)
        text = Image.frombytes("RGBa", (layer.width, layer.height), layer.samples).convert("RGBA")
    finally:
        overlay.close()
    image = background.copy()
    image.paste(text, (0, 0), text)
    return image


def _file_version(path: str | Path) -> tuple[int, int]:
    stat = Path(path).stat()
    return stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=4)
def _template_background(
    template_path: str, _version: tuple[int, int], zoom: float, clip: tuple[float, float, float, float] | None
) -> Image.Image:
    """Rasterized template page; identical for every record, so previews draw only their own text.

    Screen preview only. Printed PDFs always go through _merge_overlay_with_template_pages().
    """
    return render_pdf_first_page(Path(template_path).read_bytes(), zoom=zoom, clip=fitz.Rect(clip) if clip else None)


def generate_sheet_preview_image(
    records: list[SlipRecord],
    template_pdf_path: str | Path,
    layout_config: dict[str, Any],
    *,
    paper_size: str = "A4",
    zoom: float = 0.85,
    page_index: int = 0,
) -> Image.Image:
    """Render a full A4/Letter imposed sheet preview with margins and dashed cut guides."""
    if not records:
        raise ValueError("Cần ít nhất 1 tem để xem trước cả tờ giấy.")
    layout = get_paper_layout(paper_size, layout_config=layout_config)
    start = max(0, int(page_index)) * layout.per_page
    if start >= len(records):
        start = 0
    slice_records = [rec.with_payload() for rec in records[start : start + layout.per_page]]
    overlay_buffer = create_overlay_pdf(slice_records, layout_config)
    # Đặt mẫu và lớp chữ thẳng lên tờ giấy: cùng vị trí với _compose_edi_labels_on_a4() nhưng bỏ bước
    # ghép PDF chậm. Chỉ dùng để xem trên màn hình, không dùng để in.
    template = fitz.open(str(template_pdf_path))
    overlay = fitz.open(stream=overlay_buffer.getvalue(), filetype="pdf")
    sheet = fitz.open()
    try:
        page = sheet.new_page(width=layout.page_width, height=layout.page_height)
        for position in range(overlay.page_count):
            destination = _label_rect(layout, position)
            page.show_pdf_page(destination, template, 0, clip=EDI_TEMPLATE_CROP)
            page.show_pdf_page(destination, overlay, position, clip=EDI_TEMPLATE_CROP)
        if layout.draw_cut_guides:
            _draw_cut_guides(page, layout)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    finally:
        sheet.close()
        overlay.close()
        template.close()


def _label_rect(layout: PaperLayout, position: int) -> fitz.Rect:
    x0 = layout.left_margin + (position % layout.columns) * (layout.label_width + layout.column_gap)
    y0 = layout.top_margin + (position // layout.columns) * (layout.label_height + layout.row_gap)
    return fitz.Rect(x0, y0, x0 + layout.label_width, y0 + layout.label_height)


def render_pdf_first_page(pdf_bytes: bytes, *, zoom: float = 1.35, clip: fitz.Rect | None = None) -> Image.Image:
    document = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        page = document.load_page(0)
        matrix = fitz.Matrix(zoom, zoom)
        if clip is not None:
            pixmap = page.get_pixmap(matrix=matrix, clip=fitz.Rect(clip), alpha=False)
        else:
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
        return Image.frombytes("RGB", [pixmap.width, pixmap.height], pixmap.samples)
    finally:
        document.close()


def generate_pdf_from_records(
    records: list[SlipRecord],
    template_pdf_path: str | Path,
    output_pdf_path: str | Path,
    *,
    layout_config: dict[str, Any] | None = None,
    progress_callback: ProgressCallback | None = None,
    registry: PORegistry | None = None,
    paper_size: str = "A4",
) -> list[SlipRecord]:
    current_layout = layout_config or get_default_layout_config()
    barcode_positions = current_layout.get("barcode_positions", {})
    for index, record in enumerate(records, start=1):
        for bc_item in barcode_positions.values():
            field_name = bc_item.get("field", "item_code")
            raw_code = getattr(record, field_name, "") if hasattr(record, field_name) else ""
            if not raw_code:
                values_map = record.as_field_map()
                raw_code = values_map.get(field_name, "")
            try:
                validate_code39_text(str(raw_code or ""))
            except ValueError as exc:
                raise ValueError(f"Dòng {index}: {exc}") from exc

    normalized_records = validate_records(records, registry=registry)
    total_records = len(normalized_records)

    if progress_callback:
        progress_callback(0, total_records, f"Đã nạp {total_records} dòng để in")

    output_path = Path(output_pdf_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Gom tất cả label PDF lại (chưa dàn trang A4)
    # Gom tất cả label PDF lại (chưa dàn trang)
    all_labels_pdf = fitz.open()

    font_characters = _extra_font_characters(normalized_records)

    # Bước 1 & 2: Sinh Overlay và Merge theo lô để tiết kiệm RAM (đặc biệt là tránh PyPDF2 ngốn RAM)
    for i in range(0, total_records, BATCH_SIZE):
        batch = normalized_records[i:i + BATCH_SIZE]
        overlay_buffer = create_overlay_pdf(batch, current_layout, font_characters=font_characters)
        merged_labels_bytes = _merge_overlay_with_template_pages(overlay_buffer, template_pdf_path)
        
        batch_doc = fitz.open(stream=merged_labels_bytes, filetype="pdf")
        all_labels_pdf.insert_pdf(batch_doc)
        batch_doc.close()
        
        if progress_callback:
            progress_callback(min(i + len(batch), total_records), total_records, f"Đã ghép {min(i + len(batch), total_records)}/{total_records} tem")

    # Bước 3: Dàn trang theo khổ giấy chỉ định (A4: 6 tem/trang, Letter: 4 tem/trang)
    layout = get_paper_layout(paper_size, layout_config=current_layout)
    output_pdf = fitz.open()
    try:
        if progress_callback:
            progress_callback(total_records, total_records, f"Đang dàn trang {layout.name} ({layout.per_page} tem/trang)...")

        for first_label_index in range(0, all_labels_pdf.page_count, layout.per_page):
            output_page = output_pdf.new_page(width=layout.page_width, height=layout.page_height)
            labels_on_page = min(layout.per_page, all_labels_pdf.page_count - first_label_index)
            for position in range(labels_on_page):
                column = position % layout.columns
                row = position // layout.columns
                x0 = layout.left_margin + column * (layout.label_width + layout.column_gap)
                y0 = layout.top_margin + row * (layout.label_height + layout.row_gap)
                destination = fitz.Rect(x0, y0, x0 + layout.label_width, y0 + layout.label_height)
                output_page.show_pdf_page(
                    destination,
                    all_labels_pdf,
                    first_label_index + position,
                    clip=EDI_TEMPLATE_CROP,
                    keep_proportion=True,
                    overlay=True,
                )
            if layout.draw_cut_guides:
                _draw_cut_guides(output_page, layout)

        if progress_callback:
            progress_callback(total_records, total_records, f"Đang lưu file PDF ({output_pdf.page_count} trang {layout.name})...")

        output_pdf.save(str(output_path), garbage=4, deflate=True)
    finally:
        output_pdf.close()
        all_labels_pdf.close()

    return normalized_records


def generate_pdf_from_excel(
    excel_file: str | Path,
    template_pdf_path: str | Path,
    output_pdf_path: str | Path,
    *,
    layout_config: dict[str, Any] | None = None,
    progress_callback: ProgressCallback | None = None,
    paper_size: str = "A4",
) -> list[SlipRecord]:
    records = read_records(excel_file)
    if not records:
        raise ValueError(f"Không tìm thấy dòng dữ liệu hợp lệ. Kỳ vọng dữ liệu từ dòng {START_ROW}, cột A:J.")
    return generate_pdf_from_records(
        records,
        template_pdf_path,
        output_pdf_path,
        layout_config=layout_config,
        progress_callback=progress_callback,
        paper_size=paper_size,
    )
