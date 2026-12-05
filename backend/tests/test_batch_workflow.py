"""批量送审恢复、幂等、续页、去重和版本更正的回归验收。"""
from __future__ import annotations

import copy
import os
import tempfile
from pathlib import Path

# 必须在导入 app.store 之前指定独立数据库，避免污染开发 runtime。
os.environ.setdefault(
    "WORKBENCH_DB",
    str(Path(tempfile.mkdtemp(prefix="contract-review-batch-test-")) / "workbench.sqlite3"),
)

from app.batch_demo import (  # noqa: E402
    a_second_page_correction,
    b_second_page_supplement,
    initial_batch_payload,
)
from app.services.batch_workflow import BatchWorkflowService  # noqa: E402
from app.services.clause import ClauseService  # noqa: E402
from app.store import store  # noqa: E402


def _contract(batch: dict, key: str) -> dict:
    return next(item for item in batch["contracts"] if item["contract_key"] == key)


def _task(contract: dict, paragraph_key: str, version: str = "v1") -> dict:
    return next(
        task
        for task in contract["paragraphs"]
        if task["paragraph_key"] == paragraph_key and task["version"] == version
    )


def test_initial_batch_reports_ready_waiting_and_deduplication():
    service = BatchWorkflowService()
    payload = initial_batch_payload("BATCH-TEST-001", auto_process=True)

    batch = service.submit_batch(payload)

    assert batch["replayed"] is False
    assert batch["contract_count"] == 3
    assert batch["duplicate_page_count"] == 1

    a = _contract(batch, "A")
    b = _contract(batch, "B")
    c = _contract(batch, "C")

    assert a["readiness"] == "ready"
    assert a["missing_pages"] == []
    assert a["registered_count"] == 4
    assert {task["clause_no"] for task in a["paragraphs"]} == {
        task["clause_no"] for task in a["paragraphs"] if task["receipt_status"] == "registered"
    }

    assert b["readiness"] == "waiting_pages"
    assert b["status_label"] == "待续交"
    assert b["missing_pages"] == [2]
    assert b["registered_count"] == 0
    # 缺页合同只暂缓本合同；第一页段落任务仍已建档，但不会提前送条款抽取。
    assert b["paragraph_total"] == 2

    assert c["readiness"] == "ready"
    assert c["duplicate_count"] == 1
    duplicate = c["duplicate_pages"][0]
    assert duplicate["page_key"] == "C-P2"
    assert duplicate["duplicate_of_page_id"] == c["accepted_pages"][1]["id"]
    assert c["paragraph_total"] == 2

    legacy = next(row for row in store.rows("batch") if row["批次编号"] == "BATCH-TEST-001")
    assert "待续交" in legacy["完成状态"] or "待续交" in legacy["审核进度"]


def test_replay_is_idempotent_and_does_not_create_duplicate_clauses():
    service = BatchWorkflowService()
    payload = initial_batch_payload("BATCH-TEST-REPLAY", auto_process=True)
    first = service.submit_batch(payload)
    clause_count_before = len(store.rows("clause"))

    second = service.submit_batch(copy.deepcopy(payload))

    assert second["replayed"] is True
    assert second["id"] == first["id"]
    assert second["receipt_count"] == first["receipt_count"]
    assert len(store.rows("clause")) == clause_count_before

    conflicting = copy.deepcopy(payload)
    conflicting["title"] = "不同材料"
    try:
        service.submit_batch(conflicting)
    except Exception as exc:
        assert "不同材料" in str(exc) or "不同" in str(exc)
    else:
        raise AssertionError("相同批次编号提交不同材料必须冲突")


