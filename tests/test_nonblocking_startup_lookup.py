"""Khởi động và tra cứu 5000PJ không được chặn luồng giao diện, nhưng vẫn fail-closed."""

import queue
import sqlite3
import threading
import time

import pytest

import ui.app_controller as ac
from core.po_registry import PORegistry, RegistryIntegrityError
from core.slip_printer_engine import create_record


# ---------------------------------------------------------------- PO registry


def _network_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(PORegistry, "is_network", property(lambda self: True))
    return PORegistry(tmp_path / "po.db")


def test_network_registry_does_not_scan_database_on_open(tmp_path, monkeypatch):
    statements = []
    real_connect = sqlite3.connect

    def tracing_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", tracing_connect)
    registry = _network_registry(tmp_path, monkeypatch)
    assert not any("quick_check" in s for s in statements)
    assert registry.check_integrity() is True
    assert any("quick_check" in s for s in statements)
    registry.close()


def test_local_registry_still_checked_on_open(tmp_path):
    bad = tmp_path / "po.db"
    bad.write_bytes(b"not a database" * 200)
    registry = PORegistry(bad)
    assert registry.generate_po()
    assert list(tmp_path.glob("po_corrupted_*"))
    registry.close()


def test_corruption_found_in_background_blocks_all_writes(tmp_path, monkeypatch):
    registry = _network_registry(tmp_path, monkeypatch)
    monkeypatch.setattr(registry, "_run_quick_check", lambda conn: "row 5 missing from index")
    assert registry.check_integrity() is False
    for write in (
        registry.generate_po,
        lambda: registry.register_combo("1", "2", "3", "4"),
        lambda: registry.register_combos([("1", "2", "3", "4")]),
    ):
        with pytest.raises(RegistryIntegrityError):
            write()
    assert registry.count_registered() == 0
    registry.close()


def test_write_interrupts_running_integrity_check(tmp_path, monkeypatch):
    registry = _network_registry(tmp_path, monkeypatch)
    started = threading.Event()

    def slow_check(conn):
        started.set()
        return conn.execute(
            "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<400000000) SELECT count(*) FROM n"
        ).fetchone()[0]

    monkeypatch.setattr(registry, "_run_quick_check", slow_check)
    outcome = []
    worker = threading.Thread(target=lambda: outcome.append(registry.check_integrity()))
    worker.start()
    assert started.wait(5)
    time.sleep(0.1)
    registry.register_combo("1", "2", "3", "4")
    worker.join(5)
    assert outcome == [None]  # chưa kết luận, không phải lỗi
    assert registry.is_registered("1", "2", "3", "4")
    registry.close()


def test_history_snapshot_uses_its_own_connection(tmp_path, monkeypatch):
    registry = _network_registry(tmp_path, monkeypatch)
    registry.register_combo("1126122801", "00010", "+001", "001/001")
    stats, rows = registry.read_history_snapshot("")
    assert stats["total_count"] == 1
    assert rows[0]["po"] == "1126122801"
    registry.close()


def test_history_scan_yields_to_write_then_retries(tmp_path, monkeypatch):
    registry = _network_registry(tmp_path, monkeypatch)
    started = threading.Event()
    calls = []
    real_statistics = PORegistry._statistics_from

    def slow_first_time(conn):
        calls.append(1)
        if len(calls) == 1:
            started.set()
            conn.execute(
                "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<400000000) SELECT count(*) FROM n"
            ).fetchone()
        return real_statistics(conn)

    monkeypatch.setattr(registry, "_statistics_from", slow_first_time)
    outcome = []
    worker = threading.Thread(target=lambda: outcome.append(registry.read_history_snapshot("")))
    worker.start()
    assert started.wait(5)
    time.sleep(0.1)
    registry.register_combo("1", "2", "3", "4")
    worker.join(15)
    assert outcome and outcome[0][0]["total_count"] == 1
    registry.close()


# ------------------------------------------------------------- 5000PJ lookup


class _View:
    supports_background_lookup = True

    def __init__(self):
        self.logs = []
        self.records = None

    def append_log(self, message):
        self.logs.append(message)

    def refresh_preview_image(self):
        pass

    def set_records(self, records, select_index=None, source=None):
        self.records = records

    def auto_commit_form(self):
        return False


