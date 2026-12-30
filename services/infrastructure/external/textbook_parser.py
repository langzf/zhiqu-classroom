"""Local, bounded document extraction. No network or model calls."""
from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from threading import RLock
from zipfile import BadZipFile, ZipFile

import pymupdf
from docx import Document
from docx.text.paragraph import Paragraph


class DocumentError(ValueError):
    pass


@dataclass
class Section:
    title: str
    text: str
    depth: int = 1
    page_span: tuple[int, int] | None = None


# PyMuPDF is shared by the import worker and on-demand page rendering.
PDF_LOCK = RLock()
MAX_MIB = 512
MAX_BYTES = MAX_MIB * 1024 * 1024
SIZE_ERROR = f"文件为空或超过 {MAX_MIB} MiB"
MAX_TEXT = 5_000_000
HEADING = re.compile(r"^第[一二三四五六七八九十百零〇两0-9]+(?:单元|章|课|节|篇|部分)")
PAGE_LINE = re.compile(r"(.+?)\s*(?:[.·…]{2,}|\s)\s*(\d{1,4})$")


def _clean(text):
    return " ".join(text.replace("\x00", "").split())


def _column_toc(pages, start, offset):
    """Some PDFs extract the titles and numbers as separate, unordered columns."""
    lines = ["".join(line.split()) for line in pages[start].splitlines() if line.strip()]
    numbers = [int(line) for line in lines if re.fullmatch(r"[0-9]{1,4}", line)]
    if len(numbers) < 3 or len(set(numbers)) != len(numbers):
        return []
    # Require the whole title column before the number column. A partial match
    # must not replace normal line-by-line contents or swallow later sections.
    first_number = next(i for i, line in enumerate(lines) if line.isdigit())
    titles = set(lines[1:first_number])
    if (first_number != len(numbers) + 1 or len(titles) != len(numbers)
            or any(not 2 <= len(title) <= 80 for title in titles)
            or any(not line.isdigit() for line in lines[first_number:first_number + len(numbers)])):
        return []
    entries = []
    for number in sorted(numbers):
        index = number + offset
        if not start < index < len(pages):
            return []
        headings = {"".join(line.split()) for line in pages[index].splitlines()}
        matches = headings & titles
        if len(matches) != 1:
            return []
        title = matches.pop()
        titles.remove(title)
        entries.append((title, index, 1))
    return entries


def _printed_toc(pages):
    """Map printed page numbers to physical pages using repeated footer evidence."""
    start = next((i for i, text in enumerate(pages[:20])
                  if re.match(r"^\s*(?:目\s*录|contents)\s*(?:\n|$)", text, re.I)), None)
    if start is None:
        return []
    offsets = Counter()
    for i, text in enumerate(pages):
        footer = re.search(r"(?:^|\n)\s*[-—]?\s*(\d{1,4})\s*[-—]?\s*$", text)
        if footer:
            offsets[i - int(footer[1])] += 1
    if not offsets or offsets.most_common(1)[0][1] < 3:
        return []
    offset = offsets.most_common(1)[0][0]
    columns = _column_toc(pages, start, offset)
    if columns:
        return columns
    entries = []
    for i in range(start, min(start + 16, len(pages))):
        if entries and i >= entries[0][1]:
            break
        previous = ""
        for line in map(_clean, pages[i].splitlines()):
            if not line:
                continue
            inline = PAGE_LINE.fullmatch(line)
            if inline:
                title, number = inline.groups()
            elif re.fullmatch(r"\d{1,4}", line):
                title, number = previous, line
            else:
                previous = line
                continue
            previous = ""
            index = int(number) + offset
            if (not title or title in ("◎", "目录", "目 录") or len(title) > 150
                    or not i < index < len(pages) or (entries and index <= entries[-1][1])):
                continue
            entries.append((title, index, 1))
    return entries if len(entries) >= 2 else []


