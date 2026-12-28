"""Discover and cache hash-checked updates from configured LAN folders."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.runtime_paths import RuntimePaths
from updater.update_security import (
    MAX_ARTIFACT_BYTES,
    MAX_MANIFEST_BYTES,
    ArtifactVerificationError,
    read_manifest_file,
    safe_relative_path,
    sha256_file,
)

CONFIG_SCHEMA = 1
CATALOG_SCHEMA = 1
DELTA_CATALOG_SCHEMA = 1
MAX_DELTA_BLOB_BYTES = 256 * 1024 * 1024
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.phieuupdate$", re.IGNORECASE)
SOURCE_DISCOVERY_TIMEOUT_SECONDS = 3.5


class UpdateDeliveryError(ValueError):
    """Raised when an update source or its catalog is invalid."""


class DeltaFallbackRequired(UpdateDeliveryError):
    """Raised when delta metadata/CAS is unavailable or invalid and full package fallback should run."""


@dataclass(frozen=True)
class UpdateCandidate:
    version: str
    package_path: Path
    size: int
    sha256: str
    notes: str
    delta_catalog_path: Path | None = None
    manifest_path: Path | None = None
    manifest_sha256: str | None = None
    manifest_size: int | None = None
    cas_dir: Path | None = None
    min_app_version: str | None = None


@dataclass(frozen=True)
class DeltaPlan:
    version: str
    manifest: dict[str, Any]
    reused_files: dict[str, Path]
    downloaded_files: dict[str, Path]
    total_files: int
    reused_count: int
    downloaded_count: int
    downloaded_compressed_bytes: int
    downloaded_uncompressed_bytes: int


def _version(value: str) -> tuple[int, int, int]:
    match = SEMVER.fullmatch(str(value))
    if not match:
        raise UpdateDeliveryError(f"Version catalog không hợp lệ: {value}")
    return tuple(int(part) for part in match.groups())


def _read_json(path: Path, *, max_bytes: int = 256 * 1024) -> Any:
    try:
        if path.stat().st_size > max_bytes:
            raise UpdateDeliveryError(f"File cấu hình quá lớn: {path}")
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except UpdateDeliveryError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise UpdateDeliveryError(f"Không đọc được JSON: {path}") from exc


def validate_update_config(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"schema", "startup_check", "sources"}:
        raise UpdateDeliveryError("Cấu hình nguồn update không đúng schema")
    if value["schema"] != CONFIG_SCHEMA or not isinstance(value["startup_check"], bool) or not isinstance(value["sources"], list):
        raise UpdateDeliveryError("Cấu hình nguồn update không hợp lệ")
    sources: list[dict[str, object]] = []
    for item in value["sources"]:
        if not isinstance(item, dict) or set(item) != {"type", "location", "enabled"}:
            raise UpdateDeliveryError("Nguồn update không đúng schema")
        if item["type"] != "folder" or not isinstance(item["location"], str) or not item["location"].strip() or not isinstance(item["enabled"], bool):
            raise UpdateDeliveryError("Chỉ hỗ trợ nguồn update folder hợp lệ")
        sources.append({"type": "folder", "location": item["location"].strip(), "enabled": item["enabled"]})
    return {"schema": CONFIG_SCHEMA, "startup_check": value["startup_check"], "sources": sources}


def company_policy_config_path() -> Path:
    program_data = os.environ.get("PROGRAMDATA", "").strip()
    if program_data:
        return Path(program_data) / "InPhieuHienVat" / "update_sources.json"
    return Path(r"C:\ProgramData\InPhieuHienVat\update_sources.json")


def load_update_config(paths: RuntimePaths) -> dict[str, Any]:
    default_path = paths.bundle_dir / "update_sources.default.json"
    selected = validate_update_config(_read_json(default_path))
    override = paths.data_dir / "update_sources.json"
    if override.is_file():
        selected = validate_update_config(_read_json(override))
    policy = company_policy_config_path()
    if policy.is_file():
        selected = validate_update_config(_read_json(policy))
    return selected



def current_release_version(paths: RuntimePaths) -> str:
    metadata = _read_json(paths.bundle_dir / "release.json")
    version = str(metadata.get("version", ""))
    _version(version)
    return version


def save_update_config(paths: RuntimePaths, value: Any) -> Path:
    config = validate_update_config(value)
    destination = paths.data_dir / "update_sources.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, destination)
    return destination


def _catalog(value: Any) -> tuple[str, str, int, str, str]:
    required = {"schema", "channel", "version", "package", "sha256", "size", "notes"}
    if not isinstance(value, dict) or set(value) != required or value["schema"] != CATALOG_SCHEMA:
        raise UpdateDeliveryError("latest.json không đúng schema")
    package = value["package"]
    version = str(value["version"])
    digest = value["sha256"]
    size = value["size"]
    notes = value["notes"]
    _version(version)
    if not isinstance(package, str) or not PACKAGE_NAME.fullmatch(package):
        raise UpdateDeliveryError("Tên package trong latest.json không an toàn")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest.casefold()):
        raise UpdateDeliveryError("SHA-256 trong latest.json không hợp lệ")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_ARTIFACT_BYTES:
        raise UpdateDeliveryError("Kích thước package trong latest.json không hợp lệ")
    if not isinstance(value["channel"], str) or not isinstance(notes, str) or len(notes) > 2000:
        raise UpdateDeliveryError("Channel hoặc release note không hợp lệ")
    return package, version, size, digest.casefold(), notes


def _delta_catalog(value: Any, folder: Path) -> dict[str, Any]:
    required = {
        "schema",
        "channel",
        "version",
        "min_app_version",
        "manifest_file",
        "manifest_sha256",
        "manifest_size",
        "cas_dir",
        "notes",
    }
    if not isinstance(value, dict) or set(value) != required or value["schema"] != DELTA_CATALOG_SCHEMA:
        raise UpdateDeliveryError("latest.delta.json không đúng schema")
    version = str(value["version"])
    min_app_version = str(value["min_app_version"])
    _version(version)
    _version(min_app_version)

    try:
        manifest_rel = Path(str(safe_relative_path(str(value["manifest_file"]))))
        cas_rel = Path(str(safe_relative_path(str(value["cas_dir"]))))
    except ArtifactVerificationError as exc:
        raise UpdateDeliveryError(f"Đường dẫn delta không an toàn: {exc}") from exc
    if manifest_rel.suffix.casefold() != ".json":
        raise UpdateDeliveryError("Tên manifest_file trong latest.delta.json phải là .json")

    digest = value["manifest_sha256"]
    size = value["manifest_size"]
    notes = value["notes"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest.casefold()):
        raise UpdateDeliveryError("manifest_sha256 trong latest.delta.json không hợp lệ")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_MANIFEST_BYTES:
        raise UpdateDeliveryError("manifest_size trong latest.delta.json không hợp lệ")
    if not isinstance(value["channel"], str) or not isinstance(notes, str) or len(notes) > 2000:
        raise UpdateDeliveryError("Channel hoặc notes trong latest.delta.json không hợp lệ")

    folder_root = folder.resolve()
    manifest_path = (folder_root / manifest_rel).resolve()
    cas_dir = (folder_root / cas_rel).resolve()
    if folder_root not in manifest_path.parents or folder_root not in cas_dir.parents:
        raise UpdateDeliveryError("Đường dẫn delta vượt ra ngoài thư mục phát hành")

    return {
        "version": version,
        "min_app_version": min_app_version,
        "manifest_path": manifest_path,
        "manifest_sha256": digest.casefold(),
        "manifest_size": size,
        "cas_dir": cas_dir,
        "notes": notes,
    }


def _discover_from_folder(folder: Path, current_version: str) -> UpdateCandidate | None:
    """Return a newer catalog candidate without hashing its full package.

    Discovery runs every time the application starts. Hashing a large update
    package over a LAN share here can exceed the probe timeout and hide a real
    update. ``fetch_update`` / ``fetch_delta_plan`` perform full SHA-256 checks
    after the user accepts the update and before staging/activation.
    """
    package_name, version, size, digest, notes = _catalog(_read_json(folder / "latest.json"))
    package = folder / package_name
    if not (package.is_file() and package.stat().st_size == size and _version(version) > _version(current_version)):
        return None

    delta_path = folder / "latest.delta.json"
    if delta_path.is_file():
        try:
            delta_meta = _delta_catalog(_read_json(delta_path, max_bytes=256 * 1024), folder)
            if (
                delta_meta["version"] == version
                and _version(current_version) >= _version(delta_meta["min_app_version"])
                and delta_meta["manifest_path"].is_file()
                and delta_meta["manifest_path"].stat().st_size == delta_meta["manifest_size"]
                and delta_meta["cas_dir"].is_dir()
            ):
                return UpdateCandidate(
                    version=version,
                    package_path=package,
                    size=size,
                    sha256=digest,
                    notes=notes,
                    delta_catalog_path=delta_path,
                    manifest_path=delta_meta["manifest_path"],
                    manifest_sha256=delta_meta["manifest_sha256"],
                    manifest_size=delta_meta["manifest_size"],
                    cas_dir=delta_meta["cas_dir"],
                    min_app_version=delta_meta["min_app_version"],
                )
        except (OSError, UpdateDeliveryError, ValueError):
            pass

    return UpdateCandidate(version=version, package_path=package, size=size, sha256=digest, notes=notes)


def _discover_from_folder_with_timeout(folder: Path, current_version: str) -> UpdateCandidate | None:
    """Bound a potentially stalled UNC probe without blocking the UI worker."""
    result: list[UpdateCandidate | None] = []
    completed = threading.Event()

    def probe() -> None:
        try:
            result.append(_discover_from_folder(folder, current_version))
        except (OSError, UpdateDeliveryError, ValueError):
            result.append(None)
        finally:
            completed.set()

    threading.Thread(target=probe, daemon=True, name="inphieuhienvat-update-probe").start()
    if not completed.wait(SOURCE_DISCOVERY_TIMEOUT_SECONDS):
        return None
    return result[0] if result else None


def discover_update(paths: RuntimePaths, *, current_version: str) -> UpdateCandidate | None:
    config = load_update_config(paths)
    candidates: list[UpdateCandidate] = []
    for source in config["sources"]:
        if not source["enabled"]:
            continue
        candidate = _discover_from_folder_with_timeout(
            Path(str(source["location"])).expanduser(),
            current_version,
        )
        if candidate is not None:
            candidates.append(candidate)
    return max(candidates, key=lambda item: _version(item.version), default=None)


def fetch_update(paths: RuntimePaths, candidate: UpdateCandidate) -> Path:
    cache = paths.data_dir / ".updates" / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    destination = cache / f"InPhieuHienVat-{candidate.version}.phieuupdate"
    descriptor, temporary_name = tempfile.mkstemp(prefix="download-", suffix=".tmp", dir=cache)
    os.close(descriptor)
    temporary = Path(temporary_name)
    copied = 0
    try:
        with candidate.package_path.open("rb") as source, temporary.open("wb") as target:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                copied += len(block)
                if copied > MAX_ARTIFACT_BYTES:
                    raise UpdateDeliveryError("Package tải về vượt giới hạn dung lượng")
                target.write(block)
        if copied != candidate.size or sha256_file(temporary) != candidate.sha256:
            raise UpdateDeliveryError("Hash hoặc kích thước package tải về không khớp latest.json")
        os.replace(temporary, destination)
        return destination
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _find_reusable_local_file(
    rel_path: str,
    expected_sha: str,
    expected_size: int,
    valid_roots: list[Path],
    size_index: dict[int, list[Path]] | None,
) -> Path | None:
    # Fast path: same relative path under current/previous app bundle
    for root in valid_roots:
        candidate = root / Path(rel_path)
        try:
            if candidate.is_file() and candidate.stat().st_size == expected_size:
                if sha256_file(candidate) == expected_sha:
                    return candidate
        except OSError:
            continue

    # Fallback path: moved file across bundle layout with matching size + real SHA-256
    if size_index is None:
        return None
    for candidate in size_index.get(expected_size, ()):
        try:
            if candidate.is_file() and sha256_file(candidate) == expected_sha:
                return candidate
        except OSError:
            continue
    return None


def _decompress_verified_cas_blob(
    blob_path: Path,
    cas_cache_dir: Path,
    expected_sha: str,
    expected_size: int,
) -> tuple[Path, int]:
    """Stream-decompress a CAS .zlib blob with strict size and SHA-256 checks."""
    cached_bin = cas_cache_dir / f"{expected_sha}.bin"
    try:
        if cached_bin.is_file() and cached_bin.stat().st_size == expected_size:
            if sha256_file(cached_bin) == expected_sha:
                return cached_bin, 0
    except OSError:
        pass

    if not blob_path.is_file():
        raise DeltaFallbackRequired(f"Thiếu blob CAS cho file hash {expected_sha[:12]}")
    blob_size = blob_path.stat().st_size
    if blob_size <= 0 or blob_size > MAX_DELTA_BLOB_BYTES:
        raise DeltaFallbackRequired(f"Kích thước blob CAS bất thường: {blob_size}")

    import hashlib

    descriptor, tmp_name = tempfile.mkstemp(prefix="cas-", suffix=".tmp", dir=cas_cache_dir)
    os.close(descriptor)
    temporary = Path(tmp_name)
    decomp = zlib.decompressobj()
    digest = hashlib.sha256()
    written = 0
    try:
        with blob_path.open("rb") as src, temporary.open("wb") as dst:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                out = decomp.decompress(chunk, max_length=max(1, expected_size - written + 1024))
                if decomp.unconsumed_tail:
                    raise DeltaFallbackRequired("Dữ liệu giải nén CAS vượt kích thước khai báo")
                if out:
                    written += len(out)
                    if written > expected_size or written > MAX_ARTIFACT_BYTES:
                        raise DeltaFallbackRequired("Kích thước file sau giải nén vượt giới hạn")
                    digest.update(out)
                    dst.write(out)
            tail = decomp.flush()
            if tail:
                written += len(tail)
                if written > expected_size or written > MAX_ARTIFACT_BYTES:
                    raise DeltaFallbackRequired("Kích thước flush sau giải nén vượt giới hạn")
                digest.update(tail)
                dst.write(tail)
            if not decomp.eof:
                raise DeltaFallbackRequired(f"Luồng zlib CAS chưa kết thúc hoàn chỉnh: {blob_path.name}")

        if written != expected_size or digest.hexdigest() != expected_sha:
            raise DeltaFallbackRequired(f"Hash/size sau giải nén blob CAS {expected_sha[:12]} không khớp")
        os.replace(temporary, cached_bin)
        return cached_bin, blob_size
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def fetch_delta_plan(
    paths: RuntimePaths,
    candidate: UpdateCandidate,
    *,
    existing_roots: list[Path] | None = None,
) -> DeltaPlan:
    """Resolve and verify all target files via local CAS reuse + compressed delta blob download."""
    if (
        candidate.manifest_path is None
        or candidate.cas_dir is None
        or not candidate.manifest_sha256
        or not candidate.manifest_size
    ):
        raise DeltaFallbackRequired("Release không có metadata delta hợp lệ.")

    try:
        manifest = read_manifest_file(
            candidate.manifest_path,
            expected_sha256=candidate.manifest_sha256,
            expected_size=candidate.manifest_size,
        )
    except ArtifactVerificationError as exc:
        raise DeltaFallbackRequired(f"Manifest delta không hợp lệ: {exc}") from exc

    if manifest["version"] != candidate.version:
        raise DeltaFallbackRequired("Version trong manifest delta không khớp catalog")

    cas_root = candidate.cas_dir.resolve()
    if not cas_root.is_dir():
        raise DeltaFallbackRequired(f"Không truy cập được thư mục CAS: {cas_root}")

    valid_roots = [Path(r).resolve() for r in (existing_roots or []) if Path(r).is_dir()]
    size_index: dict[int, list[Path]] = {}
    for root in valid_roots:
        for entry in root.rglob("*"):
            if entry.is_file() and entry.name != "manifest.json":
                try:
                    size_index.setdefault(entry.stat().st_size, []).append(entry)
                except OSError:
                    continue

    cas_cache_dir = paths.data_dir / ".updates" / "cas_cache"
    cas_cache_dir.mkdir(parents=True, exist_ok=True)

    reused_files: dict[str, Path] = {}
    downloaded_files: dict[str, Path] = {}
    downloaded_blobs: dict[str, Path] = {}
    compressed_bytes = 0
    uncompressed_bytes = 0

    for item in manifest["files"]:
        rel_path = str(item["path"])
        expected_sha = str(item["sha256"]).casefold()
        expected_size = int(item["size"])

        local_match = _find_reusable_local_file(
            rel_path, expected_sha, expected_size, valid_roots, size_index
        )
        if local_match is not None:
            reused_files[rel_path] = local_match
            continue

        if expected_sha in downloaded_blobs:
            downloaded_files[rel_path] = downloaded_blobs[expected_sha]
            uncompressed_bytes += expected_size
            continue

        blob_path = (cas_root / expected_sha[:2] / f"{expected_sha}.zlib").resolve()
        if cas_root not in blob_path.parents:
            raise DeltaFallbackRequired(f"Đường dẫn blob CAS không an toàn: {blob_path}")

        try:
            cached_bin, blob_dl_bytes = _decompress_verified_cas_blob(
                blob_path, cas_cache_dir, expected_sha, expected_size
            )
        except DeltaFallbackRequired:
            raise
        except (OSError, zlib.error, ArtifactVerificationError) as exc:
            raise DeltaFallbackRequired(f"Lỗi tải/giải nén blob CAS {expected_sha[:12]}: {exc}") from exc

        downloaded_blobs[expected_sha] = cached_bin
        downloaded_files[rel_path] = cached_bin
        compressed_bytes += blob_dl_bytes
        uncompressed_bytes += expected_size

    return DeltaPlan(
        version=candidate.version,
        manifest=manifest,
        reused_files=reused_files,
        downloaded_files=downloaded_files,
        total_files=len(manifest["files"]),
        reused_count=len(reused_files),
        downloaded_count=len(downloaded_files),
        downloaded_compressed_bytes=compressed_bytes,
        downloaded_uncompressed_bytes=uncompressed_bytes,
    )
