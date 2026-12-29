"""Tab dựng khi mở, thanh chia chỉ dàn lại khi thả, ảnh xem trước nhẹ nhưng giống bản in."""

import json
import time
from pathlib import Path

import fitz
import pytest
from PIL import Image, ImageChops

from core import slip_printer_engine as engine

TEMPLATE = Path(__file__).resolve().parents[1] / "template.pdf"
LAZY_TABS = ("layout_tab", "history_tab", "qr_tab", "part_master_tab", "feedback_tab")


@pytest.fixture
def app(monkeypatch):
    import ui.app_controller as ac
    import ui.main_window as mw

    monkeypatch.setattr(ac.AppController, "check_for_update", lambda self, automatic=False: None)
    monkeypatch.setattr(mw.SlipPrinterApp, "_dispatch_pc0575_feedback_background", lambda self: None)
    window = mw.SlipPrinterApp()
    window.update()
    yield window
    window.destroy()


def _pump(app, condition, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        app.update()
        time.sleep(0.01)
    assert condition()


def test_tabs_are_built_on_first_visit_and_keep_order_and_titles(app):
    titles = [app.notebook.tab(i, "text") for i in range(app.notebook.index("end"))]
    assert len(titles) == 6
    assert all(app.built_tab(name) is None for name in LAZY_TABS)
    for index, name in enumerate(LAZY_TABS, start=1):
        app.notebook.select(index)
        _pump(app, lambda n=name: app.built_tab(n) is not None)
        panel = app.built_tab(name)
        app.update()
        assert app.notebook.index(app.notebook.select()) == index
        assert app.notebook.index(panel) == index
        assert getattr(app, name) is panel
    assert [app.notebook.tab(i, "text") for i in range(app.notebook.index("end"))] == titles


def test_direct_access_builds_tab_without_switching_to_it(app):
    panel = app.qr_tab
    assert panel.scan_panel is not None
    assert app.notebook.index(panel) == 3
    assert app.notebook.index(app.notebook.select()) == 0


def test_layout_tab_opened_late_reflects_current_state(app):
    app.controller.on_paper_size_changed("A4")
    assert app.built_tab("layout_tab") is None
    app.app_state.paper_size_var.set("Letter")
    assert app.layout_tab._active_page_paper == "Letter"
    assert app.layout_tab.layout_tree.get_children()


def test_splitter_moves_panes_only_on_release(app):
    splitter = app.splitter
    _pump(app, lambda: splitter.sashpos(0) == app.sidebar_width)
    start, y = splitter.sashpos(0), splitter.winfo_height() // 2
    x = next(i for i in range(start - 6, start + 12) if str(splitter.tk.call(splitter._w, "identify", "sash", i, y)) != "")
    splitter.event_generate("<ButtonPress-1>", x=x, y=y)
    for step in (20, 50, 90):
        splitter.event_generate("<B1-Motion>", x=x + step, y=y)
        app.update()
        assert splitter.sashpos(0) == start
    splitter.event_generate("<ButtonRelease-1>", x=x + 90, y=y)
    app.update()
    assert abs(splitter.sashpos(0) - (start + 90)) <= 2
    assert splitter._guide is None


def test_sidebar_keeps_its_width_when_layout_timer_fires_before_window_is_shown(app):
    app.withdraw()
    app.update()
    app.splitter.sashpos(0, 100)
    app._apply_splitter_width()
    assert app.splitter.sashpos(0) == 100
    app.deiconify()
    _pump(app, lambda: app.splitter.sashpos(0) == app.sidebar_width)


# ------------------------------------------------------------------ ảnh xem trước


def _record(index=1, cav="1, 2"):
    return engine.create_record(
        row_number=index, item_code=f"30C22J{1000 + index}", item_name="CASE CONTAINER YMC E", carton_qty="24",
        total_qty="1440", po="1126122811", po_detail="00010", po_sub="+001", box=f"{index:03d}/060", rev="01",
        lot="", cav_no=cav,
    )


def _printed_label(record, layout, zoom):
    overlay = engine.create_overlay_pdf([record.with_payload()], layout)
    merged = engine._merge_overlay_with_template_pages(overlay, TEMPLATE)
    return engine.render_pdf_first_page(merged, zoom=zoom, clip=engine.EDI_TEMPLATE_CROP)


def _assert_same_picture(a: Image.Image, b: Image.Image):
    assert a.size == b.size
    diff = ImageChops.difference(a, b).convert("L")
    # Chỉ cho phép lệch khử răng cưa rất nhỏ
    assert diff.getextrema()[1] <= 24, diff.getextrema()


def test_single_preview_matches_print_pipeline():
    # Mức phóng app đang dùng. Ở vài mức khác, MuPDF có thể làm tròn vị trí ảnh QR lệch 1 điểm ảnh.
    zoom = 1.45
    layout = engine.get_default_layout_config()
    record = _record()
    preview = engine.generate_preview_image(record, TEMPLATE, layout, zoom=zoom)
    _assert_same_picture(preview, _printed_label(record, layout, zoom))


@pytest.mark.parametrize("paper_size", ["A4", "Letter"])
def test_sheet_preview_matches_print_pipeline(paper_size):
    layout = engine.get_default_layout_config()
    records = [_record(i) for i in range(1, 6)]
    per_page = engine.get_paper_layout(paper_size, layout_config=layout).per_page
    preview = engine.generate_sheet_preview_image(records, TEMPLATE, layout, paper_size=paper_size, zoom=0.95)
    overlay = engine.create_overlay_pdf([r.with_payload() for r in records[:per_page]], layout)
    printed = engine.render_pdf_first_page(
        engine.merge_overlay_with_template_bytes(overlay, TEMPLATE, paper_size=paper_size, layout_config=layout),
        zoom=0.95,
    )
    _assert_same_picture(preview, printed)


def test_version_from_release_json_is_visible_in_title_and_sidebar(app, monkeypatch):
    version = json.loads((TEMPLATE.parent / "release.json").read_text(encoding="utf-8-sig"))["version"]
    assert app.title() == f"In Phiếu Hiện Vật — Phiên bản {version}"
    assert app.sidebar.version_label.cget("text") == f"Phiên bản {version}"
    assert app.sidebar.version_label.winfo_ismapped()

    monkeypatch.setattr(app.controller, "_app_version_str", lambda: "unknown")
    assert app.controller.version_label() == "Không rõ phiên bản"


def test_preview_notices_replaced_template(tmp_path):
    template = tmp_path / "t.pdf"
    template.write_bytes(TEMPLATE.read_bytes())
    layout = engine.get_default_layout_config()
    before = engine.generate_preview_image(_record(), template, layout)
    blank = fitz.open()
    blank.new_page(width=841.89, height=595.28)
    template.write_bytes(blank.tobytes())
    after = engine.generate_preview_image(_record(), template, layout)
    assert ImageChops.difference(before, after).getbbox() is not None


def test_preview_does_not_use_slow_pdf_merge(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("preview must not merge PDFs")

    monkeypatch.setattr(engine, "_merge_overlay_with_template_pages", fail)
    layout = engine.get_default_layout_config()
    engine.generate_preview_image(_record(), TEMPLATE, layout)
    engine.generate_sheet_preview_image([_record()], TEMPLATE, layout)
