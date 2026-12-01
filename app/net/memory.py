"""The shared memory of the agents: Hindsight behind SYSAI (/v1/memory/*).

The agents (the Hindsight plugin of Hermes, the bees of the swarm) never reach Hindsight themselves: SYSAI checks the
agent's token, puts every «remember» into its own journal (net_memory) before Hindsight sees it, and passes the
request on with the key of Hindsight. When Hindsight does not answer, a recall is answered from the journal — rougher
(words, not meaning), but the agent still remembers; a «remember» gets 503 and the plugin sends it again later.

Settings: SYSAI_MEMORY_URL (the Hindsight service) and SYSAI_MEMORY_KEY (its API key), or the same in the panel."""
import datetime as dt
import hashlib
import json
import logging
import re
import threading
import time

import httpx
from sqlalchemy.exc import IntegrityError

from .. import config
from ..db import SessionLocal
from .models import NetMemory

log = logging.getLogger(__name__)

BANK_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
PATH_RE = re.compile(r"v1/default/banks/([^/]+)(/.*)?")
OPEN_PATHS = ("health", "version", "v1/version")   # what the plugin asks before it knows a bank
TIMEOUT = httpx.Timeout(60.0, connect=5.0)
FALLBACK_LIMIT = 12
HEALTH_EVERY = 60.0
TEXT_MAX = 20_000
_state = {"ok": None, "at": 0.0, "why": ""}
_lock = threading.Lock()


class MemoryRefused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def url() -> str:
    return (config._panel("memory_url") or config.MEMORY_URL).rstrip("/")


def key() -> str:
    return config._panel("memory_key") or config.MEMORY_KEY


def configured() -> bool:
    return bool(url() and key())


# ----------------------------------------------------------------------------- what an agent may ask
def bank_of(path: str) -> str:
    """The bank of a path, "" for the open paths; MemoryRefused for anything else."""
    path = path.strip("/")
    if path in OPEN_PATHS:
        return ""
    m = PATH_RE.fullmatch(path)
    if not m or not BANK_RE.fullmatch(m.group(1)):
        raise MemoryRefused(404, "Такого адреса памяти нет")
    return m.group(1)


