"""How Сияй talks in Telegram: whom she answers at any hour, and how a reply is cut into messages like a person's.

Settings `ai_talk` (the «Когда отвечает» and «Как пишет» blocks of her tab):
  anytime  — roles answered at once at any hour, night and days off included: director, reviewer, admin, full, observer;
  others   — everybody else: "night" (default) — answered at once except in the quiet hours of the night,
             "work" — only in working hours (not in the quiet hours, not on the days off);
  split    — a reply goes as a few short messages (by its paragraphs), a smile «)))» at the end as its own message.
"""
import contextlib
import re
import threading

from . import settings_store

ROLES = ("director", "reviewer", "admin", "full", "observer")
ROLE_RU = {"director": "Директор", "reviewer": "Проверяющие", "admin": "Админы", "full": "С полным доступом", "observer": "Наблюдатели"}
DEFAULTS = {"anytime": ["director", "reviewer", "admin"], "others": "night", "split": True}  # a person who writes is answered; only the night holds
MAX_PARTS = 4
SMILE = re.compile(r"\s*((?:\){2,}|\)|[😊🙂😉😄😁🤗❤️👍🙌😅🤝✨]+))\s*$")
LISTY = re.compile(r"^\s*(?:[-•*—]|\d+[.)])\s", re.M)


def current() -> dict:
    saved = settings_store.get("ai_talk") or {}
    if not isinstance(saved, dict):
        saved = {}
    roles = saved.get("anytime", DEFAULTS["anytime"])
    roles = [r for r in roles if r in ROLES] if isinstance(roles, list) else list(DEFAULTS["anytime"])
    others = saved.get("others") if saved.get("others") in ("work", "night") else DEFAULTS["others"]
    return {"anytime": roles, "others": others, "split": bool(saved.get("split", DEFAULTS["split"]))}


def clean(form) -> dict:
    """From the form of her tab (checkboxes talk_anytime_<role>, talk_others, talk_split)."""
    return {"anytime": [r for r in ROLES if form.get("talk_anytime_" + r)],
            "others": "night" if form.get("talk_others") == "night" else "work",
            "split": bool(form.get("talk_split"))}


def roles_of(result: dict) -> set:
    """The one audience of the person who wrote, from the row `agent._accept` saved. Its flags are cumulative (an admin
    is a director, a director a reviewer, a reviewer has full access), so the highest one decides: unticking
    «Директор» keeps the director waiting even while «Проверяющие» stays ticked."""
    r = result or {}
    for flag, role in (("admin", "admin"), ("director", "director"), ("reviewer", "reviewer")):
        if r.get(flag):
            return {role}
    if r.get("observer"):  # sees everything but is not disturbed: answered at any hour only when ticked
        return {"observer"}
    if r.get("full_access"):
        return {"full"}
    return set()


def anytime(result: dict) -> bool:
    """Is this person answered at once at any hour?"""
    return bool(roles_of(result) & set(current()["anytime"]))


def wait_until(result: dict, now_utc=None):
    """When the answer to this person may go (None — now)."""
    from . import userbot
    if anytime(result):
        return None
    return userbot.quiet_until(now_utc, answering=current()["others"] != "work")


# ----------------------------------------------------------------------------- «answer at any hour» for one chat
_scope = threading.local()


@contextlib.contextmanager
def anytime_for(chat: str, on: bool = True):
    """While answering this chat, its replies are not held by the quiet hours (userbot._guard_send asks)."""
    before = getattr(_scope, "chat", None)
    _scope.chat = str(chat) if on else None
    try:
        yield
    finally:
        _scope.chat = before


def is_anytime_chat(chat) -> bool:
    held = getattr(_scope, "chat", None)
    return bool(held) and str(chat) == held


# ----------------------------------------------------------------------------- a reply as a person writes it
def _style_parts(text: str, enabled: bool | None = None) -> list:
    """A reply cut into messages: paragraphs (at most MAX_PARTS, the rest go into the last one) and a trailing smile
    as its own message. A list or a long structured answer stays one message: it is read as a whole."""
    text = (text or "").strip()
    if not text:
        return []
    if enabled is None:
        enabled = current()["split"]
    if not enabled:
        return [text]
    if LISTY.search(text) or len(text) > 1500:
        return [text]
    parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(parts) > MAX_PARTS:
        parts = parts[:MAX_PARTS - 1] + ["\n\n".join(parts[MAX_PARTS - 1:])]
    last = parts[-1]
    m = SMILE.search(last)
    if m and len(last) > len(m.group(0)) + 8:
        body = last[:m.start()].rstrip()
        if body and body.count("(") <= body.count(")"):  # «(см. задачу 5)»: that bracket closes, it is no smile
            parts[-1] = body
            parts.append(m.group(1))
    return parts


def split_reply(text: str, enabled: bool | None = None) -> list:
    """Style choices never override Telegram's message-size limit (UTF-16 units)."""
    out = []
    for part in _style_parts(text, enabled):
        while len(part.encode("utf-16-le")) // 2 > 3800:
            # At most two UTF-16 units per code point, including emoji.
            cut = 1900
            boundary = max(part.rfind("\n", 0, cut), part.rfind(" ", 0, cut))
            if boundary >= 1000:
                cut = boundary + 1
            out.append(part[:cut])
            part = part[cut:]
        if part:
            out.append(part)
    return out
