"""Fonts must travel inside the PDF: non-embedded Helvetica printed as boxed '?' on some PCs."""

import re
from pathlib import Path

import fitz
import pytest

from core import slip_printer_engine as engine

TEMPLATE = Path(__file__).resolve().parents[1] / "template.pdf"


def _record(index: int, item_name: str = "CASE CONTAINER YMC E"):
    return engine.create_record(
        row_number=index,
        item_code="30C22J1090",
        item_name=item_name,
        carton_qty="24",
        total_qty="1440",
        po="1126122811",
        po_detail="00010",
        po_sub="+001",
        box=f"{index:03d}/060",
        rev="01",
        lot="",
        cav_no="1, 2",
    )


def _generate(tmp_path, records) -> fitz.Document:
    out = tmp_path / "out.pdf"
    engine.generate_pdf_from_records(records, TEMPLATE, out)
    return fitz.open(out)


def _font_objects(doc: fitz.Document) -> list[str]:
    objects = [doc.xref_object(x, compressed=True) for x in range(1, doc.xref_length())]
    return [o for o in objects if re.search(r"/Type/Font\b(?!Descriptor)", o)]


def test_every_font_in_output_is_embedded(tmp_path):
    doc = _generate(tmp_path, [_record(i) for i in range(1, 8)])
    fonts = _font_objects(doc)
    assert fonts
    for font in fonts:
        assert "/FontDescriptor" in font, f"Font not embedded: {font}"
        assert "Helvetica" not in font
    text = doc[0].get_text()
    for expected in ("30C22J1090", "1126122811 00010 +001", "CASE CONTAINER YMC E", "24", "1, 2"):
        assert expected in text


def test_batches_share_one_font_program_per_face(tmp_path, monkeypatch):
    """Same-named subsets with different glyphs would let a printer cache the wrong one."""
    monkeypatch.setattr(engine, "BATCH_SIZE", 2)
    names = ["ỐNG DẪN", "NẮP ĐẬY", "KHAY GIẤY", "TRỤC LĂN", "BÁNH RĂNG", "VỎ HỘP"]
    doc = _generate(tmp_path, [_record(i, n) for i, n in enumerate(names, start=1)])
    programs: dict[str, set[bytes]] = {}
    for page in doc:
        for xref, _ext, _type, name, *_ in page.get_fonts(full=True):
            programs.setdefault(name, set()).add(doc.extract_font(xref)[3])
    assert programs
    assert all(len(variants) == 1 for variants in programs.values())
    text = doc[0].get_text()
    for name in names:
        assert name in text


def test_missing_system_font_stops_instead_of_printing_unembedded(tmp_path, monkeypatch):
    monkeypatch.setenv("WINDIR", str(tmp_path))
    monkeypatch.setattr(engine.pdfmetrics, "getRegisteredFontNames", lambda: [])
    with pytest.raises(RuntimeError, match="arial.ttf"):
        engine.create_overlay_pdf([_record(1)], engine.get_default_layout_config())


def test_template_has_no_hidden_text_or_fonts():
    page = fitz.open(TEMPLATE)[0]
    assert page.get_text().strip() == ""
    assert page.get_fonts() == []
