"""批量送审专用接口：批次提交、恢复、多选逐条办理、续页和更正。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.batch_demo import (
    a_second_page_correction,
    b_second_page_supplement,
    initial_batch_payload,
)
from app.services.batch_workflow import (
    BatchConflict,
    BatchNotFound,
    BatchWorkflowError,
    ContractNotFound,
    batch_workflow_service,
)

router = APIRouter(prefix="/api/batch-review", tags=["批量送审"])


class ParagraphIn(BaseModel):
    paragraph_key: str = Field(min_length=1)
    text: str = Field(min_length=1)
    classification: str = "通用条款"
    paragraph_no: int | None = Field(default=None, ge=1)


class PageIn(BaseModel):
    page_no: int = Field(ge=1)
    page_key: str | None = None
    source_page_key: str | None = None
    version: str = "v1"
    kind: str | None = None
    content: str | None = None
    content_hash: str | None = None
    previous_version: str | None = None
    paragraphs: list[ParagraphIn] = Field(min_length=1)


class ContractIn(BaseModel):
    contract_key: str = Field(min_length=1)
    contract_no: str = Field(min_length=1)
    contract_name: str = Field(min_length=1)
    expected_page_numbers: list[int] | None = None
    expected_page_count: int | None = Field(default=None, ge=1)
    pages: list[PageIn] = Field(min_length=1)


class BatchSubmitIn(BaseModel):
    batch_key: str | None = None
    idempotency_key: str | None = None
    title: str | None = None
    source: str = "contract_pages"
    operator: str = "批量审核"
    auto_process: bool = True
    contracts: list[ContractIn] = Field(min_length=1)


class ProcessIn(BaseModel):
    contract_keys: list[str] | None = None
    mode: Literal["next", "all"] = "all"
    confirm: bool = False
    operator: str = "批量审核"


class SupplementIn(BaseModel):
    pages: list[PageIn] = Field(min_length=1)
    operator: str = "批量审核"
    auto_process: bool = False


class CorrectionIn(PageIn):
    operator: str = "批量审核"
    auto_process: bool = True


class RegisterTaskIn(BaseModel):
    operator: str = "批量审核"


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, BatchNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ContractNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, BatchConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/demo-scenario")
def demo_scenario() -> dict[str, object]:
    """返回前端验收工作台使用的甲/乙/丙标准材料与补件、更正载荷。"""
    return {
        "ok": True,
        "initial": initial_batch_payload("BATCH-UI-001", auto_process=True),
        "recovery": initial_batch_payload("BATCH-UI-RECOVER", auto_process=False),
        "b_supplement": b_second_page_supplement(),
        "a_correction": a_second_page_correction(),
    }


@router.get("/batches")
def list_batches() -> dict[str, object]:
    items = batch_workflow_service.list_batches()
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/batches")
def submit_batch(payload: BatchSubmitIn) -> dict[str, object]:
    try:
        result = batch_workflow_service.submit_batch(payload.model_dump())
    except (BatchWorkflowError, ValueError) as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "message": result.get("message", "批次送审已受理"), "batch": result}


@router.get("/batches/{batch_key}")
def get_batch(batch_key: str, reconcile: bool = True) -> dict[str, object]:
    try:
        batch = batch_workflow_service.get_batch(batch_key, reconcile=reconcile)
    except BatchNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "batch": batch}


@router.post("/batches/{batch_key}/recover")
def recover_batch(batch_key: str) -> dict[str, object]:
    try:
        batch = batch_workflow_service.recover_batch(batch_key)
    except BatchNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "message": batch.get("message", "批次已恢复"), "batch": batch}


@router.post("/batches/{batch_key}/replay")
def replay_batch(batch_key: str) -> dict[str, object]:
    try:
        batch = batch_workflow_service.replay_batch(batch_key)
    except BatchNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (BatchConflict, BatchWorkflowError, ValueError) as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "message": "已按原始提交载荷重放；相同来源不会重复生效", "batch": batch}


@router.post("/batches/{batch_key}/process")
def process_batch(batch_key: str, payload: ProcessIn) -> dict[str, object]:
    try:
        result = batch_workflow_service.process_batch(
            batch_key,
            contract_keys=payload.contract_keys,
            mode=payload.mode,
            confirm=payload.confirm,
            operator=payload.operator,
        )
    except (BatchNotFound, ContractNotFound, BatchWorkflowError, ValueError) as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "message": f"已推进 {len(result['steps'])} 个段落登记", **result}


@router.post("/batches/{batch_key}/contracts/{contract_key}/supplements")
def supplement_pages(
    batch_key: str, contract_key: str, payload: SupplementIn
) -> dict[str, object]:
    try:
        result = batch_workflow_service.supplement_pages(
            batch_key,
            contract_key,
            [page.model_dump() for page in payload.pages],
            operator=payload.operator,
            auto_process=payload.auto_process,
        )
    except (BatchNotFound, ContractNotFound, BatchWorkflowError, ValueError) as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "message": "续页已受理，仅更新该合同的办理资格", **result}


@router.post("/batches/{batch_key}/contracts/{contract_key}/corrections")
def correct_page(
    batch_key: str, contract_key: str, payload: CorrectionIn
) -> dict[str, object]:
    try:
        result = batch_workflow_service.correct_page(
            batch_key,
            contract_key,
            payload.model_dump(exclude={"operator", "auto_process"}),
            operator=payload.operator,
            auto_process=payload.auto_process,
        )
    except (BatchNotFound, ContractNotFound, BatchWorkflowError, ValueError) as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "message": result.get("message", "更正页已作为新版本登记，原件记录保留"), **result}


@router.post("/paragraphs/{task_id}/register")
def register_task(task_id: int, payload: RegisterTaskIn | None = None) -> dict[str, object]:
    operator = payload.operator if payload else "批量审核"
    try:
        result = batch_workflow_service.register_task(task_id, operator=operator)
    except BatchNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (BatchWorkflowError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": "段落条款已登记并写入批次回执", **result}
