"""OpenRouter client (OpenAI-compatible chat completions)."""
import base64
import contextlib
import datetime as dt
import json
import logging
import re
import threading
import time

import httpx
from sqlalchemy import func

from . import config, db, settings_store

log = logging.getLogger("sysai.llm")


_SECRET = re.compile(r"(sk-or-[A-Za-z0-9_-]{6})[A-Za-z0-9_-]+|(Bearer\s+)[^\s'\"]+")


def redact(text) -> str:
    """Keys never travel in error texts (they end up in the database, the panel and messages to people)."""
    return _SECRET.sub(lambda m: (m.group(1) + "…") if m.group(1) else (m.group(2) + "…"), str(text))


class LLMError(RuntimeError):
    pass

    def __init__(self, *args):
        super().__init__(*(redact(a) if isinstance(a, str) else a for a in args))


class BudgetError(LLMError):
    """The daily limit is spent: nothing is wrong with the request, it only has to wait for the next day or a
    bigger limit."""


class IncompleteResponse(LLMError):
    pass


class ToolsUnsupported(LLMError):
    """The model (or every provider of it on OpenRouter) does not take function calls: answer in JSON instead."""


_METER = threading.local()


@contextlib.contextmanager
def meter():
    """Counts the requests, tokens and money of the chat calls made in this thread (the checking dialogs measure a
    model this way). Meters nest: an outer one sees the calls of the inner ones too."""
    box = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost": 0.0}
    stack = getattr(_METER, "stack", None)
    if stack is None:
        stack = _METER.stack = []
    stack.append(box)
    try:
        yield box
    finally:
        stack.remove(box)


def _count(usage) -> None:
    for box in getattr(_METER, "stack", None) or ():
        box["calls"] += 1
        if not isinstance(usage, dict):
            continue
        for key in ("prompt_tokens", "completion_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                box[key] += value
        cost = usage.get("cost")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
            box["cost"] += float(cost)


def _today() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


def spent_today(own: bool = False) -> float:
    """Money spent on OpenRouter today (UTC), from the costs the service itself recorded. `own` — without what the
    agents on the computers spent through the gateway (app/net): the AI employee, the meetings, the checks."""
    with db.SessionLocal() as s:
        total = s.query(func.coalesce(func.sum(db.LlmSpend.cost), 0.0)).filter(db.LlmSpend.day == _today()).scalar()
    total = float(total or 0.0)
    return max(0.0, total - spent_by_agents_today()) if own else total


def spent_by_agents_today() -> float:
    """What the agents on the computers spent today (UTC): the gateway writes every request of theirs both here
    (net_spend) and into the company's spend."""
    from .net.models import NetSpend
    with db.SessionLocal() as s:
        total = s.query(func.coalesce(func.sum(NetSpend.cost), 0.0)).filter(NetSpend.day == _today()).scalar()
    return float(total or 0.0)


def budget_usd() -> float:
    """Daily limit in dollars; 0 means no limit."""
    try:
        return max(0.0, float(settings_store.get("daily_budget_usd") or 0))
    except (TypeError, ValueError):
        return 0.0


def check_budget(everything: bool = False) -> None:
    """The daily limit. The company's own work (the AI employee, the meetings) is measured by its own spend: an agent
    on a computer that worked all day must not leave the AI employee silent. The agents (`everything` — the gateway
    asks so) stop when the whole spend of the day, theirs included, reaches the limit."""
    limit = budget_usd()
    if limit <= 0:
        return
    spent = spent_today(own=not everything)
    if spent >= limit:
        raise BudgetError(f"Дневной лимит расходов на ИИ исчерпан: ${spent:.2f} из ${limit:.2f}. "
                       "Новые запросы пойдут завтра (по UTC) или после увеличения лимита на странице «Расходы»")


def record_cost(model: str, usage) -> None:
    cost = usage.get("cost") if isinstance(usage, dict) else None
    if not isinstance(cost, (int, float)) or isinstance(cost, bool) or not cost > 0:
        return
    try:
        with db.SessionLocal() as s:
            s.add(db.LlmSpend(day=_today(), model=str(model)[:120], cost=float(cost)))
            s.commit()
    except Exception:  # noqa: BLE001  the answer is still good when the bookkeeping fails
        log.exception("could not record the cost of %s", model)


def _tool_calls(message: dict) -> list:
    calls = []
    for call in message.get("tool_calls") or []:
        function = (call or {}).get("function") if isinstance(call, dict) else None
        if not isinstance(function, dict) or not function.get("name"):
            continue
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments if arguments is not None else {}, ensure_ascii=False)
        calls.append({"id": str(call.get("id") or f"call_{len(calls) + 1}"), "name": str(function["name"]),
                      "arguments": arguments})
    return calls


