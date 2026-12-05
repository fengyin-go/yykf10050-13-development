"""按批次、合同、原件页版本和段落身份办理的批量送审领域服务。

普通 ``batch`` 资源仍保存批次台账；本服务维护可恢复的送审申请、页面来源、
段落任务以及条款抽取回执。条款记录本身仍由 ``clause`` 模块持久化，因此即使
批次回执更新中断，重启后也能从条款登记入口按稳定身份找回。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from app.services.clause import ClauseService
from app.store import store


SCHEMA = """
CREATE TABLE IF NOT EXISTS br_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_key TEXT NOT NULL UNIQUE,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'contract_pages',
    operator TEXT NOT NULL DEFAULT '批量审核',
    status TEXT NOT NULL DEFAULT 'accepted',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS br_contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES br_batches(id) ON DELETE CASCADE,
    contract_key TEXT NOT NULL,
    contract_no TEXT NOT NULL DEFAULT '',
    contract_name TEXT NOT NULL DEFAULT '',
    expected_pages_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'intake',
    missing_pages_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(batch_id, contract_key)
);
CREATE TABLE IF NOT EXISTS br_pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES br_batches(id) ON DELETE CASCADE,
    contract_id INTEGER NOT NULL REFERENCES br_contracts(id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    page_key TEXT NOT NULL,
    version TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'initial',
    source_page_key TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    occurrence_no INTEGER NOT NULL DEFAULT 1,
    is_duplicate INTEGER NOT NULL DEFAULT 0,
    duplicate_of_page_id INTEGER,
    corrects_page_id INTEGER,
    status TEXT NOT NULL DEFAULT 'accepted',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS br_pages_contract_source
    ON br_pages(contract_id, page_key, version);
CREATE TABLE IF NOT EXISTS br_paragraphs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES br_batches(id) ON DELETE CASCADE,
    contract_id INTEGER NOT NULL REFERENCES br_contracts(id) ON DELETE CASCADE,
    page_id INTEGER NOT NULL REFERENCES br_pages(id) ON DELETE CASCADE,
    paragraph_key TEXT NOT NULL,
    paragraph_no INTEGER NOT NULL DEFAULT 1,
    text TEXT NOT NULL,
    classification TEXT NOT NULL DEFAULT '通用条款',
    version TEXT NOT NULL,
    page_no INTEGER NOT NULL,
    page_key TEXT NOT NULL,
    identity_uid TEXT NOT NULL UNIQUE,
    clause_no TEXT NOT NULL UNIQUE,
    clause_id INTEGER,
    receipt_status TEXT NOT NULL DEFAULT 'pending',
    receipt_json TEXT NOT NULL DEFAULT '{}',
    receipt_source TEXT NOT NULL DEFAULT '',
    registered_at TEXT,
    confirmed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(contract_id, page_id, paragraph_key)
);
CREATE INDEX IF NOT EXISTS br_paragraphs_batch_status
    ON br_paragraphs(batch_id, receipt_status);
