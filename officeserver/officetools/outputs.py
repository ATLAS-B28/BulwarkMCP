"""Build the files the tools hand back: Word documents and email drafts."""
import io
import re
from email import policy
from email.message import EmailMessage

MAX_BODY = 20000
MAX_BLOCKS = 200
_ADDR = re.compile(r"[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+")


class OutputError(ValueError):
    """Safe to show to the model and the user."""


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "document"


def build_docx(title: str, body: str) -> bytes:
    """Plain text in, .docx out. Blank lines separate paragraphs; '# ' and '## ' make headings;
    lines starting '- ' make bullets. Text is inserted as plain runs: no macros, fields or links."""
    from docx import Document
    from docx.shared import Inches, Pt
    title, body = (title or "").strip(), (body or "").strip()
    if not title or len(title) > 120:
        raise OutputError("title must be 1 to 120 characters")
    if not body or len(body) > MAX_BODY:
        raise OutputError(f"body must be 1 to {MAX_BODY} characters")
    blocks = re.split(r"\n\s*\n", body)
    if len(blocks) > MAX_BLOCKS:
        raise OutputError("the document has too many paragraphs")

    doc = Document()
    doc.core_properties.title = title
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(11)
    for s in doc.sections:
        s.left_margin = s.right_margin = s.top_margin = s.bottom_margin = Inches(1)

    for block in blocks:
        lines = [ln.rstrip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        if len(lines) == 1 and lines[0].startswith("## "):
            doc.add_heading(lines[0][3:].strip(), level=2)
        elif len(lines) == 1 and lines[0].startswith("# "):
            doc.add_heading(lines[0][2:].strip(), level=1)
        elif all(ln.lstrip().startswith("- ") for ln in lines):
            for ln in lines:
                doc.add_paragraph(ln.lstrip()[2:].strip(), style="List Bullet")
        else:
            p = doc.add_paragraph()
            for i, ln in enumerate(lines):
                run = p.add_run(ln.strip())
                if i < len(lines) - 1:
                    run.add_break()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _addresses(value: str, field: str, required: bool) -> list:
    items = [a.strip() for a in re.split(r"[,;]", value or "") if a.strip()]
    if not items:
        if required:
            raise OutputError(f"'{field}' needs at least one email address")
        return []
    if len(items) > 10:
        raise OutputError(f"'{field}' has too many recipients (max 10)")
    for a in items:
        if len(a) > 254 or not _ADDR.fullmatch(a):
            raise OutputError(f"'{a[:60]}' is not a valid email address")
    return items


def build_eml(to: str, subject: str, body: str, cc: str = "") -> bytes:
    """An unsent draft. 'X-Unsent: 1' makes Outlook open the file ready to edit and send."""
    subject, body = (subject or "").strip(), (body or "").strip()
    if not subject or len(subject) > 200:
        raise OutputError("subject must be 1 to 200 characters")
    if not body or len(body) > MAX_BODY:
        raise OutputError(f"body must be 1 to {MAX_BODY} characters")
    msg = EmailMessage(policy=policy.SMTP)
    msg["To"] = ", ".join(_addresses(to, "to", True))
    if cc_list := _addresses(cc, "cc", False):
        msg["Cc"] = ", ".join(cc_list)
    try:
        msg["Subject"] = subject            # the email library rejects line breaks (header injection)
    except ValueError:
        raise OutputError("subject must be a single line") from None
    msg["X-Unsent"] = "1"
    msg.set_content(body)
    return msg.as_bytes()