def chat(model: str, messages: list, json_mode: bool = False, temperature: float = 0.1,
         max_tokens: int | None = None, timeout: float = 600, tools: list | None = None, tool_choice=None):
    """The text of the model's answer. With ``tools`` (function calling) the answer is a dict instead:
    {"content": text or "", "tool_calls": [{"id", "name", "arguments" (a JSON string)}]}."""
    key = config.openrouter_key()
    if not key:
        raise LLMError("Ключ OpenRouter не задан (Настройки → Подключения)")
    check_budget()
    body = {"model": model, "messages": messages, "temperature": temperature, "usage": {"include": True}}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if max_tokens:
        body["max_tokens"] = max_tokens
    if tools:
        body["tools"] = tools
        if tool_choice:
            body["tool_choice"] = tool_choice
    headers = {"Authorization": f"Bearer {key}", "X-Title": "SYSAI",
               "HTTP-Referer": config.PUBLIC_URL or "https://github.com/VadimChudin/SYSAI"}
    from . import ai_runtime
    last = None
    for attempt in range(1 if ai_runtime.active() else 3):
        try:
            r = httpx.post(f"{config.OPENROUTER_BASE_URL}/chat/completions", json=body, headers=headers,
                           timeout=ai_runtime.bounded_timeout(timeout))
            if r.status_code in (408, 429, 500, 502, 503, 504):
                last = f"HTTP {r.status_code}: {r.text[:300]}"
                if not ai_runtime.active():
                    time.sleep(5 * (attempt + 1))
                continue
            if r.status_code != 200:
                if tools and r.status_code in (400, 404) and "tool" in str(r.text).lower():
                    raise ToolsUnsupported(f"Модель {model} не принимает вызов функций: HTTP {r.status_code}: "
                                           f"{r.text[:300]}")
                raise LLMError(f"OpenRouter HTTP {r.status_code}: {r.text[:500]}")
            data = r.json()
            if "error" in data:
                raise LLMError(f"OpenRouter: {data['error']}")
            record_cost(model, data.get("usage"))
            _count(data.get("usage"))
            try:
                choice = data["choices"][0]
                reason = choice.get("finish_reason")
                message = choice["message"]
                content = message.get("content")
            except (KeyError, IndexError, TypeError, AttributeError):
                raise LLMError("OpenRouter вернул ответ без результата модели") from None
            if reason == "length":
                raise IncompleteResponse("Ответ модели обрезан по лимиту — требуется меньший фрагмент")
            if tools:
                calls = _tool_calls(message)
                if not calls and reason != "stop":
                    raise LLMError(f"Модель не завершила ответ: {reason}")
                return {"content": content if isinstance(content, str) else "", "tool_calls": calls}
            if reason != "stop":
                raise LLMError(f"Модель не завершила ответ: {reason}")
            if not isinstance(content, str) or not content.strip():
                raise LLMError("Модель вернула пустой ответ")
            return content
        except httpx.HTTPError as e:
            last = str(e)
            if not ai_runtime.active():
                time.sleep(5 * (attempt + 1))
    raise LLMError(f"OpenRouter недоступен: {last}")


