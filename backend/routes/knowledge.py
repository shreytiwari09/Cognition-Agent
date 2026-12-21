"""Company knowledge, lessons and documents: the agent's long-term memory, managed by people.

Glossary entries and lessons live in the LangGraph Store under the caller's own company (the namespace never comes from
the request). Any member can read them; owners (role pm) and managers can write. Documents are for owners and managers
only: the full text is in Firestore companies/{companyId}/documents, its chunks in the store (agent/documents.py).
Every write is also appended to Firestore companies/{companyId}/knowledgeLog so there is a record of who changed what.
"""
import logging
import os
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from slowapi import Limiter

from agent import documents
from agent.actions import delete_knowledge, save_aliases, save_knowledge
from agent.deterministic import normalize_term
from agent.llm import scrub_secrets
from agent.memory import get_store, knowledge_ns, lessons_ns
from agent.schemas import KnowledgeEntryIn
from auth_middleware import get_current_user, require_role
from firebase_config import db
from rate_limit import user_or_ip

log = logging.getLogger(__name__)
router = APIRouter(prefix="/knowledge", tags=["knowledge"])
writer = require_role("pm", "manager")
limiter = Limiter(key_func=user_or_ip)   # embedding a document uses the Gemini quota, so adding and editing are limited per person


def _document_writer(request: Request, user: dict = Depends(writer)) -> dict:
    request.state.uid = user["uid"]   # the rate-limit key
    return user

MAX_ITEMS = 500          # most entries (or lessons) a list returns
MAX_RAW_RECORDS = 5000   # most store records one list reads; aliases are records too
PAGE = 100
BULK_MAX_CHARS = 20_000
BULK_MAX_ENTRIES = 200
ACRONYM = re.compile(r"[A-Z0-9]{1,6}")
SEPARATOR = re.compile(r":| [-\u2013\u2014] ")   # "TERM: meaning" or "TERM - meaning"; whichever comes first wins


MAX_NAME = 200


class DocumentIn(BaseModel):
    name: str
    text: str


class BulkIn(BaseModel):
    text: str = Field(max_length=BULK_MAX_CHARS)


def _log(company_id: str, action: str, key: str, by: str) -> None:
    db.collection("companies").document(company_id).collection("knowledgeLog").document(uuid.uuid4().hex).set(
        {"action": action, "key": key, "by": by, "at": datetime.now(timezone.utc)})


async def _log_async(company_id: str, action: str, key: str, by: str) -> None:
    """Record the change. The store write already committed, so a failed log line is reported in the server log, not to the caller."""
    try:
        await run_in_threadpool(_log, company_id, action, key, by)
    except Exception as exc:
        log.warning("Could not write the knowledge log for %s %s: %s", action, key, scrub_secrets(str(exc))[:200])


async def _all_records(store, ns) -> list:
    """Every record in a namespace, read page by page (a search with no query is a plain listing)."""
    out: list = []
    while len(out) < MAX_RAW_RECORDS:
        page = await store.asearch(ns, limit=PAGE, offset=len(out))
        out.extend(page)
        if len(page) < PAGE:
            break
    return out


def _item(key: str, v: dict) -> dict:
    return {"key": key, "kind": v.get("kind", "other"), "term": v.get("term", key), "aliases": v.get("aliases", []),
            "meaning": v.get("meaning", ""), "source": v.get("source", "manual"), "created_at": v.get("created_at")}


def _lesson(key: str, v: dict) -> dict:
    return {"key": key, "text": v.get("text", ""), "kind": v.get("kind", "other"), "keywords": v.get("keywords", []),
            "source_meeting_id": v.get("source_meeting_id"), "created_by": v.get("created_by"),
            "created_at": v.get("created_at")}


def _key_for(term: str) -> str:
    key = normalize_term(term)
    if not key:
        raise HTTPException(status_code=422, detail="The term needs at least one letter or digit")
    return key


async def _real_entry(store, company_id: str, key: str):
    """The stored entry under `key`, or None (alias records are not entries)."""
    item = await store.aget(knowledge_ns(company_id), key)
    return None if item is None or item.value.get("alias_of") else item


@router.get("")
async def list_knowledge(user: dict = Depends(get_current_user)):
    records = await _all_records(get_store(), knowledge_ns(user["companyId"]))
    items = [_item(r.key, r.value) for r in records if not r.value.get("alias_of")]
    items.sort(key=lambda i: (i["term"].lower(), i["key"]))
    body: dict = {"items": items[:MAX_ITEMS]}
    if len(records) >= MAX_RAW_RECORDS or len(items) > MAX_ITEMS:   # not everything is shown: the UI may say so
        body["truncated"] = True
    return body


