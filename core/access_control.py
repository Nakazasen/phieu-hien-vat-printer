"""Role-based access control, Win32/AD lookup, PIN vault, and Kanban admin registry."""

from __future__ import annotations

import base64
import ctypes
import getpass
import hashlib
import hmac
import json
import os
import re
import socket
import threading
import time
from copy import deepcopy
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.runtime_paths import RuntimePaths, SHARED_REGISTRY_DIR

DEPT_KTCT = "KTCT"
DEPT_CTLK = "CTLK"
DEPARTMENT_LABELS: dict[str, str] = {
    DEPT_KTCT: "Kỹ thuật chế tạo (KTCT)",
    DEPT_CTLK: "Chế tạo linh kiện (CTLK)",
}

ROLE_SUPER_ADMIN = "super_admin"
ROLE_SEMI_ADMIN_CTLK = "semi_admin_ctlk"
ROLE_OPERATOR = "operator"
ROLE_VIEWER = "viewer"

ROLE_LABELS: dict[str, str] = {
    ROLE_SUPER_ADMIN: "Super Admin (Toàn hệ thống)",
    ROLE_SEMI_ADMIN_CTLK: "Semi Admin (CTLK)",
    ROLE_OPERATOR: "Nhân viên vận hành",
    ROLE_VIEWER: "Chỉ xem (Không in)",
}

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DISABLED = "disabled"

STATUS_LABELS: dict[str, str] = {
    STATUS_PENDING: "Chờ duyệt",
    STATUS_APPROVED: "Đã duyệt",
    STATUS_DISABLED: "Đã khóa",
}

SUPER_ADMIN_MACHINE_CODES = ("PC0575",)
SEMI_ADMIN_CTLK_MACHINE_CODES = ("PC1097",)

ENV_SIMULATED_USER = "INPHIEUHIENVAT_SIMULATED_USER"
ENV_SIMULATED_MACHINE = "INPHIEUHIENVAT_SIMULATED_MACHINE"
ENV_ACCESS_REGISTRY_DIR = "INPHIEUHIENVAT_ACCESS_REGISTRY_DIR"

DEFAULT_LAN_ADMIN_REGISTRY_DIR = Path(SHARED_REGISTRY_DIR).parent / "_admin_registry"
REGISTRY_FILENAME = "user_access_registry.json"
AUDIT_LOG_FILENAME = "access_audit.jsonl"

PBKDF2_ITERATIONS = 210_000
MAX_PIN_ATTEMPTS = 3
LOCKOUT_SECONDS = 300

