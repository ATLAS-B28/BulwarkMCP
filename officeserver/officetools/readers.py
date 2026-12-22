"""Extract the text a person would actually see in a resume or other document."""
import re
from pathlib import Path

MAX_PAGES = 12
MAX_CHARS = 20000
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class DocumentError(ValueError):
    """Safe to show to the model and the user."""


def _normalize(text: str) -> str:
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rstrip() + "\n[truncated]"


def _read_pdf(path: Path):
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise DocumentError("the PDF is password-protected")
        pages = list(reader.pages)[:MAX_PAGES]
        return "\n".join((p.extract_text() or "") for p in pages), []
    except DocumentError:
        raise
    except Exception:
        raise DocumentError("could not read the PDF") from None


def _run_visible(run) -> bool:
    """False for text a human reader cannot see: hidden, white-on-white, or ~1pt."""
    from docx.shared import Pt
    f = run.font
    if f.hidden:
        return False
    if f.size is not None and f.size < Pt(2):
        return False
    try:
        rgb = f.color.rgb if f.color is not None else None
    except Exception:
        rgb = None
    return str(rgb) != "FFFFFF"


def _read_docx(path: Path):
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from docx.text.run import Run
    try:
        doc = Document(str(path))
    except Exception:
        raise DocumentError("could not read the DOCX file") from None

    hidden = 0

    def par_text(p) -> str:
        nonlocal hidden
        out = []
        for r_el in p._p.xpath(".//w:r"):          # includes runs inside hyperlinks (emails, LinkedIn)
            run = Run(r_el, p)
            if _run_visible(run):
                out.append(run.text)
            else:
                hidden += len(run.text)
        return "".join(out)

    lines = []
    for child in doc.element.body.iterchildren():  # keep document order: paragraphs and tables
        if child.tag.endswith("}p"):
            lines.append(par_text(Paragraph(child, doc)))
        elif child.tag.endswith("}tbl"):
            for row in Table(child, doc).rows:
                cells, last = [], None
                for cell in row.cells:
                    t = " ".join(par_text(p) for p in cell.paragraphs).strip()
                    if t and t != last:            # merged cells repeat; show once
                        cells.append(t)
                    last = t
                lines.append(" | ".join(cells))
    notes = [f"{hidden} characters of hidden or white text were ignored"] if hidden else []
    return "\n".join(lines), notes


def extract_text(path: Path, kind: str):
    """Return (text, notes). Notes tell the caller what was left out."""
    if kind == "pdf":
        text, notes = _read_pdf(path)
    elif kind == "docx":
        text, notes = _read_docx(path)
    elif kind == "txt":
        text, notes = path.read_text(encoding="utf-8", errors="replace"), []
    else:
        raise DocumentError("unsupported file type")
    return _normalize(text), notes