def embed(texts: list, model: str, timeout: float = 60) -> list:
    """Embeddings for memory search (one vector per text). Counted in the daily budget like any other call."""
    key = config.openrouter_key()
    if not key:
        raise LLMError("Ключ OpenRouter не задан")
    check_budget()
    headers = {"Authorization": f"Bearer {key}", "X-Title": "SYSAI"}
    try:
        r = httpx.post(f"{config.OPENROUTER_BASE_URL}/embeddings", json={"model": model, "input": list(texts)},
                       headers=headers, timeout=timeout)
    except httpx.HTTPError as exc:
        raise LLMError(f"OpenRouter недоступен: {exc}") from None
    if r.status_code != 200:
        raise LLMError(f"OpenRouter embeddings HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    record_cost(model, data.get("usage"))
    try:
        rows = sorted(data["data"], key=lambda x: x.get("index", 0))
        vectors = [[float(v) for v in row["embedding"]] for row in rows]
    except (KeyError, TypeError, ValueError):
        raise LLMError("OpenRouter вернул эмбеддинги в неверной форме") from None
    if len(vectors) != len(texts):
        raise LLMError("OpenRouter вернул не все эмбеддинги")
    return vectors


# STT models that answer only with plain ``json``: OpenRouter rejects ``verbose_json`` for them with HTTP 400
# (OpenRouter speech-to-text guide; OpenAI accepts only json/text for its gpt-4o transcribe models).
PLAIN_JSON_STT_MODELS = frozenset({"openai/gpt-4o-transcribe", "openai/gpt-4o-mini-transcribe",
                                   "microsoft/mai-transcribe-1.5"})
_STT_FORMAT: dict = {}  # model -> the first response format variant its provider accepted (this process)
_STT_UNSUPPORTED: dict = {}  # model -> optional fields its provider rejected («keyterms», «diarize») in this process
STT_MAX_KEYTERMS = 100


def _rejected(features: dict, text: str) -> list:
    """The optional fields an HTTP 400 is about: the one it names, all of them when it names no field at all."""
    text = str(text or "").lower()
    named = [name for name in features if (name == "keyterms" and "keyterm" in text)
             or (name == "diarize" and "diariz" in text)]
    if named:
        return named
    if any(word in text for word in ("response_format", "verbose", "timestamp", "granularit")):
        return []  # the format is the problem: a simpler one is tried next
    return list(features)


def transcribe_audio(audio_bytes: bytes, model: str, audio_format: str = "mp3", language: str = "ru",
                    timeout: float = 60, prompt: str = "", keyterms: list | None = None,
                    diarize: bool = False) -> dict:
    """Call OpenRouter's dedicated speech-to-text endpoint and preserve provider timestamps when available.

    ``keyterms`` (names and terms to hear right) and ``diarize`` (a speaker on every word) are optional: a provider
    that cannot take one answers HTTP 400, and the request goes again without it (remembered for the model)."""
    key = config.openrouter_key()
    if not key:
        raise LLMError("Ключ OpenRouter не задан")
    if not isinstance(audio_bytes, bytes) or not audio_bytes:
        raise LLMError("Аудиофрагмент пуст")
    audio_format = str(audio_format or "").lower().lstrip(".")
    if audio_format not in {"wav", "mp3", "flac", "m4a", "ogg", "webm", "aac"}:
        raise LLMError(f"Неподдерживаемый формат аудио: {audio_format}")
    check_budget()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "X-Title": "SYSAI",
               "HTTP-Referer": config.PUBLIC_URL or "https://github.com/VadimChudin/SYSAI"}
    base = {"model": model, "input_audio": {"data": base64.b64encode(audio_bytes).decode("ascii"),
                                             "format": audio_format}, "language": language}
    if prompt:  # names and terms the model should spell right (OpenAI-style STT "prompt")
        base["prompt"] = prompt[:900]
    features = {}
    terms = [str(term).strip()[:100] for term in (keyterms or []) if str(term or "").strip()][:STT_MAX_KEYTERMS]
    if terms:
        features["keyterms"] = terms
    if diarize:
        features["diarize"] = True
    unsupported = _STT_UNSUPPORTED.setdefault(model, set())
    variants = [
        # word times let the transcript be cut where the voice changes, not where the provider ends its phrase
        {**base, "response_format": "verbose_json", "timestamp_granularities": ["word", "segment"]},
        {**base, "response_format": "verbose_json", "timestamp_granularities": ["segment"]},
        {**base, "response_format": "verbose_json"},
        {**base, "response_format": "json"},
    ]
    if str(model or "").split(":")[0] in PLAIN_JSON_STT_MODELS:
        variants = variants[-1:]  # verbose_json is always rejected: skip two failing requests per chunk
    first = min(_STT_FORMAT.get(model, 0), len(variants) - 1)  # a format the provider rejected is not asked again
    last_error = "неизвестная ошибка"
    for index, variant in enumerate(variants):
        if index < first:
            continue
        # speakers come only with verbose_json: a plain «json» request with «diarize» is rejected
        wanted = {name: value for name, value in features.items() if name not in unsupported
                  and (name != "diarize" or variant["response_format"] == "verbose_json")}
        retryable_error = None
        attempt = 0
        while attempt < 2:
            body = {**variant, **wanted}
            try:
                response = httpx.post(f"{config.OPENROUTER_BASE_URL}/audio/transcriptions", json=body,
                                      headers=headers, timeout=timeout)
                if response.status_code == 400 and wanted:
                    dropped = _rejected(wanted, response.text)
                    if dropped:
                        for name in dropped:
                            wanted.pop(name, None)
                            unsupported.add(name)
                        log.info("STT %s does not take %s; asking without", model, ", ".join(dropped))
                        last_error = f"HTTP 400: {response.text[:300]}"
                        continue  # the same format without the optional fields
                if response.status_code == 400 and index < len(variants) - 1:
                    last_error = f"HTTP 400: {response.text[:300]}"
                    break  # try a less provider-specific response format
                if response.status_code in (408, 429, 500, 502, 503, 504):
                    retryable_error = f"HTTP {response.status_code}: {response.text[:300]}"
                    if attempt == 0:
                        attempt += 1
                        time.sleep(2)
                        continue
                    raise LLMError(f"OpenRouter STT недоступен: {retryable_error}")
                if response.status_code != 200:
                    raise LLMError(f"OpenRouter STT HTTP {response.status_code}: {response.text[:500]}")
                try:
                    data = response.json()
                except ValueError:
                    raise LLMError("OpenRouter STT вернул некорректный JSON") from None
                if not isinstance(data, dict) or data.get("error"):
                    raise LLMError(f"OpenRouter STT: {str(data.get('error') if isinstance(data, dict) else data)[:400]}")
                if not isinstance(data.get("text"), str):
                    raise LLMError("OpenRouter STT вернул ответ без текста")
                record_cost(model, data.get("usage"))
                if index:
                    _STT_FORMAT[model] = index
                return data
            except httpx.TimeoutException as exc:
                last_error = str(exc) or "timeout"
                if attempt == 0:
                    attempt += 1
                    continue
                raise IncompleteResponse("STT не успел обработать фрагмент; нужно разделить аудио на меньшие части") from exc
            except httpx.HTTPError as exc:
                last_error = str(exc)
                if attempt == 0:
                    attempt += 1
                    continue
                raise LLMError(f"OpenRouter STT недоступен: {last_error}") from exc
        else:
            if retryable_error:
                raise LLMError(f"OpenRouter STT недоступен: {retryable_error}")
    raise LLMError(f"OpenRouter STT не принял формат ответа: {last_error}")


def parse_json(text: str):
    """Tolerant JSON extraction: strips ```json fences and leading/trailing prose."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    for open_c, close_c in (("{", "}"), ("[", "]")):
        a, b = t.find(open_c), t.rfind(close_c)
        if a != -1 and b > a:
            try:
                return json.loads(t[a:b + 1])
            except json.JSONDecodeError:
                continue
    raise LLMError("Модель вернула не JSON: " + text[:300])


def check_key() -> str:
    """Validates the OpenRouter key; returns a short human description."""
    key = config.openrouter_key()
    if not key:
        raise LLMError("Ключ не задан")
    r = httpx.get(f"{config.OPENROUTER_BASE_URL}/key", headers={"Authorization": f"Bearer {key}"}, timeout=20)
    if r.status_code != 200:
        raise LLMError(f"OpenRouter отклонил ключ (HTTP {r.status_code})")
    d = r.json().get("data", {})
    usage, limit = d.get("usage"), d.get("limit")
    return "ключ принят" + (f", израсходовано ${usage:.2f}" if isinstance(usage, (int, float)) else "") + \
        (f" из ${limit:.2f}" if isinstance(limit, (int, float)) else "")
