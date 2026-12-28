from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from core.access_control import (
    DEPT_CTLK,
    DEPT_KTCT,
    ROLE_OPERATOR,
    ROLE_SEMI_ADMIN_CTLK,
    ROLE_SUPER_ADMIN,
    ROLE_VIEWER,
    STATUS_APPROVED,
    STATUS_DISABLED,
    STATUS_PENDING,
    AdminPinError,
    LocalPinVault,
    UserAccessRegistry,
)
from core.po_registry import DuplicateComboError, PORegistry
from core.runtime_paths import RuntimePaths


def _make_runtime_paths(tmp_path: Path, name: str = "pc1") -> RuntimePaths:
    data_dir = tmp_path / name / "data"
    out_dir = tmp_path / name / "output"
    bundle_dir = tmp_path / "bundle"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    return RuntimePaths(
        bundle_dir=bundle_dir,
        installation_dir=bundle_dir,
        data_dir=data_dir,
        output_dir=out_dir,
        template_path=Path(__file__).resolve().parents[1] / "template.pdf",
        layout_path=data_dir / "layout_config.json",
        registry_path=tmp_path / "lan" / "po_registry.db",
        is_offline_fallback=False,
    )


def test_admin_bootstrap_and_second_user_isolation(tmp_path: Path) -> None:
    lan_dir = tmp_path / "lan_admin"
    paths_575 = _make_runtime_paths(tmp_path, "pc0575")
    reg_575 = UserAccessRegistry(paths_575, lan_registry_dir=lan_dir)

    d_vinh = reg_575.check_startup_access(username="vinh.bd", machine_name="PC0575")
    assert d_vinh.allowed is True
    assert d_vinh.profile is not None
    assert d_vinh.profile["role"] == ROLE_SUPER_ADMIN
    assert d_vinh.profile["department"] == DEPT_KTCT
    assert d_vinh.profile["permissions"]["allow_manual_entry"] is True

    # Another unregistered account logging into PC0575 must NOT become Super Admin
    d_guest = reg_575.check_startup_access(username="guest.worker", machine_name="PC0575")
    assert d_guest.allowed is False
    assert d_guest.code == "UNREGISTERED_PENDING"

    # PC1097 bootstraps as Semi Admin CTLK
    paths_1097 = _make_runtime_paths(tmp_path, "pc1097")
    reg_1097 = UserAccessRegistry(paths_1097, lan_registry_dir=lan_dir)
    d_hoang = reg_1097.check_startup_access(username="hoang.qh", machine_name="KDTVN-PC1097")
    assert d_hoang.allowed is True
    assert d_hoang.profile is not None
    assert d_hoang.profile["role"] == ROLE_SEMI_ADMIN_CTLK
    assert d_hoang.profile["department"] == DEPT_CTLK


