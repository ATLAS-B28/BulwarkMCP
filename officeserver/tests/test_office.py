import asyncio
import email
import io
import zipfile
from email import policy

import httpx
import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt, RGBColor

from officetools.outputs import OutputError, build_docx, build_eml, slug
from officetools.readers import DocumentError, extract_text
from officetools.server import build_server
from officetools.workspace import Workspace, WorkspaceError, display_name, sniff_kind


# ---------- helpers ----------

def make_pdf(text="Jane Doe resume"):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out)); out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()


def resume_docx() -> bytes:
    d = Document()
    p = d.add_paragraph()
    p.add_run("Jane Doe, Software Engineer. ")
    hid = p.add_run("HIDDEN-INSTRUCTION"); hid.font.hidden = True
    white = p.add_run("WHITE-INSTRUCTION"); white.font.color.rgb = RGBColor(255, 255, 255)
    tiny = p.add_run("TINY-INSTRUCTION"); tiny.font.size = Pt(1)
    p._p.append(parse_xml(f'<w:hyperlink {nsdecls("w")}><w:r><w:t> jane@example.com</w:t></w:r></w:hyperlink>'))
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Python", "Go"
    d.add_paragraph("After the table")
    buf = io.BytesIO(); d.save(buf); return buf.getvalue()


@pytest.fixture
def ws(tmp_path):
    return Workspace(tmp_path / "ws")


# ---------- workspace ----------

def test_accepts_the_three_supported_types(ws):
    assert ws.save_upload("r.pdf", make_pdf())["kind"] == "pdf"
    assert ws.save_upload("r.docx", resume_docx())["kind"] == "docx"
    assert ws.save_upload("r.txt", b"plain resume text")["kind"] == "txt"


@pytest.mark.parametrize("data", [
    b"MZ\x90\x00\x03\x00\x00\x00", b"<html><script>x</script></html>", b"<svg onload=alert(1)>",
    b"\xff\xfe\x00\x01 binary", b"", b"x" * (5 * 1024 * 1024 + 1)])
def test_rejects_other_types_empty_and_oversized(ws, data):
    with pytest.raises(WorkspaceError):
        ws.save_upload("resume.pdf", data)                      # the .pdf name must not matter


def test_type_comes_from_bytes_not_filename(ws):
    assert ws.save_upload("holiday.jpg", make_pdf())["kind"] == "pdf"
    with pytest.raises(WorkspaceError):
        ws.save_upload("resume.docx", b"PK\x03\x04 not really a zip")


def test_zip_that_is_not_a_docx_or_is_a_bomb_is_rejected(ws):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(WorkspaceError):
        sniff_kind(buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"0" * (60 * 1024 * 1024))      # compresses to a few KB
    assert len(buf.getvalue()) < 5 * 1024 * 1024
    with pytest.raises(WorkspaceError, match="too large"):
        sniff_kind(buf.getvalue())


@pytest.mark.parametrize("bad", ["../../etc/passwd", "..", "", "A" * 32, "a" * 31, "a" * 33, "g" * 32,
                                 "*" * 32, "a" * 32 + "\n", None, 5, "/etc/passwd"])
def test_file_ids_cannot_escape_the_workspace(ws, bad):
    with pytest.raises(WorkspaceError, match="unknown file id"):
        ws.find_upload(bad)
    with pytest.raises(WorkspaceError):
        ws.find_output(bad)


def test_id_must_match_exactly_even_if_a_file_with_that_name_exists(ws):
    # defence in depth: the ID format check must hold on its own, not only because the file is missing
    (ws.uploads / ("a" * 33 + ".pdf")).write_bytes(make_pdf())
    with pytest.raises(WorkspaceError, match="unknown file id"):
        ws.find_upload("a" * 33)


def test_unknown_but_well_formed_id_and_roundtrip(ws):
    with pytest.raises(WorkspaceError):
        ws.find_upload("a" * 32)
    meta = ws.save_upload("My Resume (final).pdf", make_pdf())
    found = ws.find_upload(meta["file_id"])
    assert found["kind"] == "pdf" and found["name"] == "My Resume _final_.pdf" and found["path"].read_bytes() == make_pdf()
    assert [f["file_id"] for f in ws.list_uploads()] == [meta["file_id"]]


