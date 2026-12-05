#!/usr/bin/env python3
"""批量送审端到端验收脚本。

它会用独立 SQLite 数据库启动真实 FastAPI 服务，完整执行题目中的流程：
1. 提交甲完整、乙缺第二页、丙重复页的第一批材料；
2. 另开同材料第二批，直接在条款抽取入口登记甲第一段；
3. 不更新批次回执并重启服务；
4. 从条款入口核实编号，从批次入口恢复；
5. 并发重发完全相同批次并补交乙第二页；
6. 恢复甲条款并续办其余段落，独立推进乙；
7. 更正甲第二页后重放早期提交，核对原件版/更正版回执。

用法：
    backend/.venv/bin/python backend/scripts/accept_batch_workflow.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.batch_demo import (  # noqa: E402
    a_second_page_correction,
    b_second_page_supplement,
    initial_batch_payload,
)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request(method: str, base_url: str, path: str, body: dict | None = None):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        base_url + path, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read().decode("utf-8")
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"detail": raw}
        return exc.code, payload


def wait_health(base_url: str, process: subprocess.Popen, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"服务进程提前退出，code={process.returncode}")
        try:
            status, payload = request("GET", base_url, "/api/health")
            if status == 200 and payload.get("ok"):
                return
        except Exception as exc:  # noqa: BLE001 - startup polling
            last_error = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"后端健康检查超时：{last_error}")


class Server:
    def __init__(self, db_path: Path, port: int):
        self.db_path = db_path
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.log_path = db_path.parent / "uvicorn.log"
        self.log_file = self.log_path.open("wb")
        env = os.environ.copy()
        env["WORKBENCH_DB"] = str(db_path)
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=BACKEND_ROOT,
            env=env,
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
        )
        wait_health(self.base_url, self.process)

    def restart(self) -> None:
        self.stop()
        time.sleep(0.5)
        self.__init__(self.db_path, self.port)  # type: ignore[misc]

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        self.log_file.close()


class Checks:
    def __init__(self) -> None:
        self.results: list[dict] = []

    def check(self, name: str, condition: bool, detail: object = None) -> bool:
        self.results.append({"name": name, "ok": bool(condition), "detail": detail})
        marker = "PASS" if condition else "FAIL"
        print(f"[{marker}] {name}")
        if detail is not None and not condition:
            print(f"       detail={json.dumps(detail, ensure_ascii=False)[:2000]}")
        return bool(condition)

    @property
    def failed(self) -> list[dict]:
        return [item for item in self.results if not item["ok"]]


def contract(batch: dict, key: str) -> dict:
    return next(item for item in batch["contracts"] if item["contract_key"] == key)


def task(contract_row: dict, paragraph_key: str, version: str = "v1") -> dict:
    return next(
        item
        for item in contract_row["paragraphs"]
        if item["paragraph_key"] == paragraph_key and item["version"] == version
    )


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="contract-batch-accept-"))
    db_path = workdir / "workbench.sqlite3"
    port = free_port()
    checks = Checks()
    server = Server(db_path, port)
    transcript: dict = {"workdir": str(workdir), "port": port, "steps": []}

    try:
        # 1. 第一批：完整甲、缺页乙、重复页丙。
        first_payload = initial_batch_payload("BATCH-LIVE-001", auto_process=True)
        status, response = request("POST", server.base_url, "/api/batch-review/batches", first_payload)
        checks.check("第一批提交返回 200", status == 200, response)
        first_batch = response.get("batch", {})
        transcript["first_batch_summary"] = {
            "batch_key": first_batch.get("batch_key"),
            "overall_status": first_batch.get("overall_status"),
            "contracts": [
                {
                    "key": c["contract_key"],
                    "readiness": c["readiness"],
                    "missing_pages": c["missing_pages"],
                    "duplicate_count": c["duplicate_count"],
                    "registered": c["registered_count"],
                    "total": c["paragraph_total"],
                }
                for c in first_batch.get("contracts", [])
            ],
        }
        first_a = contract(first_batch, "A")
        first_b = contract(first_batch, "B")
        first_c = contract(first_batch, "C")
        checks.check("甲两页四段全部就绪并取得回执", first_a["readiness"] == "ready" and first_a["registered_count"] == 4, first_a)
        checks.check("乙缺第二页且整合同暂缓、不登记第一段", first_b["readiness"] == "waiting_pages" and first_b["missing_pages"] == [2] and first_b["registered_count"] == 0, first_b)
        checks.check("丙重复页被去重且唯一材料仍就绪", first_c["duplicate_count"] == 1 and first_c["readiness"] == "ready" and first_c["paragraph_total"] == 2, first_c)
        checks.check("重复页指向第一次受理的来源页", first_c["duplicate_pages"][0]["duplicate_of_page_id"] == first_c["accepted_pages"][1]["id"], first_c["duplicate_pages"])

        # 2. 另开一批相同材料，但先不自动办理，用于制造“条款已登记、批次回执丢失”。
        recover_key = "BATCH-LIVE-RECOVER-002"
        second_payload = initial_batch_payload(recover_key, auto_process=False)
        status, response = request("POST", server.base_url, "/api/batch-review/batches", second_payload)
        checks.check("恢复批次提交返回 200", status == 200, response)
        second_batch = response["batch"]
        recover_a = contract(second_batch, "A")
        lost_task = task(recover_a, "A-P1-01")
        checks.check("中断前段落任务有稳定条款编号", lost_task["clause_no"].startswith("CL-"), lost_task)

        # 3. 直接走条款抽取登记入口成功登记甲第一段；不调用批次回执更新。
        clause_values = {
            "条款编号": lost_task["clause_no"],
            "条款内容": lost_task["text"],
            "条款分类": lost_task["classification"],
            "关联合同": "HT-JIA-2026-001",
            "负责人": "条款抽取",
            "附注": "验收场景：条款抽取已成功，批次回执更新被屏蔽",
        }
        status, clause_response = request("POST", server.base_url, "/api/clause", {"values": clause_values})
        checks.check("条款抽取入口登记甲第一段成功", status == 200 and clause_response.get("ok") and clause_response.get("entry"), clause_response)
        lost_clause_id = int(clause_response["entry"]["id"])

        # 4. 重启服务；数据库和已提交条款均持久化。
        server.restart()

        # 5. 从甲的条款登记入口按编号核实已有编号。
        query = "/api/clause?" + urllib.parse.urlencode({"条款编号": lost_task["clause_no"], "size": "200"})
        status, clause_list = request("GET", server.base_url, query)
        found_clause = next((row for row in clause_list.get("items", []) if row.get("条款编号") == lost_task["clause_no"]), None)
        checks.check("重启后条款入口仍能按原编号找回甲第一段", status == 200 and found_clause is not None and int(found_clause["id"]) == lost_clause_id, clause_list)

        # 6. 从批次办理入口恢复原申请，对账条款登记回执集。
        status, recover_response = request("POST", server.base_url, f"/api/batch-review/batches/{recover_key}/recover", {})
        checks.check("批次恢复接口返回 200", status == 200, recover_response)
        recovered_batch = recover_response.get("batch", {})
        # recover 端点把 recovered_tasks 放在 batch 对象内（服务返回快照后附加）。
        recovered_items = recover_response.get("batch", {}).get("recovered_tasks", [])
        recovered_task = next((item for item in recovered_items if item["paragraph_key"] == "A-P1-01"), None)
        checks.check("恢复时找回中断前已登记的甲第一段且沿用原条款 ID", recovered_task is not None and int(recovered_task["clause_id"]) == lost_clause_id, recovered_items)
        restored_a = contract(recovered_batch, "A")
        restored_first = task(restored_a, "A-P1-01")
        checks.check("批次任务已绑定原条款身份", restored_first["clause_id"] == lost_clause_id and restored_first["receipt_status"] == "registered", restored_first)

        # 原条款进入条款抽取后续确认，编号不变。
        status, confirm_response = request("POST", server.base_url, f"/api/clause/{lost_clause_id}/actions", {"action": "条款确认"})
        checks.check("恢复的甲条款可继续执行条款确认且 ID 不变", status == 200 and confirm_response.get("ok") and confirm_response["entry"]["id"] == lost_clause_id and confirm_response["entry"]["status"] == "已确认", confirm_response)

        # 7. 完全相同批次重发与乙第二页续交同时到达。
        supplement_body = {"pages": b_second_page_supplement()["pages"], "operator": "乙合同补交", "auto_process": False}
        with ThreadPoolExecutor(max_workers=2) as pool:
            replay_future = pool.submit(request, "POST", server.base_url, "/api/batch-review/batches", second_payload)
            supplement_future = pool.submit(request, "POST", server.base_url, f"/api/batch-review/batches/{recover_key}/contracts/B/supplements", supplement_body)
            replay_status, replay_response = replay_future.result()
            supplement_status, supplement_response = supplement_future.result()

        checks.check("并发重发原批次返回 200", replay_status == 200, replay_response)
        replay_batch = replay_response.get("batch", {})
        checks.check("完全相同批次重放只恢复原批次（replayed=true 且 ID 不变）", replay_batch.get("replayed") is True and replay_batch.get("id") == second_batch.get("id"), replay_batch)
        checks.check("并发补交乙第二页返回 200", supplement_status == 200, supplement_response)
        supplement_batch = supplement_response.get("batch", {})
        supplement_b = contract(supplement_batch, "B")
        checks.check("乙补件后 missing_pages 清空且只改变乙资格", supplement_b["missing_pages"] == [] and supplement_b["readiness"] == "registering", supplement_b)

        final_before_a = request("GET", server.base_url, f"/api/batch-review/batches/{recover_key}")[1]["batch"]
        a_registered_ids_before = [
            item["clause_id"] for item in contract(final_before_a, "A")["paragraphs"]
            if item["clause_id"] is not None
        ]

        # 8. 先用恢复的甲条款继续办理剩余三段。
        status, process_a = request("POST", server.base_url, f"/api/batch-review/batches/{recover_key}/process", {"contract_keys": ["A"], "mode": "all"})
        checks.check("甲剩余三段逐条登记成功", status == 200 and len(process_a.get("steps", [])) == 3, process_a)
        final_recovered = request("GET", server.base_url, f"/api/batch-review/batches/{recover_key}")[1]["batch"]
        final_a = contract(final_recovered, "A")
        checks.check("甲编号不变且四段无遗漏", final_a["readiness"] == "ready" and final_a["registered_count"] == 4 and task(final_a, "A-P1-01")["clause_id"] == lost_clause_id and len({t["clause_id"] for t in final_a["paragraphs"]}) == 4, final_a)
        checks.check(
            "乙补件未改变甲已登记条款的身份集合",
            all(task(final_a, key)["clause_id"] in a_registered_ids_before for key in ["A-P1-01"])
            and task(final_a, "A-P1-01")["clause_id"] == lost_clause_id,
            {"before_registered_ids": a_registered_ids_before, "after_ids": [t["clause_id"] for t in final_a["paragraphs"]]},
        )

        # 9. 乙独立推进两页四段。
        status, process_b = request("POST", server.base_url, f"/api/batch-review/batches/{recover_key}/process", {"contract_keys": ["B"], "mode": "all"})
        checks.check("乙独立推进四段登记", status == 200 and len(process_b.get("steps", [])) == 4, process_b)
        final_recovered = request("GET", server.base_url, f"/api/batch-review/batches/{recover_key}")[1]["batch"]
        final_b = contract(final_recovered, "B")
        checks.check("乙补页后两页四段全部就绪", final_b["readiness"] == "ready" and final_b["registered_count"] == 4 and [t["page_no"] for t in final_b["paragraphs"]] == [1, 1, 2, 2], final_b)

        status, process_c = request("POST", server.base_url, f"/api/batch-review/batches/{recover_key}/process", {"contract_keys": ["C"], "mode": "all"})
        checks.check("丙唯一两段完成办理且重复页仍只计一次", status == 200 and len(process_c.get("steps", [])) == 2, process_c)

        # 10. 更正甲第二页为 v2，再重放早期完全相同提交。
        correction = a_second_page_correction()
        status, correction_response = request("POST", server.base_url, f"/api/batch-review/batches/{recover_key}/contracts/A/corrections", correction)
        checks.check("甲第二页更正版登记返回 200", status == 200, correction_response)
        corrected_batch = correction_response.get("batch", {})
        corrected_a = contract(corrected_batch, "A")
        old_corrected_task = task(corrected_a, "A-P2-01", "v1")
        new_corrected_task = task(corrected_a, "A-P2-01", "v2")
        checks.check("更正版生成新条款身份，原件回执保留", old_corrected_task["clause_id"] is not None and new_corrected_task["clause_id"] is not None and old_corrected_task["clause_id"] != new_corrected_task["clause_id"], {"old": old_corrected_task, "new": new_corrected_task})

        status, replay_early = request("POST", server.base_url, "/api/batch-review/batches", second_payload)
        checks.check("更正后重放早期批次返回 200", status == 200, replay_early)
        early_batch = replay_early.get("batch", {})
        checks.check("早期提交重放仍为同一原批次且不重复生效", early_batch.get("replayed") is True and early_batch.get("id") == second_batch.get("id"), early_batch)
        replay_a = contract(early_batch, "A")
        replay_old = task(replay_a, "A-P2-01", "v1")
        replay_new = task(replay_a, "A-P2-01", "v2")
        checks.check("重放回执分别指向原件 v1 与更正版 v2", replay_old["clause_id"] == old_corrected_task["clause_id"] and replay_new["clause_id"] == new_corrected_task["clause_id"], {"old": replay_old, "new": replay_new})

        old_clause_status, old_clause = request("GET", server.base_url, f"/api/clause/{old_corrected_task['clause_id']}")
        new_clause_status, new_clause = request("GET", server.base_url, f"/api/clause/{new_corrected_task['clause_id']}")
        checks.check("更正前条款原文保留且未被更正文本顶替", old_clause_status == 200 and "保密期限为三年" in old_clause.get("条款内容", "") and "更正版" not in old_clause.get("条款内容", ""), old_clause)
        checks.check("新页结果指向更正版条款", new_clause_status == 200 and "保密期限调整为五年" in new_clause.get("条款内容", ""), new_clause)

        # 第一批原始验收批的状态未被第二批补件/更正污染。
        status, first_after = request("GET", server.base_url, f"/api/batch-review/batches/{first_payload['batch_key']}")
        first_after_batch = first_after.get("batch", {})
        checks.check("第一批乙仍保持缺页待续交、丙重复结果不变", contract(first_after_batch, "B")["missing_pages"] == [2] and contract(first_after_batch, "C")["duplicate_count"] == 1, first_after_batch)

        transcript["final_batch"] = request("GET", server.base_url, f"/api/batch-review/batches/{recover_key}")[1].get("batch")
        transcript["checks"] = checks.results
        print("\n=== 验收结果 ===")
        print(json.dumps({
            "workdir": str(workdir),
            "total": len(checks.results),
            "passed": len(checks.results) - len(checks.failed),
            "failed": len(checks.failed),
            "failed_names": [item["name"] for item in checks.failed],
        }, ensure_ascii=False, indent=2))
        transcript_path = workdir / "acceptance-transcript.json"
        transcript_path.write_text(
            json.dumps(transcript, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        stable_transcript = BACKEND_ROOT / "runtime" / "acceptance-transcript.json"
        stable_transcript.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(transcript_path, stable_transcript)
        print(f"完整回执记录：{transcript_path}")
        print(f"仓库内稳定副本：{stable_transcript}")
        return 1 if checks.failed else 0
    finally:
        server.stop()


if __name__ == "__main__":
    raise SystemExit(main())