CSV_TEXT_NAMES = {"30C22J1090": "NEW PART", "30C22J2000": "OTHER PART"}


@pytest.fixture
def controller(tk_root, monkeypatch):
    from ui.app_state import AppState

    state = AppState(tk_root)
    ctl = ac.AppController(state)
    ctl.set_view(_View())
    gate = threading.Event()
    ctl.gate = gate
    ctl.fetch_threads = []

    def fake_fetch(code, rev, root):
        ctl.fetch_threads.append(threading.current_thread())
        if threading.current_thread() is not threading.main_thread():
            assert gate.wait(5)
        data = ac.InspectionCSVData(
            item_code=code,
            item_name=CSV_TEXT_NAMES.get(code, "X"),
            max_cav_n=16,
            rev="02",
            version="01",
            material="ABS",
            cav_booleans=(True, True),
            file_path=ac.Path(f"{code}_02_01.csv"),
            valid_cavs=[1, 2],
            pcs_per_box=24,
        )
        return ac.InspectionLookup(data.file_path, data, "", True)

    monkeypatch.setattr(ctl, "_fetch_inspection", fake_fetch)
    monkeypatch.setattr(ac, "_is_remote_root", lambda root: True)
    yield ctl
    gate.set()
    state.po_registry.close()
    state.part_master.close()


def _deliver(ctl, timeout=5):
    kind, payload = ctl.app_state.event_queue.get(timeout=timeout)
    assert kind == "inspection_ready"
    ctl.on_inspection_ready(payload)


def _assert_only_background(ctl):
    assert ctl.fetch_threads
    assert all(t is not threading.main_thread() for t in ctl.fetch_threads)


def test_item_lookup_returns_immediately_and_applies_later(controller):
    st = controller.app_state
    st.item_code_var.set("30C22J1090")
    controller.request_item_lookup(force_reload=True)
    assert st.item_name_var.get() == ""
    controller.gate.set()
    _deliver(controller)
    assert st.item_name_var.get() == "NEW PART"
    assert st.rev_var.get() == "02"
    _assert_only_background(controller)


def test_add_while_lookup_pending_never_mixes_old_part_data(controller):
    st = controller.app_state
    for var, value in (
        (st.item_code_var, "30C22J1090"), (st.item_name_var, "OLD PART"),
        (st.rev_var, "09"), (st.carton_qty_var, "5"), (st.box_var, "001/001"),
    ):
        var.set(value)
    controller.request_item_lookup(force_reload=True)
    controller.add_record()
    assert st.records == []
    controller.gate.set()
    _deliver(controller)
    assert [(r.item_name, r.rev, r.carton_qty) for r in st.records] == [("NEW PART", "02", "24")]


def test_stale_result_is_dropped_with_its_deferred_add(controller):
    st = controller.app_state
    st.item_code_var.set("30C22J1090")
    controller.request_item_lookup(force_reload=True)
    controller.add_record()
    st.item_code_var.set("30C22J2000")
    controller.gate.set()
    _deliver(controller)
    assert st.item_name_var.get() == ""
    assert st.records == []


def test_newer_lookup_supersedes_older_one(controller):
    st = controller.app_state
    st.item_code_var.set("30C22J1090")
    controller.request_item_lookup(force_reload=True)
    st.item_code_var.set("30C22J2000")
    controller.request_item_lookup(force_reload=True)
    controller.gate.set()
    _deliver(controller)
    _deliver(controller)
    assert st.item_name_var.get() == "OTHER PART"


def test_failed_lookup_releases_the_form(controller, monkeypatch):
    def boom(code, rev, root):
        raise OSError("network down")

    monkeypatch.setattr(controller, "_fetch_inspection", boom)
    controller.app_state.item_code_var.set("30C22J1090")
    controller.request_item_lookup(force_reload=True)
    _deliver(controller)
    assert not controller._lookup_jobs


