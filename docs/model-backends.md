# 本地模型与云端接口

当前已有模型适配代码和假服务测试，尚未完成真实模型联调。没有下载模型，没有自动安装或启动 Ollama，也没有调用付费接口。

## 先理解职责

```text
用户任务 → run_agent → ChatModel → 本机 Ollama / 显式指定的云端服务
                ↓ 工具调用经过格式与参数校验
          ToolRegistry → TaskSession → 无网络、受限 Docker 容器
```

模型服务与命令容器分开。模型服务负责生成回答或工具调用，不能绕过注册表直接执行宿主命令。Docker 安全参数保持不变。这个结构暂时不是“所有组件放进一个容器”：Ollama 运行在宿主机，模型文件也存放在宿主机，删除任务容器不会删除模型。

- `agent/config.py`：应用读取环境变量并校验配置；默认本地，云端必须明确提供地址、模型和密钥。配置不能来自模型输出。
- `agent/chat_model.py`：发送非流式 Chat Completions 请求，将内部消息转换为服务协议，将返回值转换为已有动作；保留工具调用 ID 和结果关联。
- `scripts/run_agent.py`：真正的模型运行入口；原来的 `demo_agent.py` 仍是预设脚本演示。
- `tests/test_chat_model.py`：假服务覆盖配置、请求、结果回传、非法响应、工具参数验证、连接错误和清理；无需模型、网络或 Docker。

## 本地启动：下一次联调再做

本机检查发现 RTX 4070 12 GB 显存，Ollama 客户端 0.6.8，服务未运行。建议先更新 Ollama，再尝试 `qwen3:8b`。它支持工具调用，当前 Q4_K_M 模型文件约 5.2 GB；运行时还需要上下文缓存等额外内存。这里尚未验证实际速度、内存占用或工具调用成功率。

更新并启动 Ollama 后，在 PowerShell 执行以下步骤。`pull` 会联网下载数 GB 文件，本次没有执行：

```powershell
ollama --version
ollama pull qwen3:8b
ollama list

$env:AGENT_MODEL_BACKEND = 'local'
$env:AGENT_MODEL_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:AGENT_MODEL_NAME = 'qwen3:8b'
$env:AGENT_MODEL_TIMEOUT = '120'
python scripts/run_agent.py '在工作区创建 hello.txt，写入 hello，然后读取并报告内容。' --max-steps 5
```

保持 Ollama 仅监听回环地址，不设置为 `0.0.0.0`。选择已经下载的本地模型，不选云端模型；本地接口地址本身不能证明服务后面的模型一定离线。适配器不发送云端密钥、不自动下载、不自动重试、不自动切换到云端。使用默认配置时无需设置上述环境变量。

## 以后切换云端

当前接口针对支持原生 function tools 的 OpenAI-compatible `/chat/completions` 服务。它不是所有厂商 API 的通用适配器；具体服务仍需联调。服务必须支持 `tools`、`parallel_tool_calls=false`、非流式返回和工具消息回传。

```powershell
$env:AGENT_MODEL_BACKEND = 'cloud'
$env:AGENT_MODEL_BASE_URL = 'https://你的服务地址/v1'
$env:AGENT_MODEL_NAME = '支持工具调用的模型名'
# 在本机安全地设置 AGENT_MODEL_API_KEY，不要写入代码、文档或聊天。
python scripts/run_agent.py '你的任务'
```

密钥只从环境变量读取，通过 Authorization 请求头发送。程序不会加载 `.env` 文件，不打印配置密钥或远端错误正文。切换云端会把任务、导入文件元数据以及工具返回的内容发送给配置的服务；不会自动扫描或上传宿主目录。模型输出仍是不可信数据，不应把真实秘密放入任务工作区。

## 明确的边界

- 本地地址只接受 HTTP 字面回环地址；云端必须 HTTPS。请求禁用重定向和系统代理，避免请求或密钥被意外转发。需要代理的环境目前不支持。
- 默认 socket 超时为 120 秒（可设 1–300 秒），响应最多读取 1 MiB。这是连接/读取等待超时，不是整个模型请求的严格墙钟期限；持续缓慢返回仍可能延长总耗时。任务目前只有步数预算，没有总时长、费用或 token 预算。
- 每次只允许一个工具调用；多个调用、缺失 ID、非法 JSON、长度截断、拒绝或空响应都停止，且不执行这些响应中的命令。
- 命令参数仍由原工具层校验；模型连接失败由循环记录为 `model_error`，随后结束会话并清理。清理失败仍单独报告。
- 没有增加网络工具、宿主命令工具或自动重试。模型接口联网与工具容器禁止联网是两条独立边界。
- 假服务测试通过不代表本地模型已部署，也不代表任务成功率已经验证。真实验收应记录模型版本、耗时、工具失败数、任务结果与最终清理状态。

## 下一次任务可以这样写 prompt

> 在 Windows 上完成本地 Ollama 联调。先确认更新后的版本、服务仅监听回环地址以及可用显存。使用 qwen3:8b；下载前说明大小。通过现有 scripts/run_agent.py 完成“创建文件→读取文件→回答”的任务，保留工具日志和清理结果。失败时区分连接错误、协议错误、模型动作错误与工具错误，不扩大 Docker 权限，不自动切换云端。记录一次基线结果，不以模型口头声明代替任务验收。

这个拆法把“软件安装”“协议适配”“Agent 效果评估”分别验收。小模型更容易完成边界清晰、输入输出明确的任务。

参考：[Ollama 兼容接口](https://docs.ollama.com/api/openai-compatibility)、[Qwen3 8B 模型](https://ollama.com/library/qwen3:8b)。