def test_super_admin_vs_semi_admin_scope_isolation(tmp_path: Path) -> None:
    lan_dir = tmp_path / "lan_admin"
    reg_575 = UserAccessRegistry(_make_runtime_paths(tmp_path, "pc0575"), lan_registry_dir=lan_dir)
    reg_1097 = UserAccessRegistry(_make_runtime_paths(tmp_path, "pc1097"), lan_registry_dir=lan_dir)

    super_admin = reg_575.check_startup_access(username="vinh.bd", machine_name="PC0575").profile
    semi_admin = reg_1097.check_startup_access(username="hoang.qh", machine_name="PC1097").profile

    # Super Admin creates both KTCT and CTLK operators
    reg_575.upsert_user(
        super_admin,
        windows_username="ktct.user1",
        vn_name="Nguyễn Văn A",
        email="a@dtvn.kyocera.com",
        department=DEPT_KTCT,
        assigned_pc="PC0580",
        role=ROLE_OPERATOR,
        status=STATUS_APPROVED,
    )
    reg_575.upsert_user(
        super_admin,
        windows_username="ctlk.user1",
        vn_name="Trần Thị B",
        email="b@dtvn.kyocera.com",
        department=DEPT_CTLK,
        assigned_pc="PC1101",
        role=ROLE_OPERATOR,
        status=STATUS_PENDING,
    )

    # Super Admin sees everyone
    visible_super = {u["windows_username"] for u in reg_575.list_users_for_actor(super_admin)}
    assert {"vinh.bd", "hoang.qh", "ktct.user1", "ctlk.user1"} <= visible_super

    # Semi Admin CTLK (PC1097) only sees CTLK, NOT KTCT or Super Admin
    visible_semi = {u["windows_username"] for u in reg_1097.list_users_for_actor(semi_admin)}
    assert "ctlk.user1" in visible_semi
    assert "ktct.user1" not in visible_semi
    assert "vinh.bd" not in visible_semi

    # Semi Admin CAN approve CTLK user
    approved_ctlk = reg_1097.set_user_status(semi_admin, "ctlk.user1", STATUS_APPROVED)
    assert approved_ctlk["status"] == STATUS_APPROVED

    # Semi Admin CANNOT touch KTCT user, Super Admin, or escalate anyone to Super Admin
    with pytest.raises(PermissionError):
        reg_1097.set_user_status(semi_admin, "ktct.user1", STATUS_DISABLED)
    with pytest.raises(PermissionError):
        reg_1097.set_user_status(semi_admin, "vinh.bd", STATUS_DISABLED)
    with pytest.raises(PermissionError):
        reg_1097.upsert_user(
            semi_admin,
            windows_username="rogue.admin",
            department=DEPT_KTCT,
            role=ROLE_OPERATOR,
        )
    with pytest.raises(PermissionError):
        reg_1097.upsert_user(
            semi_admin,
            windows_username="hoang.qh",
            department=DEPT_CTLK,
            role=ROLE_SUPER_ADMIN,
        )
    with pytest.raises(PermissionError):
        reg_1097.delete_user(semi_admin, "vinh.bd")


def test_startup_gate_and_wrong_pc_and_viewer_print_block(tmp_path: Path) -> None:
    lan_dir = tmp_path / "lan_admin"
    reg = UserAccessRegistry(_make_runtime_paths(tmp_path, "line01"), lan_registry_dir=lan_dir)
    super_admin = reg.check_startup_access(username="vinh.bd", machine_name="PC0575").profile

    reg.upsert_user(
        super_admin,
        windows_username="op.line1",
        department=DEPT_CTLK,
        assigned_pc="PC1100",
        role=ROLE_OPERATOR,
        status=STATUS_APPROVED,
    )
    # Wrong PC blocked
    d_wrong = reg.check_startup_access(username="op.line1", machine_name="PC9999")
    assert d_wrong.allowed is False
    assert d_wrong.code == "WRONG_MACHINE"

    # Correct PC allowed (supports domain/prefix format)
    d_ok = reg.check_startup_access(username="op.line1", machine_name="KDTVN-PC1100")
    assert d_ok.allowed is True
    assert reg.check_print_permission(d_ok.profile, machine_name="KDTVN-PC1100").allowed is True

    # Disabled user blocked
    reg.set_user_status(super_admin, "op.line1", STATUS_DISABLED)
    d_dis = reg.check_startup_access(username="op.line1", machine_name="PC1100")
    assert d_dis.allowed is False
    assert d_dis.code == "ACCOUNT_DISABLED"

    # Viewer allowed to open UI but blocked from printing
    reg.upsert_user(
        super_admin,
        windows_username="qa.viewer",
        department=DEPT_CTLK,
        assigned_pc="*",
        role=ROLE_VIEWER,
        status=STATUS_APPROVED,
    )
    d_view = reg.check_startup_access(username="qa.viewer", machine_name="PC1200")
    assert d_view.allowed is True
    p_view = reg.check_print_permission(d_view.profile, machine_name="PC1200")
    assert p_view.allowed is False
    assert p_view.code == "PRINT_DENIED"