def test_selecting_row_does_not_block_and_keeps_record_values(controller):
    st = controller.app_state
    record = create_record(
        row_number=1, item_code="30C22J1090", item_name="N", carton_qty="24", total_qty="24", po="1126122801",
        po_detail="00010", po_sub="+001", box="001/001", rev="02", lot="", cav_no="1",
    )
    st.records = [record]
    st.selected_record_index = 0
    st.item_code_var.set(record.item_code)
    st.cav_var.set(record.cav_no)  # DataTabPanel nạp dòng vào biểu mẫu trước
    controller.request_cav_state_for_record(record)
    assert st.cav_var.get() == "1"
    controller.gate.set()
    _deliver(controller)
    assert st.valid_cavs == [1, 2]
    assert st.cav_var.get() == "1"
    assert st.cav_source == "csv"
    _assert_only_background(controller)


def test_excel_import_looks_up_in_background(controller, monkeypatch):
    records = [
        create_record(
            row_number=i, item_code=code, item_name="N", carton_qty="24", total_qty="24", po=f"112612280{i}",
            po_detail="00010", po_sub="+001", box="001/001", rev="02", lot="", cav_no="",
        )
        for i, code in enumerate(("30C22J1090", "30C22J2000", "30C22J1090"), start=1)
    ]
    monkeypatch.setattr(ac, "read_records", lambda path: records)
    controller.app_state.excel_var.set("x.xlsx")
    controller.import_from_excel()
    assert controller.app_state.records == []
    controller.import_from_excel()  # bấm lần hai khi đang chạy: bỏ qua
    controller.gate.set()
    _deliver(controller)
    assert [r.cav_no for r in controller.app_state.records] == ["1, 2"] * 3
    assert len(controller.fetch_threads) == 2
    _assert_only_background(controller)
    with pytest.raises(queue.Empty):
        controller.app_state.event_queue.get_nowait()


def test_real_window_starts_without_history_scan_and_loads_it_in_background(monkeypatch):
    """Ghép thật: cửa sổ chính, hàng đợi sự kiện, tab Lịch sử và tra cứu mã hàng."""
    import ui.main_window as mw

    monkeypatch.setattr(ac.AppController, "check_for_update", lambda self, automatic=False: None)
    monkeypatch.setattr(mw.SlipPrinterApp, "_dispatch_pc0575_feedback_background", lambda self: None)
    monkeypatch.setattr(PORegistry, "is_network", property(lambda self: True))
    monkeypatch.setattr(ac, "_is_remote_root", lambda root: True)
    snapshot_threads = []
    real_snapshot = PORegistry.read_history_snapshot

    def spy(self, *args, **kwargs):
        snapshot_threads.append(threading.current_thread())
        return real_snapshot(self, *args, **kwargs)

    monkeypatch.setattr(PORegistry, "read_history_snapshot", spy)
    app = mw.SlipPrinterApp()

    def pump_until(condition):
        end = time.monotonic() + 20
        while time.monotonic() < end and not condition():
            app.update()
            time.sleep(0.01)
        assert condition()

    try:
        app.update()
        assert snapshot_threads == []
        app.app_state.po_registry.register_combo("1126122801", "00010", "+001", "001/001")
        app.notebook.select(app.history_tab)
        pump_until(lambda: len(app.history_tab.history_tree.get_children()) == 1)
        assert snapshot_threads and all(t is not threading.main_thread() for t in snapshot_threads)

        fetch_threads = []

        def fake_fetch(code, rev, root):
            fetch_threads.append(threading.current_thread())
            data = ac.InspectionCSVData(
                item_code=code, item_name="NEW PART", max_cav_n=16, rev="02", version="01", material="ABS",
                cav_booleans=(True,), valid_cavs=[1], pcs_per_box=24, file_path=ac.Path("x_02_01.csv"),
            )
            return ac.InspectionLookup(data.file_path, data, "", True)

        monkeypatch.setattr(app.controller, "_fetch_inspection", fake_fetch)
        app.notebook.select(0)
        app.app_state.item_code_var.set("30C22J1090")
        app.data_tab._on_item_code_return(None)
        pump_until(lambda: app.app_state.item_name_var.get() == "NEW PART")
        assert fetch_threads and all(t is not threading.main_thread() for t in fetch_threads)
    finally:
        app.destroy()