"""


class BatchWorkflowError(RuntimeError):
    """批量送审业务错误。"""


class BatchNotFound(BatchWorkflowError):
    pass


class ContractNotFound(BatchWorkflowError):
    pass


class BatchConflict(BatchWorkflowError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slug(value: Any, *, max_length: int = 80) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[^A-Za-z0-9_.-]+", "-", text)
    text = text.strip("-") or "ITEM"
    return text[:max_length].rstrip(".-") or "ITEM"


def canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def build_identity(
    *,
    batch_key: str,
    contract_key: str,
    page_key: str,
    paragraph_key: str,
    version: str,
) -> tuple[str, str]:
    uid = "::".join(
        [batch_key, contract_key, page_key, paragraph_key, version or "v1"]
    )
    clause_no = "CL-" + "-".join(
        slug(part, max_length=24)
        for part in (batch_key, contract_key, page_key, paragraph_key, version or "v1")
    )
    return uid, clause_no


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class BatchWorkflowService:
    """批量送审用例服务；所有状态流转都在本类内完成。"""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else store.path
        self._init_tables()
        self.clause_service = ClauseService()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def transaction(self):
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_tables(self) -> None:
        with closing(self.connect()) as conn:
            conn.executescript(SCHEMA)
            conn.commit()

    # ------------------------------------------------------------------
    # 提交与幂等
    # ------------------------------------------------------------------

    def submit_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        payload = dict(payload or {})
        contracts = payload.get("contracts") or []
        if not contracts:
            raise BatchWorkflowError("批次至少需要一个合同")

        batch_key = str(payload.get("batch_key") or "").strip() or (
            f"BR-{datetime.now().strftime('%Y%m%d%H%M%S')}-"
            f"{hashlib.uuid4().hex[:8].upper()}"
        )
        idempotency_key = str(payload.get("idempotency_key") or "").strip() or (
            f"batch-source:{batch_key}"
        )
        payload_hash = canonical_hash(payload)
        timestamp = now_iso()

        try:
            with self.transaction() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO br_batches
                        (batch_key, idempotency_key, payload_hash, payload_json,
                         title, source, operator, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted', ?, ?)
                    """,
                    (
                        batch_key,
                        idempotency_key,
                        payload_hash,
                        json_dumps(payload),
                        str(payload.get("title") or batch_key),
                        str(payload.get("source") or "contract_pages"),
                        str(payload.get("operator") or "批量审核"),
                        timestamp,
                        timestamp,
                    ),
                )
                batch_id = int(cursor.lastrowid)
                intake_result = self._insert_contracts(conn, batch_id, contracts, kind="initial")
        except sqlite3.IntegrityError as exc:
            existing = self._find_batch_by_identity(
                batch_key=batch_key, idempotency_key=idempotency_key
            )
            if existing is None:
                raise BatchConflict(f"批次标识冲突且无法找回原申请：{exc}") from exc
            if existing["payload_hash"] != payload_hash:
                raise BatchConflict(
                    f"批次 {batch_key} 已用于不同材料；相同批次编号重发必须使用完全相同的提交内容"
                ) from exc
            snapshot = self.get_batch(batch_key, reconcile=True)
            snapshot["replayed"] = True
            snapshot["message"] = "完全相同的批次已受理过，本次重放只恢复原申请和回执，不重复生效"
            return snapshot

        self._sync_legacy_batch(batch_key)
        result = self.get_batch(batch_key, reconcile=True)
        result["intake"] = intake_result

        # 完整合同直接交给条款抽取；缺页合同只建立待续交任务，不发送其页段。
        if payload.get("auto_process", True):
            process_result = self.process_batch(
                batch_key,
                contract_keys=None,
                mode="all",
                confirm=False,
                operator=str(payload.get("operator") or "批量审核"),
            )
            result["process"] = {
                "steps": process_result.get("steps", []),
                "processed_tasks": len(process_result.get("steps", [])),
            }
            result = self.get_batch(batch_key, reconcile=True)
        result["replayed"] = False
        return result

    def _find_batch_by_identity(
        self, *, batch_key: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        with closing(self.connect()) as conn:
            row = conn.execute(
                """
                SELECT * FROM br_batches
                WHERE batch_key=? OR idempotency_key=?
                ORDER BY id DESC LIMIT 1
                """,
                (batch_key, idempotency_key),
            ).fetchone()
            return row_dict(row)

    def _insert_contracts(
        self,
        conn: sqlite3.Connection,
        batch_id: int,
        contracts: list[dict[str, Any]],
        *,
        kind: str,
    ) -> dict[str, Any]:
        summary = {"contracts": [], "duplicate_pages": 0, "paragraphs": 0}
        for contract_index, contract in enumerate(contracts, start=1):
            contract_key = str(contract.get("contract_key") or f"C{contract_index}").strip()
            expected = self._expected_pages(contract)
            timestamp = now_iso()
            cursor = conn.execute(
                """
                INSERT INTO br_contracts
                    (batch_id, contract_key, contract_no, contract_name,
                     expected_pages_json, status, missing_pages_json,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'intake', '[]', ?, ?)
                """,
                (
                    batch_id,
                    contract_key,
                    str(contract.get("contract_no") or contract_key),
                    str(contract.get("contract_name") or contract_key),
                    json_dumps(expected),
                    timestamp,
                    timestamp,
                ),
            )
            contract_id = int(cursor.lastrowid)
            page_result = self._add_pages(
                conn,
                batch_id=batch_id,
                contract_id=contract_id,
                contract_key=contract_key,
                pages=contract.get("pages") or [],
                kind=kind,
            )
            accepted_page_numbers = {
                row["page_no"]
                for row in conn.execute(
                    """
                    SELECT page_no FROM br_pages
                    WHERE contract_id=? AND is_duplicate=0 AND kind IN ('initial','supplement')
                    """,
                    (contract_id,),
                ).fetchall()
            }
            missing = sorted(set(expected) - accepted_page_numbers)
            conn.execute(
                """
                UPDATE br_contracts
                SET missing_pages_json=?, status=?, updated_at=?
                WHERE id=?
                """,
                (
                    json_dumps(missing),
                    "waiting_pages" if missing else "ready_to_process",
                    now_iso(),
                    contract_id,
                ),
            )
            summary["contracts"].append(
                {
                    "contract_key": contract_key,
                    "contract_id": contract_id,
                    "missing_pages": missing,
                    "duplicate_pages": page_result["duplicate_pages"],
                    "paragraphs": page_result["paragraphs"],
                }
            )
            summary["duplicate_pages"] += len(page_result["duplicate_pages"])
            summary["paragraphs"] += page_result["paragraphs"]
        return summary

    @staticmethod
    def _expected_pages(contract: dict[str, Any]) -> list[int]:
        explicit = contract.get("expected_page_numbers")
        if isinstance(explicit, list) and explicit:
            return sorted({int(page) for page in explicit if int(page) > 0})
        count = contract.get("expected_page_count")
        if count:
            return list(range(1, int(count) + 1))
        return sorted({int(page.get("page_no", 1)) for page in contract.get("pages") or []})

    def _add_pages(
        self,
        conn: sqlite3.Connection,
        *,
        batch_id: int,
        contract_id: int,
        contract_key: str,
        pages: list[dict[str, Any]],
        kind: str,
        correction_of_page_id: int | None = None,
    ) -> dict[str, Any]:
        existing_sources = {
            (row["page_key"], row["version"]): int(row["id"])
            for row in conn.execute(
                "SELECT id, page_key, version FROM br_pages WHERE contract_id=?",
                (contract_id,),
            ).fetchall()
        }
        occurrence_counts: dict[tuple[str, str], int] = {}
        duplicate_records: list[dict[str, Any]] = []
        paragraph_count = 0

        for page_index, page in enumerate(pages, start=1):
            page_no = int(page.get("page_no") or page_index)
            version = str(page.get("version") or "v1").strip() or "v1"
            page_key = str(
                page.get("page_key")
                or page.get("source_page_key")
                or f"P{page_no}"
            ).strip()
            source_page_key = str(page.get("source_page_key") or page_key)
            paragraphs = page.get("paragraphs") or []
            content = str(page.get("content") or "\n".join(
                str(p.get("text") or "") for p in paragraphs
            ))
            digest = str(page.get("content_hash") or content_hash(content))
            source_identity = (page_key, version)
            occurrence_no = occurrence_counts.get(source_identity, 0) + 1
            occurrence_counts[source_identity] = occurrence_no
            duplicate_of_id = existing_sources.get(source_identity)

            if duplicate_of_id is not None and kind != "correction":
                cursor = conn.execute(
                    """
                    INSERT INTO br_pages
                        (batch_id, contract_id, page_no, page_key, version, kind,
                         source_page_key, content_hash, content, occurrence_no,
                         is_duplicate, duplicate_of_page_id, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'duplicate', ?)
                    """,
                    (
                        batch_id, contract_id, page_no, page_key, version, kind,
                        source_page_key, digest, content, occurrence_no,
                        duplicate_of_id, now_iso(),
                    ),
                )
                duplicate_records.append({
                    "page_id": int(cursor.lastrowid),
                    "page_no": page_no,
                    "page_key": page_key,
                    "version": version,
                    "occurrence_no": occurrence_no,
                    "duplicate_of_page_id": duplicate_of_id,
                    "reason": "same_batch_or_source_page_replayed",
                })
                continue

            cursor = conn.execute(
                """
                INSERT INTO br_pages
                    (batch_id, contract_id, page_no, page_key, version, kind,
                     source_page_key, content_hash, content, occurrence_no,
                     is_duplicate, corrects_page_id, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    batch_id, contract_id, page_no, page_key, version, kind,
                    source_page_key, digest, content, occurrence_no,
                    correction_of_page_id,
                    "corrected" if kind == "correction" else "accepted",
                    now_iso(),
                ),
            )
            page_id = int(cursor.lastrowid)
            existing_sources[source_identity] = page_id

            # 更正页通过新版本形成新的来源身份；旧页和旧任务保持不变。
            if kind == "correction" and page.get("previous_version"):
                conn.execute(
                    """
                    UPDATE br_pages SET status='corrected_original_retained'
                    WHERE id=? AND status='accepted'
                    """,
                    (correction_of_page_id or self._find_page_id(
                        conn, contract_id, page_key, str(page.get("previous_version"))
                    ),),
                )

            for paragraph_index, paragraph in enumerate(paragraphs, start=1):
                paragraph_key = str(
                    paragraph.get("paragraph_key") or f"{page_key}-P{paragraph_index}"
                ).strip()
                paragraph_no = int(paragraph.get("paragraph_no") or paragraph_index)
                text = str(paragraph.get("text") or "").strip()
                if not text:
                    raise BatchWorkflowError(
                        f"合同 {contract_key} 第 {page_no} 页段落 {paragraph_key} 缺少原文"
                    )
                uid, clause_no = build_identity(
                    batch_key=self._batch_key(conn, batch_id),
                    contract_key=contract_key,
                    page_key=page_key,
                    paragraph_key=paragraph_key,
                    version=version,
                )
                timestamp = now_iso()
                conn.execute(
                    """
                    INSERT INTO br_paragraphs
                        (batch_id, contract_id, page_id, paragraph_key, paragraph_no,
                         text, classification, version, page_no, page_key,
                         identity_uid, clause_no, receipt_status, receipt_json,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '{}', ?, ?)
                    """,
                    (
                        batch_id, contract_id, page_id, paragraph_key, paragraph_no,
                        text, str(paragraph.get("classification") or "通用条款"),
                        version, page_no, page_key, uid, clause_no,
                        timestamp, timestamp,
                    ),
                )
                paragraph_count += 1

        return {"duplicate_pages": duplicate_records, "paragraphs": paragraph_count}

    @staticmethod
    def _batch_key(conn: sqlite3.Connection, batch_id: int) -> str:
        row = conn.execute("SELECT batch_key FROM br_batches WHERE id=?", (batch_id,)).fetchone()
        return str(row["batch_key"]) if row else str(batch_id)

    @staticmethod
    def _find_page_id(
        conn: sqlite3.Connection, contract_id: int, page_key: str, version: str
    ) -> int | None:
        row = conn.execute(
            "SELECT id FROM br_pages WHERE contract_id=? AND page_key=? AND version=? "
            "AND is_duplicate=0 ORDER BY id LIMIT 1",
            (contract_id, page_key, version),
        ).fetchone()
        return int(row["id"]) if row else None

    # ------------------------------------------------------------------
    # 查询、恢复与回执对账
    # ------------------------------------------------------------------

    def list_batches(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as conn:
            batches = conn.execute(
                "SELECT * FROM br_batches ORDER BY id DESC"
            ).fetchall()
            return [self._build_batch_snapshot(conn, row) for row in batches]

    def get_batch(self, batch_key: str, *, reconcile: bool = False) -> dict[str, Any]:
        with closing(self.connect()) as conn:
            batch = self._get_batch_row(conn, batch_key)
            if reconcile:
                self._reconcile(conn, int(batch["id"]))
                conn.commit()
                batch = self._get_batch_row(conn, batch_key)
            return self._build_batch_snapshot(conn, batch)

    def _get_batch_row(self, conn: sqlite3.Connection, batch_key: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM br_batches WHERE batch_key=?", (batch_key,)
        ).fetchone()
        if row is None:
            raise BatchNotFound(f"批次 {batch_key} 不存在")
        return row

    def recover_batch(self, batch_key: str) -> dict[str, Any]:
        with self.transaction() as conn:
            batch = self._get_batch_row(conn, batch_key)
            recovered = self._reconcile(conn, int(batch["id"]))
            conn.execute(
                "UPDATE br_batches SET status='recovered', updated_at=? WHERE id=?",
                (now_iso(), int(batch["id"])),
            )
            self._refresh_contract_statuses(conn, int(batch["id"]))
            snapshot = self._build_batch_snapshot(conn, batch)
        self._sync_legacy_batch(batch_key)
        snapshot["recovered_tasks"] = recovered
        snapshot["message"] = (
            f"已从条款抽取登记入口找回 {len(recovered)} 条中断前已登记段落，"
            "原条款编号和身份保持不变"
        )
        return snapshot

    def replay_batch(self, batch_key: str) -> dict[str, Any]:
        """按持久化的原始提交载荷重放同一批次，用于中断恢复后的幂等重发。"""
        with closing(self.connect()) as conn:
            batch = self._get_batch_row(conn, batch_key)
            payload = json.loads(batch["payload_json"])
        return self.submit_batch(payload)

    def reconcile_batch(self, batch_key: str) -> dict[str, Any]:
        return self.recover_batch(batch_key)

    def _reconcile(self, conn: sqlite3.Connection, batch_id: int) -> list[dict[str, Any]]:
        clauses = self.clause_service.list_entries(page=1, size=1_000_000)[0]
        clauses_by_uid = {row.get("clause_uid"): row for row in clauses if row.get("clause_uid")}
        clauses_by_no = {row.get("条款编号"): row for row in clauses if row.get("条款编号")}
        tasks = conn.execute(
            "SELECT * FROM br_paragraphs WHERE batch_id=? ORDER BY id", (batch_id,)
        ).fetchall()
        recovered: list[dict[str, Any]] = []
        timestamp = now_iso()

        for task in tasks:
            clause = clauses_by_uid.get(task["identity_uid"])
            if clause is None:
                clause = clauses_by_no.get(task["clause_no"])
            if clause is None:
                continue
            receipt = {
                "clause_id": clause.get("id"),
                "clause_no": clause.get("条款编号"),
                "clause_status": clause.get("status"),
                "registered_at": task["registered_at"] or timestamp,
                "source": "clause_registry_reconciliation",
            }
            confirmed_at = task["confirmed_at"]
            if clause.get("status") == "已确认" and not confirmed_at:
                confirmed_at = timestamp
            changed = (
                task["receipt_status"] != "registered"
                or task["clause_id"] != clause.get("id")
                or (clause.get("status") == "已确认" and not task["confirmed_at"])
            )
            conn.execute(
                """
                UPDATE br_paragraphs
                SET clause_id=?, receipt_status='registered', receipt_json=?,
                    receipt_source='clause_registry', registered_at=COALESCE(registered_at, ?),
                    confirmed_at=COALESCE(confirmed_at, ?), updated_at=?
                WHERE id=?
                """,
                (
                    int(clause["id"]), json_dumps(receipt), timestamp,
                    confirmed_at, timestamp, task["id"],
                ),
            )
            if changed:
                recovered.append({
                    "task_id": int(task["id"]),
                    "paragraph_key": task["paragraph_key"],
                    "contract_id": task["contract_id"],
                    "clause_id": int(clause["id"]),
                    "clause_no": clause.get("条款编号"),
                    "identity_uid": task["identity_uid"],
                })
        self._refresh_contract_statuses(conn, batch_id)
        return recovered

    # ------------------------------------------------------------------
    # 逐条办理
    # ------------------------------------------------------------------

    def process_batch(
        self,
        batch_key: str,
        *,
        contract_keys: list[str] | None = None,
        mode: Literal["next", "all"] = "all",
        confirm: bool = False,
        operator: str = "批量审核",
    ) -> dict[str, Any]:
        snapshot = self.get_batch(batch_key, reconcile=True)
        targets = self._select_contracts(snapshot, contract_keys)
        steps: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []

        for contract in targets:
            if contract["readiness"] == "waiting_pages":
                skipped.append({
                    "contract_key": contract["contract_key"],
                    "reason": f"缺少第 {'、'.join(map(str, contract['missing_pages']))} 页，仅暂缓该合同",
                })
                continue
            pending = [
                task for task in contract["paragraphs"]
                if task["receipt_status"] != "registered"
            ]
            if mode == "next" and pending:
                pending = pending[:1]
            for task in pending:
                step = self.register_task(int(task["id"]), operator=operator)
                if confirm and step.get("clause_id"):
                    clause, message = self._confirm_registered_task(
                        int(task["id"]), int(step["clause_id"])
                    )
                    step["clause_status"] = clause.get("status")
                    step["confirmation_message"] = message
                steps.append(step)

            # 全量办理时，也把恢复前已经登记、但尚未在批次内确认的原条款推进到条款确认。
            if confirm and mode == "all":
                for task in contract["paragraphs"]:
                    if (
                        task["receipt_status"] == "registered"
                        and task.get("clause_id")
                        and not task.get("confirmed_at")
                    ):
                        clause, message = self._confirm_registered_task(
                            int(task["id"]), int(task["clause_id"])
                        )
                        steps.append({
                            "task_id": int(task["id"]),
                            "clause_id": int(task["clause_id"]),
                            "confirmed": True,
                            "clause_status": clause.get("status"),
                            "confirmation_message": message,
                        })

        with self.transaction() as conn:
            batch = self._get_batch_row(conn, batch_key)
            self._refresh_contract_statuses(conn, int(batch["id"]))
            conn.execute(
                "UPDATE br_batches SET status='processing', updated_at=? WHERE id=?",
                (now_iso(), int(batch["id"])),
            )
        self._sync_legacy_batch(batch_key)
        return {
            "ok": True,
            "batch_key": batch_key,
            "mode": mode,
            "steps": steps,
            "skipped": skipped,
            "batch": self.get_batch(batch_key, reconcile=True),
        }

    def register_task(self, task_id: int, *, operator: str = "批量审核") -> dict[str, Any]:
        with closing(self.connect()) as conn:
            task = conn.execute("SELECT * FROM br_paragraphs WHERE id=?", (task_id,)).fetchone()
            if task is None:
                raise BatchNotFound(f"段落任务 {task_id} 不存在")
            batch = conn.execute(
                "SELECT batch_key, operator FROM br_batches WHERE id=?", (task["batch_id"],)
            ).fetchone()
            contract = conn.execute(
                "SELECT contract_key, contract_no, contract_name FROM br_contracts WHERE id=?",
                (task["contract_id"],),
            ).fetchone()

        if task["receipt_status"] == "registered" and task["clause_id"]:
            existing = self.clause_service.get_entry(int(task["clause_id"]))
            if existing is not None:
                return self._task_with_clause(task, existing)

        note = (
            f"批次 {batch['batch_key']}；合同 {contract['contract_name'] or contract['contract_no']}；"
            f"第 {task['page_no']} 页 {task['page_key']}；版本 {task['version']}；"
            f"段落 {task['paragraph_key']}"
        )
        clause, created = self.clause_service.register_paragraph(
            clause_uid=task["identity_uid"],
            clause_no=task["clause_no"],
            text=task["text"],
            classification=task["classification"],
            contract_no=contract["contract_no"] or contract["contract_key"],
            operator=operator or batch["operator"] or "批量审核",
            note=note,
            identity={
                "batch_key": batch["batch_key"],
                "contract_key": contract["contract_key"],
                "page_key": task["page_key"],
                "paragraph_key": task["paragraph_key"],
                "source_version": task["version"],
                "page_no": task["page_no"],
            },
        )
        receipt = {
            "clause_id": clause["id"],
            "clause_no": clause["条款编号"],
            "clause_status": clause.get("status"),
            "registered_at": now_iso(),
            "source": "batch_clause_registration",
            "created_now": created,
        }
        timestamp = now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE br_paragraphs
                SET clause_id=?, receipt_status='registered', receipt_json=?,
                    receipt_source='batch_clause_registration', registered_at=COALESCE(registered_at, ?),
                    updated_at=?
                WHERE id=?
                """,
                (int(clause["id"]), json_dumps(receipt), timestamp, timestamp, task_id),
            )
            self._refresh_contract_statuses(conn, task["batch_id"])
        return {
            "task_id": task_id,
            "created": created,
            "clause": clause,
            "receipt": receipt,
        }

    def _confirm_registered_task(self, task_id: int, clause_id: int) -> tuple[dict[str, Any], str]:
        clause, message = self.clause_service.run_action(clause_id, "条款确认")
        if clause is None:
            raise BatchWorkflowError(message)
        timestamp = now_iso()
        with self.transaction() as conn:
            conn.execute(
                "UPDATE br_paragraphs SET confirmed_at=?, updated_at=? WHERE id=?",
                (timestamp, timestamp, task_id),
            )
        return clause, message

    @staticmethod
    def _select_contracts(
        snapshot: dict[str, Any], contract_keys: list[str] | None
    ) -> list[dict[str, Any]]:
        contracts = snapshot["contracts"]
        if not contract_keys:
            return contracts
        by_key = {item["contract_key"]: item for item in contracts}
        missing = [key for key in contract_keys if key not in by_key]
        if missing:
            raise ContractNotFound(f"批次中不存在合同：{'、'.join(missing)}")
        return [by_key[key] for key in contract_keys]

    # ------------------------------------------------------------------
    # 续页与更正
    # ------------------------------------------------------------------

    def supplement_pages(
        self,
        batch_key: str,
        contract_key: str,
        pages: list[dict[str, Any]],
        *,
        operator: str = "批量审核",
        auto_process: bool = False,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            batch = self._get_batch_row(conn, batch_key)
            contract = conn.execute(
                "SELECT * FROM br_contracts WHERE batch_id=? AND contract_key=?",
                (int(batch["id"]), contract_key),
            ).fetchone()
            if contract is None:
                raise ContractNotFound(f"批次 {batch_key} 中不存在合同 {contract_key}")
            before_missing = json.loads(contract["missing_pages_json"] or "[]")
            page_result = self._add_pages(
                conn,
                batch_id=int(batch["id"]),
                contract_id=int(contract["id"]),
                contract_key=contract_key,
                pages=pages,
                kind="supplement",
            )
            accepted_numbers = {
                row["page_no"]
                for row in conn.execute(
                    """
                    SELECT page_no FROM br_pages
                    WHERE contract_id=? AND is_duplicate=0 AND kind IN ('initial','supplement')
                    """,
                    (int(contract["id"]),),
                ).fetchall()
            }
            expected = json.loads(contract["expected_pages_json"] or "[]")
            missing = sorted(set(expected) - accepted_numbers)
            conn.execute(
                """
                UPDATE br_contracts
                SET missing_pages_json=?, status=?, updated_at=?
                WHERE id=?
                """,
                (
                    json_dumps(missing),
                    "waiting_pages" if missing else "ready_to_process",
                    now_iso(),
                    int(contract["id"]),
                ),
            )
            conn.execute(
                "UPDATE br_batches SET status='processing', updated_at=? WHERE id=?",
                (now_iso(), int(batch["id"])),
            )
            after_missing = missing

        self._sync_legacy_batch(batch_key)
        result: dict[str, Any] = {
            "ok": True,
            "batch_key": batch_key,
            "contract_key": contract_key,
            "before_missing_pages": before_missing,
            "missing_pages": after_missing,
            "added_paragraphs": page_result["paragraphs"],
            "duplicate_pages": page_result["duplicate_pages"],
            "batch": self.get_batch(batch_key, reconcile=True),
        }
        if auto_process and not after_missing:
            processed = self.process_batch(
                batch_key,
                contract_keys=[contract_key],
                mode="all",
                operator=operator,
            )
            result["process"] = {"steps": len(processed["steps"])}
            result["batch"] = self.get_batch(batch_key, reconcile=True)
        return result

    def correct_page(
        self,
        batch_key: str,
        contract_key: str,
        page: dict[str, Any],
        *,
        operator: str = "批量审核",
        auto_process: bool = True,
    ) -> dict[str, Any]:
        page = dict(page or {})
        page.setdefault("version", "v2")
        page.setdefault("kind", "correction")
        previous_version = str(page.get("previous_version") or "v1")
        page_key = str(
            page.get("page_key") or page.get("source_page_key")
            or f"P{int(page.get('page_no') or 1)}"
        )
        corrected_version = str(page.get("version") or "v2")
        replayed_correction = False
        existing_correction_page_id: int | None = None
        with self.transaction() as conn:
            batch = self._get_batch_row(conn, batch_key)
            contract = conn.execute(
                "SELECT * FROM br_contracts WHERE batch_id=? AND contract_key=?",
                (int(batch["id"]), contract_key),
            ).fetchone()
            if contract is None:
                raise ContractNotFound(f"批次 {batch_key} 中不存在合同 {contract_key}")
            old_page_id = self._find_page_id(
                conn, int(contract["id"]), page_key, previous_version
            )
            existing_correction = conn.execute(
                """
                SELECT id FROM br_pages
                WHERE contract_id=? AND page_key=? AND version=?
                  AND kind='correction' AND is_duplicate=0
                ORDER BY id LIMIT 1
                """,
                (int(contract["id"]), page_key, corrected_version),
            ).fetchone()
            if existing_correction is not None:
                replayed_correction = True
                existing_correction_page_id = int(existing_correction["id"])
                paragraph_count = int(
                    conn.execute(
                        "SELECT COUNT(*) AS count FROM br_paragraphs WHERE page_id=?",
                        (existing_correction_page_id,),
                    ).fetchone()["count"]
                )
                page_result = {"duplicate_pages": [], "paragraphs": paragraph_count}
            else:
                page_result = self._add_pages(
                    conn,
                    batch_id=int(batch["id"]),
                    contract_id=int(contract["id"]),
                    contract_key=contract_key,
                    pages=[page],
                    kind="correction",
                    correction_of_page_id=old_page_id,
                )
            conn.execute(
                "UPDATE br_batches SET status='processing', updated_at=? WHERE id=?",
                (now_iso(), int(batch["id"])),
            )

        self._sync_legacy_batch(batch_key)
        result: dict[str, Any] = {
            "ok": True,
            "batch_key": batch_key,
            "contract_key": contract_key,
            "replayed": replayed_correction,
            "corrected_version": corrected_version,
            "previous_version": previous_version,
            "original_page_id": old_page_id,
            "correction_page_id": existing_correction_page_id,
            "added_paragraphs": page_result["paragraphs"],
            "duplicate_pages": page_result["duplicate_pages"],
            "message": (
                "相同更正版本已受理过，本次重放沿用原更正页与条款回执"
                if replayed_correction
                else "更正页已作为新版本登记，原件记录保留"
            ),
            "batch": self.get_batch(batch_key, reconcile=True),
        }
        if auto_process:
            processed = self.process_batch(
                batch_key, contract_keys=[contract_key], mode="all", operator=operator
            )
            result["process"] = {"steps": len(processed["steps"])}
            result["batch"] = self.get_batch(batch_key, reconcile=True)
        return result

    # ------------------------------------------------------------------
    # 快照与状态汇总
    # ------------------------------------------------------------------

    def _refresh_contract_statuses(self, conn: sqlite3.Connection, batch_id: int) -> None:
        contracts = conn.execute(
            "SELECT * FROM br_contracts WHERE batch_id=? ORDER BY id", (batch_id,)
        ).fetchall()
        for contract in contracts:
            tasks = conn.execute(
                "SELECT receipt_status FROM br_paragraphs WHERE contract_id=?",
                (int(contract["id"]),),
            ).fetchall()
            registered = sum(1 for task in tasks if task["receipt_status"] == "registered")
            missing = json.loads(contract["missing_pages_json"] or "[]")
            if missing:
                status = "waiting_pages"
            elif tasks and registered == len(tasks):
                status = "ready"
            elif registered or tasks:
                status = "processing"
            else:
                status = "ready_to_process"
            conn.execute(
                "UPDATE br_contracts SET status=?, updated_at=? WHERE id=?",
                (status, now_iso(), int(contract["id"])),
            )

    def _build_batch_snapshot(
        self, conn: sqlite3.Connection, batch: sqlite3.Row
    ) -> dict[str, Any]:
        contracts_rows = conn.execute(
            "SELECT * FROM br_contracts WHERE batch_id=? ORDER BY id", (batch["id"],)
        ).fetchall()
        contracts: list[dict[str, Any]] = []
        total_paragraphs = 0
        total_receipts = 0
        duplicate_pages = 0
        ready_count = 0
        waiting_count = 0

        for contract_row in contracts_rows:
            contract_id = int(contract_row["id"])
            pages_rows = conn.execute(
                "SELECT * FROM br_pages WHERE contract_id=? ORDER BY id", (contract_id,)
            ).fetchall()
            tasks_rows = conn.execute(
                "SELECT * FROM br_paragraphs WHERE contract_id=? ORDER BY id",
                (contract_id,),
            ).fetchall()
            tasks = [self._task_from_row(row) for row in tasks_rows]
            tasks_by_page: dict[int, list[dict[str, Any]]] = {}
            for task, raw in zip(tasks, tasks_rows):
                tasks_by_page.setdefault(int(raw["page_id"]), []).append(task)

            pages: list[dict[str, Any]] = []
            duplicate_list: list[dict[str, Any]] = []
            for page in pages_rows:
                page_dict = dict(page)
                page_dict["paragraphs"] = tasks_by_page.get(int(page["id"]), [])
                if int(page["is_duplicate"]) == 1:
                    duplicate_list.append(page_dict)
                    duplicate_pages += 1
                else:
                    pages.append(page_dict)

            missing = json.loads(contract_row["missing_pages_json"] or "[]")
            registered_count = sum(
                1 for task in tasks if task["receipt_status"] == "registered"
            )
            total_paragraphs += len(tasks)
            total_receipts += registered_count
            if missing:
                readiness = "waiting_pages"
                status_label = "待续交"
                waiting_count += 1
            elif tasks and registered_count == len(tasks):
                readiness = "ready"
                status_label = "就绪"
                ready_count += 1
            else:
                readiness = "registering"
                status_label = "登记中"

            version_receipts: dict[str, dict[str, Any]] = {}
            for task in tasks:
                bucket = version_receipts.setdefault(task["version"], {
                    "version": task["version"],
                    "paragraph_total": 0,
                    "receipt_count": 0,
                    "clause_nos": [],
                    "clause_ids": [],
                })
                bucket["paragraph_total"] += 1
                if task["receipt_status"] == "registered":
                    bucket["receipt_count"] += 1
                    if task.get("clause_no"):
                        bucket["clause_nos"].append(task["clause_no"])
                    if task.get("clause_id"):
                        bucket["clause_ids"].append(task["clause_id"])

            contracts.append({
                "id": contract_id,
                "contract_key": contract_row["contract_key"],
                "contract_no": contract_row["contract_no"],
                "contract_name": contract_row["contract_name"],
                "status": contract_row["status"],
                "readiness": readiness,
                "status_label": status_label,
                "evaluable": not missing,
                "expected_pages": json.loads(contract_row["expected_pages_json"] or "[]"),
                "missing_pages": missing,
                "accepted_pages": pages,
                "duplicate_pages": duplicate_list,
                "duplicate_count": len(duplicate_list),
                "pages": pages,
                "paragraphs": tasks,
                "paragraph_total": len(tasks),
                "registered_count": registered_count,
                "receipt_count": registered_count,
                "unacknowledged_count": len(tasks) - registered_count,
                "version_receipts": list(version_receipts.values()),
            })

        if waiting_count and ready_count == len(contracts) - waiting_count:
            overall_status = "待续交（仅缺页合同暂缓）"
        elif ready_count == len(contracts) and contracts:
            overall_status = "全部就绪"
        elif total_receipts:
            overall_status = "分批办理中"
        else:
            overall_status = "已受理"

        return {
            "id": int(batch["id"]),
            "batch_key": batch["batch_key"],
            "idempotency_key": batch["idempotency_key"],
            "payload_hash": batch["payload_hash"],
            "title": batch["title"],
            "source": batch["source"],
            "operator": batch["operator"],
            "status": batch["status"],
            "overall_status": overall_status,
            "created_at": batch["created_at"],
            "updated_at": batch["updated_at"],
            "contract_count": len(contracts),
            "ready_contract_count": ready_count,
            "waiting_contract_count": waiting_count,
            "duplicate_page_count": duplicate_pages,
            "paragraph_total": total_paragraphs,
            "receipt_count": total_receipts,
            "unacknowledged_count": total_paragraphs - total_receipts,
            "contracts": contracts,
        }

    @staticmethod
    def _task_from_row(row: sqlite3.Row) -> dict[str, Any]:
        receipt = json.loads(row["receipt_json"] or "{}")
        return {
            "id": int(row["id"]),
            "paragraph_key": row["paragraph_key"],
            "paragraph_no": row["paragraph_no"],
            "text": row["text"],
            "classification": row["classification"],
            "version": row["version"],
            "page_no": row["page_no"],
            "page_key": row["page_key"],
            "identity_uid": row["identity_uid"],
            "clause_no": row["clause_no"],
            "clause_id": row["clause_id"],
            "receipt_status": row["receipt_status"],
            "receipt": receipt,
            "receipt_source": row["receipt_source"],
            "registered_at": row["registered_at"],
            "confirmed_at": row["confirmed_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _task_with_clause(row: sqlite3.Row, clause: dict[str, Any]) -> dict[str, Any]:
        task = BatchWorkflowService._task_from_row(row)
        task["clause_id"] = clause.get("id")
        task["clause_no"] = clause.get("条款编号")
        task["clause_status"] = clause.get("status")
        return task

    def _sync_legacy_batch(self, batch_key: str) -> None:
        """把送审批次摘要同步到通用 ``batch`` 台账，保持原模块入口可查。"""
        snapshot = self.get_batch(batch_key)
        with store.edit("batch") as rows:
            existing = next(
                (row for row in rows if row.get("批次编号") == batch_key), None
            )
            progress = (
                f"就绪{snapshot['ready_contract_count']}/"
                f"待续交{snapshot['waiting_contract_count']}/"
                f"重复页{snapshot['duplicate_page_count']}"
            )
            note = (
                f"批次送审；段落回执 {snapshot['receipt_count']}/"
                f"{snapshot['paragraph_total']}；{snapshot['overall_status']}"
            )
            if existing is not None:
                existing.update({
                    "合同数量": snapshot["contract_count"],
                    "审核进度": progress,
                    "完成状态": snapshot["overall_status"],
                    "负责人": snapshot.get("operator") or "批量审核",
                    "附注": note,
                    "pending": snapshot["overall_status"] != "全部就绪",
                })
            else:
                rows.append({
                    "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                    "status": "待确认",
                    "pending": True,
                    "abnormal": False,
                    "批次编号": batch_key,
                    "合同数量": snapshot["contract_count"],
                    "审核进度": progress,
                    "完成状态": snapshot["overall_status"],
                    "负责人": snapshot.get("operator") or "批量审核",
                    "附注": note,
                })


batch_workflow_service = BatchWorkflowService()
