# Agent Playground

一个在 Windows 上开发的 Python Agent。用自然语言读文件、查公开资料、追问新闻，或让模型在断网的 Linux 容器里执行命令。项目重点是让每一步都可以检查，包括模型选了什么能力、依据是什么、证据不足时如何处理。

例如，先问“最近 AI 圈有什么新鲜事？”，再问“它在哪方面更强？”。如果上文只有一款模型且报道给出了比较对象，Agent 可以根据报道回答。如果有两款候选，预期行为是先请你选一个。可以用 [评测集](evals/cases.csv) 中的 25–30 号用例复现这类场景。

## 快速开始

在 Windows PowerShell 中运行。宿主端使用 Python 3.10+ 标准库。交互聊天还需要本机 Ollama 和 Docker Desktop 的 Linux 引擎。网页访问使用 Windows 的 `curl.exe`。

```powershell
git clone https://github.com/Da-qiong/Agent-playground.git
Set-Location Agent-playground
python --version
python -m unittest discover -s tests
```

已有仓库时直接在项目根目录运行后续命令。单元测试无需启动 Docker 或模型。

### 第一次聊天

先启动 Ollama 和 Docker Desktop。下面的拉取和构建命令会联网。已有模型或对应镜像时可跳过。新机器推荐使用仓库能直接构建的 PDF 会话镜像，它也支持普通聊天和沙箱命令。

```powershell
docker version
docker info --format '{{.OSType}} {{json .SecurityOptions}}'
ollama pull qwen3:8b
ollama list
docker build -t agent-playground-pdf:0.2 docker/pdf
New-Item -ItemType Directory -Force -Path data/private/Inbox | Out-Null
python scripts/chat.py --pdf
```

检查 Docker 同时列出客户端和服务端，系统为 Linux，seccomp 为 builtin。即使只聊天，交互入口也会先创建任务容器。模型服务默认位于 `127.0.0.1:11434`。

**已有默认环境**时可运行以下命令。默认会话和隔离检查依赖 [sandbox.py](agent_playground/sandbox.py) 中固定的本地 BusyBox 镜像 ID。普通的 `busybox:latest` 不保证匹配，程序不会自动下载或改用宿主机执行。

```powershell
python scripts/check_sandbox.py
python scripts/chat.py
```

动态网页阅读还需单独构建浏览器镜像。

```powershell
docker build -t agent-playground-browser:0.1 docker/browser
```

### 怎么看决策日志

使用 `python scripts/chat.py` 输入自然语言问题。每轮的 `[LOG]` 从 01 开始编号，末尾单独显示“最终回答”或“本轮未完成”。交互日志默认只显示在终端。

- 先看 `model.planner` 返回的初稿，再看 `validate.planner`。模型选择了某项能力，仍需通过参数和组合校验。
- 如果进入独立复核，对照 `model.plan_reviewer`、`route.plan` 和 `validate.dispatch` 看最终采用哪个计划。
- 进入 `ability.sandbox` 后，`model.executor` 选择工具或生成回答。`sandbox.tool` 记录工具结果。参数校验失败也会有工具结果，判断命令是否执行还要核对 execution 和退出码。
- 日志只记录可观察的结构化决策、动作和结果摘要。字符串最多预览 400 个字符，常见凭据格式会遮盖。命令、参数和输出仍可能包含私人内容，分享前请检查。

### 试几个日常问题

| 输入 | 可以观察什么 |
| --- | --- |
| 你能看到哪个文件夹？ | 返回授权目录路径 |
| 帮我总结一下周报.txt | 列目录、选择文件、读取副本、总结 |
| 里面提到了哪些风险？ | 根据当前资料追问 |
| 最近 AI 圈有什么新鲜事？ | 筛选近期新闻并列出日期和链接 |
| 总结一下 https://www.python.org/ | 阅读指定的公开 HTTPS 页面 |
| 在沙箱创建一个 hello.txt，写入 hello | 查看沙箱内的工具调用 |
| 读一下刚才的 hello.txt | 在同一沙箱会话中检查临时文件 |

