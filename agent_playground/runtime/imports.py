"""Host-side user-selected file validation; never registered as an agent tool."""

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

MAX_IMPORT_BYTES = 32768
ALLOWED_SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".json", ".log"}


class FileImportError(ValueError):
    pass


@dataclass(frozen=True)
class TextSnapshot:
    name: str
    content: bytes
    sha256: str
    suffix: str = ".txt"


def _read_selected(source: str | Path, pdf=False) -> TextSnapshot:
    """Read only the explicitly selected file, with a bounded byte snapshot."""
    if not isinstance(source, (str, Path)):
        raise FileImportError("source 必须是明确选择的本地文件绝对路径")
    path = Path(source)
    if not path.is_absolute() or path.anchor.startswith("\\\\"):
        raise FileImportError("只接受本地绝对路径，不接受相对路径或 UNC 网络路径")
    if ".." in path.parts or any(":" in part for part in path.parts[1:]):
        raise FileImportError("不允许 .. 或备用数据流路径")
    if path.suffix.lower() not in ({".pdf"} if pdf else ALLOWED_SUFFIXES):
        raise FileImportError("仅支持 .pdf 文件" if pdf else "仅支持 txt、md、csv、tsv、json、log 文本文件")
    limit = 2 * 1024 * 1024 if pdf else MAX_IMPORT_BYTES
    message = "PDF 超过 2 MiB 上限" if pdf else "文件超过 32 KiB 上限"
    try:
        # Check every component without resolving away symlinks/junctions.
        for component in [*reversed(path.parents), path]:
            meta = component.lstat()
            if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 0x400:
                raise FileImportError("不允许符号链接、目录联接或其他 reparse point")
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise FileImportError("只能导入普通文件，不能导入目录或设备")
        if before.st_size > limit:
            raise FileImportError(message)
        with path.open("rb") as handle:
            opened = os.fstat(handle.fileno())
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise FileImportError("文件在检查与打开之间发生变化")
            content = handle.read(limit + 1)
        if len(content) > limit:
            raise FileImportError("读取时文件超过 32 KiB 上限")
        if pdf:
            if not content.startswith(b"%PDF-"):
                raise FileImportError("PDF 文件缺少有效文件头")
        else:
            decoded = content.decode("utf-8")
            if any(ord(c) < 32 and c not in "\n\r\t" for c in decoded):
                raise FileImportError("文件包含二进制控制字符")
    except UnicodeError as exc:
        raise FileImportError("文件不是有效的 UTF-8 文本") from exc
    except OSError as exc:
        # Keep host paths out of normal error messages returned by this boundary.
        raise FileImportError(f"无法读取所选文件（{type(exc).__name__}）") from exc
    return TextSnapshot(path.name, content, hashlib.sha256(content).hexdigest(), ".pdf" if pdf else ".txt")


def read_selected_text(source: str | Path) -> TextSnapshot:
    return _read_selected(source)


def read_selected_pdf(source: str | Path) -> TextSnapshot:
    # Only bounded bytes/header checks on host; parsing happens inside the container.
    return _read_selected(source, pdf=True)
