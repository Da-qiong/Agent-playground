"""Application-selected PDF runtime; no model-controlled image or file path."""

import json
from pathlib import Path

from ..sandbox import Sandbox
from .imports import read_selected_pdf
from .session import TaskSession

PDF_IMAGE = "agent-playground-pdf:0.2"


class PdfSandbox(Sandbox):
    image = PDF_IMAGE

    def preflight(self):
        super().preflight()
        # Pin this instance to the resolved local image ID before creating anything.
        self.image = json.loads(self.checked("image", "inspect", self.image))[0]["Id"]


class PdfTaskSession(TaskSession):
    def _make_sandbox(self):
        return PdfSandbox()

    def _read_import(self, source):
        if isinstance(source, (str, Path)) and Path(source).suffix.lower() == ".pdf":
            return read_selected_pdf(source)
        return super()._read_import(source)