def _pdf(data, allow_scans=False):
    source = {"filename": str(data)} if isinstance(data, Path) else {"stream": data}
    with pymupdf.open(filetype="pdf", **source) as doc:
        if doc.needs_pass:
            raise DocumentError("PDF 已加密，请先解除密码保护")
        if not 1 <= len(doc) <= 1000:
            raise DocumentError("PDF 页数应为 1 至 1000 页")
        pages = []
        total = 0
        for page in doc:
            text = page.get_text().replace("\x00", "")
            total += len(text)
            if total > MAX_TEXT:
                raise DocumentError("教材文本过长，请分册上传")
            pages.append(text)
        if not allow_scans and not any(re.search(r"[^\W\d_]", p) for p in pages):
            raise DocumentError("未识别到可用文字，请先对扫描版 PDF 做 OCR")
        entries = []
        for depth, title, page in doc.get_toc():
            if (1 <= page <= len(pages) and _clean(title)
                    and (not entries or page - 1 >= entries[-1][1])):
                entries.append((_clean(title), page - 1, min(depth, 4)))
        if len(entries) < 2:
            entries = _printed_toc(pages) or entries
        if not entries:
            for i, text in enumerate(pages):
                title = next((line for line in map(_clean, text.splitlines()[:5])
                              if len(line) <= 80 and HEADING.match(line)), None)
                if title:
                    entries.append((title, i, 1))
        if not entries:
            entries = [(f"第 {i+1} 页", i, 1) for i in range(len(pages))]
        sections = []
        for j, (title, first, depth) in enumerate(entries):
            stop = entries[j + 1][1] if j + 1 < len(entries) else len(pages)
            sections.append(Section(title[:200], "\n".join(pages[first:stop]).strip(), depth, (first + 1, max(first + 1, stop))))
        return len(pages), sections


def _docx(data):
    source = str(data) if isinstance(data, Path) else BytesIO(data)
    with ZipFile(source) as archive:
        files = archive.infolist()
        # Allow image-heavy textbooks without expanding the XML budget.
        non_media = sum(i.file_size for i in files if not i.filename.startswith("word/media/"))
        if (len(files) > 3000 or non_media > 150 * 1024 * 1024
                or sum(i.file_size for i in files) > MAX_BYTES + 150 * 1024 * 1024
                or any(item.flag_bits & 1 for item in files)):
            raise DocumentError("DOCX 已加密或解压后过大，请分册上传")
    doc = Document(source)
    sections = []
    lines = []
    total = 0
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            text = _clean(block.text)
            heading = re.match(r"(?:Heading|标题)\s*(\d+)", block.style.name or "", re.I)
        else:
            text = "\n".join(" ".join(_clean(c.text) for c in row.cells) for row in block.rows).strip()
            heading = None
        if not text:
            continue
        total += len(text)
        if total > MAX_TEXT:
            raise DocumentError("教材文本过长，请分册上传")
        if heading or (len(text) <= 80 and HEADING.match(text)):
            if sections:
                sections[-1].text = "\n".join(lines)
            sections.append(Section(text[:200], "", min(4, int(heading[1])) if heading else 1))
            lines = []
        else:
            if not sections:
                sections.append(Section("正文", ""))
            lines.append(text)
    if not sections:
        raise DocumentError("未识别到 DOCX 正文")
    sections[-1].text = "\n".join(lines)
    return None, sections


def parse_document(data: bytes | Path, extension, *, allow_scans=False):
    if isinstance(data, Path):
        size = data.stat().st_size
        with data.open("rb") as stream:
            header = stream.read(1024)
    else:
        size, header = len(data), data[:1024]
    if not 0 < size <= MAX_BYTES:
        raise DocumentError(SIZE_ERROR)
    try:
        if extension == "pdf" and b"%PDF-" in header:
            with PDF_LOCK:
                result = _pdf(data, allow_scans)
        elif extension == "docx" and header.startswith(b"PK"):
            result = _docx(data)
        else:
            raise DocumentError("文件内容与 PDF 或 DOCX 格式不符")
    except (BadZipFile, pymupdf.FileDataError, KeyError, RuntimeError) as exc:
        raise DocumentError("文件已损坏或格式不正确，请重新导出后上传") from exc
    if len(result[1]) > 1500:
        raise DocumentError("章节数量过多，请分册上传")
    return result
