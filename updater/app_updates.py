"""Stage, verify, activate, and roll back versioned application updates."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from core.runtime_paths import RuntimePaths
from updater.update_delivery import (
    DeltaFallbackRequired,
    DeltaPlan,
    UpdateCandidate,
    UpdateDeliveryError,
    fetch_delta_plan,
    fetch_update,
)
from updater.update_security import (
    ArtifactVerificationError,
    canonical_json_bytes,
    read_package_manifest,
    safe_extract_package,
    safe_relative_path,
    sha256_file,
    verify_manifest_files,
)

SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


class ApplicationUpdateError(ArtifactVerificationError):
    """Raised when an application update cannot be safely activated."""


def _version(value: str) -> tuple[int, int, int]:
    match = SEMVER.fullmatch(str(value))
    if not match:
        raise ApplicationUpdateError(f"Version không hợp lệ: {value}")
    return tuple(int(part) for part in match.groups())


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ApplicationUpdateError(f"Không đọc được file trạng thái: {path}") from exc
    if not isinstance(value, dict):
        raise ApplicationUpdateError(f"File trạng thái không hợp lệ: {path}")
    return value


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(canonical_json_bytes(value))
    os.replace(temporary, path)


def application_install_root(application_dir: str | os.PathLike[str]) -> Path:
    """Resolve ``<install>/apps/<version>`` to the stable launcher root."""
    version_dir = Path(application_dir).resolve()
    if version_dir.parent.name.casefold() != "apps" or not SEMVER.fullmatch(version_dir.name):
        raise ApplicationUpdateError("Auto-update chỉ chạy từ bản cài versioned qua launcher")
    return version_dir.parent.parent


def inspect_update_package(package_path: str | os.PathLike[str], *, current_version: str) -> dict[str, Any]:
    manifest = read_package_manifest(package_path)
    if _version(manifest["version"]) <= _version(current_version):
        raise ApplicationUpdateError("Package update phải mới hơn version đang chạy")
    if _version(current_version) < _version(manifest["min_app_version"]):
        raise ApplicationUpdateError("Package update yêu cầu version cũ mới hơn")
    return manifest


def stage_update(package_path: str | os.PathLike[str], app_root: str | os.PathLike[str], *, current_version: str) -> Path:
    manifest = inspect_update_package(package_path, current_version=current_version)
    root = Path(app_root).resolve()
    destination = root / "apps" / manifest["version"]
    if destination.exists():
        raise ApplicationUpdateError(f"Version đã tồn tại: {manifest['version']}")
    staging_root = root / ".staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix="update-", dir=staging_root))
    staged = temporary / "app"
    try:
        safe_extract_package(package_path, staged)
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    shutil.rmtree(temporary, ignore_errors=True)
    return destination


def _run_health_check(version_dir: Path, manifest: dict[str, Any], paths: RuntimePaths) -> None:
    executable = (version_dir / manifest["entrypoint"]).resolve()
    if version_dir.resolve() not in executable.parents or not executable.is_file():
        raise ApplicationUpdateError("Không tìm thấy executable để health-check")
    environment = os.environ.copy()
    environment["INPHIEUHIENVAT_DATA_DIR"] = str(paths.data_dir)
    environment["INPHIEUHIENVAT_OUTPUT_DIR"] = str(paths.output_dir)
    try:
        subprocess.run([str(executable), "--health-check"], check=True, cwd=str(version_dir), env=environment, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApplicationUpdateError("Version mới không vượt qua health-check") from exc


def backup_runtime_state(paths: RuntimePaths, backup_root: Path, *, target_version: str) -> Path:
    destination = backup_root / f"before-{target_version}"
    if destination.exists():
        raise ApplicationUpdateError(f"Backup đã tồn tại: {destination}")
    destination.mkdir(parents=True)
    copied: list[dict[str, Any]] = []
    try:
        if paths.registry_path.is_file():
            target_db = destination / "po_registry.db"
            source_db: sqlite3.Connection | None = None
            target_db_connection: sqlite3.Connection | None = None
            try:
                source_db = sqlite3.connect(paths.registry_path)
                target_db_connection = sqlite3.connect(target_db)
                source_db.backup(target_db_connection)
            finally:
                if target_db_connection is not None:
                    target_db_connection.close()
                if source_db is not None:
                    source_db.close()
            copied.append({"path": target_db.name, "sha256": sha256_file(target_db), "size": target_db.stat().st_size})
        for source in (paths.layout_path,):
            if source.is_file():
                target = destination / source.name
                shutil.copy2(source, target)
                copied.append({"path": target.name, "sha256": sha256_file(target), "size": target.stat().st_size})
        (destination / "backup.json").write_bytes(canonical_json_bytes({"schema": 1, "target_version": target_version, "files": copied}))
        return destination
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise


def _place_staged_file(src_path: Path, target: Path, *, allow_hardlink: bool = True) -> None:
    """Hardlink immutable files on the same NTFS volume to skip Defender copy-scan overhead, falling back to copy2."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if allow_hardlink:
        try:
            os.link(src_path, target)
            return
        except OSError:
            pass
    shutil.copy2(src_path, target)