_AD_CACHE: dict[str, dict[str, str]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def normalize_username(raw: str | None) -> str:
    text = str(raw or "").strip().casefold()
    if "\\" in text:
        text = text.rsplit("\\", 1)[-1]
    if "@" in text:
        text = text.split("@", 1)[0]
    return re.sub(r"[^a-z0-9._-]+", "", text)


def normalize_machine_name(raw: str | None) -> str:
    text = str(raw or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    return text


def machine_matches(expected_pc: str | None, current_machine: str | None) -> bool:
    """Match an assigned PC pattern (exact, '*' wildcard, or domain/prefix + '-PCxxxx')."""
    expected = normalize_machine_name(expected_pc)
    if not expected or expected == "*":
        return expected == "*"
    current = normalize_machine_name(current_machine)
    if not current:
        return False
    if current == expected:
        return True
    if current.endswith(f"-{expected}") or current.endswith(f"_{expected}"):
        return True
    if expected.endswith(f"-{current}") or expected.endswith(f"_{current}"):
        return True
    return False


def detect_os_windows_username() -> str:
    simulated = os.environ.get(ENV_SIMULATED_USER, "").strip()
    if simulated:
        return normalize_username(simulated)
    if os.name == "nt":
        try:
            advapi32 = ctypes.windll.advapi32
            buf_len = wintypes.DWORD(256)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            if advapi32.GetUserNameW(buf, ctypes.byref(buf_len)):
                cleaned = normalize_username(buf.value)
                if cleaned:
                    return cleaned
        except Exception:
            pass
    try:
        return normalize_username(getpass.getuser())
    except Exception:
        return normalize_username(os.environ.get("USERNAME", "unknown"))


def detect_os_machine_name() -> str:
    simulated = os.environ.get(ENV_SIMULATED_MACHINE, "").strip()
    if simulated:
        return normalize_machine_name(simulated)
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            buf_len = wintypes.DWORD(256)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            if kernel32.GetComputerNameW(buf, ctypes.byref(buf_len)):
                cleaned = normalize_machine_name(buf.value)
                if cleaned:
                    return cleaned
        except Exception:
            pass
    return normalize_machine_name(os.environ.get("COMPUTERNAME") or socket.gethostname())


def admin_role_for_machine(machine_name: str | None) -> str | None:
    machine = machine_name if machine_name is not None else detect_os_machine_name()
    if any(machine_matches(code, machine) for code in SUPER_ADMIN_MACHINE_CODES):
        return ROLE_SUPER_ADMIN
    if any(machine_matches(code, machine) for code in SEMI_ADMIN_CTLK_MACHINE_CODES):
        return ROLE_SEMI_ADMIN_CTLK
    return None


def _win32_current_display_name() -> str:
    if os.name != "nt":
        return ""
    try:
        secur32 = ctypes.windll.secur32
        buf_len = wintypes.ULONG(256)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        # NameDisplay = 3
        if secur32.GetUserNameExW(3, buf, ctypes.byref(buf_len)):
            return buf.value.strip()
    except Exception:
        pass
    return ""


def _win32_ad_user_full_name(username: str) -> str:
    if os.name != "nt" or not username:
        return ""
    try:
        netapi32 = ctypes.windll.netapi32

        class USER_INFO_10(ctypes.Structure):
            _fields_ = [
                ("usri10_name", wintypes.LPWSTR),
                ("usri10_comment", wintypes.LPWSTR),
                ("usri10_usr_comment", wintypes.LPWSTR),
                ("usri10_full_name", wintypes.LPWSTR),
            ]

        dc_ptr = wintypes.LPWSTR()
        server: str | None = None
        if netapi32.NetGetDCName(None, None, ctypes.byref(dc_ptr)) == 0 and dc_ptr.value:
            server = dc_ptr.value
        try:
            info_ptr = ctypes.POINTER(USER_INFO_10)()
            status = netapi32.NetUserGetInfo(server, username, 10, ctypes.byref(info_ptr))
            if status == 0 and info_ptr:
                try:
                    full_name = str(info_ptr.contents.usri10_full_name or "").strip()
                    return full_name
                finally:
                    netapi32.NetApiBufferFree(info_ptr)
        finally:
            if dc_ptr:
                netapi32.NetApiBufferFree(dc_ptr)
    except Exception:
        pass
    return ""


def lookup_windows_account_profile(username: str, *, timeout: float = 2.5) -> dict[str, str]:
    """Best-effort Active Directory / Win32 display name lookup bounded by timeout."""
    clean = normalize_username(username)
    if not clean:
        return {"windows_username": "", "display_name": "", "email": "", "source": "empty"}
    if clean in _AD_CACHE:
        return dict(_AD_CACHE[clean])

    profile = {"windows_username": clean, "display_name": "", "email": "", "source": "os"}
    if os.environ.get(ENV_SIMULATED_USER, "").strip() or os.environ.get("PYTEST_CURRENT_TEST"):
        _AD_CACHE[clean] = dict(profile)
        return profile

    result: list[str] = []
    done = threading.Event()
    current_user = detect_os_windows_username()

    def worker() -> None:
        try:
            name = _win32_ad_user_full_name(clean)
            if not name and clean == current_user:
                name = _win32_current_display_name()
            if name:
                result.append(name)
        finally:
            done.set()

    threading.Thread(target=worker, daemon=True, name="ad-user-lookup").start()
    done.wait(timeout=max(0.2, float(timeout)))
    if result:
        profile["display_name"] = result[0]
        profile["source"] = "ad"
    _AD_CACHE[clean] = dict(profile)
    return profile


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        tmp.write_text(data, encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


class AdminPinError(ValueError):
    """Raised when Admin PIN validation or setup fails."""


class LocalPinVault:
    """PBKDF2-HMAC-SHA256 Admin PIN store with 3-attempt lockout and no default PIN."""

    def __init__(self, vault_path: str | Path) -> None:
        self.vault_path = Path(vault_path)

    def _read_state(self) -> dict[str, Any] | None:
        if not self.vault_path.is_file():
            return None
        try:
            data = json.loads(self.vault_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def is_configured(self) -> bool:
        state = self._read_state()
        return bool(state and state.get("salt_b64") and state.get("hash_b64"))

    @staticmethod
    def _derive(pin: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)

    @staticmethod
    def _validate_pin_format(pin: str) -> str:
        clean = str(pin or "").strip()
        if not re.fullmatch(r"\d{4,12}", clean):
            raise AdminPinError("Mã PIN phải gồm 4 đến 12 chữ số.")
        return clean

    def set_pin(self, pin: str, *, updated_by: str = "") -> None:
        clean = self._validate_pin_format(pin)
        salt = os.urandom(16)
        digest = self._derive(clean, salt, PBKDF2_ITERATIONS)
        payload = {
            "schema": 1,
            "algorithm": "pbkdf2_hmac_sha256",
            "iterations": PBKDF2_ITERATIONS,
            "salt_b64": base64.b64encode(salt).decode("ascii"),
            "hash_b64": base64.b64encode(digest).decode("ascii"),
            "failed_attempts": 0,
            "locked_until": 0.0,
            "updated_by": updated_by,
            "updated_at": _now_iso(),
        }
        _atomic_write_json(self.vault_path, payload)

    def clear_pin(self) -> None:
        self.vault_path.unlink(missing_ok=True)

    def verify_pin(self, pin: str) -> tuple[bool, str]:
        state = self._read_state()
        if not state or not state.get("salt_b64") or not state.get("hash_b64"):
            return False, "Chưa thiết lập mã PIN quản trị viên."

        now = time.time()
        locked_until = float(state.get("locked_until", 0.0) or 0.0)
        if locked_until > now:
            wait_sec = max(1, int(locked_until - now))
            return False, f"Nhập sai PIN quá {MAX_PIN_ATTEMPTS} lần. Vui lòng thử lại sau {wait_sec} giây."

        clean = str(pin or "").strip()
        if not clean:
            return False, "Vui lòng nhập mã PIN."

        try:
            salt = base64.b64decode(str(state["salt_b64"]))
            expected_hash = base64.b64decode(str(state["hash_b64"]))
            iterations = int(state.get("iterations", PBKDF2_ITERATIONS))
        except Exception:
            return False, "Dữ liệu PIN bị lỗi; vui lòng đặt lại PIN từ Super Admin."

        actual_hash = self._derive(clean, salt, iterations)
        if hmac.compare_digest(actual_hash, expected_hash):
            if state.get("failed_attempts") or state.get("locked_until"):
                state["failed_attempts"] = 0
                state["locked_until"] = 0.0
                _atomic_write_json(self.vault_path, state)
            return True, "Xác thực PIN thành công."

        attempts = int(state.get("failed_attempts", 0) or 0) + 1
        state["failed_attempts"] = attempts
        if attempts >= MAX_PIN_ATTEMPTS:
            state["locked_until"] = now + LOCKOUT_SECONDS
            _atomic_write_json(self.vault_path, state)
            return False, f"Sai mã PIN {MAX_PIN_ATTEMPTS} lần liên tiếp. Đã khóa tạm {LOCKOUT_SECONDS // 60} phút."

        _atomic_write_json(self.vault_path, state)
        remaining = MAX_PIN_ATTEMPTS - attempts
        return False, f"Mã PIN không chính xác. Còn {remaining} lần thử."


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    code: str
    reason: str
    profile: dict[str, Any] | None = None
    admin_contact: str = "PC0575 (KTCT) hoặc PC1097 (CTLK)"
    mode: str = ""
    warning: str = ""


def _default_permissions_for_role(role: str, *, allow_manual_entry: bool | None = None) -> dict[str, bool]:
    if role == ROLE_SUPER_ADMIN:
        return {
            "can_print": True,
            "allow_manual_entry": True if allow_manual_entry is None else bool(allow_manual_entry),
            "can_edit_layout": True,
            "can_submit_feedback": True,
        }
    if role == ROLE_SEMI_ADMIN_CTLK:
        return {
            "can_print": True,
            "allow_manual_entry": False if allow_manual_entry is None else bool(allow_manual_entry),
            "can_edit_layout": True,
            "can_submit_feedback": True,
        }
    if role == ROLE_VIEWER:
        return {
            "can_print": False,
            "allow_manual_entry": False,
            "can_edit_layout": False,
            "can_submit_feedback": True,
        }
    return {
        "can_print": True,
        "allow_manual_entry": False if allow_manual_entry is None else bool(allow_manual_entry),
        "can_edit_layout": False,
        "can_submit_feedback": True,
    }


def _normalize_user_record(key: str, raw: dict[str, Any]) -> dict[str, Any]:
    username = normalize_username(raw.get("windows_username") or key)
    dept = str(raw.get("department") or DEPT_CTLK).upper()
    if dept not in DEPARTMENT_LABELS:
        dept = DEPT_CTLK
    role = str(raw.get("role") or ROLE_OPERATOR).casefold()
    if role not in ROLE_LABELS:
        role = ROLE_OPERATOR
    status = str(raw.get("status") or STATUS_PENDING).casefold()
    if status not in STATUS_LABELS:
        status = STATUS_PENDING

    perms_raw = raw.get("permissions") if isinstance(raw.get("permissions"), dict) else {}
    defaults = _default_permissions_for_role(role)
    permissions = {
        "can_print": bool(perms_raw.get("can_print", defaults["can_print"])),
        "allow_manual_entry": bool(perms_raw.get("allow_manual_entry", defaults["allow_manual_entry"])),
        "can_edit_layout": bool(perms_raw.get("can_edit_layout", defaults["can_edit_layout"])),
        "can_submit_feedback": bool(perms_raw.get("can_submit_feedback", defaults["can_submit_feedback"])),
    }
    if role == ROLE_VIEWER:
        permissions["can_print"] = False
        permissions["allow_manual_entry"] = False

    now = _now_iso()
    return {
        "account_key": key,
        "windows_username": username,
        "display_name": str(raw.get("display_name", "") or "").strip(),
        "vn_name": str(raw.get("vn_name", "") or "").strip(),
        "email": str(raw.get("email", "") or "").strip(),
        "department": dept,
        "assigned_pc": normalize_machine_name(raw.get("assigned_pc") or "*") or "*",
        "last_machine_name": normalize_machine_name(raw.get("last_machine_name") or ""),
        "role": role,
        "status": status,
        "permissions": permissions,
        "printed_count": max(0, int(raw.get("printed_count", 0) or 0)),
        "registered_at": str(raw.get("registered_at") or now),
        "approved_by": str(raw.get("approved_by") or ""),
        "approved_at": str(raw.get("approved_at") or ""),
        "last_used_at": str(raw.get("last_used_at") or ""),
        "updated_at": str(raw.get("updated_at") or now),
        "notes": str(raw.get("notes") or "").strip(),
    }


def resolve_lan_admin_registry_dir(custom_dir: str | Path | None = None) -> Path:
    if custom_dir is not None:
        return Path(custom_dir)
    env_dir = os.environ.get(ENV_ACCESS_REGISTRY_DIR, "").strip()
    if env_dir:
        return Path(env_dir)
    return DEFAULT_LAN_ADMIN_REGISTRY_DIR


class UserAccessRegistry:
    """Two-way synchronized LAN/local registry with KTCT Super Admin & CTLK Semi Admin RBAC."""

    def __init__(
        self,
        paths: RuntimePaths,
        *,
        lan_registry_dir: str | Path | None = None,
    ) -> None:
        self.paths = paths
        self.local_security_dir = paths.data_dir / "security"
        self.local_security_dir.mkdir(parents=True, exist_ok=True)
        self.local_registry_path = self.local_security_dir / REGISTRY_FILENAME
        self.local_audit_path = self.local_security_dir / AUDIT_LOG_FILENAME
        self.lan_registry_dir = resolve_lan_admin_registry_dir(lan_registry_dir)
        if (
            lan_registry_dir is None
            and not os.environ.get(ENV_ACCESS_REGISTRY_DIR, "").strip()
            and os.environ.get("PYTEST_CURRENT_TEST")
        ):
            self.lan_registry_dir = paths.data_dir / "_pytest_isolated_lan_admin"
        self.lan_registry_path = self.lan_registry_dir / REGISTRY_FILENAME
        self.lan_audit_path = self.lan_registry_dir / AUDIT_LOG_FILENAME
        self.pin_vault = LocalPinVault(self.local_security_dir / "admin_pin.json")
        self.lan_connected: bool = False
        self._lock = threading.RLock()

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "schema": 1,
            "updated_at": _now_iso(),
            "users": {},
            "deleted_accounts": {},
            "pin_reset_requests": {},
        }

    @staticmethod
    def _read_registry_file(path: Path) -> dict[str, Any] | None:
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("users"), dict):
            return None
        state = {
            "schema": int(payload.get("schema", 1) or 1),
            "updated_at": str(payload.get("updated_at") or _now_iso()),
            "users": {},
            "deleted_accounts": dict(payload.get("deleted_accounts") or {}),
            "pin_reset_requests": dict(payload.get("pin_reset_requests") or {}),
        }
        for key, raw_user in payload["users"].items():
            if isinstance(raw_user, dict):
                state["users"][str(key)] = _normalize_user_record(str(key), raw_user)
        return state

    def _merge_states(self, local_state: dict[str, Any] | None, lan_state: dict[str, Any] | None) -> dict[str, Any]:
        merged = self._empty_state()
        deleted: dict[str, str] = {}
        for source in (local_state, lan_state):
            if not source:
                continue
            for key, ts in source.get("deleted_accounts", {}).items():
                if key not in deleted or str(ts) > deleted[key]:
                    deleted[key] = str(ts)
            for req_key, req_val in source.get("pin_reset_requests", {}).items():
                existing_req = merged["pin_reset_requests"].get(req_key)
                if not existing_req or str(req_val.get("requested_at", "")) > str(existing_req.get("requested_at", "")):
                    merged["pin_reset_requests"][req_key] = dict(req_val)

        all_users: dict[str, dict[str, Any]] = {}
        for source in (local_state, lan_state):
            if not source:
                continue
            for key, user in source.get("users", {}).items():
                del_ts = deleted.get(key)
                if del_ts and del_ts >= str(user.get("updated_at", "")):
                    continue
                existing = all_users.get(key)
                if existing is None:
                    all_users[key] = deepcopy(user)
                else:
                    if str(user.get("updated_at", "")) >= str(existing.get("updated_at", "")):
                        winner = deepcopy(user)
                        winner["printed_count"] = max(existing.get("printed_count", 0), user.get("printed_count", 0))
                        all_users[key] = winner
                    else:
                        existing["printed_count"] = max(existing.get("printed_count", 0), user.get("printed_count", 0))

        merged["users"] = all_users
        merged["deleted_accounts"] = deleted
        merged["updated_at"] = _now_iso()
        return merged

    def load_state(self, *, sync_lan: bool = True) -> dict[str, Any]:
        with self._lock:
            local_state = self._read_registry_file(self.local_registry_path)
            lan_state: dict[str, Any] | None = None
            self.lan_connected = False
            if sync_lan:
                try:
                    if self.lan_registry_dir.exists() or os.environ.get(ENV_ACCESS_REGISTRY_DIR):
                        self.lan_registry_dir.mkdir(parents=True, exist_ok=True)
                        lan_state = self._read_registry_file(self.lan_registry_path)
                        self.lan_connected = True
                except OSError:
                    self.lan_connected = False

            merged = self._merge_states(local_state, lan_state)
            if sync_lan and self.lan_connected and lan_state is None and merged["users"]:
                try:
                    _atomic_write_json(self.lan_registry_path, merged)
                except OSError:
                    self.lan_connected = False
            return merged

    def save_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            state["updated_at"] = _now_iso()
            _atomic_write_json(self.local_registry_path, state)
            try:
                self.lan_registry_dir.mkdir(parents=True, exist_ok=True)
                _atomic_write_json(self.lan_registry_path, state)
                self.lan_connected = True
            except OSError:
                self.lan_connected = False

    def append_audit(
        self,
        event_type: str,
        *,
        actor_username: str = "",
        actor_machine: str = "",
        target_account: str = "",
        detail: str = "",
        department: str = "",
    ) -> None:
        entry = {
            "timestamp": _now_iso(),
            "event": event_type,
            "actor_username": actor_username,
            "actor_machine": actor_machine,
            "target_account": target_account,
            "department": department,
            "detail": detail,
        }
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        for log_path in (self.local_audit_path, self.lan_audit_path):
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
            except OSError:
                continue

    def read_audit_logs(self, *, actor_profile: dict[str, Any] | None = None, limit: int = 200) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        source_path = self.lan_audit_path if self.lan_audit_path.is_file() else self.local_audit_path
        if not source_path.is_file():
            return rows
        try:
            lines = source_path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            return rows
        is_semi_ctlk = bool(actor_profile and actor_profile.get("role") == ROLE_SEMI_ADMIN_CTLK)
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if is_semi_ctlk and item.get("department") == DEPT_KTCT:
                continue
            rows.append(item)
            if len(rows) >= limit:
                break
        return rows

    def bootstrap_admin_if_applicable(
        self,
        *,
        username: str | None = None,
        machine_name: str | None = None,
    ) -> dict[str, Any] | None:
        """Bootstrap PC0575 as Super Admin (KTCT) and PC1097 as Semi Admin (CTLK) on first run."""
        clean_user = normalize_username(username or detect_os_windows_username())
        clean_machine = normalize_machine_name(machine_name or detect_os_machine_name())
        machine_role = admin_role_for_machine(clean_machine)
        if machine_role is None:
            return None

        state = self.load_state()
        users: dict[str, dict[str, Any]] = state["users"]

        # Only bootstrap when that admin role/machine has no approved holder yet
        if machine_role == ROLE_SUPER_ADMIN:
            existing_holders = [
                u for u in users.values()
                if u.get("role") == ROLE_SUPER_ADMIN and u.get("status") == STATUS_APPROVED
            ]
            dept = DEPT_KTCT
            assigned_pc = "PC0575"
        else:
            existing_holders = [
                u for u in users.values()
                if u.get("role") == ROLE_SEMI_ADMIN_CTLK and u.get("status") == STATUS_APPROVED
            ]
            dept = DEPT_CTLK
            assigned_pc = "PC1097"

        if existing_holders:
            for holder in existing_holders:
                if holder.get("windows_username") == clean_user:
                    return deepcopy(holder)
            return None

        key = clean_user
        ad_info = lookup_windows_account_profile(clean_user)
        now = _now_iso()
        profile = _normalize_user_record(
            key,
            {
                "account_key": key,
                "windows_username": clean_user,
                "display_name": ad_info.get("display_name", ""),
                "vn_name": "Admin KTCT (PC0575)" if machine_role == ROLE_SUPER_ADMIN else "Admin CTLK (PC1097)",
                "email": "vinh.bd@dtvn.kyocera.com" if machine_role == ROLE_SUPER_ADMIN else "",
                "department": dept,
                "assigned_pc": assigned_pc,
                "last_machine_name": clean_machine,
                "role": machine_role,
                "status": STATUS_APPROVED,
                "permissions": _default_permissions_for_role(machine_role),
                "registered_at": now,
                "approved_by": "SYSTEM_BOOTSTRAP",
                "approved_at": now,
                "last_used_at": now,
                "updated_at": now,
                "notes": f"Tự khởi tạo Admin từ máy {clean_machine}",
            },
        )
        users[key] = profile
        self.save_state(state)
        self.append_audit(
            "ADMIN_BOOTSTRAPPED",
            actor_username=clean_user,
            actor_machine=clean_machine,
            target_account=key,
            department=dept,
            detail=f"Khởi tạo {machine_role} trên {clean_machine}",
        )
        return deepcopy(profile)

    def _find_matching_user(
        self,
        users: dict[str, dict[str, Any]],
        clean_user: str,
        clean_machine: str,
    ) -> dict[str, Any] | None:
        exact_matches: list[dict[str, Any]] = []
        fallback_matches: list[dict[str, Any]] = []
        for user in users.values():
            if user.get("windows_username") != clean_user:
                continue
            if machine_matches(user.get("assigned_pc"), clean_machine):
                exact_matches.append(user)
            else:
                fallback_matches.append(user)
        if exact_matches:
            # Prefer approved record if multiple
            exact_matches.sort(key=lambda u: (u.get("status") != STATUS_APPROVED, u.get("assigned_pc") == "*"))
            return exact_matches[0]
        if fallback_matches:
            return fallback_matches[0]
        return None

    def resolve_user(
        self,
        *,
        username: str | None = None,
        machine_name: str | None = None,
    ) -> dict[str, Any] | None:
        clean_user = normalize_username(username or detect_os_windows_username())
        clean_machine = normalize_machine_name(machine_name or detect_os_machine_name())
        self.bootstrap_admin_if_applicable(username=clean_user, machine_name=clean_machine)
        state = self.load_state()
        match = self._find_matching_user(state["users"], clean_user, clean_machine)
        return deepcopy(match) if match is not None else None

    def check_startup_access(
        self,
        *,
        username: str | None = None,
        machine_name: str | None = None,
    ) -> AccessDecision:
        """Fail-closed startup gate: only registered & approved users on authorized PCs may enter."""
        clean_user = normalize_username(username or detect_os_windows_username())
        clean_machine = normalize_machine_name(machine_name or detect_os_machine_name())

        self.bootstrap_admin_if_applicable(username=clean_user, machine_name=clean_machine)
        state = self.load_state()
        users = state["users"]
        match = self._find_matching_user(users, clean_user, clean_machine)

        if match is None:
            ad_info = lookup_windows_account_profile(clean_user)
            now = _now_iso()
            key = clean_user
            pending_record = _normalize_user_record(
                key,
                {
                    "account_key": key,
                    "windows_username": clean_user,
                    "display_name": ad_info.get("display_name", ""),
                    "vn_name": "",
                    "email": "",
                    "department": DEPT_CTLK,
                    "assigned_pc": clean_machine or "*",
                    "last_machine_name": clean_machine,
                    "role": ROLE_OPERATOR,
                    "status": STATUS_PENDING,
                    "permissions": _default_permissions_for_role(ROLE_OPERATOR, allow_manual_entry=False),
                    "registered_at": now,
                    "updated_at": now,
                    "notes": "Tự ghi nhận khi mở phần mềm (Chờ Admin duyệt)",
                },
            )
            users[key] = pending_record
            self.save_state(state)
            self.append_audit(
                "UNAUTHORIZED_ACCESS_BLOCKED",
                actor_username=clean_user,
                actor_machine=clean_machine,
                target_account=key,
                department=DEPT_CTLK,
                detail="Chưa được đăng ký duyệt; tự tạo yêu cầu chờ duyệt",
            )
            return AccessDecision(
                allowed=False,
                code="UNREGISTERED_PENDING",
                reason=(
                    f"Tài khoản '{clean_user}' trên máy '{clean_machine}' CHƯA được cấp phép sử dụng phần mềm.\n"
                    f"Hệ thống đã ghi nhận trạng thái CHỜ DUYỆT. Vui lòng liên hệ Admin PC0575 (KTCT) hoặc PC1097 (CTLK)."
                ),
                profile=deepcopy(pending_record),
            )

        status = match.get("status", STATUS_PENDING)
        if status == STATUS_PENDING:
            self.append_audit(
                "UNAUTHORIZED_ACCESS_BLOCKED",
                actor_username=clean_user,
                actor_machine=clean_machine,
                target_account=match["account_key"],
                department=match.get("department", ""),
                detail="Tài khoản đang ở trạng thái chờ duyệt (pending)",
            )
            return AccessDecision(
                allowed=False,
                code="PENDING_APPROVAL",
                reason=(
                    f"Tài khoản '{clean_user}' (máy '{clean_machine}') đang CHỜ DUYỆT.\n"
                    f"Vui lòng liên hệ Admin {self._contact_for_dept(match.get('department', DEPT_CTLK))} để kích hoạt."
                ),
                profile=deepcopy(match),
            )

        if status == STATUS_DISABLED:
            self.append_audit(
                "UNAUTHORIZED_ACCESS_BLOCKED",
                actor_username=clean_user,
                actor_machine=clean_machine,
                target_account=match["account_key"],
                department=match.get("department", ""),
                detail="Tài khoản đã bị khóa (disabled)",
            )
            return AccessDecision(
                allowed=False,
                code="ACCOUNT_DISABLED",
                reason=(
                    f"Tài khoản '{clean_user}' đã bị KHÓA quyền sử dụng.\n"
                    f"Liên hệ Admin {self._contact_for_dept(match.get('department', DEPT_CTLK))} để biết chi tiết."
                ),
                profile=deepcopy(match),
            )

        if not machine_matches(match.get("assigned_pc"), clean_machine):
            self.append_audit(
                "UNAUTHORIZED_ACCESS_BLOCKED",
                actor_username=clean_user,
                actor_machine=clean_machine,
                target_account=match["account_key"],
                department=match.get("department", ""),
                detail=f"Sai PC được gán: yêu cầu {match.get('assigned_pc')}, hiện tại {clean_machine}",
            )
            return AccessDecision(
                allowed=False,
                code="WRONG_MACHINE",
                reason=(
                    f"Tài khoản '{clean_user}' chỉ được cấp phép dùng trên máy '{match.get('assigned_pc')}' "
                    f"(máy hiện tại: '{clean_machine}')."
                ),
                profile=deepcopy(match),
            )

        # Approved & authorized on this machine -> update last seen timestamp
        match["last_machine_name"] = clean_machine
        match["last_used_at"] = _now_iso()
        match["updated_at"] = match["last_used_at"]
        users[match["account_key"]] = match
        self.save_state(state)
        return AccessDecision(
            allowed=True,
            code="OK",
            reason="Được phép sử dụng phần mềm.",
            profile=deepcopy(match),
        )

    @staticmethod
    def _contact_for_dept(department: str) -> str:
        if department == DEPT_KTCT:
            return "PC0575 (Kỹ thuật chế tạo)"
        return "PC1097 (Chế tạo linh kiện) hoặc Super Admin PC0575 (KTCT)"

    @staticmethod
    def check_print_permission(profile: dict[str, Any] | None, *, machine_name: str | None = None) -> AccessDecision:
        if not profile:
            return AccessDecision(
                allowed=False,
                code="NO_PROFILE",
                reason="Chưa xác thực được người dùng hợp lệ; không thể in tem.",
            )
        if profile.get("status") != STATUS_APPROVED:
            return AccessDecision(
                allowed=False,
                code="NOT_APPROVED",
                reason=f"Tài khoản '{profile.get('windows_username')}' chưa được duyệt hoặc đã khóa; bị chặn in tem.",
                profile=profile,
            )
        if machine_name and not machine_matches(profile.get("assigned_pc"), machine_name):
            return AccessDecision(
                allowed=False,
                code="WRONG_MACHINE",
                reason=f"Máy '{machine_name}' không khớp PC được cấp phép ({profile.get('assigned_pc')}).",
                profile=profile,
            )
        perms = profile.get("permissions") or {}
        if not perms.get("can_print", False):
            return AccessDecision(
                allowed=False,
                code="PRINT_DENIED",
                reason=f"Tài khoản '{profile.get('windows_username')}' chỉ có quyền xem, không có quyền in tem.",
                profile=profile,
            )
        return AccessDecision(allowed=True, code="OK", reason="Được phép in tem.", profile=profile)

    @staticmethod
    def check_manual_entry_permission(
        profile: dict[str, Any] | None,
        *,
        has_5000pj_access: bool,
        missing_from_5000pj: bool = False,
    ) -> AccessDecision:
        """Enforce 5000PJ vs explicit manual entry rules:

        - Users with 5000PJ access (e.g. PC1097/CTLK) auto-load verified 5000PJ master data.
        - Users with allow_manual_entry=True (or Super Admin PC0575) may enter fields manually even without 5000PJ.
        - Users without 5000PJ (or missing part) and without allow_manual_entry=True are blocked.
        """
        if not profile or profile.get("status") != STATUS_APPROVED:
            return AccessDecision(
                allowed=False,
                code="NOT_APPROVED",
                reason="Tài khoản chưa được duyệt; không thể nhập dữ liệu tem.",
                profile=profile,
                mode="blocked",
            )

        perms = profile.get("permissions") or {}
        allow_manual = (profile.get("role") == ROLE_SUPER_ADMIN) or bool(perms.get("allow_manual_entry", False))

        if has_5000pj_access and not missing_from_5000pj:
            return AccessDecision(
                allowed=True,
                code="PJ5000_VERIFIED",
                reason="Đang sử dụng dữ liệu chuẩn từ 5000PJ.",
                profile=profile,
                mode="5000pj_auto" if not allow_manual else "5000pj_or_manual",
                warning="" if allow_manual else "Khóa sửa tay dữ liệu gốc 5000PJ.",
            )

        if allow_manual:
            reason = (
                "Chế độ nhập tay được cấp phép (Ngoài dữ liệu 5000PJ)."
                if not has_5000pj_access
                else "Chế độ nhập tay được cấp phép (Mã chưa có trên 5000PJ)."
            )
            return AccessDecision(
                allowed=True,
                code="MANUAL_ALLOWED",
                reason=reason,
                profile=profile,
                mode="manual_allowed",
                warning="Đang nhập tay ngoài 5000PJ — số PO sẽ tự đồng bộ khóa chống trùng qua LAN.",
            )

        if not has_5000pj_access:
            return AccessDecision(
                allowed=False,
                code="MANUAL_BLOCKED_NO_5000PJ",
                reason=(
                    "Không truy cập được dữ liệu gốc 5000PJ (\\\\10.170.178.1\\data\\5000PJ\\Inspection_data) "
                    "và tài khoản chưa được cấp quyền nhập tay ngoài 5000PJ."
                ),
                profile=profile,
                mode="blocked",
            )

        return AccessDecision(
            allowed=False,
            code="MANUAL_BLOCKED_MISSING_PART",
            reason=(
                "Mã hàng chưa có trong dữ liệu chuẩn 5000PJ và tài khoản không có quyền tự nhập tay.\n"
                "Vui lòng liên hệ Super Admin PC0575 (KTCT) hoặc Admin PC1097 (CTLK)."
            ),
            profile=profile,
            mode="blocked",
        )

    def assert_admin_scope(
        self,
        actor_profile: dict[str, Any] | None,
        *,
        target_department: str,
        target_role: str = ROLE_OPERATOR,
        existing_target: dict[str, Any] | None = None,
    ) -> None:
        if not actor_profile or actor_profile.get("status") != STATUS_APPROVED:
            raise PermissionError("Tài khoản quản trị chưa được kích hoạt.")
        actor_role = actor_profile.get("role")
        if actor_role == ROLE_SUPER_ADMIN:
            return
        if actor_role != ROLE_SEMI_ADMIN_CTLK:
            raise PermissionError("Tài khoản không có quyền quản trị viên.")
        if target_department != DEPT_CTLK:
            raise PermissionError("Semi Admin CTLK (PC1097) chỉ được quản lý nhân sự bộ phận CTLK.")
        if target_role == ROLE_SUPER_ADMIN:
            raise PermissionError("Semi Admin CTLK không được phép cấp quyền Super Admin.")
        if existing_target is not None:
            if existing_target.get("department") != DEPT_CTLK or existing_target.get("role") == ROLE_SUPER_ADMIN:
                raise PermissionError("Semi Admin CTLK không được phép chỉnh sửa tài khoản KTCT hoặc Super Admin.")

    def list_users_for_actor(
        self,
        actor_profile: dict[str, Any] | None,
        *,
        department_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        state = self.load_state()
        users = list(state["users"].values())
        is_semi = bool(actor_profile and actor_profile.get("role") == ROLE_SEMI_ADMIN_CTLK)
        if is_semi:
            users = [
                u for u in users
                if u.get("department") == DEPT_CTLK and u.get("role") != ROLE_SUPER_ADMIN
            ]
        elif department_filter in DEPARTMENT_LABELS:
            users = [u for u in users if u.get("department") == department_filter]
        users.sort(key=lambda u: (u.get("status") != STATUS_PENDING, u.get("department", ""), u.get("windows_username", "")))
        return [deepcopy(u) for u in users]

    def upsert_user(
        self,
        actor_profile: dict[str, Any] | None,
        *,
        windows_username: str,
        display_name: str = "",
        vn_name: str = "",
        email: str = "",
        department: str = DEPT_CTLK,
        assigned_pc: str = "*",
        role: str = ROLE_OPERATOR,
        status: str = STATUS_APPROVED,
        permissions: dict[str, bool] | None = None,
        notes: str = "",
        account_key: str | None = None,
    ) -> dict[str, Any]:
        clean_user = normalize_username(windows_username)
        if not clean_user:
            raise ValueError("Tài khoản Windows không được để trống.")
        dept = str(department).upper()
        if dept not in DEPARTMENT_LABELS:
            raise ValueError("Bộ phận phải là KTCT hoặc CTLK.")
        if role not in ROLE_LABELS:
            raise ValueError(f"Quyền không hợp lệ: {role}")
        if status not in STATUS_LABELS:
            raise ValueError(f"Trạng thái không hợp lệ: {status}")

        state = self.load_state()
        key = account_key or clean_user
        existing = state["users"].get(key)

        self.assert_admin_scope(
            actor_profile,
            target_department=dept,
            target_role=role,
            existing_target=existing,
        )

        # Look up AD if display_name is blank
        resolved_ad_name = display_name.strip()
        if not resolved_ad_name and existing:
            resolved_ad_name = existing.get("display_name", "")
        if not resolved_ad_name:
            resolved_ad_name = lookup_windows_account_profile(clean_user).get("display_name", "")

        now = _now_iso()
        actor_name = (actor_profile or {}).get("windows_username", "admin")
        merged_perms = _default_permissions_for_role(role)
        if permissions:
            merged_perms.update({k: bool(v) for k, v in permissions.items() if k in merged_perms})

        approved_by = (existing or {}).get("approved_by", "")
        approved_at = (existing or {}).get("approved_at", "")
        if status == STATUS_APPROVED and (not existing or existing.get("status") != STATUS_APPROVED):
            approved_by = actor_name
            approved_at = now

        record = _normalize_user_record(
            key,
            {
                "account_key": key,
                "windows_username": clean_user,
                "display_name": resolved_ad_name,
                "vn_name": vn_name.strip() or (existing or {}).get("vn_name", ""),
                "email": email.strip() or (existing or {}).get("email", ""),
                "department": dept,
                "assigned_pc": normalize_machine_name(assigned_pc) or "*",
                "last_machine_name": (existing or {}).get("last_machine_name", ""),
                "role": role,
                "status": status,
                "permissions": merged_perms,
                "printed_count": (existing or {}).get("printed_count", 0),
                "registered_at": (existing or {}).get("registered_at", now),
                "approved_by": approved_by,
                "approved_at": approved_at,
                "last_used_at": (existing or {}).get("last_used_at", ""),
                "updated_at": now,
                "notes": notes.strip() if notes is not None else (existing or {}).get("notes", ""),
            },
        )
        state["users"][key] = record
        state.get("deleted_accounts", {}).pop(key, None)
        self.save_state(state)

        event = "USER_UPDATED" if existing else "USER_CREATED"
        if status == STATUS_APPROVED and (not existing or existing.get("status") != STATUS_APPROVED):
            event = "USER_APPROVED"
        elif status == STATUS_DISABLED:
            event = "USER_DISABLED"
        self.append_audit(
            event,
            actor_username=actor_name,
            actor_machine=detect_os_machine_name(),
            target_account=key,
            department=dept,
            detail=f"role={role}, pc={record['assigned_pc']}, status={status}, manual={merged_perms['allow_manual_entry']}",
        )
        return deepcopy(record)

    def set_user_status(
        self,
        actor_profile: dict[str, Any] | None,
        account_key: str,
        new_status: str,
    ) -> dict[str, Any]:
        state = self.load_state()
        existing = state["users"].get(account_key)
        if not existing:
            raise KeyError(f"Không tìm thấy tài khoản: {account_key}")
        self.assert_admin_scope(
            actor_profile,
            target_department=existing.get("department", DEPT_CTLK),
            target_role=existing.get("role", ROLE_OPERATOR),
            existing_target=existing,
        )
        return self.upsert_user(
            actor_profile,
            account_key=account_key,
            windows_username=existing["windows_username"],
            display_name=existing.get("display_name", ""),
            vn_name=existing.get("vn_name", ""),
            email=existing.get("email", ""),
            department=existing.get("department", DEPT_CTLK),
            assigned_pc=existing.get("assigned_pc", "*"),
            role=existing.get("role", ROLE_OPERATOR),
            status=new_status,
            permissions=existing.get("permissions"),
            notes=existing.get("notes", ""),
        )

    def delete_user(self, actor_profile: dict[str, Any] | None, account_key: str) -> None:
        state = self.load_state()
        existing = state["users"].get(account_key)
        if not existing:
            raise KeyError(f"Không tìm thấy tài khoản: {account_key}")
        if existing.get("role") == ROLE_SUPER_ADMIN:
            raise PermissionError("Không thể xóa tài khoản Super Admin gốc.")
        self.assert_admin_scope(
            actor_profile,
            target_department=existing.get("department", DEPT_CTLK),
            target_role=existing.get("role", ROLE_OPERATOR),
            existing_target=existing,
        )
        now = _now_iso()
        state["users"].pop(account_key, None)
        state.setdefault("deleted_accounts", {})[account_key] = now
        self.save_state(state)
        self.append_audit(
            "USER_DELETED",
            actor_username=(actor_profile or {}).get("windows_username", ""),
            actor_machine=detect_os_machine_name(),
            target_account=account_key,
            department=existing.get("department", ""),
            detail=f"Xóa tài khoản {existing.get('windows_username')}",
        )

    def request_machine_pin_reset(self, actor_profile: dict[str, Any] | None, target_machine: str) -> None:
        if not actor_profile or actor_profile.get("role") != ROLE_SUPER_ADMIN:
            raise PermissionError("Chỉ Super Admin (PC0575) mới được cấp lệnh đặt lại PIN cho trạm Admin khác.")
        machine = normalize_machine_name(target_machine)
        state = self.load_state()
        state.setdefault("pin_reset_requests", {})[machine] = {
            "requested_by": actor_profile.get("windows_username", ""),
            "requested_at": _now_iso(),
        }
        self.save_state(state)
        self.append_audit(
            "PIN_RESET_ISSUED",
            actor_username=actor_profile.get("windows_username", ""),
            actor_machine=detect_os_machine_name(),
            target_account=machine,
            department=DEPT_CTLK,
            detail=f"Cấp quyền đặt lại mã PIN Admin cho máy {machine}",
        )

    def consume_pin_reset_if_requested(self, machine_name: str | None = None) -> bool:
        machine = normalize_machine_name(machine_name or detect_os_machine_name())
        state = self.load_state()
        reqs = state.get("pin_reset_requests", {})
        matched_key = next((k for k in reqs if machine_matches(k, machine)), None)
        if not matched_key:
            return False
        reqs.pop(matched_key, None)
        self.pin_vault.clear_pin()
        self.save_state(state)
        return True

    def record_print_usage(self, account_key: str, *, slips_count: int) -> None:
        if not account_key or slips_count <= 0:
            return
        state = self.load_state()
        user = state["users"].get(account_key)
        if not user:
            return
        now = _now_iso()
        user["printed_count"] = int(user.get("printed_count", 0) or 0) + int(slips_count)
        user["last_used_at"] = now
        user["last_machine_name"] = detect_os_machine_name()
        user["updated_at"] = now
        self.save_state(state)


def probe_5000pj_access(custom_root: str | Path | None = None, *, timeout: float = 1.5) -> bool:
    """Check whether the verified 5000PJ Inspection_data root directory is reachable without hanging."""
    from core.part_master import get_inspection_data_root

    root = get_inspection_data_root(custom_root)
    if str(root).strip() == "":
        return False
    # Fast path for local directories in tests
    if not str(root).startswith("\\\\"):
        return root.is_dir()

    result: list[bool] = []
    done = threading.Event()

    def _probe() -> None:
        try:
            result.append(root.is_dir())
        except OSError:
            result.append(False)
        finally:
            done.set()

    threading.Thread(target=_probe, daemon=True, name="probe-5000pj-dir").start()
    if not done.wait(timeout=max(0.2, float(timeout))):
        return False
    return bool(result and result[0])
