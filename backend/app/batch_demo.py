"""验收场景使用的甲、乙、丙合同材料。

这些构造数据同时被后端回归测试和可重复执行的端到端验收脚本使用，避免
测试脚本与演示脚本各自维护一套不一致的页面/段落身份。
"""
from __future__ import annotations

import copy
from typing import Any


def initial_batch_payload(batch_key: str = "BATCH-ACCEPT-001", *, auto_process: bool = True) -> dict[str, Any]:
    """甲完整两页、乙只有第一页（缺第二页）、丙重复提交第二页。"""
    return {
        "batch_key": batch_key,
        "title": "甲完整 / 乙缺页 / 丙重复页验收批",
        "source": "contract-pages-acceptance",
        "operator": "批量审核验收员",
        "auto_process": auto_process,
        "contracts": [
            {
                "contract_key": "A",
                "contract_no": "HT-JIA-2026-001",
                "contract_name": "甲公司采购合同",
                "expected_page_numbers": [1, 2],
                "pages": [
                    {
                        "page_no": 1,
                        "page_key": "A-P1",
                        "version": "v1",
                        "content": "甲合同第一页：付款与争议解决",
                        "paragraphs": [
                            {
                                "paragraph_key": "A-P1-01",
                                "paragraph_no": 1,
                                "classification": "付款条款",
                                "text": "甲方应在验收合格后十个工作日内支付合同总价的百分之九十。",
                            },
                            {
                                "paragraph_key": "A-P1-02",
                                "paragraph_no": 2,
                                "classification": "争议解决",
                                "text": "因本合同引起的争议，双方应先协商；协商不成的，提交甲方所在地人民法院诉讼解决。",
                            },
                        ],
                    },
                    {
                        "page_no": 2,
                        "page_key": "A-P2",
                        "version": "v1",
                        "content": "甲合同第二页：保密与期限",
                        "paragraphs": [
                            {
                                "paragraph_key": "A-P2-01",
                                "paragraph_no": 1,
                                "classification": "保密条款",
                                "text": "乙方应对在履行合同过程中知悉的商业秘密承担保密义务，保密期限为三年。",
                            },
                            {
                                "paragraph_key": "A-P2-02",
                                "paragraph_no": 2,
                                "classification": "合同期限",
                                "text": "本合同自双方签字盖章之日起生效，有效期为两年；期满前三十日可协商续期。",
                            },
                        ],
                    },
                ],
            },
            {
                "contract_key": "B",
                "contract_no": "HT-YI-2026-002",
                "contract_name": "乙公司运维服务合同",
                "expected_page_numbers": [1, 2],
                "pages": [
                    {
                        "page_no": 1,
                        "page_key": "B-P1",
                        "version": "v1",
                        "content": "乙合同第一页：服务范围与费用",
                        "paragraphs": [
                            {
                                "paragraph_key": "B-P1-01",
                                "paragraph_no": 1,
                                "classification": "服务范围",
                                "text": "乙方按附件清单提供系统运维服务，服务时间为工作日九点至十八点。",
                            },
                            {
                                "paragraph_key": "B-P1-02",
                                "paragraph_no": 2,
                                "classification": "服务费用",
                                "text": "年度服务费为人民币十二万元，按季度平均支付。",
                            },
                        ],
                    }
                ],
            },
            {
                "contract_key": "C",
                "contract_no": "HT-BING-2026-003",
                "contract_name": "丙公司设备采购合同",
                "expected_page_numbers": [1, 2],
                "pages": [
                    {
                        "page_no": 1,
                        "page_key": "C-P1",
                        "version": "v1",
                        "content": "丙合同第一页：交货",
                        "paragraphs": [
                            {
                                "paragraph_key": "C-P1-01",
                                "paragraph_no": 1,
                                "classification": "交货条款",
                                "text": "丙方应于合同生效后十五日内交付全部设备，并随附出厂合格证。",
                            }
                        ],
                    },
                    {
                        "page_no": 2,
                        "page_key": "C-P2",
                        "version": "v1",
                        "content": "丙合同第二页：质量保证",
                        "paragraphs": [
                            {
                                "paragraph_key": "C-P2-01",
                                "paragraph_no": 1,
                                "classification": "质量保证",
                                "text": "设备质量保证期为十二个月，质保期内发生质量问题由丙方负责更换。",
                            }
                        ],
                    },
                    # 同一来源页在同批材料中重复到达：只能去重生效一次。
                    {
                        "page_no": 2,
                        "page_key": "C-P2",
                        "source_page_key": "C-P2",
                        "version": "v1",
                        "content": "丙合同第二页：质量保证（重复送达副本）",
                        "paragraphs": [
                            {
                                "paragraph_key": "C-P2-01",
                                "paragraph_no": 1,
                                "classification": "质量保证",
                                "text": "设备质量保证期为十二个月，质保期内发生质量问题由丙方负责更换。",
                            }
                        ],
                    },
                ],
            },
        ],
    }


def b_second_page_supplement() -> dict[str, Any]:
    return {
        "pages": [
            {
                "page_no": 2,
                "page_key": "B-P2",
                "version": "v1",
                "content": "乙合同续交第二页：验收与违约",
                "paragraphs": [
                    {
                        "paragraph_key": "B-P2-01",
                        "paragraph_no": 1,
                        "classification": "验收条款",
                        "text": "每季度服务期满后五个工作日内，甲方按服务水平指标组织验收。",
                    },
                    {
                        "paragraph_key": "B-P2-02",
                        "paragraph_no": 2,
                        "classification": "违约责任",
                        "text": "乙方未达到可用性指标的，应按约定支付违约金并赔偿损失。",
                    },
                ],
            }
        ]
    }


def a_second_page_correction() -> dict[str, Any]:
    return {
        "page_no": 2,
        "page_key": "A-P2",
        "version": "v2",
        "previous_version": "v1",
        "content": "甲合同第二页更正版：保密期限五年、合同有效期三年",
        "paragraphs": [
            {
                "paragraph_key": "A-P2-01",
                "paragraph_no": 1,
                "classification": "保密条款",
                "text": "更正版：乙方应对在履行合同过程中知悉的商业秘密承担保密义务，保密期限调整为五年，且不得向第三方披露。",
            },
            {
                "paragraph_key": "A-P2-02",
                "paragraph_no": 2,
                "classification": "合同期限",
                "text": "更正版：本合同自双方签字盖章之日起生效，有效期调整为三年；期满前三十日可协商续期。",
            },
        ],
    }


def clone_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(payload)