把小文件放入 `data/private/Inbox/` 即可按文件名提问。仅检查该目录的第一层。支持 UTF-8 文本、Markdown、CSV、TSV、JSON、日志和文字型 PDF，单文件上限 **32 KiB**。读取 PDF 需要 PDF 镜像，Inbox 读取普通文本仍使用默认 BusyBox 镜像。没有默认镜像时，可以在 PDF 会话刚启动时用 `/file` 手动导入文本副本，再要求在沙箱中阅读。扫描件没有 OCR 支持。

| 聊天命令 | 用法 |
| --- | --- |
| `/help` | 查看当前注册的能力 |
| `/file C:\path\report.txt` | 首次执行工具前导入副本，每个任务最多 4 个。手动导入 PDF 需用 `--pdf` 启动 |
| `/search 关键词`、`/bing 关键词` | 分别用 DuckDuckGo、必应列出候选结果 |
| `/web https://www.python.org/` | 读取网页，随后可直接提问 |
| `/back` | 离开当前资料问答，保留任务容器 |
| `/new`、`/exit` | 清理当前会话并重新开始，或退出 |

## 已实现的能力

- **规划与执行**。本地 Qwen 根据能力表生成有序计划。程序检查允许的名称、参数、依赖和互斥关系，补齐已声明的前后步骤。计划最多 5 步，无法执行时可以追问或说明缺少的能力。
- **上下文与证据**。在内存中保存最近四轮截断问答及当前资料。历史用来理解指代，事实应回到原始资料核对。公开新闻追问可触发一轮补查，检索主体须在公开新闻中出现，关键词须来自本轮提问。模型仍可能误判，重要结论请核对来源。
- **检索与重规划**。自动网页搜索使用必应。可以筛选候选、换来源，在静态页面需要脚本时尝试隔离的 Chromium。浏览器按同源和资源预算读取，不能登录或绕过访问限制。新闻简报筛选 IT 之家和 36 氪近七天的订阅摘要，覆盖范围有限。另有 FRED 纳斯达克综合指数收盘数据能力。
- **隔离执行**。同一任务的命令共享工作区。普通非零退出允许继续，命令超时终止整个沙箱，清理结果单独报告。没有通用的无限重试机制。
- **评估**。使用真实本地模型和模拟资料复现问答、歧义、证据冲突、工具超时及权限边界。报告展示实际回答，语义正确性由人复核。

## 切换模型与协议

聊天、单任务和评测入口共用 [LLM Gateway](agent_playground/agent/gateway.py)。不带参数时使用本机 Ollama 原生协议和 `qwen3:8b`。同一次运行的所有角色共享一个服务端，可按角色指定不同模型。

```powershell
python scripts/chat.py --backend local --protocol ollama --model qwen3:8b
python scripts/chat.py --backend local --protocol openai --model qwen3:8b
```

两条命令都访问本机。云端需显式指定 `--backend cloud`、HTTPS 地址、模型及环境变量密钥。查看[模型配置与调用统计](docs/model-backends.md)。输入 `/stats` 可查看当前会话按角色汇总的调用次数、耗时和 Token 用量。

## 项目结构

```text
agent_playground/
├── agent/
│   ├── skills.py             聊天能力表和处理函数绑定
│   ├── capabilities.py       计划生成、校验、派发
│   ├── context.py            会话历史、指代、证据判断和补查
│   ├── inbox.py              授权目录和文件选择
│   ├── web_sources.py        搜索排序、证据检查、换源
│   └── loop.py               模型与沙箱工具的循环
├── abilities/                文件、网页、新闻、对话等上层能力
├── tools/                    工具契约、参数规范、注册和执行
├── runtime/                  会话、文件导入、PDF、网页和浏览器运行时
├── sandbox.py                容器策略和一次性命令执行
└── checks.py                 隔离检查
docker/                       PDF 和 Chromium 镜像构建文件
scripts/                      聊天、批量评测、诊断及真实环境验收
evals/                        用例、模拟资料和评分说明
tests/                        自动化测试及自生成的 PDF 样例
docs/                         设计说明与开发记录
```