def test_interrupted_clause_receipt_is_recovered_and_resume_keeps_identity():
    service = BatchWorkflowService()
    batch_key = "BATCH-TEST-RECOVER"
    payload = initial_batch_payload(batch_key, auto_process=False)
    submitted = service.submit_batch(payload)

    a_before = _contract(submitted, "A")
    first_task = _task(a_before, "A-P1-01")
    assert first_task["receipt_status"] == "pending"
    assert first_task["clause_no"].startswith("CL-")

    # 模拟条款抽取入口已经成功登记，但批次回执更新被屏蔽、进程随后中断。
    clause, created = ClauseService().create_entry(
        {
            "条款编号": first_task["clause_no"],
            "条款内容": first_task["text"],
            "条款分类": first_task["classification"],
            "关联合同": "HT-JIA-2026-001",
            "负责人": "条款抽取",
            "附注": "中断前条款抽取已登记，批次未收到回执",
        }
    )
    assert created is not None and clause is not None
    clause_id = int(clause["id"])

    # 重启后使用新的服务对象读取同一个 SQLite 持久化仓库。
    restarted = BatchWorkflowService()
    recovered = restarted.recover_batch(batch_key)
    recovered_task = next(
        item for item in recovered["recovered_tasks"] if item["paragraph_key"] == "A-P1-01"
    )
    assert recovered_task["clause_id"] == clause_id
    assert recovered_task["clause_no"] == first_task["clause_no"]

    recovered_batch = restarted.get_batch(batch_key)
    a = _contract(recovered_batch, "A")
    recovered_first = _task(a, "A-P1-01")
    assert recovered_first["clause_id"] == clause_id
    assert recovered_first["receipt_status"] == "registered"

    # 原条款身份可直接进入条款抽取的后续确认动作，编号不变。
    confirmed, message = ClauseService().run_action(clause_id, "条款确认")
    assert confirmed is not None
    assert confirmed["id"] == clause_id
    assert confirmed["status"] == "已确认"
    assert "条款已条款确认" in message

    # 完全相同的批次重发：只恢复原申请，不新建批次或条款。
    replay = restarted.submit_batch(copy.deepcopy(payload))
    assert replay["replayed"] is True
    replayed_a = _contract(replay, "A")
    assert _task(replayed_a, "A-P1-01")["clause_id"] == clause_id

    # 乙补第二页只改变乙的资格；甲的编号集合保持不变。
    a_ids_before = [
        task["clause_id"]
        for task in _contract(restarted.get_batch(batch_key), "A")["paragraphs"]
    ]
    supplement = restarted.supplement_pages(
        batch_key, "B", b_second_page_supplement()["pages"], auto_process=False
    )
    b = _contract(supplement["batch"], "B")
    assert b["missing_pages"] == []
    assert b["readiness"] == "registering"
    assert supplement["before_missing_pages"] == [2]

    after_supplement = restarted.get_batch(batch_key)
    a_after = _contract(after_supplement, "A")
    assert [task["clause_id"] for task in a_after["paragraphs"]] == a_ids_before

    # 先用恢复的甲身份继续办理剩余三段；第一段不得重复登记，也不得遗漏。
    process_a = restarted.process_batch(batch_key, contract_keys=["A"], mode="all")
    assert len(process_a["steps"]) == 3
    assert all(step["task_id"] != first_task["id"] for step in process_a["steps"])
    a_ready = _contract(restarted.get_batch(batch_key), "A")
    assert a_ready["readiness"] == "ready"
    assert a_ready["registered_count"] == 4
    assert len({task["clause_id"] for task in a_ready["paragraphs"]}) == 4
    assert _task(a_ready, "A-P1-01")["clause_id"] == clause_id

    # 乙独立推进：两页共四段全部登记。
    process_b = restarted.process_batch(batch_key, contract_keys=["B"], mode="all")
    assert len(process_b["steps"]) == 4
    b_ready = _contract(restarted.get_batch(batch_key), "B")
    assert b_ready["readiness"] == "ready"
    assert b_ready["registered_count"] == 4
    assert [task["page_no"] for task in b_ready["paragraphs"]] == [1, 1, 2, 2]

    process_c = restarted.process_batch(batch_key, contract_keys=["C"], mode="all")
    assert len(process_c["steps"]) == 2
    c_ready = _contract(restarted.get_batch(batch_key), "C")
    assert c_ready["readiness"] == "ready"
    assert c_ready["duplicate_count"] == 1

    # 勾选“登记后条款确认”的全量办理会把恢复的原条款和新登记段落一并推进。
    confirm_a = restarted.process_batch(
        batch_key, contract_keys=["A"], mode="all", confirm=True
    )
    assert len(confirm_a["steps"]) == 3
    a_confirmed = _contract(restarted.get_batch(batch_key), "A")
    assert all(task["confirmed_at"] for task in a_confirmed["paragraphs"])
    assert all(
        ClauseService().get_entry(int(task["clause_id"]))["status"] == "已确认"
        for task in a_confirmed["paragraphs"]
    )


