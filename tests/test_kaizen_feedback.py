from __future__ import annotations

import email
import json
from pathlib import Path

import pytest
from PIL import Image

from core.kaizen_feedback import (
    DEFAULT_FEEDBACK_RECIPIENT,
    KANBAN_STATUS_CLARIFY,
    KANBAN_STATUS_DONE,
    KANBAN_STATUS_NEW,
    KaizenFeedbackStore,
    PC0575FeedbackDispatcher,
    analyze_proposal_clarity,
    build_clarification_email_thread,
    open_outlook_draft_or_eml,
)
from core.runtime_paths import RuntimePaths


def _make_paths(tmp_path: Path, name: str = "pc") -> RuntimePaths:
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


def _sample_png(path: Path) -> Path:
    img = Image.new("RGB", (120, 80), color=(40, 120, 220))
    img.save(path)
    return path


def test_clarity_analyzer_detects_vague_vs_detailed_proposals() -> None:
    vague = analyze_proposal_clarity(
        title="Lỗi in",
        current_situation="bị lỗi khi in",
        proposed_improvement="sửa giúp",
        category="Lỗi phần mềm",
        attachments_count=0,
    )
    assert vague["is_clear"] is False
    assert vague["score"] < 65
    assert len(vague["clarification_questions"]) >= 2

    detailed = analyze_proposal_clarity(
        title="Giãn khoảng cắt giữa 2 hàng tem A4",
        current_situation="Khi in khổ A4 6 tem trên máy in line CTLK và cắt bằng dao bàn, khe giữa hàng 1 và hàng 2 chỉ có 2.3 mm nên hay bị cắt lẹm vào viền chữ.",
        proposed_improvement="Thu gọn khoảng trống dưới chân tem và tăng khe giữa 2 hàng tem lên 8.5 mm, giữ nguyên kích thước mã QR để dễ quét.",
        category="Bố cục tem / Máy in",
        attachments_count=1,
    )
    assert detailed["is_clear"] is True
    assert detailed["score"] >= 80


def test_submit_kaizen_ticket_with_images_and_pc0575_dispatch(tmp_path: Path) -> None:
    queue_dir = tmp_path / "lan_feedback_queue"
    mailbox_dir = tmp_path / "pc0575_mailbox"
    img_file = _sample_png(tmp_path / "capture_issue.png")

    store_op = KaizenFeedbackStore(_make_paths(tmp_path, "op"), queue_dir=queue_dir, mailbox_dir=mailbox_dir)

    with pytest.raises(ValueError, match="Email"):
        store_op.submit_kaizen_ticket(
            title="Test",
            current_situation="Mô tả đủ dài trên màn hình in A4",
            proposed_improvement="Tăng khe cắt",
            sender_email="not-an-email",
        )

    # Submit an unclear ticket from operator PC1098
    ticket = store_op.submit_kaizen_ticket(
        title="Lỗi mất chữ khi in",
        current_situation="bị lỗi in tem",
        proposed_improvement="xem lại giúp",
        sender_email="hoang.qh@dtvn.kyocera.com",
        department="CTLK",
        category="Bố cục tem / Máy in",
        sender_username="hoang.qh",
        sender_display_name="Quản Hữu Hoàng",
        sender_machine="PC1098",
        image_paths=[img_file],
    )
    assert ticket["to_email"] == DEFAULT_FEEDBACK_RECIPIENT
    assert ticket["kanban_status"] == KANBAN_STATUS_CLARIFY
    assert len(ticket["attachments"]) == 1

    # Non-PC0575 station must NOT dispatch to PC0575 mailbox
    disp_other = PC0575FeedbackDispatcher(store_op, mailbox_dir=mailbox_dir)
    assert disp_other.dispatch_pending(machine_name="PC1097") == []

    # PC0575 pulls from LAN queue -> writes RealQueue ticket, kaizen-signals JSON, and nudge markdown
    store_575 = KaizenFeedbackStore(_make_paths(tmp_path, "pc0575"), queue_dir=queue_dir, mailbox_dir=mailbox_dir)
    disp_575 = PC0575FeedbackDispatcher(store_575, mailbox_dir=mailbox_dir)
    dispatched = disp_575.dispatch_pending(machine_name="PC0575")
    assert len(dispatched) == 1
    tid = dispatched[0]["ticket_id"]

    signal_file = mailbox_dir / "kaizen-signals" / f"{tid}.json"
    ticket_md = mailbox_dir / f"PMIN-{tid}.md"
    nudges = list((mailbox_dir / "nudges").glob(f"*-kaizen-can-xac-nhan-{tid}.md"))
    assert signal_file.is_file()
    assert ticket_md.is_file()
    assert Path(dispatched[0]["pc0575_nudge_path"]).is_file()
    assert len(nudges) == 1
    assert "May dich: PC0575" in ticket_md.read_text(encoding="utf-8")
    assert "Re: [PM-InTem]" in nudges[0].read_text(encoding="utf-8")

    # Idempotent second pass does not duplicate
    assert disp_575.dispatch_pending(machine_name="PC0575") == []

    # Move status cleanly
    updated = store_575.update_ticket_status(tid, KANBAN_STATUS_DONE, admin_notes="Đã fix ở v0.1.19")
    assert updated["kanban_status"] == KANBAN_STATUS_DONE


def test_build_clarification_email_thread_and_eml_attachments(tmp_path: Path) -> None:
    queue_dir = tmp_path / "q"
    mailbox_dir = tmp_path / "m"
    img_file = _sample_png(tmp_path / "slip_photo.png")
    store = KaizenFeedbackStore(_make_paths(tmp_path, "u1"), queue_dir=queue_dir, mailbox_dir=mailbox_dir)

    ticket = store.submit_kaizen_ticket(
        title="Bổ sung lọc theo mã hàng",
        current_situation="Hiện trạng danh sách tem quá dài.",
        proposed_improvement="Thêm ô lọc.",
        sender_email="operator@dtvn.kyocera.com",
        sender_display_name="Nguyễn An",
        sender_machine="PC1102",
        image_paths=[img_file],
    )
    assert ticket["kanban_status"] in (KANBAN_STATUS_NEW, KANBAN_STATUS_CLARIFY)

    spec = build_clarification_email_thread(
        ticket,
        extra_questions=["Anh muốn lọc theo Mã hàng hay theo PO?"],
        mode="clarify",
    )
    tid = ticket["ticket_id"]
    assert spec["to"] == "operator@dtvn.kyocera.com"
    assert spec["cc"] == DEFAULT_FEEDBACK_RECIPIENT
    assert spec["subject"].startswith(f"Re: [PM-InTem][{tid}]")
    assert "-----Original Message-----" in spec["body"]
    assert "Anh muốn lọc theo Mã hàng hay theo PO?" in spec["body"]

    result = open_outlook_draft_or_eml(
        spec,
        drafts_dir=tmp_path / "drafts",
        ticket_id=tid,
        attachments=store.resolve_attachment_paths(ticket),
        open_ui=False,
    )
    eml_path = Path(result["path"])
    assert eml_path.is_file()
    parsed = email.message_from_bytes(eml_path.read_bytes())
    assert parsed["To"] == "operator@dtvn.kyocera.com"
    assert parsed["X-Kaizen-Ticket-ID"] == tid
    attachment_names = [part.get_filename() for part in parsed.walk() if part.get_filename()]
    assert any("slip_photo.png" in name for name in attachment_names)
