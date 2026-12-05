# 合同审查台

本地NLP模型根据合同条款段落判断风险级别与缺失条款，展示判断依据并将模糊条款交给人工复核。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 合同登记 | `contract` | 合同 | 合同编号、合同名称、签约主体 |
| 条款抽取 | `clause` | 条款 | 条款编号、条款内容、条款分类 |
| 风险模型 | `risk_model` | 风险模型 | 模型版本、训练样本、准确率值 |
| 风险评估 | `risk_result` | 风险评估 | 评估编号、条款编号、风险等级 |
| 人工复核 | `review` | 人工复核 | 复核编号、原评估结果、复核意见 |
| 条款模板 | `template` | 条款模板 | 模板名称、条款分类、标准表述 |
| 缺失条款 | `gap` | 缺失条款 | 合同编号、缺失类型、影响程度 |
| 签约主体 | `party` | 签约主体 | 主体名称、信用等级、历史纠纷 |
| 期限管理 | `deadline` | 期限 | 期限编号、起算日期、截止日期 |
| 修订记录 | `amendment` | 修订记录 | 修订编号、修订内容、修订原因 |
| 关键词库 | `keyword` | 关键词 | 关键词、风险权重、匹配模式 |
| 训练样本 | `train_data` | 训练样本 | 样本编号、条款原文、标注结果 |
| 版本比对 | `compare` | 版本比对 | 比对编号、源版本号、目标版本 |
| 法规库 | `statute` | 法规 | 法规编号、法规名称、发布单位 |
| 纠错反馈 | `feedback` | 纠错 | 纠错编号、原预测项、正确结果 |
| 义务矩阵 | `obligation` | 义务矩阵 | 义务编号、责任主体、义务内容 |
| 违约金条款 | `penalty` | 违约金 | 条款编号、触发条件、计算方式 |
| 历史合同 | `history` | 历史合同 | 合同编号、合同摘要、履行状态 |
| 批量审核 | `batch` | 批量审核 | 批次编号、合同数量、审核进度 |
| 审核报告 | `report` | 审核报告 | 报告编号、合同编号、风险汇总 |

## 批量送审工作流

`/batch` 是新增的专用批量送审工作台，支持多选可评估合同并按页、按段落逐条推进；原通用批次台账仍保留在 `/batch-ledger` 和 `/api/batch`。

身份与去重规则：

- 批次用 `batch_key` 和提交载荷哈希识别，完全相同的批次重放只返回原申请。
- 合同用 `contract_key` 区分；原件页用 `(page_key, version)` 区分首次提交、续页和更正版。
- 段落稳定身份为 `batch_key::contract_key::page_key::paragraph_key::version`，并生成确定性条款编号 `CL-...`。
- 完整合同在受理后直接登记条款；缺页合同只建立待续交任务并暂缓该合同，不提前发送其页段。
- 同一来源页重复到达时记录重复页并忽略；乙补交第二页只更新乙的资格，不改变甲的条款身份。
- 中断后以条款抽取模块中实际存在的 `clause_uid` 或确定性 `条款编号` 为准找回回执；已登记条款继续使用原数据库 ID 进入确认等后续动作。
- 更正页使用新的 `version` 生成新段落任务和条款回执；更正前条款原文保留，早期批次重放仍指向原件版本。

专用接口前缀为 `/api/batch-review`：

| 方法与路径 | 用途 |
| --- | --- |
| `GET /demo-scenario` | 获取甲完整、乙缺页、丙重复页及补件/更正材料 |
| `GET /batches`、`GET /batches/{batch_key}` | 批次和合同/页面/段落回执快照 |
| `POST /batches` | 提交批次材料；相同 `batch_key` 与相同载荷幂等重放 |
| `POST /batches/{batch_key}/recover` | 重启后从条款登记入口对账并恢复批次 |
| `POST /batches/{batch_key}/replay` | 按持久化的原始载荷重放批次 |
| `POST /batches/{batch_key}/process` | 多选合同后按 `next`（每合同下一段）或 `all` 逐条登记 |
| `POST /batches/{batch_key}/contracts/{contract_key}/supplements` | 补交缺页 |
| `POST /batches/{batch_key}/contracts/{contract_key}/corrections` | 登记新版本更正页 |
| `POST /paragraphs/{task_id}/register` | 登记单个段落并写回批次回执 |

验收与回归：

```bash
cd backend
.venv/bin/pytest -q
.venv/bin/python scripts/accept_batch_workflow.py
```

端到端脚本会使用独立 SQLite 数据库启动真实 FastAPI 服务，执行“第一批查看就绪/待续交/去重 → 第二批制造条款已登记但回执丢失并重启 → 恢复 → 并发重放和乙补页 → 办理甲、乙 → 更正甲第二页并重放”的完整链路；当前为 31 项检查全部通过。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