def test_correction_creates_new_version_receipts_and_replay_keeps_original():
    service = BatchWorkflowService()
    batch_key = "BATCH-TEST-CORRECT"
    payload = initial_batch_payload(batch_key, auto_process=True)
    service.submit_batch(payload)

    correction = service.correct_page(
        batch_key, "A", a_second_page_correction(), auto_process=True
    )
    corrected_batch = correction["batch"]
    a = _contract(corrected_batch, "A")

    old_p1 = _task(a, "A-P2-01", "v1")
    old_p2 = _task(a, "A-P2-02", "v1")
    new_p1 = _task(a, "A-P2-01", "v2")
    new_p2 = _task(a, "A-P2-02", "v2")

    assert old_p1["clause_id"] is not None and new_p1["clause_id"] is not None
    assert old_p1["clause_id"] != new_p1["clause_id"]
    assert old_p2["clause_id"] != new_p2["clause_id"]

    old_clause = ClauseService().get_entry(int(old_p1["clause_id"]))
    new_clause = ClauseService().get_entry(int(new_p1["clause_id"]))
    assert "保密期限为三年" in old_clause["条款内容"]
    assert "更正版" not in old_clause["条款内容"]
    assert "保密期限调整为五年" in new_clause["条款内容"]
    assert old_clause["clause_uid"].endswith("::v1")
    assert new_clause["clause_uid"].endswith("::v2")

    # 同一更正版本重复提交只生效一次；按持久化原载荷重放早期批次也保持幂等。
    clause_count_before_repeat = len(store.rows("clause"))
    repeat_correction = service.correct_page(
        batch_key, "A", a_second_page_correction(), auto_process=True
    )
    assert repeat_correction["replayed"] is True
    assert repeat_correction["added_paragraphs"] == 2
    assert len(store.rows("clause")) == clause_count_before_repeat
    replayed_service_batch = service.replay_batch(batch_key)
    assert replayed_service_batch["replayed"] is True

    # 更正后重放早期完全相同的提交：返回原批次，回执仍分别指向 v1/v2。
    replayed = service.submit_batch(copy.deepcopy(payload))
    assert replayed["replayed"] is True
    replayed_a = _contract(replayed, "A")
    assert _task(replayed_a, "A-P2-01", "v1")["clause_id"] == old_p1["clause_id"]
    assert _task(replayed_a, "A-P2-01", "v2")["clause_id"] == new_p1["clause_id"]
    assert _task(replayed_a, "A-P2-02", "v1")["clause_id"] == old_p2["clause_id"]
    assert _task(replayed_a, "A-P2-02", "v2")["clause_id"] == new_p2["clause_id"]

    versions = {item["version"]: item for item in replayed_a["version_receipts"]}
    assert versions["v1"]["receipt_count"] == 4
    assert versions["v2"]["receipt_count"] == 2
    assert versions["v1"]["clause_ids"][:2] == [
        _task(replayed_a, "A-P1-01", "v1")["clause_id"],
        _task(replayed_a, "A-P1-02", "v1")["clause_id"],
    ]
