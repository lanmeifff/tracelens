# TraceLens

> **The flight recorder + QA line for LLM apps.** Trace every call, version prompts, run dataset evals, and know whether a change actually made things better.

**TraceLens** 是给 LLM 应用装上「行车记录仪 + 质检线」的开源平台：Tracing SDK 采集每次调用，Prompt 版本可管理，数据集评测可回归，A/B 对比说清改版到底变好还是变差。一个仓库即可跑通 **埋点 → 采集 → 可视化 → 评测 → 回归门禁** 全链路。

[![CI](https://github.com/lanmeifff/tracelens/actions/workflows/ci.yml/badge.svg)](https://github.com/lanmeifff/tracelens/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688)
![License](https://img.shields.io/badge/license-MIT-green)

![dashboard](docs/screenshot.png)

## 解决的痛点

上线后的 LLM 应用通常有三个问题：

- **效果不可测**：改完 prompt 只能靠感觉，没有可复现的数据集回归。
- **成本不可见**：不知道每次调用花了多少 token / 美元，也不知道改版是省钱还是烧钱。
- **问题难排查**：一次回答背后有检索、工具、多次模型调用，出错后无法回放整条链路。

TraceLens 提供对应的四件事：**Span 级 Trace 与瀑布流**、**Token/成本统计**、**数据集 + 指标 + LLM-as-judge 评测**、**Prompt 版本与 run 对比/回归门禁**。

## 核心能力

| 能力 | 说明 |
|---|---|
| Tracing SDK | 线程安全、contextvar 关联 span 树、后台线程批量上报（batch 20 / 2s）、队列满降级丢弃、`flush()` + atexit 保证不丢 |
| 自动脱敏 | 命中 `api_key / authorization / token / password / secret` 的字段值替换为 `***`，input/output 截断到 8KB |
| Collector API | `POST /v1/traces` API key 鉴权、trace_id 幂等、批量写入 SQLite（WAL） |
| 评测引擎 | `ThreadPoolExecutor` 并发 + 信号量限流 + 单 case 超时 + 失败重试 + 指标聚合（pass rate / avg / p95 / cost） |
| 7 类指标 | `exact_match`、`contains`、`regex`、`json_valid`、`json_fields`、`numeric_tolerance`、`llm_judge`，可加权、可注册 |
| LLM-as-judge | MockJudge 离线、确定性；LLMJudge 走真实模型并要求输出 JSON 分数，judge prompt 内置 rubric |
| Prompt 版本 | 模板多版本、激活/回滚、服务端 `difflib` unified diff |
| A/B 对比 | run 间 pass rate 差、提升/退化用例列表、逐 case 输出 diff、延迟/成本差 |
| 回归门禁 | `--min-pass-rate` 不达标 exit 1；`--baseline` 要求不低于历史 run（容差 0.02），可直接进 CI |
| 控制台 | 7 个服务端渲染页面：概览 / Traces / Trace 详情（瀑布流）/ Evals / 评测详情 / Compare / Prompts |
| 零配置 | provider 默认 `mock`，`demo seed` 后直接 `serve` 就能看到完整控制台 |

## 架构

```mermaid
flowchart LR
    subgraph App["LLM 应用 / Agent"]
        SDK["Tracing SDK<br/>Tracer / Span / flush"]
    end

    subgraph Platform["TraceLens"]
        Collector["Collector API<br/>POST /v1/traces<br/>API key + 幂等"]
        Engine["Eval Engine<br/>并发 / 超时 / 重试 / 聚合"]
        Judge["Judge<br/>MockJudge / LLMJudge"]
        Providers["Provider<br/>Mock / OpenAI 兼容"]
        Console["Web Console<br/>Jinja2 + CSS + 少量 JS"]
        CLI["CLI<br/>eval / compare / demo / serve"]
        API["REST API<br/>traces / prompts / datasets / evals"]
    end

    DB[("SQLite（WAL）<br/>traces · spans · prompts<br/>datasets · eval_runs · results")]

    SDK -->|"批量上报（失败降级）"| Collector
    Collector --> DB
    Engine --> Providers
    Engine --> Judge
    Engine --> DB
    CLI --> Engine
    CLI --> DB
    API --> DB
    Console --> DB
    DB --> API
```

一次请求：SDK 在业务代码里 `with tracer.trace(...)`，退出时把整棵 span 树投递到内存队列，后台线程批量 POST 到 Collector；Collector 鉴权后写入 SQLite；控制台从同一份数据渲染瀑布流，评测引擎从数据集 + PromptVersion 出发并发调用 provider，逐 case 计算指标并落库。

## 快速开始（3 条命令）

```bash
pip install -e ".[dev]"          # Python 3.12
tracelens demo seed              # 生成 demo 项目 / 36 条用例 / 3 个 Prompt 版本 / 3 次真实评测 / 24 条 trace
tracelens serve --port 8000      # 打开 http://127.0.0.1:8000
```

无需 API key、无需网络。provider 默认是 `mock`，界面与 CLI 都会显示 **`mock (simulated)`**。

### Docker

```bash
docker compose up -d --build
docker compose exec tracelens tracelens demo seed
# http://127.0.0.1:8000
```

数据通过 `./data` 卷持久化。

## Demo：真实跑出来的评测数字

`support_tickets` 评测集共 **36 条中文客服工单**，任务是把工单抽取成固定 JSON：

```json
{"category": "退款|物流|质量|账号|其他", "priority": "P0|P1|P2", "sentiment": "负向|中性|正向", "summary": "…"}
```

三个 Prompt 版本体现真实的 prompt 工程差异：

| 版本 | 改动 | 通过率（真实执行） | 用例 | 平均延迟 | P95 | 成本（估算） |
|---|---|---|---|---|---|---|
| v1 | 只给任务描述，无 schema、无示例 | **0.0%**（0/36） | 36 | 25 ms | 26 ms | $0.000453 |
| v2 | 加输出 schema + 3 个 few-shot | **72.2%**（26/36） | 36 | 26 ms | 26 ms | $0.002633 |
| v3 | v2 + 边界规则（退款诉求优先）+ 只输出 JSON | **97.2%**（35/36） | 36 | 26 ms | 26 ms | $0.003081 |

> 上表数字由 `tracelens demo seed` 现场跑出，不是写死的常量；不同机器延迟会有波动，通过率与样本数稳定。

![eval detail](docs/screenshot-eval.png)

> 评测详情页：通过率、P95、成本、各指标通过率与失败用例的 expected / actual diff。

**机制为什么是真的**：`MockProvider` 不是固定返回 JSON 的假模型，而是一个离线规则抽取器——它从渲染后的 prompt 中解析「是否包含 schema」「是否包含边界规则」：
- v1 没有 schema → 输出自由文本 → `json_valid` / `json_fields` 失败；
- v2 有 schema → 按「物流 > 质量 > 账号 > 退款」的关键词顺序抽取，12 条混合工单里退款优先的被判成物流/质量/账号；
- v3 的边界规则要求「含退款诉求优先退款」→ 这些边界用例被修正。

因此 v1 < v2 < v3 的提升来自 prompt 内容对模型行为的影响，而不是种子脚本写死的数字。**MockProvider 是可复现的离线模拟，用于演示评测流程，不代表真实模型能力。**

运行示例用 SDK 产生自己的 trace：

```bash
python examples/demo_support_agent.py        # 上报 6 条 trace（含 1 条模拟错误）
# 另开终端：tracelens serve
```

将 InsightSQL 的问答 run 转成 TraceLens span（跨项目叙事）：

```bash
python examples/insight_sql_bridge.py                 # 内置 3 条示例 run
python examples/insight_sql_bridge.py --input runs.json
```

## 核心设计

### 1. SDK：批量上报、脱敏、失败降级

```python
from tracelens import Tracer

tracer = Tracer(endpoint="http://127.0.0.1:8000", api_key="tl_demo_key", project="demo")

with tracer.trace("answer_question", input={"q": "退款怎么处理？"}) as trace:
    with trace.span("retrieve", kind="retriever") as span:
        span.set_output({"doc_ids": [1, 2]})
    with trace.span("llm", kind="llm", model="mock-triage-v1") as span:
        span.set_usage(prompt_tokens=120, completion_tokens=32, cost_usd=0.00006)
        span.set_output({"text": "…"})
tracer.flush()   # 进程退出前同步发送剩余数据（atexit 也会兜底）
```

- **span 树**：`contextvars` 记录当前 span，嵌套 `with trace.span(...)` 自动建立 parent/child，异常自动标记 `status=error` 并记录错误信息。
- **批量与背压**：队列满时丢弃并计数（`dropped`），业务线程永不阻塞；上报失败指数退避重试 3 次，最终丢弃并计数。
- **脱敏与截断**：上报前递归脱敏敏感字段，input/output 按 UTF-8 字节截断到 8KB。
- **dry_run**：只打印不上报，本地调试无副作用。

![trace detail](docs/screenshot-trace.png)

> Trace 详情页：输入/输出、span 瀑布流与相对耗时；点开任意 span 可看模型、token、成本与错误。

### 2. 评测引擎：并发、超时、重试、聚合

- `ThreadPoolExecutor(max_workers=concurrency)` + 单 case 超时（默认 30s），超时 case 记为失败并附 `timeout` 错误，不会拖垮整轮评测。
- 失败重试默认 1 次；每个 case 记录 attempts、latency、tokens、cost、逐指标明细。
- 加权指标分数 ≥ 阈值（默认 0.8）判定 `passed`；聚合 pass rate、avg/p95 延迟、总成本、分指标通过率与失败 case 列表。
- 指标函数注册在 `METRICS` 表里，新增指标只需 `@register("name")`。

### 3. Prompt 版本与 A/B 对比

- `PromptTemplate` 下挂多个 `PromptVersion`，可激活任意版本；评测 run 绑定具体版本 ID，保证可复现。
- Prompt 页展示 `difflib.unified_diff`，新增/删除行着色。
- `compare_runs` 输出 pass rate 差、提升/退化/持平 case 数、逐 case 的 base/cand 输出与分数，以及延迟、成本变化。

### 4. 回归门禁（可进 CI）

```bash
# 低于 80% 通过率 → exit 1
tracelens eval run --dataset support_tickets --prompt support-triage --version 3 --min-pass-rate 0.8

# 不允许比历史 run 差超过 2 个百分点
tracelens eval run --version 3 --baseline 1
```

退出码约定：`0` 通过 / `1` 门禁不通过或评测失败 / `2` 参数或数据错误。GitHub Actions 中直接作为质量门禁使用。

## CLI

```bash
tracelens demo seed [--reset]        # 幂等：缺什么补什么；--reset 清库重建
tracelens eval run --dataset support_tickets --prompt support-triage --version 3 \
    --provider mock --min-pass-rate 0.8 [--baseline RUN_ID] [--json]
tracelens eval compare --base 1 --candidate 3 [--json]
tracelens serve --port 8000
```

真实输出示例：

```text
=== TraceLens eval run #4 ===
dataset : support_tickets (36 cases)
prompt  : support-triage v3
provider: mock (simulated) / model mock-triage-v1
status  : completed
pass rate: 97.2% (35/36)
latency : avg 25 ms · p95 26 ms
cost    : $0.003081
gate    : min-pass-rate 0.80 -> PASS
```

## API

统一响应 `{code, message, data}`；仅 `/v1/traces` 需要 `X-API-Key`（demo 假 key 为 `tl_demo_key`）。

| Method | Path | 说明 |
|---|---|---|
| GET | `/api/health` | 状态、版本、provider |
| POST | `/v1/traces` | SDK 批量上报（API key 鉴权、trace_id 幂等） |
| GET | `/api/traces?limit=&status=&q=` | Trace 列表 |
| GET | `/api/traces/{id}` | Trace 详情 + span 树 / 瀑布流数据 |
| POST | `/api/prompts` · `POST /api/prompts/{id}/versions` · `POST /api/prompts/{id}/activate` | 模板与版本 |
| GET | `/api/prompts` · `/api/prompts/{id}` | 列表 / 详情（含 diff） |
| POST | `/api/datasets` · `POST /api/datasets/{id}/cases` · `GET /api/datasets` | 数据集 |
| POST | `/api/evals` | 启动评测（同步执行，返回 run） |
| GET | `/api/evals` · `/api/evals/{id}` · `/api/evals/compare?base=&cand=` | 结果与对比 |

页面路由：`/`、`/traces`、`/traces/{id}`、`/evals`、`/evals/{id}`、`/compare`、`/prompts`。

### Trace 上报格式

```json
{
  "traces": [
    {
      "id": "trace-id",
      "name": "support_agent.answer",
      "status": "ok",
      "input": "{\"ticket\": \"…\"}",
      "output": "{\"category\": \"退款\"}",
      "latency_ms": 240,
      "started_at": "2026-12-20T12:00:00+00:00",
      "tags": ["support"],
      "spans": [
        {
          "id": "span-id",
          "parent_id": null,
          "name": "llm.triage",
          "kind": "llm",
          "model": "mock-triage-v1",
          "prompt_tokens": 120,
          "completion_tokens": 32,
          "cost_usd": 0.00005,
          "latency_ms": 180,
          "status": "ok"
        }
      ]
    }
  ]
}
```

## 接入真实模型

```bash
export TRACELENS_PROVIDER=openai-compat
export TRACELENS_OPENAI_BASE_URL=https://api.openai.com/v1   # DeepSeek/Ollama 同理
export TRACELENS_OPENAI_API_KEY=sk-...
export TRACELENS_MODEL=gpt-4o-mini

tracelens eval run --dataset support_tickets --prompt support-triage --version 3 --judge llm
```

`OpenAICompatProvider` 调用 `/chat/completions`，支持 OpenAI / DeepSeek / Ollama 等兼容接口；`--judge llm` 时 LLM-as-judge 也走同一 provider（judge prompt 内置 rubric，要求返回 `{"score": …, "reason": …}`）。成本按 token 估算，口径在 `providers.py` 中集中定义。

配置项见 [`.env.example`](.env.example)：`TRACELENS_DB_URL`、`TRACELENS_API_KEY`、`TRACELENS_PROVIDER`、`TRACELENS_OPENAI_BASE_URL`、`TRACELENS_OPENAI_API_KEY`、`TRACELENS_MODEL`。

## 测试与工程质量

```bash
ruff check .     # 零告警
pytest           # 83 passed，全部离线（临时 SQLite，无网络）
```

测试覆盖：SDK span 树 / 异常 / 脱敏 / 截断 / 批量 / flush / 队列降级 / 线程安全、7 个指标正常与边界、MockJudge/LLMJudge、引擎并发/超时/重试/聚合、API 鉴权/幂等/筛选、Prompt 版本/diff、评测/对比、CLI 退出码、seed 幂等、7 个页面冒烟。CI 见 [`.github/workflows/ci.yml`](.github/workflows/ci.yml)。

## 项目结构

```text
tracelens/
├─ tracelens/
│  ├─ sdk.py / client.py / redact.py     # Tracing SDK
│  ├─ cli.py                             # argparse CLI
│  ├─ demo/                              # demo 数据、规则抽取器、seed
│  └─ server/
│     ├─ main.py config.py db.py models.py schemas.py services.py
│     ├─ api/ traces prompts datasets evals dashboard
│     ├─ eval/ engine metrics providers judge
│     ├─ templates/ static/              # Jinja2 + 原生 CSS/JS
├─ examples/ demo_support_agent.py insight_sql_bridge.py
├─ scripts/seed_demo.py
├─ tests/                                 # 83 个离线测试
├─ Dockerfile docker-compose.yml Makefile pyproject.toml
└─ .github/workflows/ci.yml
```

## Roadmap

- [ ] 后台异步评测 + 进度条（当前同步执行，demo 数据量足够）
- [ ] 采样率与 tail-based sampling
- [ ] 更多指标（BLEU/ROUGE、结构化 schema 校验、工具调用成功率）
- [ ] SQLite → PostgreSQL 迁移与多项目隔离
- [ ] Trace 全文检索与自定义看板

## 已知限制

- 评测接口同步执行；超过浏览器超时的大数据集建议走 CLI 或后续异步队列。
- 超时依赖线程池 future 取消，Python 线程无法强杀，超时 case 的后台调用会自然结束（结果丢弃）。
- MockProvider 是离线规则模拟，用于演示流程与回归机制，不代表真实模型效果。
- 成本为按 token 估算值，真实计费以 provider 账单为准。
- 单进程 SQLite（WAL）适合本地/小团队；高并发上报需换 PostgreSQL。

## License

[MIT](LICENSE) © 2026 方自豪 (lanmeifff)