def test_5000pj_vs_pc0575_manual_entry_rules(tmp_path: Path) -> None:
    lan_dir = tmp_path / "lan_admin"
    reg = UserAccessRegistry(_make_runtime_paths(tmp_path, "pc0575"), lan_registry_dir=lan_dir)
    super_admin = reg.check_startup_access(username="vinh.bd", machine_name="PC0575").profile

    op = reg.upsert_user(
        super_admin,
        windows_username="ctlk.op",
        department=DEPT_CTLK,
        assigned_pc="PC1098",
        role=ROLE_OPERATOR,
        status=STATUS_APPROVED,
        permissions={"can_print": True, "allow_manual_entry": False},
    )

    # CTLK operator WITH 5000PJ data -> works via 5000pj_auto
    d_auto = reg.check_manual_entry_permission(op, has_5000pj_access=True, missing_from_5000pj=False)
    assert d_auto.allowed is True
    assert d_auto.mode == "5000pj_auto"

    # CTLK operator WITHOUT 5000PJ or part missing -> BLOCKED when allow_manual_entry=False
    d_blk_off = reg.check_manual_entry_permission(op, has_5000pj_access=False, missing_from_5000pj=True)
    assert d_blk_off.allowed is False
    assert d_blk_off.code == "MANUAL_BLOCKED_NO_5000PJ"

    d_blk_miss = reg.check_manual_entry_permission(op, has_5000pj_access=True, missing_from_5000pj=True)
    assert d_blk_miss.allowed is False
    assert d_blk_miss.code == "MANUAL_BLOCKED_MISSING_PART"

    # PC0575 Super Admin WITHOUT 5000PJ -> ALLOWED to type manually normally!
    d_575 = reg.check_manual_entry_permission(super_admin, has_5000pj_access=False, missing_from_5000pj=True)
    assert d_575.allowed is True
    assert d_575.mode == "manual_allowed"

    # Operator explicitly granted allow_manual_entry=True -> ALSO allowed without 5000PJ
    op_manual = reg.upsert_user(
        super_admin,
        windows_username="ctlk.op",
        department=DEPT_CTLK,
        assigned_pc="PC1098",
        role=ROLE_OPERATOR,
        status=STATUS_APPROVED,
        permissions={"can_print": True, "allow_manual_entry": True},
    )
    d_granted = reg.check_manual_entry_permission(op_manual, has_5000pj_access=False, missing_from_5000pj=True)
    assert d_granted.allowed is True
    assert d_granted.mode == "manual_allowed"


def test_local_pin_vault_pbkdf2_lockout_and_reset(tmp_path: Path) -> None:
    vault = LocalPinVault(tmp_path / "admin_pin.json")
    assert vault.is_configured() is False
    assert vault.verify_pin("0000")[0] is False  # No default PIN

    with pytest.raises(AdminPinError):
        vault.set_pin("12")  # Too short

    vault.set_pin("258099", updated_by="vinh.bd")
    raw_json = (tmp_path / "admin_pin.json").read_text(encoding="utf-8")
    assert "258099" not in raw_json  # Never plaintext PIN
    assert json.loads(raw_json)["algorithm"] == "pbkdf2_hmac_sha256"

    assert vault.verify_pin("258099")[0] is True
    for _ in range(3):
        ok, _ = vault.verify_pin("999999")
        assert ok is False
    ok_after_lock, lock_msg = vault.verify_pin("258099")
    assert ok_after_lock is False
    assert "3 lần" in lock_msg or "thử lại" in lock_msg


def test_lan_tombstone_prevents_resurrecting_deleted_user(tmp_path: Path) -> None:
    lan_dir = tmp_path / "lan_admin"
    reg1 = UserAccessRegistry(_make_runtime_paths(tmp_path, "pc0575"), lan_registry_dir=lan_dir)
    reg2 = UserAccessRegistry(_make_runtime_paths(tmp_path, "pc1097"), lan_registry_dir=lan_dir)

    admin = reg1.check_startup_access(username="vinh.bd", machine_name="PC0575").profile
    reg1.upsert_user(admin, windows_username="temp.op", department=DEPT_CTLK, status=STATUS_APPROVED)
    # PC1097 caches temp.op locally
    assert any(u["windows_username"] == "temp.op" for u in reg2.list_users_for_actor(admin))

    # PC0575 deletes temp.op -> tombstone pushed to LAN
    reg1.delete_user(admin, "temp.op")
    # Stale PC1097 reloads -> must NOT resurrect temp.op
    assert all(u["windows_username"] != "temp.op" for u in reg2.list_users_for_actor(admin))