def stage_delta_update(
    delta_plan: DeltaPlan,
    app_root: str | os.PathLike[str],
    *,
    current_version: str,
) -> Path:
    """Assemble and verify a delta-updated version directory inside .staging before promotion."""
    manifest = delta_plan.manifest
    if _version(manifest["version"]) <= _version(current_version):
        raise ApplicationUpdateError("Package update phải mới hơn version đang chạy")
    if _version(current_version) < _version(manifest["min_app_version"]):
        raise ApplicationUpdateError("Package update yêu cầu version cũ mới hơn")

    root = Path(app_root).resolve()
    destination = root / "apps" / manifest["version"]
    if destination.exists():
        raise ApplicationUpdateError(f"Version đã tồn tại: {manifest['version']}")

    staging_root = root / ".staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix="delta-", dir=staging_root))
    staged = temporary / "app"
    staged.mkdir(parents=True, exist_ok=True)
    staged_root = staged.resolve()
    try:
        file_sources: dict[str, Path] = {}
        file_sources.update(delta_plan.reused_files)
        file_sources.update(delta_plan.downloaded_files)
        for item in manifest["files"]:
            rel_str = str(item["path"])
            src_path = file_sources.get(rel_str)
            if src_path is None or not src_path.is_file():
                raise ApplicationUpdateError(f"Thiếu file nguồn trong delta plan: {rel_str}")
            relative = safe_relative_path(rel_str)
            target = (staged_root / relative).resolve()
            if staged_root not in target.parents:
                raise ApplicationUpdateError(f"Đường dẫn staging không an toàn: {rel_str}")
            _place_staged_file(src_path, target, allow_hardlink=True)

        (staged / "manifest.json").write_bytes(canonical_json_bytes(manifest))
        verify_manifest_files(manifest, staged)
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    shutil.rmtree(temporary, ignore_errors=True)
    return destination


def cleanup_update_caches(paths: RuntimePaths | None) -> None:
    """Remove temporary .updates downloads and CAS decompression cache after activation."""
    if paths is None:
        return
    downloads_dir = paths.data_dir / ".updates" / "downloads"
    if downloads_dir.is_dir():
        for stale in downloads_dir.glob("*.phieuupdate"):
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass
    cas_cache_dir = paths.data_dir / ".updates" / "cas_cache"
    if cas_cache_dir.is_dir():
        shutil.rmtree(cas_cache_dir, ignore_errors=True)


def prune_old_versions(app_root: str | os.PathLike[str], paths: RuntimePaths | None = None) -> list[str]:
    """Keep only current and previous installed versions plus matching rollback backups."""
    root = Path(app_root).resolve()
    apps_dir = root / "apps"
    if not apps_dir.is_dir():
        return []

    keep_versions: set[str] = set()
    for state_name in ("current.json", "previous.json"):
        state_file = root / state_name
        if state_file.is_file():
            try:
                ver = str(_read_json(state_file).get("version", "")).strip()
                if ver:
                    keep_versions.add(ver)
            except ApplicationUpdateError:
                pass
    if not keep_versions:
        return []

    removed: list[str] = []
    for child in list(apps_dir.iterdir()):
        if not child.is_dir() or child.name in keep_versions:
            continue
        try:
            shutil.rmtree(child, ignore_errors=False)
            removed.append(child.name)
        except OSError:
            pass

    backups_dir = root / "backups"
    if backups_dir.is_dir():
        for backup_child in list(backups_dir.iterdir()):
            if not backup_child.is_dir() or not backup_child.name.startswith("before-"):
                continue
            target_ver = backup_child.name[len("before-"):]
            if target_ver not in keep_versions:
                shutil.rmtree(backup_child, ignore_errors=True)

    cleanup_update_caches(paths)
    return removed


def activate_staged_update(
    app_root: str | os.PathLike[str],
    version: str,
    paths: RuntimePaths,
    *,
    _skip_manifest_verify: bool = False,
) -> dict[str, Any]:
    root = Path(app_root).resolve()
    version_dir = root / "apps" / version
    manifest = _read_json(version_dir / "manifest.json")
    if manifest.get("version") != version:
        raise ApplicationUpdateError("Manifest không khớp version staging")
    if not _skip_manifest_verify:
        verify_manifest_files(manifest, version_dir)
    _run_health_check(version_dir, manifest, paths)
    orphan_backup = root / "backups" / f"before-{version}"
    if orphan_backup.exists() and not (orphan_backup / "backup.json").is_file():
        shutil.rmtree(orphan_backup, ignore_errors=True)
    backup_runtime_state(paths, root / "backups", target_version=version)
    current_path = root / "current.json"
    if current_path.is_file():
        _write_json_atomic(root / "previous.json", _read_json(current_path))
    state = {
        "schema": 1,
        "version": version,
        "entrypoint": manifest["entrypoint"],
        "manifest_sha256": sha256_file(version_dir / "manifest.json"),
    }
    _write_json_atomic(current_path, state)
    return state