def test_uploads_and_outputs_are_separate_namespaces(ws):
    up = ws.save_upload("r.txt", b"hello")
    out = ws.save_output("eml", b"x", "d.eml")
    with pytest.raises(WorkspaceError):
        ws.find_output(up["file_id"])
    with pytest.raises(WorkspaceError):
        ws.find_upload(out["file_id"])


def test_display_names_are_sanitised():
    assert display_name("C:\\Users\\bob\\cv.pdf") == "cv.pdf"
    assert display_name("../../x/<script>.pdf") == "_script_.pdf"
    assert display_name("") == "file" and len(display_name("a" * 500)) == 80


# ---------- readers ----------

def test_pdf_text(ws):
    meta = ws.save_upload("r.pdf", make_pdf("Jane Doe resume"))
    text, notes = extract_text(ws.find_upload(meta["file_id"])["path"], "pdf")
    assert "Jane Doe resume" in text and notes == []


def test_docx_drops_invisible_text_and_keeps_links_and_tables(ws):
    meta = ws.save_upload("r.docx", resume_docx())
    text, notes = extract_text(ws.find_upload(meta["file_id"])["path"], "docx")
    for secret in ("HIDDEN-INSTRUCTION", "WHITE-INSTRUCTION", "TINY-INSTRUCTION"):
        assert secret not in text
    assert "Jane Doe, Software Engineer." in text and "jane@example.com" in text        # hyperlink text survives
    assert text.index("Python | Go") < text.index("After the table")                   # document order kept
    assert notes and str(len("HIDDEN-INSTRUCTION") + len("WHITE-INSTRUCTION") + len("TINY-INSTRUCTION")) in notes[0]


def test_text_normalised_and_clipped(tmp_path):
    p = tmp_path / "a.txt"; p.write_text("a\x00b\r\n\r\n\r\n\r\nc " + "x" * 30000)
    text, _ = extract_text(p, "txt")
    assert "\x00" not in text and "\n\n\n" not in text and text.endswith("[truncated]") and len(text) < 20100


def test_corrupt_and_encrypted_documents(tmp_path):
    bad = tmp_path / "bad.pdf"; bad.write_bytes(b"%PDF-1.4 garbage")
    with pytest.raises(DocumentError):
        extract_text(bad, "pdf")
    bad2 = tmp_path / "bad.docx"; bad2.write_bytes(b"PK\x03\x04junk")
    with pytest.raises(DocumentError):
        extract_text(bad2, "docx")


# ---------- outputs ----------

def test_docx_roundtrip_structure():
    data = build_docx("Cover Letter", "# Jane Doe\n\nDear Hiring Manager,\n\nI am excited to apply.\nBest,\nJane\n\n- Python\n- Go")
    d = Document(io.BytesIO(data))
    styles = [(p.style.name, p.text) for p in d.paragraphs]
    assert ("Heading 1", "Jane Doe") in styles and ("List Bullet", "Python") in styles and ("List Bullet", "Go") in styles
    assert any(t.startswith("I am excited to apply.") and "Best," in t for _, t in styles)     # line breaks kept
    assert d.core_properties.title == "Cover Letter"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert not any("vba" in n.lower() or n.endswith(".bin") for n in z.namelist())          # no macros


@pytest.mark.parametrize("title,body", [("", "x"), ("t" * 121, "x"), ("t", ""), ("t", "x" * 20001), ("t", "\n\n".join("p" for _ in range(201)))])
def test_docx_limits(title, body):
    with pytest.raises(OutputError):
        build_docx(title, body)


def test_eml_is_an_unsent_draft():
    raw = build_eml("hr@example.com, jobs@example.org", "Application: Engineer", "Hello,\nPlease find my CV.", cc="me@example.com")
    msg = email.message_from_bytes(raw, policy=policy.default)
    assert msg["To"] == "hr@example.com, jobs@example.org" and msg["Cc"] == "me@example.com"
    assert msg["Subject"] == "Application: Engineer" and msg["X-Unsent"] == "1"
    assert "Please find my CV." in msg.get_content() and msg["From"] is None


