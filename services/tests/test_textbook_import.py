"""Local textbook pipeline, with no external storage or model dependencies."""
from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pymupdf
import pytest
from docx import Document

from application.services import textbook_import as jobs
from application.services.content_service import ContentService
from application.services.model_config_service import ModelConfigService
from infrastructure.external.llm_client import LLMClient
from infrastructure.external.textbook_parser import DocumentError, parse_document, _printed_toc

BOOKS = "admin/content/textbooks"
FORM = {"title": "识字", "subject": "chinese", "grade_range": "grade_1"}


def docx_bytes():
    doc = Document()
    doc.add_heading("第一单元", level=1)
    doc.add_paragraph("第一段")
    doc.add_heading("天地人", level=2)
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "课堂内容"
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_pdf_and_printed_contents():
    assert _printed_toc(["封面", "目 录\n开篇……1\n课文\n3", "开篇\n1", "更多\n2", "课文\n3"]) == [
        ("开篇", 2, 1), ("课文", 4, 1)]
    with pymupdf.open() as pdf:
        pdf.new_page()
        with pytest.raises(DocumentError, match="OCR"):
            parse_document(pdf.tobytes(), "pdf")
        pdf[0].insert_text((50, 50), "sample text")
        pdf.new_page().insert_text((50, 50), "chapter text")
        pdf.set_toc([[1, "Book", 1], [2, "Chapter", 2]])
        pages, chapters = parse_document(pdf.tobytes(), "pdf")
        assert pages == 2 and [(c.depth, c.text) for c in chapters] == [(1, "sample text"), (2, "chapter text")]
        encrypted = pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="test")
        with pytest.raises(DocumentError, match="加密"):
            parse_document(encrypted, "pdf")


@pytest.mark.asyncio
async def test_upload_validation_and_storage_outage(api, monkeypatch):
    client, _, actor, _, admin = api
    store = AsyncMock(side_effect=OSError())
    monkeypatch.setattr(jobs.storage, "upload_file", store)
    files = {"file": ("book.docx", docx_bytes())}
    assert (await client.post(BOOKS + "/upload", data=FORM, files=files)).status_code == 403
    actor.sub, actor.role = admin, "admin"
    for name, blob in [("bad.exe", b"abc"), ("bad.pdf", b""), ("bad.docx", b"%PDF-invalid")]:
        response = await client.post(BOOKS + "/upload", data=FORM, files={"file": (name, blob)})
        assert response.status_code == 422
    store.assert_not_awaited()
    assert (await client.post(BOOKS + "/upload", data=FORM, files=files)).status_code == 502
    assert (await client.get(BOOKS)).json()["data"]["total"] == 0


