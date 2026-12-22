
import io
import re
import secrets
import zipfile
from pathlib import Path

ID_RE = re.compile(r"[a-f0-9]{32}")
MAX_UPLOAD = 5 * 1024 * 1024
MAX_ZIP_ENTRIES = 500
MAX_UNCOMPRESSED = 50 * 1024 * 1024        # guards against zip bombs (a .docx is a zip)
UPLOAD_KINDS, OUTPUT_KINDS = ("pdf", "docx", "txt"), ("docx", "eml")


class WorkspaceError(ValueError):
    """Safe to show to the model and the user."""


def sniff_kind(data: bytes) -> str:
    """Decide the type from the BYTES, never from the file name."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
                    raise WorkspaceError("the document is too large or too complex")
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
        raise WorkspaceError("only PDF, DOCX and plain-text files are supported")
    if b"\x00" not in data[:4096]:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise WorkspaceError("only PDF, DOCX and plain-text files are supported") from None
        if data.lstrip()[:16].lower().startswith((b"<!doctype", b"<html", b"<svg", b"<?xml", b"<script")):
            raise WorkspaceError("only PDF, DOCX and plain-text files are supported")
        return "txt"
    raise WorkspaceError("only PDF, DOCX and plain-text files are supported")


def display_name(name) -> str:
    base = Path(str(name or "file").replace("\\", "/")).name
    return re.sub(r"[^A-Za-z0-9._ -]", "_", base)[:80].strip() or "file"


class Workspace:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.uploads, self.outputs = self.root / "uploads", self.root / "outputs"
        for d in (self.uploads, self.outputs):
            d.mkdir(parents=True, exist_ok=True)

    def _save(self, folder: Path, kind: str, data: bytes, name: str) -> dict:
        file_id = secrets.token_hex(16)
        (folder / f"{file_id}.{kind}").write_bytes(data)
        (folder / f"{file_id}.name").write_text(name, encoding="utf-8")
        return {"file_id": file_id, "kind": kind, "name": name, "bytes": len(data)}

    def save_upload(self, filename, data: bytes) -> dict:
        if not data:
            raise WorkspaceError("the file is empty")
        if len(data) > MAX_UPLOAD:
            raise WorkspaceError("the file is larger than 5 MB")
        return self._save(self.uploads, sniff_kind(data), data, display_name(filename))

    def save_output(self, kind: str, data: bytes, name: str) -> dict:
        assert kind in OUTPUT_KINDS
        return self._save(self.outputs, kind, data, display_name(name))

    def _find(self, folder: Path, file_id, kinds):
        if not isinstance(file_id, str) or not ID_RE.fullmatch(file_id):   # blocks "../x", globs, newlines
            raise WorkspaceError("unknown file id")
        for kind in kinds:
            p = folder / f"{file_id}.{kind}"
            if p.is_file() and p.resolve().parent == folder:
                name = folder / f"{file_id}.name"
                return {"path": p, "kind": kind, "file_id": file_id,
                        "name": name.read_text(encoding="utf-8") if name.is_file() else f"{file_id}.{kind}"}
        raise WorkspaceError("unknown file id")

    def find_upload(self, file_id):
        return self._find(self.uploads, file_id, UPLOAD_KINDS)

    def find_output(self, file_id):
        return self._find(self.outputs, file_id, OUTPUT_KINDS)

    def list_uploads(self) -> list:
        found = []
        for sidecar in sorted(self.uploads.glob("*.name"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                info = self.find_upload(sidecar.stem)
            except WorkspaceError:
                continue
            found.append({"file_id": info["file_id"], "name": info["name"], "kind": info["kind"],
                          "bytes": info["path"].stat().st_size})
        return found