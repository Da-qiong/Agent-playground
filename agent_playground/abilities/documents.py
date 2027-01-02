from dataclasses import dataclass
from ..agent import inbox
from ..agent.trace import progress
from ..agent.context import Context, ClarificationNeeded


def location(chat, task, session, arg):
    return f"把文件放入这个文件夹即可\n{inbox.INBOX}\n放好后直接告诉我文件名。"


@dataclass
class Files:
    paths: list

    def display(self):
        return "可见文件\n" + ("\n".join(p.name for p in self.paths) or "暂无支持的文件。")


def listing(chat, task, session, arg):
    return Files(inbox.catalog())


def document(chat, task, session, arg, files):
    if any(x in task for x in ("..", "/", chr(92))):
        raise ValueError("请只提供 Inbox 内的文件名。")
    chat.web = chat.document = None
    named = [p for p in files.paths if p.name.casefold() in task.casefold()]
    if named:
        choices = named
    elif arg.casefold() in ("pdf", ".pdf", ""):
        if ".pdf" in task.casefold():
            raise ValueError("没有匹配指定的 PDF，请核对文件名。")
        choices = [p for p in files.paths if "pdf" not in task.casefold() or p.suffix.lower() == ".pdf"]
    else:
        choices = inbox.resolve(arg, files.paths)
    if not choices:
        raise ClarificationNeeded("Inbox 中没有匹配项，请核对文件名。可选文件：" + "、".join(p.name for p in files.paths[:8]))
    if len(choices) > 1:
        raise ClarificationNeeded("你想读取哪一份？请指定完整文件名。" + "、".join(p.name for p in choices))
    path = choices[0]
    progress("  读取", ascii(path.name), flush=True)
    return (path.name, *inbox.read_copy(path))


def follow_up(chat, task, session, arg, source):
    if isinstance(source, tuple):
        chat.document, chat.web = source, None
    elif isinstance(source, str):
        chat.web, chat.document = source, None
    memory = getattr(chat, "context", None)
    if chat.document:
        history = memory.turns if isinstance(memory, Context) and source is None else []
        response = inbox.answer(chat.model, task, chat.document, history)
        warning = "仅根据已提取的片段回答。\n" if chat.document[2] else ""
        if isinstance(memory, Context):
            warning = "文件 " + chat.document[0] + "\n" + warning
        return warning + response.get("text", "文件问答禁止执行命令。")
    if chat.web:
        if source is None and isinstance(memory, Context):
            return memory.follow(task, chat.reply)
        return chat.reply(task, chat.web)
    return "请先指定文件名或网页地址。"
