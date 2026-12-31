"""Explicit capability table. Importing a handler alone does not grant access."""
from ..abilities import documents, web, conversation, news
from .capabilities import Registry

registry = Registry()

registry.register("inbox_location", "告诉用户可见文件夹的位置、路径或应该把文件放到哪里。无需读取任何文件。", verify_target=True, reviewable=True)(documents.location)

registry.register("inbox_list", "列出可见文件或为读取提供候选列表。", produces="files", reviewable=True)(documents.listing)

registry.register("document", "从候选列表选择并读取一份文本或文字 PDF，供下步总结。无 OCR。",
                   "原文文件名、pdf 或空字符串", consumes=("files",), produces="source", optional=True,
                   prerequisite="inbox_list", finish="follow_up",
                   validate=lambda v: not any(x in v for x in ("..", "/", chr(92), ":")), reviewable=True)(documents.document)

registry.register("follow_up", "根据上步资料总结、翻译或回答。已有上下文时可独立追问。",
                   consumes=("source", "results", ""), task_only=True, reviewable=True)(documents.follow_up)

registry.register("web_search", "查询近期公开事实、最新动态或用户要求搜索时，用必应列出候选标题和链接，不能获取全文或替用户进行外部操作。",
                   "用户本轮原话中的连续搜索词", produces="results", validate=lambda v: len(v) <= 200, verify_target=True, reviewable=True)(web.search)

registry.register("web_read", "已提供网页下载器。查看、打开、总结用户给出的 HTTPS 链接都直接选择此能力，例如看看 https://www.python.org/ 。仅限公开静态页面。",
                   "原文 HTTPS 地址，接搜索结果时留空", consumes=("", "results"), produces="source", finish="follow_up",
                   optional=True, missing_input="请提供要读取的公开 HTTPS 链接。",
                  validate=lambda v: not v or v.startswith("https://"), reviewable=True)(web.web)

registry.register("sandbox", "在断网临时 Linux 沙箱中执行命令、创建或修改临时文件、处理手动导入的副本。不能操作 Windows 或对外发送信息。",
                   exclusive=True)(conversation.sandbox)

registry.register("chat", "闲聊、写作、解释知识。不能执行操作、获取实时数据或假装已经完成任务。", exclusive=True, task_only=True)(conversation.general)

registry.register("back", "退出当前资料问答，返回沙箱对话。", exclusive=True)(conversation.back)

registry.register("browser_read", "用隔离 Chromium 运行 JavaScript，读取动态网页。仅公开 HTTPS、同源资源，不支持登录、交互或绕过网站限制。",
                  "原文 HTTPS 地址，接搜索结果时留空", consumes=("", "results"), produces="source",
                  finish="follow_up", optional=True,
                  missing_input="请提供要读取的公开 HTTPS 链接。",
                  validate=lambda v: not v or v.startswith("https://"), reviewable=True)(web.browser_read)

registry.register("index_closes", "联网读取 FRED 纳斯达克综合指数最近五个已公布的日收盘点位，适用于明确的综合指数近期走势。若说纳指股票或纳斯达克股票，先追问指综合指数还是某只股票。无需网址。不是纳斯达克100，不提供个股或实时价格。",
                  exclusive=True, reviewable=True)(web.index_closes)

registry.web_fallbacks["index_closes"] = web.covers_closes

registry.register("news_digest", "联网检索最近七天的 AI 圈、人工智能或科技行业新闻和新鲜事，按用户主题筛选多条并总结，附日期和报道链接。无需搜索词，单独调用。",
                  exclusive=True, reviewable=True)(news.digest)
