"""Kaizen improvement submission, clarity analysis, PC0575 ticket dispatch, and email threads."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from core.access_control import admin_role_for_machine, ROLE_SUPER_ADMIN
from core.runtime_paths import RuntimePaths, SHARED_REGISTRY_DIR

DEFAULT_FEEDBACK_RECIPIENT = "vinh.bd@dtvn.kyocera.com"
DEFAULT_FEEDBACK_QUEUE_DIR = Path(SHARED_REGISTRY_DIR).parent / "feedback_queue"
DEFAULT_PC0575_MAILBOX_DIR = Path(r"D:\Sandbox\aios-dieu-phoi\hop-thu\lan-desktop-pc0575")
DEFAULT_QUEUE_BRIDGE_SCRIPT = Path(r"D:\Sandbox\aios-dieu-phoi\sidecar\queue-ingest-bridge.js")

ENV_FEEDBACK_QUEUE_DIR = "INPHIEUHIENVAT_FEEDBACK_QUEUE_DIR"
ENV_PC0575_MAILBOX_DIR = "INPHIEUHIENVAT_PC0575_MAILBOX_DIR"

ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_ATTACHMENTS = 6

KANBAN_STATUS_NEW = "moi"
KANBAN_STATUS_CLARIFY = "can-lam-ro"
KANBAN_STATUS_IN_PROGRESS = "dang-xu-ly"
KANBAN_STATUS_DONE = "hoan-thanh"

KANBAN_STATUS_LABELS: dict[str, str] = {
    KANBAN_STATUS_NEW: "Mới tiếp nhận",
    KANBAN_STATUS_CLARIFY: "Chờ làm rõ",
    KANBAN_STATUS_IN_PROGRESS: "Đang xử lý",
    KANBAN_STATUS_DONE: "Hoàn thành",
}

KAIZEN_CATEGORIES = [
    "Bố cục tem / Máy in",
    "Dữ liệu 5000PJ / KHSX",
    "Lỗi phần mềm",
    "Đề xuất tính năng mới",
    "Khác",
]

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def validate_email_address(email: str | None, *, field_label: str = "Email") -> str:
    cleaned = str(email or "").strip()
    if not cleaned:
        raise ValueError(f"{field_label} không được để trống.")
    if not _EMAIL_RE.fullmatch(cleaned):
        raise ValueError(f"{field_label} không đúng định dạng (ví dụ: ten@dtvn.kyocera.com).")
    return cleaned


def resolve_feedback_queue_dir(custom_dir: str | Path | None = None) -> Path:
    if custom_dir is not None:
        return Path(custom_dir)
    env_dir = os.environ.get(ENV_FEEDBACK_QUEUE_DIR, "").strip()
    if env_dir:
        return Path(env_dir)
    return DEFAULT_FEEDBACK_QUEUE_DIR


def resolve_pc0575_mailbox_dir(custom_dir: str | Path | None = None) -> Path:
    if custom_dir is not None:
        return Path(custom_dir)
    env_dir = os.environ.get(ENV_PC0575_MAILBOX_DIR, "").strip()
    if env_dir:
        return Path(env_dir)
    return DEFAULT_PC0575_MAILBOX_DIR


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: Any) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


@dataclass
class KaizenTicket:
    ticket_id: str
    created_at: str
    updated_at: str
    department: str
    category: str
    title: str
    sender_username: str
    sender_display_name: str
    sender_email: str
    sender_machine: str
    to_email: str
    current_situation: str
    proposed_improvement: str
    attachments: list[dict[str, Any]] = field(default_factory=list)
    kanban_status: str = KANBAN_STATUS_NEW
    clarity_report: dict[str, Any] = field(default_factory=dict)
    dispatched_to_pc0575: bool = False
    dispatched_at: str = ""
    pc0575_signal_path: str = ""
    pc0575_ticket_path: str = ""
    pc0575_nudge_path: str = ""
    thread_messages: list[dict[str, Any]] = field(default_factory=list)
    admin_notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_CONTEXT_HINTS = (
    "tab",
    "màn hình",
    "bước",
    "nút",
    "mã hàng",
    "tem",
    "a4",
    "letter",
    "pdf",
    "excel",
    "qr",
    "barcode",
    "mã vạch",
    "5000pj",
    "csv",
    "po",
    "máy in",
    "cắt",
    "lệch",
    "lẹm",
    "lỗi",
    "treo",
    "không mở",
    "update",
    "cập nhật",
    "cav",
    "lot",
    "rev",
    "quyền",
)

_VAGUE_PHRASES = (
    "bị lỗi",
    "lỗi rồi",
    "không được",
    "sửa giúp",
    "xem lại",
    "khó dùng",
    "chậm",
    "hỏng",
    "không chạy",
)


def _meaningful_words(text: str) -> list[str]:
    tokens = re.findall(r"[0-9A-Za-zÀ-ỹ]+", str(text or "").casefold())
    return [tok for tok in tokens if len(tok) >= 2 and len(set(tok)) > 1 or tok.isdigit()]


def analyze_proposal_clarity(
    *,
    title: str,
    current_situation: str,
    proposed_improvement: str,
    category: str = "",
    attachments_count: int = 0,
) -> dict[str, Any]:
    """Evaluate whether a Kaizen proposal has enough detail or needs clarification from PC0575."""
    clean_title = str(title or "").strip()
    clean_cur = str(current_situation or "").strip()
    clean_prop = str(proposed_improvement or "").strip()

    cur_words = _meaningful_words(clean_cur)
    prop_words = _meaningful_words(clean_prop)
    combined_lower = f"{clean_title} {clean_cur} {clean_prop}".casefold()

    missing_points: list[str] = []
    questions: list[str] = []
    score = 0

    # 1. Current situation richness
    if len(clean_cur) >= 40 and len(cur_words) >= 8:
        score += 35
    elif len(clean_cur) >= 25 and len(cur_words) >= 5:
        score += 20
        missing_points.append("Hiện trạng còn ngắn")
        questions.append(
            "Hiện trạng đang xảy ra tại bước/màn hình nào trong phần mềm và biểu hiện cụ thể khi thao tác là gì?"
        )
    else:
        missing_points.append("Thiếu mô tả chi tiết hiện trạng")
        questions.append(
            "Anh/chị vui lòng mô tả rõ hơn từng bước thao tác đang làm, hiện tượng thực tế gặp phải (hoặc thông báo lỗi hiển thị)?"
        )

    # 2. Operational / domain context
    has_context = any(hint in combined_lower for hint in _CONTEXT_HINTS)
    only_vague = (
        len(cur_words) < 7
        and any(phrase in clean_cur.casefold() for phrase in _VAGUE_PHRASES)
    )
    if has_context and not only_vague:
        score += 25
    else:
        missing_points.append("Thiếu ngữ cảnh (mã hàng / khổ giấy / máy in / bước thao tác)")
        questions.append(
            "Vấn đề này phát sinh với mã hàng, khổ giấy (A4 6 tem / Letter), hay máy in / trạm PC cụ thể nào và tần suất gặp là bao nhiêu?"
        )

    # 3. Proposed improvement concreteness
    if len(clean_prop) >= 25 and len(prop_words) >= 6:
        score += 25
    elif len(clean_prop) >= 12 and len(prop_words) >= 3:
        score += 15
    else:
        missing_points.append("Chưa rõ kết quả hoặc cách cải tiến mong muốn")
        questions.append(
            "Sau khi cải tiến, anh/chị mong muốn phần mềm hoặc mẫu tem in ra thay đổi cụ thể như thế nào?"
        )

    # 4. Supporting image / screenshot evidence
    if attachments_count > 0:
        score += 15
    else:
        if any(k in f"{category} {combined_lower}".casefold() for k in ("lỗi", "lẹm", "lệch", "tem", "in", "màn hình")):
            questions.append(
                "Nếu có thể, anh/chị đính kèm thêm ảnh chụp màn hình phần mềm hoặc ảnh chụp tờ tem thực tế để KTCT đối chiếu nhanh hơn nhé."
            )

    is_clear = bool(
        score >= 65
        and len(clean_cur) >= 25
        and len(cur_words) >= 5
        and not only_vague
    )

    if is_clear:
        ai_summary = f"Mô tả đạt độ rõ ({score}/100). Đủ thông tin để tiếp nhận xử lý."
    else:
        ai_summary = (
            f"Mô tả cần làm rõ thêm ({score}/100): " + ", ".join(missing_points[:3])
            if missing_points
            else f"Mô tả còn ngắn/mơ hồ ({score}/100), cần hỏi lại người gửi."
        )

    # Deduplicate questions preserving order
    dedup_questions: list[str] = []
    for q in questions:
        if q not in dedup_questions:
            dedup_questions.append(q)

    return {
        "is_clear": is_clear,
        "score": min(100, score),
        "missing_points": missing_points,
        "clarification_questions": dedup_questions,
        "ai_summary": ai_summary,
    }


def _generate_ticket_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = uuid.uuid4().hex[:4].upper()
    return f"KAIZEN-{stamp}-{suffix}"


class KaizenFeedbackStore:
    """Manages local & LAN feedback tickets, image attachments, clarity flags, and thread emails."""

    def __init__(
        self,
        paths: RuntimePaths,
        *,
        queue_dir: str | Path | None = None,
        mailbox_dir: str | Path | None = None,
    ) -> None:
        self.paths = paths
        self.local_dir = paths.data_dir / "feedback"
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.queue_dir = resolve_feedback_queue_dir(queue_dir)
        self.mailbox_dir = resolve_pc0575_mailbox_dir(mailbox_dir)
        if os.environ.get("PYTEST_CURRENT_TEST"):
            if queue_dir is None and not os.environ.get(ENV_FEEDBACK_QUEUE_DIR, "").strip():
                self.queue_dir = paths.data_dir / "_pytest_isolated_feedback_queue"
            if mailbox_dir is None and not os.environ.get(ENV_PC0575_MAILBOX_DIR, "").strip():
                self.mailbox_dir = paths.data_dir / "_pytest_isolated_pc0575_mailbox"
        self._lock = threading.RLock()

    def _index_roots(self) -> list[Path]:
        roots = [self.local_dir]
        try:
            if self.queue_dir.exists() or os.environ.get(ENV_FEEDBACK_QUEUE_DIR):
                self.queue_dir.mkdir(parents=True, exist_ok=True)
                roots.insert(0, self.queue_dir)
        except OSError:
            pass
        return roots

    def save_ticket(self, ticket_dict: dict[str, Any]) -> None:
        with self._lock:
            ticket_id = str(ticket_dict["ticket_id"])
            ticket_dict["updated_at"] = _now_iso()
            # Always keep local copy
            local_ticket_dir = self.local_dir / ticket_id
            local_ticket_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write_json(local_ticket_dir / "ticket.json", ticket_dict)
            # Push to LAN queue
            try:
                self.queue_dir.mkdir(parents=True, exist_ok=True)
                lan_ticket_dir = self.queue_dir / ticket_id
                lan_ticket_dir.mkdir(parents=True, exist_ok=True)
                _atomic_write_json(lan_ticket_dir / "ticket.json", ticket_dict)
            except OSError:
                pass

    def load_all_tickets(self) -> list[dict[str, Any]]:
        with self._lock:
            merged: dict[str, dict[str, Any]] = {}
            for root in (self.local_dir, self.queue_dir):
                if not root.is_dir():
                    continue
                try:
                    children = list(root.iterdir())
                except OSError:
                    continue
                for child in children:
                    if not child.is_dir():
                        continue
                    tfile = child / "ticket.json"
                    if not tfile.is_file():
                        continue
                    try:
                        data = json.loads(tfile.read_text(encoding="utf-8-sig"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    tid = str(data.get("ticket_id") or "").strip()
                    if not tid:
                        continue
                    data["_storage_dir"] = str(child)
                    prev = merged.get(tid)
                    if prev is None or str(data.get("updated_at", "")) >= str(prev.get("updated_at", "")):
                        merged[tid] = data
            tickets = list(merged.values())
            tickets.sort(key=lambda item: str(item.get("created_at", "")), reverse=True)
            return tickets

    def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        for item in self.load_all_tickets():
            if item.get("ticket_id") == ticket_id:
                return item
        return None

    def resolve_attachment_paths(self, ticket_dict: dict[str, Any]) -> list[Path]:
        tid = str(ticket_dict.get("ticket_id", ""))
        roots = []
        if ticket_dict.get("_storage_dir"):
            roots.append(Path(str(ticket_dict["_storage_dir"])))
        roots.extend([self.queue_dir / tid, self.local_dir / tid])

        resolved: list[Path] = []
        for att in ticket_dict.get("attachments", []):
            rel = Path(str(att.get("rel_path", "")))
            for r in roots:
                candidate = r / rel
                if candidate.is_file():
                    resolved.append(candidate)
                    break
        return resolved

    def submit_kaizen_ticket(
        self,
        *,
        title: str,
        current_situation: str,
        proposed_improvement: str,
        sender_email: str,
        to_email: str = DEFAULT_FEEDBACK_RECIPIENT,
        department: str = "CTLK",
        category: str = "Bố cục tem / Máy in",
        sender_username: str = "",
        sender_display_name: str = "",
        sender_machine: str = "",
        image_paths: list[str | Path] | None = None,
    ) -> dict[str, Any]:
        clean_title = str(title or "").strip()
        if len(clean_title) < 4:
            raise ValueError("Vui lòng nhập Tiêu đề đề xuất (ít nhất 4 ký tự).")
        clean_cur = str(current_situation or "").strip()
        if len(clean_cur) < 8:
            raise ValueError("Vui lòng mô tả Hiện trạng rõ ràng hơn (ít nhất 8 ký tự).")
        clean_prop = str(proposed_improvement or "").strip()
        if len(clean_prop) < 4:
            raise ValueError("Vui lòng nhập Đề xuất cải tiến mong muốn.")

        valid_sender_email = validate_email_address(sender_email, field_label="Email của bạn")
        valid_to_email = validate_email_address(to_email or DEFAULT_FEEDBACK_RECIPIENT, field_label="Email người nhận")

        images = list(image_paths or [])
        if len(images) > MAX_ATTACHMENTS:
            raise ValueError(f"Chỉ được đính kèm tối đa {MAX_ATTACHMENTS} hình ảnh mỗi đề xuất.")

        validated_imgs: list[Path] = []
        for img in images:
            p = Path(img)
            if not p.is_file():
                raise ValueError(f"Không tìm thấy tệp ảnh đính kèm: {p.name}")
            if p.suffix.casefold() not in ALLOWED_IMAGE_SUFFIXES:
                raise ValueError(f"Định dạng ảnh không hỗ trợ ({p.suffix}): chỉ hỗ trợ PNG/JPG/BMP/WEBP.")
            size = p.stat().st_size
            if size <= 0 or size > MAX_ATTACHMENT_BYTES:
                raise ValueError(f"Ảnh '{p.name}' vượt quá giới hạn 10 MB.")
            validated_imgs.append(p)

        ticket_id = _generate_ticket_id()
        now = _now_iso()
        local_img_dir = self.local_dir / ticket_id / "images"
        local_img_dir.mkdir(parents=True, exist_ok=True)
        lan_img_dir: Path | None = None
        try:
            self.queue_dir.mkdir(parents=True, exist_ok=True)
            lan_img_dir = self.queue_dir / ticket_id / "images"
            lan_img_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            lan_img_dir = None

        attachments_meta: list[dict[str, Any]] = []
        for idx, src in enumerate(validated_imgs, start=1):
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", src.name)
            dest_name = f"{idx:02d}_{safe_name}"
            local_dest = local_img_dir / dest_name
            shutil.copy2(src, local_dest)
            digest = _sha256_file(local_dest)
            size = local_dest.stat().st_size
            if lan_img_dir is not None:
                try:
                    shutil.copy2(local_dest, lan_img_dir / dest_name)
                except OSError:
                    pass
            attachments_meta.append(
                {
                    "filename": src.name,
                    "rel_path": f"images/{dest_name}",
                    "sha256": digest,
                    "size": size,
                }
            )

        clarity = analyze_proposal_clarity(
            title=clean_title,
            current_situation=clean_cur,
            proposed_improvement=clean_prop,
            category=category,
            attachments_count=len(attachments_meta),
        )
        initial_status = KANBAN_STATUS_NEW if clarity["is_clear"] else KANBAN_STATUS_CLARIFY

        initial_subject = f"[PM-InTem][{ticket_id}] Đề xuất cải tiến ({department}): {clean_title}"
        initial_body = (
            f"Kính gửi Anh/Chị,\n\n"
            f"Em xin gửi ghi nhận / đề xuất cải tiến khi sử dụng phần mềm In Phiếu Hiện Vật:\n"
            f"- Mã vé: {ticket_id}\n"
            f"- Bộ phận: {department} | Hạng mục: {category}\n"
            f"- Người gửi: {sender_display_name or sender_username} ({valid_sender_email}) | Máy: {sender_machine}\n\n"
            f"1. HIỆN TRẠNG:\n{clean_cur}\n\n"
            f"2. ĐỀ XUẤT CẢI TIẾN:\n{clean_prop}\n\n"
            f"3. ẢNH ĐÍNH KÈM: {len(attachments_meta)} tệp\n"
        )

        ticket = KaizenTicket(
            ticket_id=ticket_id,
            created_at=now,
            updated_at=now,
            department=department,
            category=category,
            title=clean_title,
            sender_username=sender_username,
            sender_display_name=sender_display_name or sender_username,
            sender_email=valid_sender_email,
            sender_machine=sender_machine,
            to_email=valid_to_email,
            current_situation=clean_cur,
            proposed_improvement=clean_prop,
            attachments=attachments_meta,
            kanban_status=initial_status,
            clarity_report=clarity,
            thread_messages=[
                {
                    "timestamp": now,
                    "direction": "outbound_submit",
                    "from_email": valid_sender_email,
                    "to_email": valid_to_email,
                    "subject": initial_subject,
                    "body": initial_body,
                }
            ],
        )
        ticket_dict = ticket.to_dict()
        self.save_ticket(ticket_dict)
        return ticket_dict

    def update_ticket_status(
        self,
        ticket_id: str,
        new_status: str,
        *,
        admin_notes: str | None = None,
    ) -> dict[str, Any]:
        if new_status not in KANBAN_STATUS_LABELS:
            raise ValueError(f"Trạng thái vé không hợp lệ: {new_status}")
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            raise KeyError(f"Không tìm thấy vé đề xuất: {ticket_id}")
        ticket.pop("_storage_dir", None)
        ticket["kanban_status"] = new_status
        if admin_notes is not None:
            ticket["admin_notes"] = admin_notes.strip()
        self.save_ticket(ticket)
        return ticket

    def flag_ticket_for_clarification(
        self,
        ticket_id: str,
        extra_questions: list[str],
        *,
        ai_summary: str = "",
    ) -> dict[str, Any]:
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            raise KeyError(f"Không tìm thấy vé đề xuất: {ticket_id}")
        ticket.pop("_storage_dir", None)
        clarity = dict(ticket.get("clarity_report") or {})
        clarity["is_clear"] = False
        existing_q = list(clarity.get("clarification_questions") or [])
        for q in extra_questions:
            cleaned = str(q or "").strip()
            if cleaned and cleaned not in existing_q:
                existing_q.append(cleaned)
        clarity["clarification_questions"] = existing_q
        if ai_summary.strip():
            clarity["ai_summary"] = ai_summary.strip()
        ticket["clarity_report"] = clarity
        ticket["kanban_status"] = KANBAN_STATUS_CLARIFY
        self.save_ticket(ticket)
        return ticket


def build_clarification_email_thread(
    ticket: dict[str, Any],
    *,
    extra_questions: list[str] | None = None,
    mode: str = "clarify",
    sender_override: str = "",
) -> dict[str, Any]:
    """Build a threaded Subject/To/CC/Body draft linking back to the original proposal thread."""
    tid = str(ticket.get("ticket_id", "KAIZEN"))
    title = str(ticket.get("title", ""))
    sender_email = str(ticket.get("sender_email", ""))
    sender_name = str(ticket.get("sender_display_name") or ticket.get("sender_username") or "Anh/Chị")
    to_email = str(ticket.get("to_email") or DEFAULT_FEEDBACK_RECIPIENT)

    thread = list(ticket.get("thread_messages") or [])
    orig_msg = thread[0] if thread else {}
    orig_subject = str(orig_msg.get("subject") or f"[PM-InTem][{tid}] Đề xuất cải tiến ({ticket.get('department', '')}): {title}")

    if mode == "initial_submit":
        return {
            "to": to_email,
            "cc": "",
            "subject": orig_subject,
            "body": str(orig_msg.get("body") or ""),
        }

    # Mode = "clarify": Admin / PC0575 replies to sender keeping the thread subject
    clarity = ticket.get("clarity_report") or {}
    questions: list[str] = []
    for q in list(clarity.get("clarification_questions") or []) + list(extra_questions or []):
        clean_q = str(q or "").strip()
        if clean_q and clean_q not in questions:
            questions.append(clean_q)
    if not questions:
        questions.append("Anh/chị vui lòng mô tả chi tiết hơn các bước thực hiện và kết quả mong muốn để KTCT triển khai chính xác.")

    numbered_questions = "\n".join(f"  {i}. {q}" for i, q in enumerate(questions, start=1))
    re_subject = orig_subject if orig_subject.lower().startswith("re:") else f"Re: {orig_subject}"
    from_addr = sender_override or to_email
    cc_addr = to_email if sender_email.casefold() != to_email.casefold() else ""

    orig_sent = str(orig_msg.get("timestamp") or ticket.get("created_at", ""))
    orig_body = str(
        orig_msg.get("body")
        or (
            f"Hiện trạng:\n{ticket.get('current_situation', '')}\n\n"
            f"Đề xuất:\n{ticket.get('proposed_improvement', '')}"
        )
    )

    body = (
        f"Chào {sender_name},\n\n"
        f"Cảm ơn anh/chị đã gửi đề xuất cải tiến [{tid}] cho phần mềm In Phiếu Hiện Vật.\n"
        f"Để Kỹ thuật chế tạo (PC0575) hiểu chính xác vấn đề và xử lý đúng nhu cầu thực tế, "
        f"nhờ anh/chị phản hồi giúp thêm các thông tin sau:\n\n"
        f"{numbered_questions}\n\n"
        f"Anh/chị vui lòng bấm Reply All và giữ nguyên tiêu đề [{tid}] để hệ thống theo dõi xuyên suốt luồng trao đổi.\n\n"
        f"Trân trọng,\n"
        f"Kỹ thuật chế tạo (PC0575)\n\n"
        f"-----Original Message-----\n"
        f"From: {sender_name} <{sender_email}>\n"
        f"Sent: {orig_sent}\n"
        f"To: {to_email}\n"
        f"Subject: {orig_subject}\n"
        f"Ticket-ID: {tid}\n"
        f"Machine: {ticket.get('sender_machine', '')} | Department: {ticket.get('department', '')}\n\n"
        f"{orig_body}\n"
    )
    return {
        "from": from_addr,
        "to": sender_email,
        "cc": cc_addr,
        "subject": re_subject,
        "body": body,
    }


def save_eml_draft(
    email_spec: dict[str, Any],
    output_dir: Path,
    *,
    ticket_id: str,
    attachments: list[Path] | None = None,
) -> Path:
    """Write an RFC-2822 .eml draft containing subject, thread headers, body, and image attachments."""
    msg = EmailMessage()
    if email_spec.get("from"):
        msg["From"] = str(email_spec["from"])
    msg["To"] = str(email_spec.get("to", ""))
    if email_spec.get("cc"):
        msg["Cc"] = str(email_spec["cc"])
    msg["Subject"] = str(email_spec.get("subject", ""))
    msg["X-Unsent"] = "1"
    msg["X-Kaizen-Ticket-ID"] = ticket_id
    msg.set_content(str(email_spec.get("body", "")), charset="utf-8")

    for att_path in attachments or []:
        if not att_path.is_file():
            continue
        ctype, _ = mimetypes.guess_type(str(att_path))
        maintype, subtype = (ctype.split("/", 1) if ctype and "/" in ctype else ("application", "octet-stream"))
        msg.add_attachment(att_path.read_bytes(), maintype=maintype, subtype=subtype, filename=att_path.name)

    output_dir.mkdir(parents=True, exist_ok=True)
    eml_path = output_dir / f"{ticket_id}_{datetime.now().strftime('%H%M%S')}.eml"
    eml_path.write_bytes(msg.as_bytes())
    return eml_path


def open_outlook_draft_or_eml(
    email_spec: dict[str, Any],
    *,
    drafts_dir: Path,
    ticket_id: str,
    attachments: list[Path] | None = None,
    open_ui: bool = True,
) -> dict[str, str]:
    """Open an Outlook compose window via COM when available, or write/open a standard .eml file."""
    if open_ui and os.name == "nt" and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            import win32com.client  # type: ignore[import-untyped]

            outlook = win32com.client.Dispatch("Outlook.Application")
            mail = outlook.CreateItem(0)
            mail.To = str(email_spec.get("to", ""))
            if email_spec.get("cc"):
                mail.CC = str(email_spec["cc"])
            mail.Subject = str(email_spec.get("subject", ""))
            mail.Body = str(email_spec.get("body", ""))
            for att in attachments or []:
                if att.is_file():
                    mail.Attachments.Add(str(att.resolve()))
            mail.Display(False)
            return {"method": "outlook_com", "path": ""}
        except Exception:
            pass

    eml_path = save_eml_draft(email_spec, drafts_dir, ticket_id=ticket_id, attachments=attachments)
    if open_ui and os.name == "nt" and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            os.startfile(str(eml_path))  # noqa: S606
        except OSError:
            pass
    return {"method": "eml", "path": str(eml_path)}


class PC0575FeedbackDispatcher:
    """Dispatches Kaizen tickets into PC0575 aios-dieu-phoi mailbox and nudges unclear ones."""

    def __init__(
        self,
        store: KaizenFeedbackStore,
        *,
        mailbox_dir: str | Path | None = None,
        bridge_script: str | Path | None = None,
    ) -> None:
        self.store = store
        self.mailbox_dir = Path(mailbox_dir) if mailbox_dir is not None else store.mailbox_dir
        self.bridge_script = Path(bridge_script) if bridge_script is not None else DEFAULT_QUEUE_BRIDGE_SCRIPT

    @staticmethod
    def is_pc0575_station(machine_name: str | None = None) -> bool:
        return admin_role_for_machine(machine_name) == ROLE_SUPER_ADMIN

    def dispatch_pending(
        self,
        *,
        force: bool = False,
        machine_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """Pull new tickets on PC0575 and write RealQueue ticket + kaizen-signals + clarity nudge."""
        if not force and not self.is_pc0575_station(machine_name):
            return []

        signals_dir = self.mailbox_dir / "kaizen-signals"
        nudges_dir = self.mailbox_dir / "nudges"
        signals_dir.mkdir(parents=True, exist_ok=True)
        nudges_dir.mkdir(parents=True, exist_ok=True)

        dispatched: list[dict[str, Any]] = []
        for ticket in self.store.load_all_tickets():
            if ticket.get("dispatched_to_pc0575"):
                continue

            tid = str(ticket["ticket_id"])
            clarity = ticket.get("clarity_report") or {}
            is_clear = bool(clarity.get("is_clear", True))
            now = _now_iso()

            signal_json_path = signals_dir / f"{tid}.json"
            signal_payload = {
                "schema": 1,
                "source": "in-phieu-hien-vat",
                "ticket_id": tid,
                "created_at": ticket.get("created_at"),
                "dispatched_at": now,
                "department": ticket.get("department"),
                "category": ticket.get("category"),
                "title": ticket.get("title"),
                "sender_username": ticket.get("sender_username"),
                "sender_display_name": ticket.get("sender_display_name"),
                "sender_email": ticket.get("sender_email"),
                "sender_machine": ticket.get("sender_machine"),
                "to_email": ticket.get("to_email"),
                "current_situation": ticket.get("current_situation"),
                "proposed_improvement": ticket.get("proposed_improvement"),
                "kanban_status": ticket.get("kanban_status"),
                "clarity_report": clarity,
                "attachments": [str(p) for p in self.store.resolve_attachment_paths(ticket)],
            }
            _atomic_write_json(signal_json_path, signal_payload)

            realqueue_md_path = self.mailbox_dir / f"PMIN-{tid}.md"
            status_tag = "can-lam-ro" if not is_clear else "moi"
            realqueue_md = (
                f"# [PM-InTem] Đề xuất cải tiến: {ticket.get('title', '')}\n\n"
                f"- Ma ve: PMIN-{tid}\n"
                f"- Loai: kaizen-feedback\n"
                f"- Trang thai: {status_tag}\n"
                f"- Muc do: {'cao' if not is_clear else 'trung-binh'}\n"
                f"- May dich: PC0575\n"
                f"- Nguoi gui: {ticket.get('sender_display_name', '')} ({ticket.get('sender_email', '')})\n"
                f"- Bo phan: {ticket.get('department', '')} | Hạng mục: {ticket.get('category', '')}\n"
                f"- Mo ta:\n"
                f"  - Hien trang: {ticket.get('current_situation', '')}\n"
                f"  - De xuat: {ticket.get('proposed_improvement', '')}\n"
                f"  - Danh gia AI: {clarity.get('ai_summary', '')}\n"
                f"- Checklist:\n"
                f"  - [ ] Xem chi tiết và ảnh đính kèm trong Kanban Quản trị PC0575\n"
                f"  - [ ] {'Gửi thư làm rõ cho người đề xuất' if not is_clear else 'Phân tích phương án triển khai'}\n"
                f"- Lich su:\n"
                f"  - {now}: Tiếp nhận từ máy {ticket.get('sender_machine', '')} và phát vé sang PC0575.\n"
            )
            _atomic_write_text(realqueue_md_path, realqueue_md)

            nudge_path_str = ""
            if not is_clear:
                email_draft = build_clarification_email_thread(ticket, mode="clarify")
                ts_slug = datetime.now().strftime("%Y%m%d-%H%M%S")
                nudge_path = nudges_dir / f"{ts_slug}-kaizen-can-xac-nhan-{tid}.md"
                questions_md = "\n".join(
                    f"{i}. {q}" for i, q in enumerate(clarity.get("clarification_questions") or [], start=1)
                )
                nudge_md = (
                    f"# [CẦN XÁC NHẬN] Đề xuất {tid}: {ticket.get('title', '')}\n\n"
                    f"- Người gửi: {ticket.get('sender_display_name', '')} (`{ticket.get('sender_email', '')}`)\n"
                    f"- Máy / Bộ phận: `{ticket.get('sender_machine', '')}` · `{ticket.get('department', '')}`\n"
                    f"- Đánh giá AI: {clarity.get('ai_summary', '')}\n\n"
                    f"## Câu hỏi AI cần làm rõ\n"
                    f"{questions_md}\n\n"
                    f"## Thư Hỏi đáp dựng sẵn (`{email_draft['subject']}`)\n"
                    f"- To: `{email_draft['to']}`\n"
                    f"- Subject: `{email_draft['subject']}`\n\n"
                    f"```text\n{email_draft['body']}```\n"
                )
                _atomic_write_text(nudge_path, nudge_md)
                nudge_path_str = str(nudge_path)

            clean_ticket = dict(ticket)
            clean_ticket.pop("_storage_dir", None)
            clean_ticket["dispatched_to_pc0575"] = True
            clean_ticket["dispatched_at"] = now
            clean_ticket["pc0575_signal_path"] = str(signal_json_path)
            clean_ticket["pc0575_ticket_path"] = str(realqueue_md_path)
            clean_ticket["pc0575_nudge_path"] = nudge_path_str
            self.store.save_ticket(clean_ticket)
            dispatched.append(clean_ticket)

        if dispatched and not os.environ.get("PYTEST_CURRENT_TEST") and self.bridge_script.is_file():
            node_exe = shutil.which("node")
            if node_exe:
                try:
                    subprocess.run(
                        [node_exe, str(self.bridge_script), "--lane=pc0575", "--json"],
                        timeout=5,
                        check=False,
                        capture_output=True,
                    )
                except Exception:
                    pass

        return dispatched