def _texts(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # content blocks: the text of them, pictures stay with Hindsight
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _items(path: str, method: str, body) -> list[dict]:
    """The items of a «remember» (POST …/memories), [] for any other request."""
    if method != "POST" or not re.search(r"/memories/?$", "/" + path.strip("/")) or not isinstance(body, dict):
        return []
    items = body.get("items")
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


# ----------------------------------------------------------------------------- the journal
def journal(agent_id: int, bank: str, items: list[dict]) -> list[int]:
    """Every item into net_memory before Hindsight sees it; a resent item (the same text in the bank) is one row."""
    ids = []
    for item in items:
        text = _texts(item.get("content")).strip()[:TEXT_MAX]
        if not text:
            continue
        digest = hashlib.sha256(text.encode()).hexdigest()
        with SessionLocal() as s:
            row = s.query(NetMemory).filter(NetMemory.bank == bank, NetMemory.digest == digest).first()
            if row is None:
                row = NetMemory(agent_id=agent_id, bank=bank, text=text, digest=digest,
                                document_id=str(item.get("document_id") or "")[:200],
                                context=str(item.get("context") or "")[:300])
                s.add(row)
                try:
                    s.commit()
                except IntegrityError:  # the same item from two requests at once
                    s.rollback()
                    row = s.query(NetMemory).filter(NetMemory.bank == bank, NetMemory.digest == digest).one()
            ids.append(row.id)
    return ids


def delivered(ids: list[int]) -> None:
    if not ids:
        return
    with SessionLocal() as s:
        for row in s.query(NetMemory).filter(NetMemory.id.in_(ids), NetMemory.delivered.is_(False)):
            row.delivered, row.delivered_at = True, dt.datetime.now(dt.timezone.utc)
        s.commit()


WORD_RE = re.compile(r"\w{3,}", re.UNICODE)


def recall_from_journal(bank: str, query: str, limit: int = FALLBACK_LIMIT) -> dict:
    """The answer of a recall while Hindsight is away, in its shape: the entries of the bank with the most words of
    the query (a word matches by its first letters, so «шкафа» finds «шкаф»), newest first among equals."""
    words = {w.lower()[:6] for w in WORD_RE.findall(query or "")}
    with SessionLocal() as s:
        rows = s.query(NetMemory).filter(NetMemory.bank == bank).order_by(NetMemory.at.desc()).limit(2000).all()
    scored = []
    for row in rows:
        text = row.text.lower()
        score = sum(1 for w in words if w in text)
        if score:
            scored.append((score, row))
    scored.sort(key=lambda pair: pair[0], reverse=True)  # stable: newest first among equal scores
    results = [{"id": f"journal-{row.id}", "text": row.text, "type": "experience", "context": row.context or None,
                "document_id": row.document_id or None,
                "mentioned_at": row.at.isoformat() if row.at else None} for _, row in scored[:limit]]
    return {"results": results, "trace": None, "entities": None, "chunks": None, "source_facts": None}


# ----------------------------------------------------------------------------- Hindsight
def _send(method: str, target: str, query: bytes, body: bytes, content_type: str) -> httpx.Response:
    headers = {"Authorization": f"Bearer {key()}"}
    if content_type:
        headers["Content-Type"] = content_type
    full = f"{target}?{query.decode()}" if query else target
    return httpx.request(method, full, content=body or None, headers=headers, timeout=TIMEOUT)


def _mark(ok: bool, why: str = "") -> None:
    with _lock:
        _state.update(ok=ok, at=time.monotonic(), why=why[:200])


def status(probe: bool = True) -> dict:
    """{"configured", "ok", "why"}: Hindsight asked at most once a minute."""
    if not configured():
        return {"configured": False, "ok": False, "why": "не задан адрес памяти"}
    with _lock:
        fresh = _state["ok"] is not None and time.monotonic() - _state["at"] < HEALTH_EVERY
        known = dict(_state)
    if fresh or not probe:
        if known["ok"] is None:
            return {"configured": True, "ok": None, "why": "ещё не проверялась"}
        return {"configured": True, "ok": bool(known["ok"]), "why": known["why"]}
    try:
        r = httpx.get(f"{url()}/health", timeout=httpx.Timeout(10.0, connect=5.0))
        _mark(r.status_code == 200, "" if r.status_code == 200 else f"HTTP {r.status_code}")
    except httpx.HTTPError as exc:
        _mark(False, f"{type(exc).__name__}: {exc}")
    return status(probe=False)


_watch_stop = threading.Event()


def start_watch() -> None:
    """Asks Hindsight once a minute, so /health and the panel show a fact, not the last agent's request."""
    _watch_stop.clear()

    def loop():
        while not _watch_stop.is_set():
            try:
                if configured():
                    status(probe=True)
            except Exception:  # noqa: BLE001 — the watch must outlive any single failure
                log.exception("memory watch")
            _watch_stop.wait(HEALTH_EVERY)

    threading.Thread(target=loop, name="memory-watch", daemon=True).start()


def stop_watch() -> None:
    _watch_stop.set()


def forward(agent_id: int, method: str, path: str, query: bytes, body: bytes, content_type: str, parsed) -> tuple:
    """(status, headers, bytes) for the agent. MemoryRefused for a request SYSAI refuses."""
    bank = bank_of(path)
    if not configured():
        raise MemoryRefused(503, "Память не подключена: в SYSAI не задан адрес Hindsight")
    ids = journal(agent_id, bank, _items(path, method, parsed)) if bank else []
    try:
        r = _send(method, f"{url()}/{path.strip('/')}", query, body, content_type)
    except httpx.HTTPError as exc:
        _mark(False, f"{type(exc).__name__}: {exc}")
        return _away(bank, path, method, parsed, f"{type(exc).__name__}")
    if r.status_code >= 500:
        _mark(False, f"HTTP {r.status_code}")
        return _away(bank, path, method, parsed, f"HTTP {r.status_code}")
    _mark(True)
    if 200 <= r.status_code < 300:
        delivered(ids)
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type",)}
    return r.status_code, keep, r.content


def _away(bank: str, path: str, method: str, parsed, why: str) -> tuple:
    """Hindsight did not answer: a recall comes from the journal, anything else is 503 (the plugin sends it again)."""
    if bank and method == "POST" and path.strip("/").endswith("/memories/recall"):
        query = parsed.get("query") if isinstance(parsed, dict) else ""
        data = recall_from_journal(bank, str(query or ""))
        return 200, {"content-type": "application/json", "x-sysai-memory": "journal"}, json.dumps(data).encode()
    body = {"detail": f"Память временно недоступна ({why}): запись сохранена в журнале SYSAI, повторите позже"}
    return 503, {"content-type": "application/json", "retry-after": "30"}, json.dumps(body, ensure_ascii=False).encode()


def remember(agent_id, bank: str, text: str, context: str = "") -> list[int]:
    """A «remember» SYSAI itself makes for the agents (the team's notes and the results of missions): into the journal
    now, to Hindsight in the background when it is configured — the caller never waits for it."""
    ids = journal(agent_id, bank, [{"content": text, "context": context}])
    if not ids or not configured() or not BANK_RE.fullmatch(bank):
        return ids

    def send():
        body = json.dumps({"items": [{"content": text, "context": context}]}).encode()
        try:
            r = _send("POST", f"{url()}/v1/default/banks/{bank}/memories", b"", body, "application/json")
            if 200 <= r.status_code < 300:
                delivered(ids)
        except httpx.HTTPError as exc:
            log.info("memory: remember for %s not delivered (%s) — it stays in the journal", bank, exc)

    threading.Thread(target=send, name="memory-remember", daemon=True).start()
    return ids
