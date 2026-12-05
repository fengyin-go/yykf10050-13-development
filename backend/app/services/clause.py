"""条款抽取领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ClauseService(BaseModuleService):
    MODULE = "clause"
    ENTITY = "条款"
    OPERATION_TERM = "条款确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["条款编号", "条款内容", "条款分类", "关联合同", "负责人", "附注"]
    REQUIRED_FIELDS = ["条款编号", "条款内容", "条款分类"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"条款确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    IDENTITY_FIELDS = [
        "clause_uid",
        "batch_key",
        "contract_key",
        "page_key",
        "paragraph_key",
        "source_version",
        "page_no",
        "source_page_key",
    ]

    def after_create(self, entry):
        from app.model import classify
        text = entry.get("条款内容", "")
        if text:
            result = classify(text)
            rr = store.rows("risk_result")
            rid = max((int(r.get("id", 0)) for r in rr), default=0) + 1
            rr.append({"id": rid, "评估编号": f"RS-{rid}", "条款编号": entry.get("条款编号", ""),
                "风险等级": result["category"], "置信度值": str(result["confidence"]),
                "负责人": entry.get("负责人", ""), "附注": "",
                "status": "草稿", "pending": True, "abnormal": result["confidence"] < 0.5})

    def find_registered_paragraph(
        self, *, clause_uid: str | None = None, clause_no: str | None = None
    ) -> dict[str, Any] | None:
        """按稳定段落身份或确定性条款编号找回已提交的条款。"""
        rows = store.rows(self.MODULE)
        if clause_uid:
            found = next((row for row in rows if row.get("clause_uid") == clause_uid), None)
            if found:
                return found
        if clause_no:
            return next((row for row in rows if row.get("条款编号") == clause_no), None)
        return None

    def register_paragraph(
        self,
        *,
        clause_uid: str,
        clause_no: str,
        text: str,
        classification: str,
        contract_no: str,
        operator: str = "批量审核",
        note: str = "",
        identity: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """幂等登记一个批次段落。

        同一 ``clause_uid`` 或同一确定性 ``条款编号`` 只创建一次；中断后的
        重试/恢复会返回原条款及其数据库 ID，而不是生成第二条条款。
        """
        existing = self.find_registered_paragraph(
            clause_uid=clause_uid, clause_no=clause_no
        )
        if existing is not None:
            return existing, False

        values = {
            "条款编号": clause_no,
            "条款内容": text,
            "条款分类": classification or "通用条款",
            "关联合同": contract_no,
            "负责人": operator,
            "附注": note,
        }
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            raise ValueError(f"条款登记缺少必填字段：{'、'.join(missing)}")

        with store.edit(self.MODULE):
            # 进入事务后再查一次，避免并发请求同时插入同一身份。
            rows = store.rows(self.MODULE)
            existing = next(
                (
                    row
                    for row in rows
                    if row.get("clause_uid") == clause_uid
                    or row.get("条款编号") == clause_no
                ),
                None,
            )
            if existing is not None:
                return existing, False

            entry: dict[str, Any] = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1
            }
            entry.update(values)
            entry["status"] = self.STATUS_ORDER[0]
            entry["pending"] = True
            entry["abnormal"] = False
            entry["clause_uid"] = clause_uid
            for key, value in (identity or {}).items():
                if key in self.IDENTITY_FIELDS or key in {"batch_key", "contract_key"}:
                    entry[key] = value
            rows.append(entry)
            self.after_create(entry)
            return entry, True