def install_update(package_path: str | os.PathLike[str], app_root: str | os.PathLike[str], paths: RuntimePaths, *, current_version: str) -> dict[str, Any]:
    staged: Path | None = None
    try:
        staged = stage_update(package_path, app_root, current_version=current_version)
        return activate_staged_update(app_root, staged.name, paths, _skip_manifest_verify=True)
    except Exception as exc:
        if staged is not None:
            shutil.rmtree(staged, ignore_errors=True)
        if isinstance(exc, ApplicationUpdateError):
            raise
        raise ApplicationUpdateError("Cài update không thành công") from exc


def install_delta_or_full_update(
    candidate: UpdateCandidate,
    app_root: str | os.PathLike[str],
    paths: RuntimePaths,
    *,
    current_version: str,
    defer_prune: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Prefer verified delta update from LAN CAS, falling back seamlessly to full .phieuupdate."""
    root = Path(app_root).resolve()
    if candidate.manifest_path is not None and candidate.cas_dir is not None:
        existing_roots: list[Path] = []
        cur_dir = root / "apps" / current_version
        if cur_dir.is_dir():
            existing_roots.append(cur_dir)
        prev_file = root / "previous.json"
        if prev_file.is_file():
            try:
                prev_ver = str(_read_json(prev_file).get("version", "")).strip()
                prev_dir = root / "apps" / prev_ver
                if prev_ver and prev_dir.is_dir() and prev_dir not in existing_roots:
                    existing_roots.append(prev_dir)
            except ApplicationUpdateError:
                pass

        staged: Path | None = None
        try:
            plan = fetch_delta_plan(paths, candidate, existing_roots=existing_roots)
            staged = stage_delta_update(plan, root, current_version=current_version)
            state = activate_staged_update(root, staged.name, paths, _skip_manifest_verify=True)
            if defer_prune:
                cleanup_update_caches(paths)
            else:
                prune_old_versions(root, paths)
            stats = {
                "mode": "delta",
                "reused_files": plan.reused_count,
                "downloaded_files": plan.downloaded_count,
                "downloaded_bytes": plan.downloaded_compressed_bytes,
                "uncompressed_bytes": plan.downloaded_uncompressed_bytes,
                "total_files": plan.total_files,
            }
            return state, stats
        except (DeltaFallbackRequired, UpdateDeliveryError, ArtifactVerificationError, OSError):
            if staged is not None:
                shutil.rmtree(staged, ignore_errors=True)

    package_path = fetch_update(paths, candidate)
    state = install_update(package_path, root, paths, current_version=current_version)
    if defer_prune:
        cleanup_update_caches(paths)
    else:
        prune_old_versions(root, paths)
    stats = {
        "mode": "full",
        "reused_files": 0,
        "downloaded_files": 1,
        "downloaded_bytes": int(candidate.size),
        "uncompressed_bytes": int(candidate.size),
        "total_files": 1,
    }
    return state, stats


def rollback_update(app_root: str | os.PathLike[str]) -> dict[str, Any]:
    root = Path(app_root).resolve()
    current = _read_json(root / "current.json")
    previous = _read_json(root / "previous.json")
    version_dir = root / "apps" / str(previous.get("version", ""))
    entrypoint = (version_dir / str(previous.get("entrypoint", ""))).resolve()
    if version_dir.resolve() not in entrypoint.parents or not entrypoint.is_file():
        raise ApplicationUpdateError("Version trước đó không còn executable để rollback")
    _write_json_atomic(root / "current.json", previous)
    _write_json_atomic(root / "previous.json", current)
    return previous


def launch_activated_update(app_root: str | os.PathLike[str], *, current_pid: int | None = None) -> Path:
    """Start the active version after the current process exits."""
    root = Path(app_root).resolve()
    state = _read_json(root / "current.json")
    version_dir = root / "apps" / str(state.get("version", ""))
    entrypoint = (version_dir / str(state.get("entrypoint", ""))).resolve()
    if version_dir.resolve() not in entrypoint.parents or not entrypoint.is_file():
        raise ApplicationUpdateError("Không tìm thấy executable version mới để khởi động")
    pid = int(current_pid if current_pid is not None else os.getpid())
    if pid <= 0:
        raise ApplicationUpdateError("PID hiện tại không hợp lệ")
    try:
        subprocess.Popen([str(entrypoint), "--wait-for-pid", str(pid)], cwd=str(entrypoint.parent), close_fds=True)
    except OSError as exc:
        raise ApplicationUpdateError("Không thể khởi động version mới") from exc
    return entrypoint