@pytest.mark.asyncio
async def test_retry_review_and_student_directory(api, monkeypatch):
    client, db, actor, student, admin = api
    actor.sub, actor.role = admin, "admin"

    @asynccontextmanager
    async def begin():
        async with db.begin_nested():
            yield db

    monkeypatch.setattr(jobs, "async_session_factory", SimpleNamespace(begin=begin))
    blob = docx_bytes()
    upload = AsyncMock()
    monkeypatch.setattr(jobs.storage, "upload_file", upload)
    monkeypatch.setattr(jobs.storage, "download_file", AsyncMock(side_effect=[OSError(), blob]))
    response = await client.post(BOOKS + "/upload", data=FORM, files={"file": ("sample.docx", blob)})
    book = response.json()["data"]
    assert book["parse_status"] == "pending"
    assert upload.await_args.args[:2] == ("textbooks/" + book["id"] + "/source.docx", blob)
    url = BOOKS + "/" + book["id"]
    assert await jobs.process_one()
    failed = (await client.get(url)).json()["data"]
    assert failed["parse_status"] == "failed" and failed["parse_error"] and not failed["chapters"]
    assert (await client.get("app/content/textbooks")).json()["data"]["total"] == 0
    assert (await client.get(url.replace("admin/", "app/"))).status_code == 404
    assert (await client.post(url + "/parse")).status_code == 200
    assert await jobs.process_one()
    assert not await jobs.process_one()
    assert (await client.post(url + "/parse")).status_code == 409
    done = (await client.get(url)).json()["data"]
    assert done["parse_status"] == "completed" and done["chapter_count"] == 2 and not done["parse_error"]
    first, second = done["chapters"]
    assert second["parent_id"] == first["id"]
    chapter = "admin/content/chapters/" + second["id"]
    assert (await client.post(chapter + "/suggestions")).status_code == 400
    resolve = AsyncMock(return_value=object())
    monkeypatch.setattr(ModelConfigService, "resolve_model", resolve)
    llm = AsyncMock()
    llm.chat.return_value = SimpleNamespace(content='[{"title":"识字","description":"说明","difficulty":2}]')
    monkeypatch.setattr(LLMClient, "from_config", lambda config: llm)
    drafts = (await client.post(chapter + "/suggestions")).json()["data"]
    resolve.assert_awaited_once_with("knowledge_extract")
    assert "课堂内容" in llm.chat.await_args.kwargs["user_content"]
    assert not (await client.get(chapter + "/knowledge-points")).json()["data"]
    point = dict(drafts[0], chapter_id=second["id"])
    assert (await client.post("admin/content/knowledge-points", json=point)).status_code == 200
    assert (await client.post("admin/content/knowledge-points", json=point)).status_code == 409
    assert (await client.get("admin/content/exercise-topics")).json()["data"][0]["title"] == "识字"
    response = await client.patch("admin/users/" + student, json={"grade": "grade_1"})
    assert response.json()["data"]["grade"] == "grade_1"
    assert (await ContentService(db).student_directory(student, "识字"))[0]["chapter"] == "天地人"
    actor.sub, actor.role = student, "student"
    assert (await client.get("app/content/textbooks")).json()["data"]["total"] == 1
    points = (await client.get(chapter.replace("admin/", "app/") + "/knowledge-points")).json()["data"]
    assert points[0]["title"] == "识字"


@pytest.mark.asyncio
async def test_chunk_replay_recovery_and_isolation(api, monkeypatch, tmp_path):
    client, _, actor, _, admin = api
    monkeypatch.setattr(jobs, "_staging", SimpleNamespace(name=str(tmp_path)))
    upload = AsyncMock()
    monkeypatch.setattr(jobs.storage, "upload_file", upload)
    head = b"%PDF-" + bytes(jobs.CHUNK_BYTES - 5)
    tail = b"test"
    url = f"{BOOKS}/upload/{uuid4()}/"

    async def post(index, data):
        return await client.post(url + str(index), files={"file": ("chunk", data)},
                                 data={**FORM, "extension": "pdf", "size": len(head) + len(tail)})

    assert (await post(0, head)).status_code == 403
    actor.sub, actor.role = admin, "admin"
    assert (await post(0, tail)).status_code == 422
    assert (await post(1, tail)).json()["data"]["received"] == 0
    for _ in range(2):
        result = (await post(0, head)).json()["data"]
        assert result == {"received": len(head), "book": None}
    assert (await post(0, bytes(len(head)))).status_code == 409
    assert (await client.get(BOOKS)).json()["data"]["total"] == 0
    actor.sub = str(uuid4())
    assert (await post(1, tail)).json()["data"]["received"] == 0
    actor.sub = admin
    upload.side_effect = OSError()
    assert (await post(1, tail)).status_code == 502
    upload.side_effect = None
    result = (await post(1, tail)).json()["data"]
    assert result["book"]["parse_status"] == "pending"
    assert result == (await post(1, tail)).json()["data"]
    assert upload.await_count == 2 and upload.await_args.args[1] == head + tail
    assert not list(tmp_path.glob("*.part"))
    assert (await client.get(BOOKS)).json()["data"]["total"] == 1