聊天调用链是 `scripts/chat.py → Registry.plan → Registry.execute → 能力处理函数`。选择沙箱能力后，才进入 `run_agent → ToolRegistry → TaskSession`。宿主 Python 程序负责联网和受控文件导入，命令容器本身保持断网。

## 如何增加自定义功能

### 给聊天增加一项能力

例如让用户问“今天星期几？”。先创建 `agent_playground/abilities/calendar_info.py`。

```python
from datetime import date


def weekday(chat, task, session, arg):
    today = date.today()
    day = "一二三四五六日"[today.weekday()]
    return f"{today.isoformat()} 星期{day}"
```

在 [skills.py](agent_playground/agent/skills.py) 的导入区引入模块，在现有注册表初始化后增加一项。

```python
from ..abilities import calendar_info

registry.register(
    "weekday",
    "查询本机当前日期和星期几。无需参数，单独使用。",
    exclusive=True,
)(calendar_info.weekday)
```

重启聊天，用 `/help` 确认注册，再问“今天周几？”。这是扩展示例，仓库默认没有注册它。可以先用以下测试绕过模型，单独验证绑定与返回值。

```python
from agent_playground.agent.skills import registry

plan = {"status": "ready", "reason": "",
        "steps": [{"name": "weekday", "argument": ""}]}
answer = registry.execute(plan, None, "今天周几？", None)
assert "星期" in answer
```

需要组合能力时参考 `document` 和 `follow_up`。用 `produces` 声明输出类型，`consumes` 声明可接收的类型，处理函数用第五个参数接收上一步结果。可用 `prerequisite` 和 `finish` 声明前后步骤。有参数时写清 `argument` 描述及 `validate` 校验规则。模型给出的参数必须能从用户本轮原话中摘取。

### 给沙箱模型增加一个工具

1. 在 [tools/](agent_playground/tools/) 实现处理函数，按 [contracts.py](agent_playground/tools/contracts.py) 返回 `ToolResult`。拒绝未知参数、错误类型和越界值。
2. 在 [specs.py](agent_playground/tools/specs.py) 添加模型可见的参数规范，在 [registry.py](agent_playground/tools/registry.py) 显式注册。需要特定会话的工具只在对应会话启用。
3. 先用假执行器验证非法请求不会触发执行，再测试失败输出、超时和清理。新增宿主权限需要独立设计执行边界，不能把任意主机路径、Docker 参数或宿主命令直接交给模型。

## 批量评测与回归

```powershell
python scripts/run_evals.py
python scripts/run_evals.py --ids 25 26 27 28 29 30
```

第一条跑完整评测集，第二条只跑指定编号。需要本机 Ollama，无需 Docker。打开终端打印的 `outputs/eval-*.html`，逐条比较用户原话、前置条件、预期行为、通过标准与真实回答。展开卡片可看执行过程及证据。每条独立运行，预置上文后只测最后一问。运行完成不代表全部答对。

在 [cases.csv](evals/cases.csv) 添加唯一编号和评分标准，有前置状态的用例还要在 [fixtures.json](evals/fixtures.json) 写入模拟输入。预期答案不发送给模型。详见[评估说明](evals/README.md)。

## 安全边界与清理

默认命令容器使用非 root 用户、只读根文件系统、断网、移除全部 Linux capabilities、禁止提权以及默认 seccomp。无宿主目录或 Docker socket 挂载。工作区为 16 MiB 的临时文件系统，限制 1 个 CPU、256 MiB 内存和 64 个进程。浏览器使用独立资源限制。容器隔离不能代替安全审计。

退出会话会尝试清理任务容器。模型、镜像、Inbox 原件和本地报告仍会保留。不要把密钥或私人资料放入查询、测试样例或提交记录。公开检索会将查询发送到外部服务。

## 开发参考

[任务拆解](docs/task-breakdown.md) · [Agent 循环](docs/agent-loop.md) · [工具接口](docs/tool-interface.md) · [任务会话](docs/task-session.md) · [文件工具](docs/file-tools.md) · [文件导入](docs/file-import.md) · [PDF 读取](docs/pdf-reading.md)
