"""Is the AI employee working right now, and on what: for her circle on the A2A map.

She is «working» while a message waits for her or was answered within the last ACTIVE_SECONDS; otherwise the circle
is hidden. Only what is safe for any viewer of the map is said: never who wrote or what about.
"""
import datetime as dt

from . import avatars, model_tiers, userbot
from .db import ConversationMessage, SessionLocal

ACTIVE_SECONDS = 120
WAITING = ("agent_pending",)


def _aware(moment):
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)


def view(stamp=None) -> dict:
    stamp = stamp or dt.datetime.now(dt.timezone.utc)
    if not userbot.ai_mode():
        return {"active": False}
    since = stamp - dt.timedelta(seconds=ACTIVE_SECONDS)
    with SessionLocal() as s:
        waiting = s.query(ConversationMessage).filter(ConversationMessage.status.in_(WAITING)).count()
        last = (s.query(ConversationMessage).filter(ConversationMessage.role == "assistant")
                .order_by(ConversationMessage.id.desc()).first())
        recent_user = (s.query(ConversationMessage)
                       .filter(ConversationMessage.role == "user",
                               ConversationMessage.status.in_(("agent_done",) + WAITING))
                       .order_by(ConversationMessage.id.desc()).first())
    answered = _aware(last.created_at) if last is not None else None
    active = bool(waiting) or bool(answered and answered >= since)
    if not active:
        return {"active": False}
    tier = ((recent_user.result or {}).get("tier") if recent_user is not None else "") or model_tiers.base()
    me = userbot.me()
    name = me.get("name") or me.get("first_name") or "ИИ-сотрудница"
    return {"active": True, "name": name, "initials": avatars.initials(name),
            "photo": "/avatars/ai" if avatars.ai_key() else "",
            "doing": (f"отвечает · в очереди {waiting}" if waiting > 1 else "отвечает") if waiting else "только что ответила",
            "tier": tier, "tier_ru": model_tiers.TIER_RU.get(tier, "")}
