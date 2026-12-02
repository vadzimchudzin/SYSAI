"""Four levels of models for the AI employee, and which one a message goes to.

- free: free models of OpenRouter (":free"); cheap to keep chatting, may be slow or busy;
- light: cheap but good (the default for ordinary messages);
- medium: Sonnet-level, for messages that need thinking;
- high: Opus-level, for the hardest ones.

The director picks the model of each level, the level of ordinary messages (base) and the highest level a message may
climb to (max). A message climbs one or two levels above the base when it needs thinking: a long text, files, a plan,
an analysis, a comparison, numbers, a "why". Short replies («ок», «спасибо», «привет») stay at the base. A message that
looks like a prompt injection never climbs: an attacker must not make the company pay for Opus.
"""
import re

from . import settings_store

TIERS = ("free", "light", "medium", "high")
TIER_RU = {"free": "Обычный", "light": "Лёгкий", "medium": "Средний", "high": "Высокий"}
TIER_HINT = {"free": "бесплатные модели OpenRouter", "light": "дёшево, но качественно",
             "medium": "уровня Sonnet", "high": "уровня Opus"}
BUILT_IN = {"free": "openrouter/free", "light": "google/gemini-2.5-flash",
            "medium": "anthropic/claude-sonnet-4.6", "high": "anthropic/claude-opus-4.8"}
MODEL_ID = re.compile(r"~?[A-Za-z0-9._:/-]{1,200}")

_THINK = re.compile(
    r"проанализ|анализ|почему|сравни|посчитай|рассчит|расчёт|расчет|спланир|план\b|планир|стратег|оцени|разбер|"
    r"объясни|придумай|предлож|составь|напиши (?:письмо|отч|доклад|документ|текст)|отч[её]т|сводк|протокол|"
    r"таблиц|график|прогноз|риск|бюджет|договор|смет|проект|техническ|ошибк|баг|не работает",
    re.I)
_HARD = re.compile(r"стратег|прогноз|бюджет|договор|смет|архитектур|подробн|детальн|глубок|по шагам|всесторонн", re.I)
_SMALL_TALK = re.compile(r"^\s*(ок|окей|ага|угу|да|нет|спасибо|спс|понял|поняла|хорошо|привет|здравствуй\w*|"
                         r"доброе утро|добрый (?:день|вечер)|пока|ясно|супер|отлично)[\s.!)(]*$", re.I)


def models() -> dict:
    saved = settings_store.get("ai_tiers") or {}
    if not isinstance(saved, dict):
        saved = {}
    out = {}
    for tier in TIERS:
        value = str(saved.get(tier) or "").strip()
        out[tier] = value if value and MODEL_ID.fullmatch(value) else BUILT_IN[tier]
    if not str(saved.get("light") or "").strip():  # the older single setting stays the light level
        out["light"] = str(settings_store.get("agent_model") or BUILT_IN["light"]).strip()
    return out


def set_light(model: str) -> None:
    """One model of ordinary messages: the «ИИ-сотрудник» field of the settings, the pick of the skill checks and the
    «Лёгкий» level of her tab are the same value, so whichever page sets it, the others show it."""
    model = str(model or "").strip()
    saved = settings_store.get("ai_tiers") or {}
    saved = dict(saved) if isinstance(saved, dict) else {}
    saved["light"] = model
    settings_store.set_many({"agent_model": model, "ai_tiers": saved})


def _tier(key: str, default: str) -> str:
    value = str(settings_store.get(key) or "").strip()
    return value if value in TIERS else default


def base() -> str:
    return _tier("ai_tier_base", "light")


def ceiling() -> str:
    top = _tier("ai_tier_max", "medium")
    return top if TIERS.index(top) >= TIERS.index(base()) else base()


def effort(text: str, *, files: int = 0) -> int:
    """How much thinking a message needs: 0 — none, 1 — some, 2 — a lot."""
    text = str(text or "")
    if _SMALL_TALK.match(text):
        return 0
    score = 0
    if len(text) > 400 or files:
        score += 1
    if _THINK.search(text):
        score += 1
    if _HARD.search(text) or len(text) > 1500 or text.count("?") >= 3:
        score += 1
    return min(2, score)


def pick(text: str, *, files: int = 0, suspicious: bool = False) -> tuple:
    """(tier, model) for one message."""
    low, top = TIERS.index(base()), TIERS.index(ceiling())
    level = low if suspicious else min(top, low + effort(text, files=files))
    tier = TIERS[level]
    return tier, models()[tier]


def fallback(tier: str) -> tuple | None:
    """The next level up when a model of this level failed (free models are often busy); None at the top."""
    i = TIERS.index(tier)
    if i + 1 >= len(TIERS):
        return None
    nxt = TIERS[i + 1]
    return nxt, models()[nxt]


def clean(form) -> dict:
    """Settings from the form: {"ai_tiers": {...}, "ai_tier_base": ..., "ai_tier_max": ...}; ValueError on a bad id."""
    tiers = {}
    for tier in TIERS:
        value = str(form.get("tier_" + tier) or "").strip()
        if value and not MODEL_ID.fullmatch(value):
            raise ValueError(f"Некорректный идентификатор модели уровня «{TIER_RU[tier]}»")
        if tier == "free" and value and value != "openrouter/free" and not value.endswith(":free"):
            raise ValueError("Для уровня «Обычный» нужна openrouter/free или модель с суффиксом :free")
        # «Лёгкий» is kept even when it equals the built-in model: otherwise the older agent_model would take over
        if value and (tier == "light" or value != BUILT_IN[tier]):
            tiers[tier] = value
    b = str(form.get("tier_base") or "light")
    m = str(form.get("tier_max") or "medium")
    if b not in TIERS or m not in TIERS:
        raise ValueError("Выберите уровень из списка")
    if TIERS.index(m) < TIERS.index(b):
        m = b
    out = {"ai_tiers": tiers, "ai_tier_base": b, "ai_tier_max": m}
    if tiers.get("light"):  # the same model as the «ИИ-сотрудник» field of the settings
        out["agent_model"] = tiers["light"]
    return out
