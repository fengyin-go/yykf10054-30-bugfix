# 故障诊断台

本地分类模型根据设备运行参数和历史检修记录判断故障类型，展示判断依据并将低置信度预测交给人工研判。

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
| 设备台账 | `device` | 设备 | 设备编号、设备名称、设备类型 |
| 运行参数 | `parameter` | 参数 | 参数编号、参数名称、当前数值 |
| 诊断模型 | `model` | 模型 | 模型版本、训练日期、准确率值 |
| 诊断预测 | `prediction` | 预测 | 预测编号、设备编号、预测故障 |
| 人工研判 | `review` | 研判 | 研判编号、原预测项、研判意见 |
| 维修记录 | `repair_log` | 维修记录 | 记录编号、故障类型、报修时间 |
| 传感器校准 | `sensor` | 传感器 | 传感器编号、安装位置、校准日期 |
| 趋势分析 | `trend` | 趋势 | 趋势编号、参数编号、变化方向 |
| 振动监测 | `vibration` | 振动 | 监测编号、振动频率、振幅数值 |
| 温度热像 | `thermal` | 温度 | 热像编号、最高温度、异常区域 |
| 润滑油分析 | `lubrication` | 润滑油 | 油样编号、采样日期、粘度数值 |
| 部件关联 | `component` | 部件 | 部件编号、部件名称、适用设备 |
| 训练样本 | `training` | 样本 | 样本编号、故障现象、标注类型 |
| 纠错记录 | `feedback` | 纠错 | 纠错编号、错误预测、正确故障 |
| 停机记录 | `downtime` | 停机 | 停机编号、设备编号、停机时长 |
| 诊断规则 | `rule` | 规则 | 规则编号、规则条件、故障类型 |
| 告警策略 | `alarm` | 告警 | 策略编号、告警级别、通知方式 |
| 检修计划 | `plan` | 计划 | 计划编号、设备编号、计划日期 |
| 可靠性指标 | `mtbf` | 可靠性 | 指标编号、MTBF值、MTTR值 |
| 诊断审计 | `audit` | 审计 | 审计编号、诊断时间、模型版本 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 否认语义修复与诊断证据链

本地分类器原先直接做关键词命中计数，`未见振动异常` 中的「振动异常」也被计为轴承故障票，
导致明确否认振动的文本被显示成「轴承故障 / 置信度 1」，否认语义丢失。

修复后的否认感知引擎位于 `backend/app/diagnosis/engine.py`，历史入口 `app/model.py:classify`
保持 `{category, confidence}` 形状并切换到新引擎：

- 文本按小句切分，否定词（无 / 未 / 没有 / 未见 / 未发现 / 否认 / 明确否认 / 排除 / 并非…）
  在小句作用域内管辖症状；转折词（但 / 然而…）会截断否定 scope。
- 每个命中症状都生成一条 `finding`：症状词、归属分类、极性 `confirmed/denied`、否定词、
  来源 `source_id/source_name`、`sentence_index` 与**精确原句**（来源文本的真实子串）。
- 只有 `confirmed` 症状参与类别计分；`denied` 症状保留在证据明细中但 `contributes=false`，
  不能成为任何已确认故障的贡献项。
- 全部症状被否认（或未命中症状词）时返回 `未知`、`confidence=0.0`，`reason` 逐条给出
  「哪个症状被哪个否定词、在哪个来源的哪句否认」，原因可查。
- 多来源聚合时每条症状都可回查来源与原句；跨来源矛盾（A 否认振动、B 确认振动）按极性分别留痕。

证据链工作流（`backend/app/diagnosis/service.py` + `app/routers/diagnosis.py`，数据落在
`diagnosis_cases` 表，与通用模块共用同一 SQLite 文件）：

- `POST /api/diagnosis/analyze`：多来源文本试分析（不落库）。
- `GET /api/diagnosis/cases`、`GET /api/diagnosis/cases/{code}`：案件完整证据链。
- `POST /api/diagnosis/cases`：建案；`POST /api/diagnosis/cases/{code}/sources`：**只追加**来源，
  重新聚合并生成不可变证据快照，同步诊断预测列表的最新分类与历史。
- `POST /api/diagnosis/reviews/{review_id}/sign`：人工逐项勾选核对症状判定后签字，
  回执（`receipt_no`、结论、`evidence_hash`、采用快照与全部 adopted_findings）冻结当次证据。
  已签回执不可重复签字；通用 `POST /api/review/{id}/actions` 的「研判确认」对挂证据链的
  研判单直接拒绝，防止绕开回执。
- `POST /api/diagnosis/cases/{code}/recheck`：必须引用晚于上次回执采用集合的新来源作为
  合法依据，生成新一轮研判单；新一轮签字生成新回执。后到矛盾证据永不改写已签回执的来源与结论，
  案件详情的时间线同时保留原结论、签字回执与随后证据。
- `POST /api/diagnosis/scenario/ensure|reset`：幂等播种 / 重置任务叙述的演练事件
  `EVT-VIB-20261207-001`（来源 `SRC-INIT` 明确否认振动等症状 → 预测「未知」；
  签字后追加 `SRC-LATE-VIB` 振动复测确认 → 翻转为「轴承故障」；R1 回执冻结「未知」，
  凭 B 发起复查 R2 并签出「轴承故障」回执）。后端启动时会自动 `ensure_scenario`。

前端：

- 「诊断预测」(`/prediction`) 与「人工研判」(`/review`) 列表新增「症状判定与复核」列，
  行内显示分类徽章 / 回执摘要；点击按钮打开 `frontend/src/components/DiagnosisDrawer.vue`：
  分类横幅与原因、按来源分组的逐句症状判定（确认/否认徽章、原句回查）、快照与时间线、
  追加来源、逐项核对签字与回执卡片、轮次切换与合法复查。
- 新增「诊断分析台」(`/diagnosis-lab`，`frontend/src/views/DiagnosisLab.vue`)，
  可粘贴多来源文本现场重跑纯否定与否定+绝缘两组输入。

验证：

```bash
cd backend
.venv/bin/python -m pytest tests/ -q                      # 20 项（含 test_diagnosis.py 12 项）
./run.sh                                                   # 启动后端（另开终端）
.venv/bin/python scripts/verify_negation_flow.py           # 29 项端到端断言，
                                                           # 报告写入 ../verification-report.md
cd ../frontend && npm run typecheck && npm run build       # 前端类型检查与构建
```

`scripts/verify_negation_flow.py` 依次完成：本地引擎与 HTTP 双重复跑纯否定（期望未知、原因可查）
和否定+绝缘（期望电气故障）；重置场景后核对预测列表初始为「未知/0.00」；签署 R1 并校验回执只绑定
来源 A 与快照指纹；追加矛盾来源 B 后核对预测列表翻为轴承故障而 R1 回执原样冻结；凭 B 发起复查 R2、
签字并核对预测列表 / R1+R2 回执 / 引擎独立复算三方一致，最后输出对比表与 Markdown 报告。
