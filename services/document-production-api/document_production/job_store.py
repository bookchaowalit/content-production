"""Transactional local ledger for idempotent document jobs."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

JobAction = Literal["run", "running", "replay"]
JobState = Literal["pending", "running", "accepted", "failed"]


class IdempotencyConflict(RuntimeError):
    """Raised when an idempotency key is reused for a different request."""


@dataclass(frozen=True)
class JobClaim:
    action: JobAction
    job_id: str
    request_hash: str
    manifest_path: str | None
    state: JobState


class JobStore:
    """Persist job claims without holding a database transaction during rendering."""

    def __init__(self, root: str | Path, *, scope: str = "documents") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "jobs.sqlite3"
        self.scope = scope
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS document_jobs (
                    scope TEXT NOT NULL,
                    key_hash TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'accepted', 'failed')),
                    manifest_path TEXT,
                    recipe_version TEXT NOT NULL,
                    schema_version TEXT NOT NULL,
                    engine_version TEXT NOT NULL,
                    lease_until REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (scope, key_hash),
                    UNIQUE (job_id)
                );
                CREATE INDEX IF NOT EXISTS idx_document_jobs_job_id ON document_jobs(job_id);
                CREATE TABLE IF NOT EXISTS document_numbers (
                    scope TEXT NOT NULL,
                    series TEXT NOT NULL,
                    period TEXT NOT NULL,
                    sequence INTEGER NOT NULL CHECK (sequence > 0),
                    key_hash TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (scope, series, period, sequence),
                    UNIQUE (scope, key_hash)
                );
                CREATE TABLE IF NOT EXISTS document_status (
                    scope TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('issued', 'void')),
                    key_hash TEXT NOT NULL,
                    void_reason TEXT,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (scope, document_id)
                );
                CREATE TABLE IF NOT EXISTS credit_notes (
                    scope TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    original_document_id TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    key_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (scope, document_id)
                );
                """
            )
            self._migrate_legacy_index(connection)
        finally:
            connection.close()

    def _migrate_legacy_index(self, connection: sqlite3.Connection) -> None:
        legacy_path = self.root / "idempotency.json"
        if not legacy_path.exists():
            return
        try:
            payload = json.loads(legacy_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("legacy idempotency index is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise TypeError("legacy idempotency index must be an object")
        now = time.time()
        for key_hash, raw_entry in payload.items():
            if not isinstance(raw_entry, dict):
                continue
            manifest_path = str(raw_entry.get("manifest_path", ""))
            manifest_file = self.root / manifest_path
            job_id = f"legacy-{str(key_hash)[:24]}"
            recipe_version = "invoice-v1"
            if manifest_file.exists():
                try:
                    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
                    job_id = str(manifest.get("job_id", job_id))
                    recipe_version = str(manifest.get("recipe", recipe_version))
                except (OSError, json.JSONDecodeError):
                    pass
            request_hash = str(raw_entry.get("request_hash", ""))
            if not request_hash:
                continue
            connection.execute(
                """
                INSERT OR IGNORE INTO document_jobs
                    (scope, key_hash, request_hash, job_id, state, manifest_path,
                     recipe_version, schema_version, engine_version, lease_until,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, 'accepted', ?, ?, ?, ?, NULL, ?, ?)
                """,
                (self.scope, str(key_hash), request_hash, job_id, manifest_path, recipe_version, "document-request.v1", "document-engine.v1", now, now),
            )

    def _manifest_complete(self, manifest_path: str | None) -> bool:
        if not manifest_path:
            return False
        path = self.root / manifest_path
        if not path.exists():
            return False
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        artifacts = manifest.get("artifacts", [])
        if not isinstance(artifacts, list):
            return False
        return all((path.parent / str(artifact.get("filename", ""))).is_file() for artifact in artifacts if isinstance(artifact, dict))

    def claim(
        self,
        *,
        key_hash: str,
        request_hash: str,
        job_id: str,
        recipe_version: str,
        schema_version: str,
        engine_version: str,
        lease_seconds: float = 300.0,
    ) -> JobClaim:
        """Claim an idempotency key atomically, then release the transaction before rendering."""

        now = time.time()
        lease_until = now + max(lease_seconds, 0.0)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM document_jobs WHERE scope = ? AND key_hash = ?",
                (self.scope, key_hash),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO document_jobs
                        (scope, key_hash, request_hash, job_id, state, manifest_path,
                         recipe_version, schema_version, engine_version, lease_until,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'running', NULL, ?, ?, ?, ?, ?, ?)
                    """,
                    (self.scope, key_hash, request_hash, job_id, recipe_version, schema_version, engine_version, lease_until, now, now),
                )
                connection.commit()
                return JobClaim("run", job_id, request_hash, None, "running")

            if str(row["request_hash"]) != request_hash:
                connection.rollback()
                raise IdempotencyConflict("idempotency key is already bound to different input")

            existing_job_id = str(row["job_id"])
            state = str(row["state"])
            manifest_path = str(row["manifest_path"]) if row["manifest_path"] is not None else None
            versions_match = (
                str(row["recipe_version"]) == recipe_version
                and str(row["schema_version"]) == schema_version
                and str(row["engine_version"]) == engine_version
            )
            if state == "accepted" and versions_match and self._manifest_complete(manifest_path):
                connection.commit()
                return JobClaim("replay", existing_job_id, request_hash, manifest_path, "accepted")

            running_lease = float(row["lease_until"]) if row["lease_until"] is not None else 0.0
            if state in {"pending", "running"} and running_lease > now:
                connection.commit()
                return JobClaim("running", existing_job_id, request_hash, manifest_path, state)  # type: ignore[arg-type]

            replacement_job_id = existing_job_id
            if state in {"pending", "running", "failed"} or not versions_match:
                # A reclaimed lease must fence the previous worker. Reusing its
                # job id would let a late completion update the new run.
                replacement_job_id = job_id

            connection.execute(
                """
                UPDATE document_jobs
                SET job_id = ?, state = 'running', lease_until = ?, updated_at = ?,
                    recipe_version = ?, schema_version = ?, engine_version = ?
                WHERE scope = ? AND key_hash = ?
                """,
                (replacement_job_id, lease_until, now, recipe_version, schema_version, engine_version, self.scope, key_hash),
            )
            connection.commit()
            return JobClaim("run", replacement_job_id, request_hash, manifest_path, "running")
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def assign_number(self, *, key_hash: str, series: str, period: str, format_number: Callable[[int], str]) -> tuple[int, str]:
        """Next number in ``series``/``period`` for this idempotency key; the same key always gets the same number."""

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT sequence, document_id FROM document_numbers WHERE scope = ? AND key_hash = ?",
                (self.scope, key_hash),
            ).fetchone()
            if row is not None:
                connection.commit()
                return int(row["sequence"]), str(row["document_id"])
            top = connection.execute(
                "SELECT MAX(sequence) FROM document_numbers WHERE scope = ? AND series = ? AND period = ?",
                (self.scope, series, period),
            ).fetchone()[0]
            sequence = int(top or 0) + 1
            document_id = format_number(sequence)
            connection.execute(
                """
                INSERT INTO document_numbers (scope, series, period, sequence, key_hash, document_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (self.scope, series, period, sequence, key_hash, document_id, time.time()),
            )
            connection.commit()
            return sequence, document_id
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def release_number(self, key_hash: str) -> bool:
        """Give a failed job's number back if it is still the last one handed out in its series.

        A number with later numbers after it stays bound to its key (a retry with
        the same key reuses it), so released numbers never leave a gap.
        """

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT series, period, sequence FROM document_numbers WHERE scope = ? AND key_hash = ?",
                (self.scope, key_hash),
            ).fetchone()
            if row is None:
                connection.commit()
                return False
            top = connection.execute(
                "SELECT MAX(sequence) FROM document_numbers WHERE scope = ? AND series = ? AND period = ?",
                (self.scope, row["series"], row["period"]),
            ).fetchone()[0]
            released = int(top) == int(row["sequence"])
            if released:
                connection.execute("DELETE FROM document_numbers WHERE scope = ? AND key_hash = ?", (self.scope, key_hash))
            connection.commit()
            return released
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def status_problem(self, *, document_id: str, status: Literal["issued", "void"], key_hash: str) -> str | None:
        """Why ``document_id`` cannot be issued or voided now, as an issue code, or ``None``.

        A voided number is never issued again; only a document issued in this
        output root can be voided, and only once.
        """

        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT status, key_hash FROM document_status WHERE scope = ? AND document_id = ?",
                (self.scope, document_id),
            ).fetchone()
        finally:
            connection.close()
        if status == "issued":
            return "document_voided" if row is not None and row["status"] == "void" else None
        if row is None:
            return "document_not_issued"
        if row["status"] == "void" and row["key_hash"] != key_hash:
            return "document_already_void"
        return None

    def record_status(self, *, document_id: str, status: Literal["issued", "void"], key_hash: str, void_reason: str | None = None) -> None:
        """Remember an accepted issued or void document; an issued job never turns a void number back."""

        connection = self._connect()
        try:
            connection.execute(
                """
                INSERT INTO document_status (scope, document_id, status, key_hash, void_reason, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (scope, document_id) DO UPDATE
                SET status = excluded.status, key_hash = excluded.key_hash,
                    void_reason = excluded.void_reason, updated_at = excluded.updated_at
                WHERE document_status.status != 'void'
                """,
                (self.scope, document_id, status, key_hash, void_reason, time.time()),
            )
        finally:
            connection.close()

    def credit_problem(self, *, original_document_id: str, original_amount: Decimal, amount: Decimal, key_hash: str) -> str | None:
        """Why a credit note of ``amount`` against ``original_document_id`` cannot be issued, or ``None``.

        ``amount`` is negative for a debit note, which raises what later credit
        notes may take off. A void original takes no credit or debit note, and
        the notes issued here (void ones left out) never take off more than the
        original's value plus its debit notes.
        """

        connection = self._connect()
        try:
            original = connection.execute(
                "SELECT status FROM document_status WHERE scope = ? AND document_id = ?",
                (self.scope, original_document_id),
            ).fetchone()
            rows = connection.execute(
                """
                SELECT credit_notes.amount FROM credit_notes
                LEFT JOIN document_status ON document_status.scope = credit_notes.scope
                    AND document_status.document_id = credit_notes.document_id
                WHERE credit_notes.scope = ? AND credit_notes.original_document_id = ?
                    AND credit_notes.key_hash != ? AND COALESCE(document_status.status, 'issued') != 'void'
                """,
                (self.scope, original_document_id, key_hash),
            ).fetchall()
        finally:
            connection.close()
        if original is not None and original["status"] == "void":
            return "original_voided"
        if sum((Decimal(row["amount"]) for row in rows), Decimal(0)) + amount > original_amount:
            return "credit_exceeds_original"
        return None

    def record_credit(self, *, document_id: str, original_document_id: str, amount: Decimal, key_hash: str) -> None:
        """Remember an accepted credit note (positive ``amount``) or debit note (negative) so later ones add up."""

        connection = self._connect()
        try:
            connection.execute(
                """
                INSERT INTO credit_notes (scope, document_id, original_document_id, amount, key_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (scope, document_id) DO NOTHING
                """,
                (self.scope, document_id, original_document_id, f"{amount:.2f}", key_hash, time.time()),
            )
        finally:
            connection.close()

    def document_status(self, document_id: str) -> dict[str, Any] | None:
        """``{"status", "void_reason"}`` of a document issued or voided in this output root."""

        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT status, void_reason FROM document_status WHERE scope = ? AND document_id = ?",
                (self.scope, document_id),
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else {"status": row["status"], "void_reason": row["void_reason"]}

    def finish(self, job_id: str, *, state: Literal["accepted", "failed"], manifest_path: str | None) -> None:
        now = time.time()
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                UPDATE document_jobs
                SET state = ?, manifest_path = ?, lease_until = NULL, updated_at = ?
                WHERE scope = ? AND job_id = ?
                """,
                (state, manifest_path, now, self.scope, job_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"unknown document job: {job_id}")
        finally:
            connection.close()
