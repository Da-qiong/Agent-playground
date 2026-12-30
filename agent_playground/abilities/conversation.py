

def sandbox(chat, task, session, arg):
    chat.web = chat.document = None
    chat.ask(task, session)


def general(chat, task, session, arg):
    return chat.reply(task)


def back(chat, task, session, arg):
    chat.web = chat.document = None
    return "已返回沙箱对话。"