@router.post("")
@limiter.shared_limit("60/hour", scope="knowledge")
async def create_knowledge(request: Request, entry: KnowledgeEntryIn, user: dict = Depends(writer)):
    company_id, store = user["companyId"], get_store()
    key = _key_for(entry.term)
    if await _real_entry(store, company_id, key):
        raise HTTPException(status_code=409, detail=f"'{entry.term}' is already in the company knowledge")
    saved = await save_knowledge(store, company_id, entry)
    await _log_async(company_id, "create", key, user["uid"])
    return _item(key, saved)


# Registered before the "/{key}" routes so "bulk" and "lessons" are never read as keys
@router.post("/bulk")
@limiter.shared_limit("10/hour", scope="knowledge_bulk")
async def bulk_knowledge(request: Request, body: BulkIn, user: dict = Depends(writer)):
    company_id, store = user["companyId"], get_store()
    created, skipped = 0, []
    for line in (ln.strip() for ln in body.text.splitlines()):
        if not line:
            continue
        match = SEPARATOR.search(line)
        term, meaning = (line[:match.start()].strip(), line[match.end():].strip()) if match else ("", "")
        if not term or not meaning or len(term) > 80 or len(meaning) > 500 or not normalize_term(term):
            skipped.append(line)
            continue
        key = normalize_term(term)
        if created >= BULK_MAX_ENTRIES or await _real_entry(store, company_id, key):
            skipped.append(line)
            continue
        kind = "acronym" if ACRONYM.fullmatch(term) else "other"
        await save_knowledge(store, company_id, KnowledgeEntryIn(kind=kind, term=term, aliases=[], meaning=meaning))
        await _log_async(company_id, "create", key, user["uid"])
        created += 1
    return {"created": created, "skipped": skipped}


@router.get("/lessons")
async def list_lessons(user: dict = Depends(get_current_user)):
    records = await _all_records(get_store(), lessons_ns(user["companyId"]))
    items = [_lesson(r.key, r.value) for r in records]
    items.sort(key=lambda lesson: lesson["created_at"] or "", reverse=True)
    return {"items": items[:MAX_ITEMS]}


@router.delete("/lessons/{key}")
async def delete_lesson(key: str, user: dict = Depends(writer)):
    company_id, store = user["companyId"], get_store()
    if await store.aget(lessons_ns(company_id), key) is None:
        raise HTTPException(status_code=404, detail="Lesson not found")
    await store.adelete(lessons_ns(company_id), key)
    await _log_async(company_id, "delete_lesson", key, user["uid"])
    return {"ok": True}


# ── Documents (owners and managers only) ──────────────────────────────────────

LIST_FIELDS = ["name", "source", "chars", "chunks", "status", "error", "created_at", "updated_at", "created_by"]   # all but the text


def _documents(company_id: str):
    return db.collection("companies").document(company_id).collection("documents")


def documents_limit(demo: bool) -> int:
    """Most documents one company may keep. A demo workspace gets the smaller DEMO_DOCUMENTS_PER_COMPANY."""
    var, default = ("DEMO_DOCUMENTS_PER_COMPANY", 5) if demo else ("DOCUMENTS_PER_COMPANY", 30)
    try:
        return max(0, int(os.getenv(var, str(default))))
    except ValueError:
        return default


def _refuse_when_full(company_id: str, demo: bool) -> None:
    limit = documents_limit(demo)
    if sum(1 for _ in _documents(company_id).select(["name"]).stream()) >= limit:
        raise HTTPException(status_code=400, detail=f"A company can keep {limit} documents. Delete one before adding another.")


def _document(document_id: str, v: dict) -> dict:
    return {"id": document_id, "name": v.get("name", ""), "source": v.get("source", "text"), "chars": v.get("chars", 0),
            "chunks": v.get("chunks", 0), "status": v.get("status", "failed"), "error": v.get("error"),
            "created_at": v.get("created_at"), "updated_at": v.get("updated_at"), "created_by": v.get("created_by")}


def _document_name(name: str) -> str:
    name = " ".join(documents.clean_text(name).split())
    if not name or len(name) > MAX_NAME:
        raise HTTPException(status_code=400, detail=f"The name must be 1 to {MAX_NAME} characters")
    return name


async def _find_document(company_id: str, document_id: str) -> dict:
    snap = await run_in_threadpool(lambda: _documents(company_id).document(document_id).get())
    if not snap.exists:
        raise HTTPException(status_code=404, detail="Document not found")
    return snap.to_dict()


