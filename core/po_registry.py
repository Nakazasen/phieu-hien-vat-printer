"""Persistent PO registry backed by SQLite.

Responsibilities
----------------
1. Auto-generate PO numbers in the format ``11YYMMDDNN`` where NN is a daily
   sequence from 01 to 99.
2. Enforce global uniqueness of the composite key
   ``(po, po_detail, po_sub, box)`` across all sessions, including manual
   entry and Excel import.
3. Provide constants for the fixed PO detail (``00010``) and PO sub
   (``+001``).

The database file ``po_registry.db`` lives in the application's runtime
directory (next to the EXE or next to the source script) and survives
application restarts.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

AUTO_PO_PREFIX = "11"
FIXED_PO_DETAIL = "00010"
FIXED_PO_SUB = "+001"
MAX_NN = 99


class PORegistryError(Exception):
    """Base error for PO registry operations."""


class DuplicateComboError(PORegistryError):
    """Raised when a (po, po_detail, po_sub, box) combo already exists."""


class DailySequenceExhaustedError(PORegistryError):
    """Raised when the daily NN sequence exceeds 99."""


class RegistryIntegrityError(PORegistryError):
    """Raised when writing is refused because the shared database failed its integrity check."""


class OfflinePOGenerationBlockedError(PORegistryError, ValueError):
    """Raised when attempting to auto-generate a PO while offline to prevent duplicate PO collisions."""


class PORegistry:
    """SQLite-backed PO number generator and uniqueness enforcer.

    Parameters
    ----------
    db_path:
        Path to the SQLite database file.  Use ``":memory:"`` for tests.
    """

    def __init__(self, db_path: str | Path, *, is_offline_fallback: bool = False) -> None:
        self._db_path = str(db_path)
        self.is_offline_fallback = is_offline_fallback
        self._integrity_error: str | None = None
        self._readers_lock = threading.Lock()
        self._readers: set[sqlite3.Connection] = set()
        self._init_connection()

    @property
    def is_network(self) -> bool:
        """True when the database lives on a shared UNC path."""
        return self._db_path.startswith(("\\\\", "//"))

    # ------------------------------------------------------------------
    # Background readers (LAN database only)
    # ------------------------------------------------------------------

    @contextmanager
    def _background_reader(self) -> Iterator[sqlite3.Connection]:
        """Private read-only connection whose long scans yield to any write of this app."""
        conn = sqlite3.connect(self._db_path, check_same_thread=False, timeout=30.0)
        try:
            conn.execute("PRAGMA query_only=ON")
            with self._readers_lock:
                self._readers.add(conn)
            yield conn
        finally:
            with self._readers_lock:
                self._readers.discard(conn)
            conn.close()

    @staticmethod
    def _run_quick_check(conn: sqlite3.Connection) -> str:
        row = conn.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row else "ok"

    def check_integrity(self) -> bool | None:
        """Scan the whole database on a private connection; safe to call from a worker thread.

        Returns True when sound, False when corrupt (every later write is refused) and
        None when no verdict was reached: interrupted by a write, or the share is unreachable.
        """
        try:
            with self._background_reader() as conn:
                result = self._run_quick_check(conn)
        except sqlite3.OperationalError:
            return None
        except sqlite3.DatabaseError as exc:
            result = str(exc)
        if result == "ok":
            return True
        self._integrity_error = result
        return False

    def _interrupt_readers(self) -> None:
        """Release the shared locks of background scans so they never delay a write or shutdown."""
        with self._readers_lock:
            for conn in self._readers:
                conn.interrupt()

    def _prepare_write(self) -> None:
        self._interrupt_readers()
        if self._integrity_error is not None:
            raise RegistryIntegrityError(
                f"Cơ sở dữ liệu PO trên mạng LAN bị lỗi: {self._integrity_error}. "
                "Hệ thống từ chối ghi để bảo vệ dữ liệu chung. Vui lòng báo quản trị viên."
            )

    def read_history_snapshot(self, search: str = "", limit: int = 500) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Read statistics and history on a private connection, for use off the UI thread."""
        attempts = 5
        for attempt in range(1, attempts + 1):
            try:
                with self._background_reader() as conn:
                    return self._statistics_from(conn), self._fetch_history_impl(search, limit, conn=conn)
            except sqlite3.OperationalError as exc:
                if "interrupt" not in str(exc).lower() or attempt == attempts:
                    raise
                time.sleep(1.0)  # nhường cho lệnh ghi vừa ngắt lượt đọc này
        raise AssertionError("unreachable")

    def _setup_pragmas(self) -> None:
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._conn.execute("PRAGMA foreign_keys=ON")
        # Network shares (UNC) do not support shared-memory WAL safely across multiple machines
        is_network = self._db_path.startswith(r"\\") or self._db_path.startswith("//")
        if is_network:
            self._conn.execute("PRAGMA journal_mode=DELETE")
        else:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                self._conn.execute("PRAGMA journal_mode=DELETE")

    def _init_connection(self) -> None:
        if self._db_path != ":memory:":
            try:
                Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            except (OSError, PermissionError):
                pass
        try:
            self._conn = sqlite3.connect(self._db_path, check_same_thread=False, timeout=30.0)
            self._setup_pragmas()
            # A full scan of the shared LAN database takes 15-20 s on a cold cache, so there it
            # runs later in the background (check_integrity). Local files are checked right here.
            if not self.is_network:
                check = self._run_quick_check(self._conn)
                if check != "ok":
                    raise sqlite3.DatabaseError(f"Database corruption: {check}")
            self._create_tables()
        except (sqlite3.DatabaseError, sqlite3.OperationalError) as exc:
            if self._db_path != ":memory:" and any(
                keyword in str(exc).lower()
                for keyword in ("malformed", "corrupt", "disk image", "not a database")
            ):
                self._recover_corrupted_database(exc)
            else:
                raise

    def _recover_corrupted_database(self, cause: Exception) -> None:
        """Safely backup a malformed database and rebuild a clean registry."""
        is_network = self._db_path.startswith(r"\\") or self._db_path.startswith("//")
        if is_network:
            raise sqlite3.DatabaseError(
                f"Phát hiện lỗi cơ sở dữ liệu trên mạng LAN: {cause}. "
                "Hệ thống từ chối tự động khởi tạo lại để bảo vệ toàn vẹn dữ liệu chung."
            ) from cause
        try:
            if hasattr(self, "_conn") and self._conn is not None:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass

        path = Path(self._db_path)
        if path.is_file():
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = path.with_name(f"{path.stem}_corrupted_{timestamp}{path.suffix}.bak")
            try:
                path.rename(backup_path)
            except Exception:  # noqa: BLE001
                pass

            # Also cleanup stale WAL and SHM files
            wal = path.with_name(f"{path.name}-wal")
            shm = path.with_name(f"{path.name}-shm")
            try:
                if wal.exists():
                    wal.unlink(missing_ok=True)
                if shm.exists():
                    shm.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass

        # Reopen fresh database
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False, timeout=30.0)
        self._setup_pragmas()
        self._create_tables()

    def _execute_with_auto_recovery(self, func):
        """Execute a database function with retry on busy/locked and auto-healing on corruption."""
        max_retries = 5
        base_delay = 0.05
        is_network = self._db_path.startswith(r"\\") or self._db_path.startswith("//")
        for attempt in range(max_retries):
            try:
                return func()
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    if attempt < max_retries - 1:
                        time.sleep(base_delay * (2 ** attempt))
                        continue
                raise
            except sqlite3.DatabaseError as exc:
                if (
                    not is_network
                    and self._db_path != ":memory:"
                    and any(
                        keyword in str(exc).lower()
                        for keyword in ("malformed", "corrupt", "disk image", "not a database")
                    )
                ):
                    self._recover_corrupted_database(exc)
                    return func()
                raise

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def _create_tables(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS po_registry (
                po        TEXT    NOT NULL,
                po_detail TEXT    NOT NULL,
                po_sub    TEXT    NOT NULL,
                box       TEXT    NOT NULL,
                created_at TEXT   NOT NULL DEFAULT (datetime('now','localtime')),
                PRIMARY KEY (po, po_detail, po_sub, box)
            );

            CREATE TABLE IF NOT EXISTS po_sequence (
                date_key  TEXT    PRIMARY KEY,
                next_nn   INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # PO generation
    # ------------------------------------------------------------------

    def generate_po(self, target_date: date | None = None) -> str:
        """Generate the next PO number for *target_date* (default: today).

        Format: ``11YYMMDDNN``

        The NN counter is atomically incremented inside a transaction so
        concurrent calls are safe.

        Raises
        ------
        OfflinePOGenerationBlockedError
            If running in offline fallback mode without LAN database connectivity.
        DailySequenceExhaustedError
            If NN would exceed 99 for the given date.
        """
        if self.is_offline_fallback:
            raise OfflinePOGenerationBlockedError(
                "MẤT KẾT NỐI MẠNG LAN: Không thể tự sinh số PO khi mất kết nối cơ sở dữ liệu LAN dùng chung để tránh trùng lặp."
            )

        self._prepare_write()

        if target_date is None:
            target_date = datetime.now().date()

        date_key = target_date.strftime("%Y%m%d")
        yy = target_date.strftime("%y")
        mm = target_date.strftime("%m")
        dd = target_date.strftime("%d")

        def _do_generate() -> int:
            cursor = self._conn.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")

                row = cursor.execute(
                    "SELECT next_nn FROM po_sequence WHERE date_key = ?",
                    (date_key,),
                ).fetchone()

                if row is None:
                    nn = 1
                    cursor.execute(
                        "INSERT INTO po_sequence (date_key, next_nn) VALUES (?, ?)",
                        (date_key, nn + 1),
                    )
                else:
                    nn = row[0]
                    if nn > MAX_NN:
                        raise DailySequenceExhaustedError(
                            f"Đã hết số thứ tự PO trong ngày {target_date.isoformat()} "
                            f"(tối đa {MAX_NN:02d})."
                        )
                    cursor.execute(
                        "UPDATE po_sequence SET next_nn = ? WHERE date_key = ?",
                        (nn + 1, date_key),
                    )

                self._conn.commit()
                return nn
            except Exception:
                self._conn.rollback()
                raise

        nn = self._execute_with_auto_recovery(_do_generate)
        return f"{AUTO_PO_PREFIX}{yy}{mm}{dd}{nn:02d}"

    # ------------------------------------------------------------------
    # Uniqueness enforcement
    # ------------------------------------------------------------------

    def register_combo(
        self,
        po: str,
        po_detail: str,
        po_sub: str,
        box: str,
    ) -> None:
        """Register a ``(po, po_detail, po_sub, box)`` combination.

        Raises
        ------
        DuplicateComboError
            If the exact combination already exists in the registry.
        """
        self._prepare_write()
        return self._execute_with_auto_recovery(
            lambda: self._register_combo_impl(po, po_detail, po_sub, box)
        )

    def _register_combo_impl(
        self,
        po: str,
        po_detail: str,
        po_sub: str,
        box: str,
    ) -> None:
        try:
            self._conn.execute(
                "INSERT INTO po_registry (po, po_detail, po_sub, box) "
                "VALUES (?, ?, ?, ?)",
                (po, po_detail, po_sub, box),
            )
            self._conn.commit()
        except sqlite3.IntegrityError:
            self._conn.rollback()
            raise DuplicateComboError(
                f"Chuỗi PO đã tồn tại: PO={po}, "
                f"PO chi tiết={po_detail}, PO phụ={po_sub}, Box={box}."
            )

    def register_combos(
        self,
        combos: Sequence[tuple[str, str, str, str]],
    ) -> None:
        self._prepare_write()
        return self._execute_with_auto_recovery(lambda: self._register_combos_impl(combos))

    def _register_combos_impl(
        self,
        combos: Sequence[tuple[str, str, str, str]],
    ) -> None:
        if not combos:
            return
        cursor = self._conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE")
            for po, po_detail, po_sub, box in combos:
                try:
                    cursor.execute(
                        "INSERT INTO po_registry (po, po_detail, po_sub, box) "
                        "VALUES (?, ?, ?, ?)",
                        (po, po_detail, po_sub, box),
                    )
                except sqlite3.IntegrityError:
                    raise DuplicateComboError(
                        f"Chuỗi PO đã tồn tại: PO={po}, "
                        f"PO chi tiết={po_detail}, PO phụ={po_sub}, Box={box}."
                    )
            self._conn.commit()
        except DuplicateComboError:
            self._conn.rollback()
            raise
        except Exception:
            self._conn.rollback()
            raise


    def is_registered(
        self,
        po: str,
        po_detail: str,
        po_sub: str,
        box: str,
    ) -> bool:
        """Check whether a combination already exists."""
        return self._execute_with_auto_recovery(
            lambda: self._conn.execute(
                "SELECT 1 FROM po_registry "
                "WHERE po = ? AND po_detail = ? AND po_sub = ? AND box = ?",
                (po, po_detail, po_sub, box),
            ).fetchone()
            is not None
        )

    def get_used_po_details(self, po: str) -> list[str]:
        """Return all po_detail values registered for a given PO."""
        return self._execute_with_auto_recovery(
            lambda: [
                r[0]
                for r in self._conn.execute(
                    "SELECT DISTINCT po_detail FROM po_registry WHERE po = ?",
                    (po,),
                ).fetchall()
            ]
        )

    def generate_split_po_detail(
        self,
        po: str,
        base_detail: str = "00010",
        exclude_details: Sequence[str] = (),
    ) -> str:
        """Generate a split detail by incrementing D1 and preserving D3-D5.

        The EDI detail has five digits: ``[D1][D2][D3D4D5]``.  Splitting
        resets D2 to ``0``, allocates the next available D1, and keeps the
        original item-detail suffix intact (for example ``00020`` becomes
        ``10020`` then ``20020``).

        Raises
        ------
        OfflinePOGenerationBlockedError
            If running in offline fallback mode without LAN database connectivity.
        PORegistryError
            If all 9 split detail slots (10010 through 90010) have been exhausted for the given PO.
        """
        if self.is_offline_fallback:
            raise OfflinePOGenerationBlockedError(
                "MẤT KẾT NỐI MẠNG LAN: Không thể tự sinh mã PO chi tiết khi mất kết nối cơ sở dữ liệu LAN dùng chung để tránh trùng lặp mã tem."
            )

        base_detail = self._normalize_operation_detail(base_detail)
        suffix = base_detail[2:]
        used = set(self.get_used_po_details(po)) | set(exclude_details)
        for d1 in range(1, 10):
            candidate = f"{d1}0{suffix}"
            if candidate not in used:
                return candidate
        raise PORegistryError(
            f"Đã đạt giới hạn tối đa 9 lần phân tách cho mã PO {po}, "
            f"mã chi tiết gốc {base_detail}."
        )

    def generate_return_po_detail(
        self,
        po: str,
        base_detail: str = "10010",
        exclude_details: Sequence[str] = (),
    ) -> str:
        """Generate a return detail by incrementing D2 on the scanned branch.

        Returning preserves D1 and D3-D5 from the scanned label.  Thus
        ``10010`` becomes ``11010``, ``20010`` becomes ``21010``, and a
        later return of ``11010`` becomes ``12010``.

        Raises
        ------
        OfflinePOGenerationBlockedError
            If running in offline fallback mode without LAN database connectivity.
        PORegistryError
            If all 9 return detail slots (11010 through 91010) have been exhausted for the given PO.
        """
        if self.is_offline_fallback:
            raise OfflinePOGenerationBlockedError(
                "MẤT KẾT NỐI MẠNG LAN: Không thể tự sinh mã PO chi tiết khi mất kết nối cơ sở dữ liệu LAN dùng chung để tránh trùng lặp mã tem."
            )

        base_detail = self._normalize_operation_detail(base_detail)
        d1 = base_detail[0]
        suffix = base_detail[2:]
        current_d2 = int(base_detail[1])
        used = set(self.get_used_po_details(po)) | set(exclude_details)
        for d2 in range(current_d2 + 1, 10):
            candidate = f"{d1}{d2}{suffix}"
            if candidate not in used:
                return candidate
        raise PORegistryError(
            f"Đã đạt giới hạn tối đa 9 lần hoàn kho cho nhánh mã chi tiết "
            f"{base_detail} của PO {po}."
        )

    @staticmethod
    def _normalize_operation_detail(base_detail: str) -> str:
        """Validate an EDI five-digit PO detail before deriving a new one."""
        detail = (base_detail or "00010").strip().zfill(5)
        if len(detail) != 5 or not detail.isdigit():
            raise PORegistryError(
                f"Mã PO chi tiết phải gồm đúng 5 chữ số, nhận được: {base_detail!r}."
            )
        return detail

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def count_registered(self) -> int:
        """Return the total number of registered combos."""
        return self._execute_with_auto_recovery(
            lambda: (self._conn.execute("SELECT COUNT(*) FROM po_registry").fetchone() or [0])[0]
        )

    def current_nn(self, target_date: date | None = None) -> int:
        """Return the current (next available) NN for *target_date*."""
        if target_date is None:
            target_date = datetime.now().date()
        date_key = target_date.strftime("%Y%m%d")
        return self._execute_with_auto_recovery(
            lambda: (
                self._conn.execute(
                    "SELECT next_nn FROM po_sequence WHERE date_key = ?",
                    (date_key,),
                ).fetchone()
                or [1]
            )[0]
        )

    def fetch_history(self, search: str = "", limit: int = 500, offset: int = 0) -> list[dict[str, Any]]:
        """Fetch history records from po_registry with optional search filter."""
        return self._execute_with_auto_recovery(
            lambda: self._fetch_history_impl(search, limit, offset)
        )

    def _fetch_history_impl(
        self, search: str = "", limit: int = 500, offset: int = 0, *, conn: sqlite3.Connection | None = None
    ) -> list[dict[str, Any]]:
        conn = conn or self._conn
        search = search.strip()
        if search:
            query = """
                SELECT po, po_detail, po_sub, box, created_at
                FROM po_registry
                WHERE po LIKE ? OR po_detail LIKE ? OR po_sub LIKE ? OR box LIKE ? OR created_at LIKE ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            """
            pattern = f"%{search}%"
            rows = conn.execute(query, (pattern, pattern, pattern, pattern, pattern, limit, offset)).fetchall()
        else:
            query = """
                SELECT po, po_detail, po_sub, box, created_at
                FROM po_registry
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            """
            rows = conn.execute(query, (limit, offset)).fetchall()

        return [
            {
                "po": r[0],
                "po_detail": r[1],
                "po_sub": r[2],
                "box": r[3],
                "created_at": r[4],
            }
            for r in rows
        ]

    def get_statistics(self) -> dict[str, Any]:
        """Return high-level statistics about registered POs."""
        return self._execute_with_auto_recovery(lambda: self._statistics_from(self._conn))

    @staticmethod
    def _statistics_from(conn: sqlite3.Connection) -> dict[str, Any]:
        today = datetime.now().date()
        total = conn.execute("SELECT COUNT(*) FROM po_registry").fetchone()[0]
        today_count = conn.execute(
            "SELECT COUNT(*) FROM po_registry WHERE date(created_at) = date('now','localtime')"
        ).fetchone()[0]
        nn_row = conn.execute(
            "SELECT next_nn FROM po_sequence WHERE date_key = ?", (today.strftime("%Y%m%d"),)
        ).fetchone()
        current_nn = nn_row[0] if nn_row else 1
        next_po = f"{AUTO_PO_PREFIX}{today.strftime('%y%m%d')}{current_nn:02d}"
        return {
            "total_count": total,
            "today_count": today_count,
            "next_po": next_po,
            "current_nn": current_nn,
        }

    def export_history_to_csv(self, file_path: str | Path, search: str = "") -> int:
        """Export history records to a CSV file (UTF-8 with BOM for Excel compatibility)."""
        import csv
        records = self.fetch_history(search=search, limit=100000)
        path = Path(file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["Thời gian tạo", "Số PO", "PO Chi tiết", "PO Phụ", "Số Box"])
            for r in records:
                writer.writerow([r["created_at"], r["po"], r["po_detail"], r["po_sub"], r["box"]])
        return len(records)

    def close(self) -> None:
        """Close the database connection."""
        self._interrupt_readers()
        self._conn.close()
