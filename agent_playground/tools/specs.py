"""Provider-neutral tool descriptions; executable validation remains authoritative."""

def spec(name, description, properties, required):
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required, "additionalProperties": False}}


SPECS = {
    "run_command": spec("run_command", "在当前任务的断网 Linux 沙箱执行命令；不能访问宿主，不能选择容器或挂载。",
                        {"command": {"type": "string", "description": "非空，最多8192 UTF-8字节"},
                         "timeout_seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 60, "default": 10}}, ["command"]),
    "list_files": spec("list_files", "分页列出当前任务工作区的一层目录，不跟随链接。",
                       {"path": {"type": "string", "default": ".", "description": "工作区相对路径"},
                        "offset": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 0},
                        "max_entries": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50}}, []),
    "read_file": spec("read_file", "按行读取工作区内最多32 KiB的UTF-8文本；拒绝链接和二进制。",
                      {"path": {"type": "string", "description": "工作区相对路径"},
                       "start_line": {"type": "integer", "minimum": 1, "maximum": 1000000, "default": 1},
                       "max_lines": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100}}, ["path"]),
    "read_document": spec("read_document", "读取本任务导入的小型PDF，返回页码、文字和警告；不支持OCR。",
                          {"file_id": {"type": "string", "pattern": "^file_[0-9a-f]{32}$"},
                           "start_page": {"type": "integer", "minimum": 1, "maximum": 100, "default": 1},
                           "max_pages": {"type": "integer", "minimum": 1, "maximum": 3, "default": 3}}, ["file_id"]),
}
