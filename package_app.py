"""Build the versioned onedir bundle consumed by Inno Setup and the updater."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001, S110
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001, S110
            pass


PROJECT_ROOT = Path(__file__).resolve().parent
APP_NAME = "InPhieuHienVat"
LAUNCHER_NAME = "InPhieuHienVat_Launcher"
APP_ENTRYPOINT = f"{APP_NAME}.exe"
APP_DIST = PROJECT_ROOT / "dist" / APP_NAME
LAUNCHER_DIST = PROJECT_ROOT / "dist" / LAUNCHER_NAME
RELEASE_ARTIFACTS = PROJECT_ROOT / "release_artifacts"
INSTALL_BUNDLE = RELEASE_ARTIFACTS / "install_bundle"
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")

DEFAULT_LAN_SETUP_DIR = r"\\fstvn01\Data\00_KDTVN Common(KDTVN共通)\⑤Production Engineering(製造技術)\Hang muc can luu\Vinh\PMintemEDI"
DEFAULT_LAN_UPDATE_DIR = r"\\fstvn01\Data\00_KDTVN Common(KDTVN共通)\⑤Production Engineering(製造技術)\Hang muc can luu\Vinh\PMintemEDI\release_update"


def _release() -> dict[str, Any]:
    value = json.loads((PROJECT_ROOT / "release.json").read_text(encoding="utf-8-sig"))
    version = str(value.get("version", ""))
    if not SEMVER.fullmatch(version):
        raise ValueError("release.json phải có version dạng major.minor.patch")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inventory(root: Path) -> list[dict[str, object]]:
    files: list[dict[str, object]] = []
    for path in sorted(item for item in root.rglob("*") if item.is_file() and item.name != "manifest.json"):
        files.append(
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": _sha256(path),
                "size": path.stat().st_size,
            }
        )
    if not files:
        raise RuntimeError(f"Bundle rỗng: {root}")
    return files


def _remove_disallowed_bundle_files(root: Path) -> None:
    """Remove metadata files whose paths are rejected by the secure updater."""
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            path.unlink()


def _validate_app_dist(root: Path) -> None:
    # PyInstaller --onedir keeps application resources under _internal while
    # the executable stays at the bundle root.  Keep this validation aligned
    # with runtime_paths.bundle_dir(), which resolves to sys._MEIPASS.
    resource_root = root / "_internal"
    required = [
        root / APP_ENTRYPOINT,
        resource_root / "template.pdf",
        resource_root / "layout_config.json",
        resource_root / "release.json",
        resource_root / "update_sources.default.json",
        resource_root / "assets" / "user_guide" / "huong_dan_su_dung.html",
        resource_root / "assets" / "user_guide" / "Huong_Dan_Su_Dung_InPhieuHienVat.pdf",
    ]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError("Bundle app thiếu file bắt buộc:\n- " + "\n- ".join(missing))


UNUSED_APP_EXCLUDES = [
    "pytest",
    "_pytest",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "pyarrow",
    "pandas",
    "matplotlib",
]

UNUSED_LAUNCHER_EXCLUDES = [
    *UNUSED_APP_EXCLUDES,
    "sv_ttk",
    "customtkinter",
    "reportlab",
    "fitz",
    "pymupdf",
    "PIL",
    "openpyxl",
    "qrcode",
]


def _run_pyinstaller(
    script: Path,
    name: str,
    *,
    add_data: list[Path],
    console: bool,
    icon: Path,
    noarchive: bool = False,
    exclude_modules: list[str] | None = None,
    include_app_hooks: bool = True,
) -> Path:
    arguments = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--noupx",
        "--onedir",
        "--name",
        name,
        "--distpath",
        str(PROJECT_ROOT / "dist"),
        "--workpath",
        str(PROJECT_ROOT / "build" / name),
        "--specpath",
        str(PROJECT_ROOT / "build" / "specs"),
        "--icon",
        str(icon),
    ]
    if noarchive:
        arguments.extend(["--debug", "noarchive"])
    for mod in exclude_modules or []:
        arguments.extend(["--exclude-module", mod])
    if include_app_hooks:
        arguments.extend(
            [
                "--collect-data",
                "sv_ttk",
                "--collect-submodules",
                "reportlab.graphics.barcode",
                "--hidden-import",
                "reportlab.graphics.barcode.code128",
                "--hidden-import",
                "reportlab.graphics.barcode.code93",
                "--hidden-import",
                "reportlab.graphics.barcode.common",
                "--hidden-import",
                "reportlab.graphics.barcode.eanbc",
                "--hidden-import",
                "reportlab.graphics.barcode.usps",
                "--hidden-import",
                "reportlab.graphics.barcode.widgets",
            ]
        )
    arguments.append("--console" if console else "--windowed")
    for path in add_data:
        if path.is_dir():
            rel_dest = path.relative_to(PROJECT_ROOT).as_posix()
            arguments.extend(["--add-data", f"{path}{os.pathsep}{rel_dest}"])
        else:
            arguments.extend(["--add-data", f"{path}{os.pathsep}."])
    arguments.append(str(script))
    subprocess.run(arguments, check=True, cwd=str(PROJECT_ROOT))
    return PROJECT_ROOT / "dist" / name


def build_application() -> Path:
    icon = PROJECT_ROOT / "app_icon.ico"
    assets = [
        PROJECT_ROOT / "template.pdf",
        PROJECT_ROOT / "layout_config.json",
        PROJECT_ROOT / "release.json",
        PROJECT_ROOT / "update_sources.default.json",
        icon,
    ]
    if (PROJECT_ROOT / "DummySlip.xlsx").is_file():
        assets.append(PROJECT_ROOT / "DummySlip.xlsx")
    if (PROJECT_ROOT / "letter_explanation.png").is_file():
        assets.append(PROJECT_ROOT / "letter_explanation.png")
    user_guide_dir = PROJECT_ROOT / "assets" / "user_guide"
    if user_guide_dir.is_dir():
        assets.append(user_guide_dir)
    root = _run_pyinstaller(
        PROJECT_ROOT / "slip_printer_app.py",
        APP_NAME,
        add_data=assets,
        console=False,
        icon=icon,
        noarchive=True,
        exclude_modules=UNUSED_APP_EXCLUDES,
        include_app_hooks=True,
    )
    _remove_disallowed_bundle_files(root)
    _validate_app_dist(root)
    return root


def build_launcher() -> Path:
    icon = PROJECT_ROOT / "app_icon.ico"
    root = _run_pyinstaller(
        PROJECT_ROOT / "updater" / "update_launcher.py",
        LAUNCHER_NAME,
        add_data=[],
        console=True,
        icon=icon,
        noarchive=False,
        exclude_modules=UNUSED_LAUNCHER_EXCLUDES,
        include_app_hooks=False,
    )
    _remove_disallowed_bundle_files(root)
    return root


def _smoke_health(executable: Path, *, app_root: Path | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="inphieuhienvat-health-") as temp:
        temp_root = Path(temp)
        environment = os.environ.copy()
        environment["INPHIEUHIENVAT_DATA_DIR"] = str(temp_root / "data")
        environment["INPHIEUHIENVAT_OUTPUT_DIR"] = str(temp_root / "output")
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUTF8"] = "1"
        command = [str(executable)]
        if app_root is not None:
            command.extend(["--app-root", str(app_root)])
        command.append("--health-check")
        subprocess.run(command, check=True, cwd=str(executable.parent), env=environment, timeout=180)


def _validate_inno_version(version: str) -> None:
    script = PROJECT_ROOT / "installer" / "InPhieuHienVat.iss"
    if not script.is_file():
        raise FileNotFoundError(f"Thiếu Inno Setup script: {script}")
    text = script.read_text(encoding="utf-8")
    if f'#define AppVersion "{version}"' not in text:
        raise RuntimeError("Version trong installer/InPhieuHienVat.iss không khớp release.json")


def assemble_install_bundle(app_dist: Path, launcher_dist: Path) -> Path:
    release = _release()
    version = str(release["version"])
    if INSTALL_BUNDLE.exists():
        shutil.rmtree(INSTALL_BUNDLE)
    version_dir = INSTALL_BUNDLE / "apps" / version
    shutil.copytree(app_dist, version_dir)
    shutil.copytree(launcher_dist, INSTALL_BUNDLE, dirs_exist_ok=True)
    manifest = {
        "schema": 1,
        "kind": "application",
        "id": APP_NAME,
        "version": version,
        "min_app_version": "0.1.0",
        "entrypoint": APP_ENTRYPOINT,
        "files": _inventory(version_dir),
    }
    manifest_path = version_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    current = {
        "schema": 1,
        "version": version,
        "entrypoint": APP_ENTRYPOINT,
        "manifest_sha256": _sha256(manifest_path),
    }
    (INSTALL_BUNDLE / "current.json").write_text(
        json.dumps(current, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    return INSTALL_BUNDLE


def find_iscc() -> Path | None:
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return Path(found)
    candidates = [
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe")),
        Path(os.path.expandvars(r"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe")),
        Path(os.path.expandvars(r"%ProgramFiles%\Inno Setup 6\ISCC.exe")),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def compile_installer(iss_path: Path | None = None) -> Path | None:
    target_iss = iss_path or (PROJECT_ROOT / "installer" / "InPhieuHienVat.iss")
    if not target_iss.is_file():
        raise FileNotFoundError(f"Không tìm thấy file Inno Setup script: {target_iss}")
    iscc = find_iscc()
    if iscc is None:
        print("Inno Setup compiler (ISCC.exe) không tìm thấy trên máy tính; bỏ qua bước tạo file Setup.exe.")
        return None
    print(f"Đang biên dịch installer với {iscc}...")
    subprocess.run([str(iscc), str(target_iss)], check=True, cwd=str(PROJECT_ROOT))
    release = _release()
    setup_exe = RELEASE_ARTIFACTS / f"InPhieuHienVat_Setup_{release['version']}.exe"
    if setup_exe.is_file():
        print(f"Đã tạo thành công bộ cài đặt: {setup_exe}")
        return setup_exe
    return None


def package(*, compile_iss: bool = True) -> Path:
    release = _release()
    _validate_inno_version(str(release["version"]))
    app_dist = build_application()
    _smoke_health(app_dist / APP_ENTRYPOINT)
    launcher_dist = build_launcher()
    bundle = assemble_install_bundle(app_dist, launcher_dist)
    _smoke_health(bundle / f"{LAUNCHER_NAME}.exe", app_root=bundle)
    print(f"Đã tạo gói cài đặt: {bundle}")
    if compile_iss:
        compile_installer()
    return bundle


def build_update_package(app_dist: Path, output_path: Path, *, min_app_version: str) -> Path:
    release = _release()
    version = str(release["version"])
    if not SEMVER.fullmatch(min_app_version):
        raise ValueError("min_app_version phải có dạng major.minor.patch")
    _validate_app_dist(app_dist)
    manifest = {
        "schema": 1,
        "kind": "application",
        "id": APP_NAME,
        "version": version,
        "min_app_version": min_app_version,
        "entrypoint": APP_ENTRYPOINT,
        "files": _inventory(app_dist),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
            for item in manifest["files"]:
                archive.write(app_dist / Path(str(item["path"])), str(item["path"]))
        os.replace(temporary, output_path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return output_path


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 8, delay: float = 0.25) -> None:
    """Retry os.replace briefly when SMB/Windows Defender transiently locks a newly written file."""
    last_exc: Exception | None = None
    for idx in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_exc = exc
            if idx + 1 >= attempts:
                break
            time.sleep(delay * (idx + 1))
    if last_exc is not None:
        raise last_exc


def _atomic_write_bytes(destination: Path, data: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(destination.suffix + ".part")
    try:
        tmp.write_bytes(data)
        _replace_with_retry(tmp, destination)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def build_delta_artifacts(
    app_dist: Path,
    delta_root: Path,
    *,
    min_app_version: str,
    notes: str = "",
) -> dict[str, Any]:
    """Generate CAS .zlib blobs, version manifest, and latest.delta.json for delta updates."""
    release = _release()
    version = str(release["version"])
    if not SEMVER.fullmatch(min_app_version):
        raise ValueError("min_app_version phải có dạng major.minor.patch")
    _validate_app_dist(app_dist)

    inventory = _inventory(app_dist)
    manifest = {
        "schema": 1,
        "kind": "application",
        "id": APP_NAME,
        "version": version,
        "min_app_version": min_app_version,
        "entrypoint": APP_ENTRYPOINT,
        "files": inventory,
    }
    manifest_rel = Path("manifests") / f"{APP_NAME}-{version}.manifest.json"
    manifest_path = delta_root / manifest_rel
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    _atomic_write_bytes(manifest_path, manifest_bytes)

    cas_rel = Path("cas") / "sha256"
    cas_root = delta_root / cas_rel
    seen_hashes: set[str] = set()
    new_blobs = 0
    total_cas_bytes = 0
    for item in inventory:
        digest = str(item["sha256"]).casefold()
        rel = Path(str(item["path"]))
        if digest in seen_hashes:
            continue
        seen_hashes.add(digest)
        blob_path = cas_root / digest[:2] / f"{digest}.zlib"
        if blob_path.is_file() and blob_path.stat().st_size > 0:
            total_cas_bytes += blob_path.stat().st_size
            continue
        compressed = zlib.compress((app_dist / rel).read_bytes(), level=6)
        _atomic_write_bytes(blob_path, compressed)
        new_blobs += 1
        total_cas_bytes += len(compressed)

    delta_catalog_path = delta_root / "latest.delta.json"
    delta_payload = {
        "schema": 1,
        "channel": str(release["channel"]),
        "version": version,
        "min_app_version": min_app_version,
        "manifest_file": manifest_rel.as_posix(),
        "manifest_sha256": _sha256(manifest_path),
        "manifest_size": manifest_path.stat().st_size,
        "cas_dir": cas_rel.as_posix(),
        "notes": notes,
    }
    _atomic_write_bytes(
        delta_catalog_path,
        (json.dumps(delta_payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    return {
        "manifest_path": manifest_path,
        "cas_root": cas_root,
        "delta_catalog_path": delta_catalog_path,
        "unique_blobs": len(seen_hashes),
        "new_blobs": new_blobs,
        "total_cas_bytes": total_cas_bytes,
    }


def verify_writable_share(folder: Path) -> None:
    """Verify write access on the target LAN share before publishing."""
    folder.mkdir(parents=True, exist_ok=True)
    probe_name = f".probe_{os.getpid()}_{int(time.time())}.tmp"
    probe_file = folder / probe_name
    try:
        probe_file.write_text("ok", encoding="utf-8")
        if probe_file.read_text(encoding="utf-8") != "ok":
            raise RuntimeError(f"Không thể đọc lại probe file trên LAN: {folder}")
    except Exception as exc:
        raise RuntimeError(f"Không có quyền ghi trên thư mục LAN: {folder}") from exc
    finally:
        probe_file.unlink(missing_ok=True)


def _archive_older_artifacts(publish_dir: Path, *, keep_name: str, glob_pattern: str) -> None:
    """Move older Setup (.exe) or Update (.phieuupdate) artifacts in publish_dir into publish_dir / 'old'."""
    old_dir = publish_dir / "old"
    try:
        for existing in publish_dir.glob(glob_pattern):
            if not existing.is_file() or existing.name == keep_name:
                continue
            old_dir.mkdir(parents=True, exist_ok=True)
            target = old_dir / existing.name
            try:
                os.replace(existing, target)
            except OSError:
                shutil.copy2(existing, target)
                existing.unlink(missing_ok=True)
            print(f"Đã chuyển bản cũ vào thư mục lưu trữ old: {target}")
    except OSError as exc:
        print(f"Cảnh báo: Không thể dọn dẹp phiên bản cũ trong {publish_dir}: {exc}")


def publish_setup(setup_exe: Path, publish_dir: Path, *, force: bool = False) -> Path:
    """Publish Setup installer (.exe) to the LAN software directory using atomic .part copy."""
    if not setup_exe.is_file():
        raise FileNotFoundError(f"Không tìm thấy file Setup để phát hành: {setup_exe}")
    verify_writable_share(publish_dir)
    destination = publish_dir / setup_exe.name
    need_copy = True
    if destination.is_file():
        if _sha256(destination) == _sha256(setup_exe):
            print(f"Setup {setup_exe.name} đã tồn tại trên LAN với hash trùng khớp; bỏ qua copy.")
            need_copy = False
        elif not force:
            raise RuntimeError(f"Setup {setup_exe.name} đã tồn tại trên LAN nhưng khác hash! Dừng để tránh ghi đè artifact lịch sử.")
        else:
            print(f"Ghi đè Setup {setup_exe.name} trên LAN theo cờ --force.")
    if need_copy:
        _copy_file_atomic(setup_exe, destination)
        if _sha256(destination) != _sha256(setup_exe):
            raise RuntimeError("Xác minh Setup trên LAN sau khi rename không khớp")
    _archive_older_artifacts(publish_dir, keep_name=destination.name, glob_pattern=f"{APP_NAME}_Setup_*.exe")
    return destination


def _copy_file_atomic(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    try:
        shutil.copyfile(src, part)
        if _sha256(src) != _sha256(part) or part.stat().st_size != src.stat().st_size:
            raise RuntimeError(f"Hash hoặc kích thước khi copy lên LAN không khớp: {src.name}")
        _replace_with_retry(part, dst)
    except Exception:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _publish_delta_artifacts(
    local_delta_root: Path,
    publish_dir: Path,
    *,
    notes: str,
    force: bool = False,
) -> Path | None:
    delta_catalog_src = local_delta_root / "latest.delta.json"
    if not delta_catalog_src.is_file():
        return None
    delta_meta = json.loads(delta_catalog_src.read_text(encoding="utf-8-sig"))
    manifest_rel = Path(str(delta_meta["manifest_file"]))
    manifest_src = local_delta_root / manifest_rel
    if not manifest_src.is_file():
        return None

    manifest = json.loads(manifest_src.read_text(encoding="utf-8-sig"))
    cas_src_root = local_delta_root / Path(str(delta_meta["cas_dir"]))
    cas_dst_root = publish_dir / Path(str(delta_meta["cas_dir"]))

    seen: set[str] = set()
    for item in manifest["files"]:
        digest = str(item["sha256"]).casefold()
        if digest in seen:
            continue
        seen.add(digest)
        src_blob = cas_src_root / digest[:2] / f"{digest}.zlib"
        dst_blob = cas_dst_root / digest[:2] / f"{digest}.zlib"
        if src_blob.is_file() and dst_blob.is_file() and dst_blob.stat().st_size == src_blob.stat().st_size:
            if not force or _sha256(dst_blob) == _sha256(src_blob):
                continue
        if src_blob.is_file():
            _copy_file_atomic(src_blob, dst_blob)

    dst_manifest = publish_dir / manifest_rel
    if not dst_manifest.is_file() or _sha256(dst_manifest) != _sha256(manifest_src) or force:
        _copy_file_atomic(manifest_src, dst_manifest)

    delta_payload = dict(delta_meta)
    delta_payload["notes"] = notes
    dst_delta_catalog = publish_dir / "latest.delta.json"
    _atomic_write_bytes(
        dst_delta_catalog,
        (json.dumps(delta_payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    return dst_delta_catalog


def publish_update(
    package_path: Path,
    publish_dir: Path,
    *,
    notes: str,
    force: bool = False,
    delta_root: Path | None = None,
) -> tuple[Path, Path]:
    release = _release()
    if package_path.suffix.casefold() != ".phieuupdate" or not package_path.is_file():
        raise ValueError("Không tìm thấy package .phieuupdate hợp lệ")
    if len(notes) > 2000:
        raise ValueError("Release note dài quá 2000 ký tự")
    verify_writable_share(publish_dir)
    destination = publish_dir / package_path.name
    need_copy = True
    if destination.is_file():
        if _sha256(destination) == _sha256(package_path):
            print(f"Package {package_path.name} đã tồn tại trên LAN với hash trùng khớp.")
            need_copy = False
        else:
            if not force:
                raise RuntimeError(f"Package {destination.name} đã tồn tại trên LAN nhưng khác hash! Dừng để tránh ghi đè artifact lịch sử.")
            print(f"Ghi đè Package {destination.name} trên LAN theo cờ --force.")
    if need_copy:
        _copy_file_atomic(package_path, destination)

    delta_source = delta_root if delta_root is not None else package_path.parent
    published_delta = _publish_delta_artifacts(delta_source, publish_dir, notes=notes, force=force)
    if published_delta is not None:
        print(f"Đã phát hành delta catalog: {published_delta}")

    catalog = publish_dir / "latest.json"
    payload = {
        "schema": 1,
        "channel": str(release["channel"]),
        "version": str(release["version"]),
        "package": destination.name,
        "sha256": _sha256(destination),
        "size": destination.stat().st_size,
        "notes": notes,
    }
    _atomic_write_bytes(catalog, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    _archive_older_artifacts(publish_dir, keep_name=destination.name, glob_pattern=f"{APP_NAME}-*.phieuupdate")
    return destination, catalog


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Đóng gói In Phiếu Hiện Vật")
    parser.add_argument("--build-update", action="store_true")
    parser.add_argument("--min-app-version")
    parser.add_argument("--publish-dir", help="Thư mục phát hành package auto-update (.phieuupdate + latest.json)")
    parser.add_argument("--publish-setup-dir", help="Thư mục phát hành Setup installer (.exe) lên LAN")
    parser.add_argument("--publish-lan", action="store_true", help="Tự động phát hành cả Setup và Update lên các thư mục LAN chuẩn của KDTVN")
    parser.add_argument("--release-notes", default="")
    parser.add_argument("--compile-installer", action="store_true", help="Chỉ chạy bước biên dịch Inno Setup (.iss)")
    parser.add_argument("--no-installer", action="store_true", help="Bỏ qua bước gọi Inno Setup khi đóng gói")
    parser.add_argument("--force", action="store_true", help="Cho phép ghi đè artifact nếu đã tồn tại trên LAN")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.compile_installer:
        compile_installer()
        return 0
    if not args.build_update:
        bundle = package(compile_iss=not args.no_installer)
        if args.publish_lan or args.publish_setup_dir:
            setup_dir = Path(args.publish_setup_dir or DEFAULT_LAN_SETUP_DIR)
            release = _release()
            setup_exe = RELEASE_ARTIFACTS / f"{APP_NAME}_Setup_{release['version']}.exe"
            if setup_exe.is_file():
                published_setup = publish_setup(setup_exe, setup_dir, force=args.force)
                print(f"Đã phát hành Setup lên LAN: {published_setup}")
        return 0
    if not args.min_app_version:
        raise SystemExit("Thiếu --min-app-version khi tạo update")
    bundle = package(compile_iss=not args.no_installer)
    release = _release()
    output = RELEASE_ARTIFACTS / f"{APP_NAME}-{release['version']}.phieuupdate"
    artifact = build_update_package(APP_DIST, output, min_app_version=args.min_app_version)
    print(f"Đã tạo gói cập nhật: {artifact}")
    delta_info = build_delta_artifacts(
        APP_DIST,
        RELEASE_ARTIFACTS,
        min_app_version=args.min_app_version,
        notes=args.release_notes,
    )
    print(
        f"Đã tạo Delta CAS: {delta_info['delta_catalog_path']} "
        f"({delta_info['unique_blobs']} blobs, mới: {delta_info['new_blobs']}, "
        f"tổng CAS: {delta_info['total_cas_bytes'] / (1024 * 1024):.1f} MiB)"
    )

    local_catalog = RELEASE_ARTIFACTS / "latest.json"
    local_payload = {
        "schema": 1,
        "channel": str(release["channel"]),
        "version": str(release["version"]),
        "package": output.name,
        "sha256": _sha256(output),
        "size": output.stat().st_size,
        "notes": args.release_notes,
    }
    local_catalog.write_text(json.dumps(local_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Đã tạo catalog cục bộ: {local_catalog}")

    update_dir = Path(args.publish_dir or (DEFAULT_LAN_UPDATE_DIR if args.publish_lan else "")) if (args.publish_dir or args.publish_lan) else None
    if update_dir:
        published, catalog = publish_update(
            artifact,
            update_dir,
            notes=args.release_notes,
            force=args.force,
            delta_root=RELEASE_ARTIFACTS,
        )
        print(f"Đã phát hành gói cập nhật: {published}")
        print(f"Đã phát hành catalog: {catalog}")

    setup_dir = Path(args.publish_setup_dir or (DEFAULT_LAN_SETUP_DIR if args.publish_lan else "")) if (args.publish_setup_dir or args.publish_lan) else None
    if setup_dir:
        setup_exe = RELEASE_ARTIFACTS / f"{APP_NAME}_Setup_{release['version']}.exe"
        if not setup_exe.is_file():
            compile_installer()
        if setup_exe.is_file():
            published_setup = publish_setup(setup_exe, setup_dir, force=args.force)
            print(f"Đã phát hành Setup lên LAN: {published_setup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
