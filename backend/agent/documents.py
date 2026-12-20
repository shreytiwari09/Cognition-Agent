"""Company documents as the agent's knowledge: read the text out of a file, cut it into chunks, index them in the
LangGraph Store under the company, and search them by meaning and by exact words.

The full text and its metadata live in Firestore (routes/knowledge.py). Document text is untrusted: whoever puts a
passage into a prompt wraps it like other data.
"""
import io
import logging
import re
import zipfile

from langgraph.store.base import PutOp

from agent.llm import describe_exc
from agent.memory import documents_ns, fallback_count, put_texts

log = logging.getLogger(__name__)

MAX_CHARS = 200_000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ENTRY_BYTES = 8 * 1024 * 1024       # a .docx is a zip: no part of it may unpack to more than this
MAX_UNZIPPED_BYTES = 16 * 1024 * 1024   # ...nor all of it together
MAX_ZIP_ENTRIES = 200
MAX_PDF_PAGES = 300
EXTENSIONS = (".pdf", ".docx", ".txt", ".md")
CHUNK_CHARS = 1000
CHUNK_OVERLAP = 150
BATCH = 100
MAX_CHUNKS_SCANNED = 5000   # most chunks one exact-word search reads
MIN_SCORE = 0.55
PRELOAD_MIN_SCORE = 0.6   # a whole transcript is a vague query, so a passage must be a closer match to be put in every prompt

NO_TEXT = "No readable text was found (a scanned PDF has no text to read)"
TOO_LONG = f"The text is too long. The limit is {MAX_CHARS:,} characters."
QUOTA_ERROR = ("The AI quota is used up, so this can only be found by its exact words for now. "
               "Open it and save it again later.")
INDEX_ERROR = "The agent could not index this text. Open it and save it again to retry."


class DocumentError(ValueError):
    """The file or text cannot be used; the message is for the person who sent it."""


# ── Reading ────────────────────────────────────────────────────────────────────

def clean_text(text: str) -> str:
    """Line endings as "\\n", without the characters Firestore and Postgres refuse (NUL, lone surrogates)."""
    text = (text or "").encode("utf-8", "ignore").decode("utf-8")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def check_text(text: str) -> str:
    """The cleaned text, or DocumentError when there is nothing to read or too much."""
    text = clean_text(text)
    if not any(c.isalnum() for c in text):
        raise DocumentError(NO_TEXT)
    if len(text) > MAX_CHARS:
        raise DocumentError(TOO_LONG)
    return text


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise DocumentError("This PDF is password protected")
    if len(reader.pages) > MAX_PDF_PAGES:
        raise DocumentError(f"The PDF has more than {MAX_PDF_PAGES} pages")
    pages, total = [], 0
    for page in reader.pages:
        if total > MAX_CHARS:   # stop reading as soon as there is too much
            raise DocumentError(TOO_LONG)
        text = page.extract_text() or ""
        total += len(text.strip())
        pages.append(text)
    return "\n".join(pages)