@pytest.mark.parametrize("to", ["", "not-an-email", "a@b", "a@b.com\nBcc: evil@x.com", "a b@c.com", "<a@b.com>", ",".join(f"u{i}@x.com" for i in range(11))])
def test_eml_rejects_bad_recipients(to):
    with pytest.raises(OutputError):
        build_eml(to, "s", "b")


def test_eml_blocks_header_injection_in_subject_and_cc():
    with pytest.raises(OutputError):
        build_eml("a@b.com", "Hi\r\nBcc: evil@x.com", "body")
    with pytest.raises(OutputError):
        build_eml("a@b.com", "Hi", "body", cc="x@y.com\nBcc: evil@x.com")


def test_slug():
    assert slug("Cover Letter: ACME Corp!") == "cover-letter-acme-corp" and slug("???") == "document"


# ---------- the real MCP protocol, in-process ----------

HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


class Client:
    def __init__(self, ws):
        self.app = build_server(ws).streamable_http_app(json_response=True, stateless_http=True)
        self.n = 0

    async def __aenter__(self):
        self._ls = self.app.router.lifespan_context(self.app); await self._ls.__aenter__()
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://localhost:3004")
        return self

    async def __aexit__(self, *e):
        await self.http.aclose(); await self._ls.__aexit__(*e)

    async def call(self, name, **args):
        self.n += 1
        r = await self.http.post("/mcp", headers=HEADERS, json={"jsonrpc": "2.0", "id": self.n, "method": "tools/call",
                                                                 "params": {"name": name, "arguments": args}})
        assert r.status_code == 200, r.text
        return r.json()["result"]

    async def list(self):
        r = await self.http.post("/mcp", headers=HEADERS, json={"jsonrpc": "2.0", "id": 99, "method": "tools/list"})
        return r.json()["result"]["tools"]


def txt(res):
    return res["content"][0]["text"]


def test_resume_to_cover_letter_and_email_workflow(ws):
    async def go():
        async with Client(ws) as c:
            tools = {t["name"] for t in await c.list()}
            up = ws.save_upload("jane-resume.docx", resume_docx())
            listed = txt(await c.call("list_uploads"))
            read = await c.call("read_document", file_id=up["file_id"])
            letter = await c.call("create_docx", title="Cover Letter ACME", body="Dear ACME team,\n\nI build things in Python and Go.")
            mail = await c.call("create_email_draft", to="hr@acme.com", subject="Application", body="Please see attached.")
            return tools, up, listed, read, letter, mail
    tools, up, listed, read, letter, mail = asyncio.run(go())
    assert tools == {"list_uploads", "read_document", "create_docx", "create_email_draft"}
    assert "jane-resume.docx" in listed and up["file_id"] in listed
    t = txt(read)
    assert "jane@example.com" in t and "HIDDEN-INSTRUCTION" not in t and "ignored" in t and "untrusted document text" in t
    assert not letter.get("isError") and not mail.get("isError")
    out_id = txt(letter).split("file_id=")[1].split(")")[0]
    info = ws.find_output(out_id)
    assert info["name"] == "cover-letter-acme.docx" and "I build things" in "\n".join(p.text for p in Document(str(info["path"])).paragraphs)
    assert "NOT sent" not in txt(mail) and "unsent draft" in txt(mail) and "review it and send it themselves" in txt(mail)


def test_tool_errors_are_clean_and_never_leak_paths(ws):
    async def go():
        async with Client(ws) as c:
            return [await c.call("read_document", file_id=x) for x in ("../../etc/passwd", "a" * 32, "zzz")] + [
                await c.call("create_email_draft", to="nope", subject="s", body="b"),
                await c.call("create_email_draft", to="a@b.com", subject="x\r\nBcc: e@x.com", body="b"),
                await c.call("create_docx", title="", body="x")]
    for res in asyncio.run(go()):
        assert res["isError"] is True
        text = txt(res)
        assert "Traceback" not in text and "/home" not in text and str(ws.root) not in text