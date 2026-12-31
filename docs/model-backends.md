# 统一模型调用网关

`scripts/chat.py`、`scripts/run_agent.py` 和 `scripts/run_evals.py` 共享相同的模型参数。聊天和单任务依赖 Docker，评测使用模拟工具。命令行参数优先于同名环境变量，不会写入系统设置。每次启动读取一次配置。

## 本机与 API 切换

以下命令假设已在仓库根目录启动 PowerShell。已有 PDF 镜像但没有默认镜像时，给聊天命令追加 `--pdf`。

```powershell
# 本机 Ollama 原生接口，默认 POST /api/chat
python scripts/chat.py
# 保持本机推理，改走 OpenAI Chat Completions 格式
python scripts/chat.py --backend local --protocol openai --model qwen3:8b
# 仅规划角色改用另一款已安装且支持结构化输出的模型
python scripts/chat.py --model qwen3:8b --role-model planner=你的规划模型名
# 只评测两个用例
python scripts/run_evals.py --ids 25 26 --protocol ollama
```

`--backend` 决定请求可以发往哪里。`local` 只接受 HTTP 回环地址，默认端口 11434，忽略残留的 API 密钥。`cloud` 要求显式配置 HTTPS 服务、模型和密钥，只支持 OpenAI 协议。服务地址不含完整操作路径。

`--protocol` 决定请求和响应的格式。`ollama` 使用原生 format 与工具参数对象。`openai` 在基地址后追加 `/chat/completions`，本机默认基地址为 http://127.0.0.1:11434/v1。服务端须支持非流式 Chat Completions、严格 JSON Schema 结构化输出，沙箱模型还须支持 function calling。仅支持普通聊天的第三方接口可能无法规划任务。没有自动降级或跨服务重试。

## 云端示例

将下方地址和模型替换为可信服务的实际值。只在本机提示符中输入密钥，避免把密钥写在命令、仓库或报告里。云端可能接收问题、对话历史、文件内容、网页资料和工具结果，并产生费用。确认资料可外发后再运行。

```powershell
$env:AGENT_MODEL_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'API Key' -AsSecureString)).Password
try {
    python scripts/chat.py --backend cloud --base-url https://api.openai.com/v1 --model 你的模型名
} finally {
    Remove-Item Env:AGENT_MODEL_API_KEY -ErrorAction SilentlyContinue
}
```

| 参数 | 环境变量 | 默认值或约束 |
| --- | --- | --- |
| --backend | AGENT_MODEL_BACKEND | local 或 cloud |
| --protocol | AGENT_MODEL_PROTOCOL | 本机默认 ollama，云端默认 openai |
| --base-url | AGENT_MODEL_BASE_URL | 云端必须指定，含版本路径，不带查询或凭据 |
| --model | AGENT_MODEL_NAME | 本机默认 qwen3:8b，云端必须指定 |
| --role-model planner=模型名 | AGENT_MODEL_PLANNER | 可重复传入不同角色，未指定则继承默认模型 |
| 仅环境变量 | AGENT_MODEL_API_KEY | 只在云端的 Authorization 请求头使用 |
| 仅环境变量 | AGENT_MODEL_TIMEOUT | 每次请求超时秒数，1 至 300，默认 120 |

角色包括 planner（规划）、plan_reviewer（复核）、context_resolver（追问）、reranker（搜索排序）、evaluator（网页判断）、news_selector（新闻筛选）、executor（沙箱决策）和 answer（回答与文件总结）。角色环境变量名使用 AGENT_MODEL_ 加大写角色名。所有角色共用同一协议、地址和凭据，不能在一轮中混用云端和本地。

## 实现与诊断

- `config.py` 解析并验证参数。`gateway.py` 选择模型、转换协议、汇总指标。每轮路由通过 ContextVar 绑定当前对话网关，结束或抛错时恢复。直接构造旧接口 ChatModel(ModelConfig()) 仍使用原有的本地 OpenAI 兼容协议，三个脚本都通过参数解析器启动。
- `chat_model.py` 负责 HTTP 传输、内部消息转换和动作校验。禁用自动重定向和环境代理。工具调用仍经过 ToolRegistry 校验，切换模型不改变 Docker 权限。
- 聊天输入 /stats 查看当前会话，/new 后重新计数。单任务输出 llm_stats，评测报告在每个用例的执行过程展示统计。calls 为请求次数，errors 为网关传输或响应解析错误，elapsed_ms 为累计毫秒。input_tokens 和 output_tokens 仅累计服务端提供的用量，usage_missing 表示成功返回但缺少用量的次数。业务层拒绝计划不计入网关错误。未自动估算价格。
- 使用 python -m unittest discover -s tests 运行离线测试。不要用真实密钥测试不受信任的端点。