def _check_unpacked_size(data: bytes) -> None:
    """Refuse a zip that unpacks into too much. The sizes in the zip's header are written by whoever made the file, so
    each part is really unpacked, and the reading stops one byte past the limit."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise DocumentError("This Word file has too many parts")
        total = 0
        for info in infos:
            with archive.open(info) as part:
                size = len(part.read(MAX_ENTRY_BYTES + 1))
            total += size
            if size > MAX_ENTRY_BYTES or total > MAX_UNZIPPED_BYTES:
                raise DocumentError("This Word file is too large once unpacked")


def _docx(data: bytes) -> str:
    from docx import Document
    from docx.table import Table

    _check_unpacked_size(data)
    lines = []
    for block in Document(io.BytesIO(data)).iter_inner_content():
        if not isinstance(block, Table):
            lines.append(block.text)
            continue
        for row in block.rows:
            cells = []
            for cell in row.cells:   # a merged cell is listed once per column it spans
                if cell.text.strip() and (not cells or cells[-1] != cell.text.strip()):
                    cells.append(cell.text.strip())
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _plain(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
    if "\x00" in text:
        raise DocumentError(NO_TEXT)
    return text


def extract_text(filename: str, data: bytes) -> str:
    """The text of an uploaded file, checked. DocumentError for a type, size or content that cannot be used."""
    name = (filename or "").lower()
    if not name.endswith(EXTENSIONS):
        raise DocumentError("Only PDF, Word (.docx), TXT or Markdown files can be used")
    if len(data) > MAX_FILE_BYTES:
        raise DocumentError("The file is larger than 5 MB")
    try:
        text = _pdf(data) if name.endswith(".pdf") else _docx(data) if name.endswith(".docx") else _plain(data)
    except DocumentError:
        raise
    except Exception as exc:
        log.warning("Could not read an uploaded file: %s", describe_exc(exc)[:200])
        raise DocumentError(NO_TEXT) from exc
    return check_text(text)


# ── Indexing ───────────────────────────────────────────────────────────────────

def chunk_text(text: str) -> list[str]:
    """Pieces of about CHUNK_CHARS, cut at a line or word break, each repeating the end of the one before."""
    chunks, start = [], 0
    while start < len(text):
        end = min(start + CHUNK_CHARS, len(text))
        if end < len(text):
            cut = max(text.rfind("\n", start + CHUNK_CHARS // 2, end), text.rfind(" ", start + CHUNK_CHARS // 2, end))
            end = cut if cut > 0 else end
        if piece := text[start:end].strip():
            chunks.append(piece)
        if end >= len(text):
            break
        start = end - CHUNK_OVERLAP
        space = text.find(" ", start, end)
        start = space + 1 if space != -1 else start
    return chunks


async def delete_chunks(store, company_id: str, document_id: str) -> None:
    ns = documents_ns(company_id)
    while True:   # deleting shifts the listing, so always read from the start
        items = await store.asearch(ns, filter={"doc_id": document_id}, limit=BATCH)
        if not items:
            return
        await store.abatch([PutOp(ns, item.key, None) for item in items])


async def index_document(store, company_id: str, document_id: str, name: str, text: str) -> tuple[int, str | None]:
    """Replace a document's chunks. Returns (how many are stored, what went wrong or None)."""
    ns = documents_ns(company_id)
    await delete_chunks(store, company_id, document_id)
    pieces = chunk_text(text)
    ops = [PutOp(ns, f"{document_id}:{i}", {"doc_id": document_id, "name": name, "n": i, "text": piece})
           for i, piece in enumerate(pieces)]
    before = fallback_count()
    try:
        await put_texts(store, ops, BATCH)   # one embedding request per batch, not per chunk
    except Exception as exc:
        log.warning("Indexing document %s failed: %s", document_id, describe_exc(exc)[:300])
        await delete_chunks(store, company_id, document_id)
        return 0, INDEX_ERROR
    return len(pieces), QUOTA_ERROR if fallback_count() != before else None


# ── Searching ──────────────────────────────────────────────────────────────────

async def all_chunks(store, company_id: str) -> list:
    """Every stored chunk of the company (up to MAX_CHUNKS_SCANNED), for the exact-word search. One query, not pages:
    chunks saved together share a timestamp, so Postgres would not page through them in a stable order."""
    return await store.asearch(documents_ns(company_id), limit=MAX_CHUNKS_SCANNED)


def _passage(item) -> dict:
    return {"file": item.value.get("name", ""), "text": item.value.get("text", "")}


async def find_passages(store, company_id: str, term: str, chunks: list, limit: int = 3) -> list[dict]:
    """The passages for one term: chunks containing it as whole words (so a short code like "BMS" is found inside a
    long file), and chunks close to it in meaning. `chunks` is `all_chunks`."""
    words = term.split()
    exact: list = []
    if words:
        pattern = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)", re.IGNORECASE)
        counted = [(len(pattern.findall(c.value.get("text", ""))), c) for c in chunks]
        exact = [c for n, c in sorted(counted, key=lambda pair: pair[0], reverse=True) if n][:limit]
    close = [h for h in await store.asearch(documents_ns(company_id), query=term, limit=limit)
             if h.score is None or h.score >= MIN_SCORE]
    found: dict = {}
    for item in exact[:limit - 1] + close + exact[limit - 1:]:   # room is kept for a match by meaning
        found.setdefault(item.key, item)
    return [_passage(item) for item in list(found.values())[:limit]]


async def best_passages(store, company_id: str, query: str, limit: int = 4) -> list[dict]:
    """The chunks close in meaning to `query` (at least PRELOAD_MIN_SCORE), best first: what the guard step puts into the
    planner's prompt. Words that must match exactly are found by the planner's own lookup."""
    return [_passage(h) for h in await store.asearch(documents_ns(company_id), query=query, limit=limit)
            if h.score is None or h.score >= PRELOAD_MIN_SCORE]