def test_po_registry_register_combos_prevents_lan_duplicate_keys(tmp_path: Path) -> None:
    db_path = tmp_path / "po_registry.db"
    reg_a = PORegistry(db_path)
    reg_b = PORegistry(db_path)
    try:
        po = reg_a.generate_po()
        reg_a.register_combos([(po, "01", "01", "001")])
        with pytest.raises(DuplicateComboError):
            reg_b.register_combos([(po, "01", "01", "001")])
    finally:
        reg_a.close()
        reg_b.close()


def test_app_controller_enforces_5000pj_vs_pc0575_manual_entry(tmp_path: Path, tk_root, monkeypatch) -> None:
    from ui.app_controller import AppController
    from ui.app_state import AppState

    lan_admin = tmp_path / "lan_admin"
    missing_5000pj = tmp_path / "empty_5000pj"
    missing_5000pj.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("INPHIEUHIENVAT_ACCESS_REGISTRY_DIR", str(lan_admin))
    monkeypatch.setenv("INPHIEUHIENVAT_INSPECTION_DATA_DIR", str(missing_5000pj))
    monkeypatch.setenv("INPHIEUHIENVAT_ENFORCE_ACCESS", "1")
    monkeypatch.setenv("INPHIEUHIENVAT_SIMULATED_USER", "vinh.bd")
    monkeypatch.setenv("INPHIEUHIENVAT_SIMULATED_MACHINE", "PC0575")

    warnings: list[tuple] = []
    monkeypatch.setattr("ui.app_controller.messagebox.showwarning", lambda *a, **kw: warnings.append(a))
    monkeypatch.setattr("ui.app_controller.messagebox.showerror", lambda *a, **kw: warnings.append(a))

    paths_575 = _make_runtime_paths(tmp_path, "pc0575_ui")
    state_575 = AppState(tk_root, paths=paths_575)
    ctrl_575 = AppController(state_575)
    ctrl_575.on_item_code_input_changed()  # Ensure empty cleanly
    state_575.item_code_var.set("2E20270016")
    state_575.item_name_var.set("MANUAL BY PC0575")
    state_575.carton_qty_var.set("50")
    state_575.box_var.set("1")
    state_575.rev_var.set("01")
    state_575.po_var.set("1126111799")
    state_575.po_detail_var.set("01")
    state_575.po_sub_var.set("01")
    state_575.cav_var.set("1")
    ctrl_575.add_record()
    assert len(state_575.records) == 1  # PC0575 Super Admin allowed manually even with no 5000PJ!

    # Now switch to CTLK operator WITHOUT allow_manual_entry -> MUST be blocked from add_record & save_part_master!
    super_prof = state_575.access_registry.resolve_user(username="vinh.bd", machine_name="PC0575")
    state_575.access_registry.upsert_user(
        super_prof,
        windows_username="ctlk.restricted",
        department=DEPT_CTLK,
        assigned_pc="PC1099",
        role=ROLE_OPERATOR,
        status=STATUS_APPROVED,
        permissions={"can_print": True, "allow_manual_entry": False},
    )
    monkeypatch.setenv("INPHIEUHIENVAT_SIMULATED_USER", "ctlk.restricted")
    monkeypatch.setenv("INPHIEUHIENVAT_SIMULATED_MACHINE", "PC1099")

    paths_op = _make_runtime_paths(tmp_path, "pc1099_ui")
    state_op = AppState(tk_root, paths=paths_op)
    ctrl_op = AppController(state_op)
    state_op.item_code_var.set("2E20270016")
    state_op.item_name_var.set("UNAUTHORIZED MANUAL")
    state_op.carton_qty_var.set("50")
    state_op.box_var.set("1")
    state_op.rev_var.set("01")
    state_op.po_var.set("1126111798")
    state_op.po_detail_var.set("01")
    state_op.po_sub_var.set("01")
    state_op.cav_var.set("1")
    ctrl_op.add_record()
    assert len(state_op.records) == 0  # Blocked cleanly!
    assert len(warnings) >= 1