async def _save_and_index(company_id: str, document_id: str, record: dict) -> dict:
    """Save the text first (marked failed, so an interrupted indexing shows), then index it and record how it went."""
    ref = _documents(company_id).document(document_id)
    record = {**record, "chars": len(record["text"]), "chunks": 0, "status": "failed", "error": documents.INDEX_ERROR}
    await run_in_threadpool(ref.set, record)
    chunks, error = await documents.index_document(get_store(), company_id, document_id, record["name"], record["text"])
    record.update(chunks=chunks, status="failed" if error else "ready", error=error)
    await run_in_threadpool(ref.set, record)
    return _document(document_id, record)


@router.get("/documents")
def list_documents(user: dict = Depends(writer)):
    items = [_document(d.id, d.to_dict()) for d in _documents(user["companyId"]).select(LIST_FIELDS).stream()]
    items.sort(key=lambda d: d["updated_at"] or "", reverse=True)
    return {"items": items}


@router.get("/documents/{document_id}")
async def get_document(document_id: str, user: dict = Depends(writer)):
    record = await _find_document(user["companyId"], document_id)
    return {**_document(document_id, record), "text": record.get("text", "")}


@router.post("/documents")
@limiter.shared_limit("10/hour", scope="documents")
async def create_document(request: Request, file: UploadFile | None = File(None), name: str | None = Form(None),
                          text: str | None = Form(None), user: dict = Depends(_document_writer)):
    """A file, or a name with pasted text."""
    await run_in_threadpool(_refuse_when_full, user["companyId"], bool(user.get("isDemo")))
    try:
        if file is not None:
            data = await file.read(documents.MAX_FILE_BYTES + 1)
            filename = re.split(r"[/\\]", file.filename or "")[-1]
            content = await run_in_threadpool(documents.extract_text, filename, data)
            name, source = name or filename[-MAX_NAME:], "file"
        else:
            content, source = documents.check_text(text or ""), "text"
    except documents.DocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    company_id, document_id, now = user["companyId"], uuid.uuid4().hex[:12], datetime.now(timezone.utc).isoformat()
    saved = await _save_and_index(company_id, document_id, {
        "name": _document_name(name or ""), "text": content, "source": source,
        "created_at": now, "updated_at": now, "created_by": user["uid"]})
    await _log_async(company_id, "create_document", document_id, user["uid"])
    return saved


@router.put("/documents/{document_id}")
@limiter.shared_limit("10/hour", scope="documents")
async def update_document(request: Request, document_id: str, body: DocumentIn, user: dict = Depends(_document_writer)):
    company_id = user["companyId"]
    previous = await _find_document(company_id, document_id)
    name = _document_name(body.name)
    try:
        content = documents.check_text(body.text)
    except documents.DocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    saved = await _save_and_index(company_id, document_id, {
        **previous, "name": name, "text": content, "updated_at": datetime.now(timezone.utc).isoformat()})
    await _log_async(company_id, "update_document", document_id, user["uid"])
    return saved


@router.delete("/documents/{document_id}")
async def delete_document(document_id: str, user: dict = Depends(writer)):
    company_id = user["companyId"]
    await _find_document(company_id, document_id)
    await documents.delete_chunks(get_store(), company_id, document_id)   # first: a failure leaves it listed, to retry
    await run_in_threadpool(_documents(company_id).document(document_id).delete)
    await _log_async(company_id, "delete_document", document_id, user["uid"])
    return {"ok": True}


@router.put("/{key}")
@limiter.shared_limit("60/hour", scope="knowledge")
async def update_knowledge(request: Request, key: str, entry: KnowledgeEntryIn, user: dict = Depends(writer)):
    company_id, store = user["companyId"], get_store()
    previous = await _real_entry(store, company_id, key)
    if previous is None:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    new_key = _key_for(entry.term)
    if new_key != key and await _real_entry(store, company_id, new_key):
        raise HTTPException(status_code=409, detail=f"'{entry.term}' is already in the company knowledge")
    # Save under the new key first so a failure never loses the entry, then drop the old key and its old
    # aliases (aliases that moved to the new entry now point at it and are left alone). The old entry
    # blocked its own name from becoming an alias of the new one, so the aliases are saved again after.
    saved = await save_knowledge(store, company_id, entry, source=previous.value.get("source", "manual"),
                                 created_at=previous.value.get("created_at"))
    if new_key != key:
        await delete_knowledge(store, company_id, key)
        await save_aliases(store, company_id, new_key, entry.aliases)
    await _log_async(company_id, "update", new_key if new_key == key else f"{key}->{new_key}", user["uid"])
    return _item(new_key, saved)


@router.delete("/{key}")
async def remove_knowledge(key: str, user: dict = Depends(writer)):
    company_id = user["companyId"]
    if not await delete_knowledge(get_store(), company_id, key):
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    await _log_async(company_id, "delete", key, user["uid"])
    return {"ok": True}
