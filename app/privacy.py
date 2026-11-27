"""Other people's personal data reach only the director and the admins (the plan «Сияй: права и подтверждения»).

For everybody else the code hides phones, e-mails, Telegram contacts and document numbers in what the model is given
(the person's own card and their own conversation stay as they are), and the same patterns are taken out of the
answer unless they are the person's own (said by them or in their card). The model cannot give what it never saw, and
what slips through is not sent.
"""
import re

HIDDEN = "[личные данные скрыты]"
PATTERNS = (
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),                                            # e-mail
    re.compile(r"(?<![\w.])@[A-Za-z][A-Za-z0-9_]{4,31}\b"),                                 # Telegram @name
    re.compile(r"(?:\+\d{1,3}|(?<!\d)8)[\s\-(]*\d{2,4}[\s\-)]*\d{2,3}[\s\-]*\d{2}[\s\-]*\d{2}(?!\d)"),  # phone
    re.compile(r"(?<!\w)\d{7}[A-ZА-Я]\d{3}[A-ZА-Я]{2}\d(?!\w)"),                            # personal number (BY)
    re.compile(r"(?<!\w)[A-ZА-Я]{2}\s?\d{7}(?!\w)"),                                        # passport (BY)
    re.compile(r"(?<!\d)\d{2}\s\d{2}\s\d{6}(?!\d)"),                                        # passport (RU)
)
# What the person may see as it is: their own card and their own conversation.
OWN_KEYS = {"employee", "history", "conversation", "dialog_memory", "from_earlier", "recalled", "memory", "now"}
# The cards of clients and objects: their contacts are the company's working contacts, not a colleague's private data.
OPEN_KEYS = {"about_entities"}


def found(text: str) -> list:
    out = []
    for pattern in PATTERNS:
        out += [m.group(0) for m in pattern.finditer(str(text or ""))]
    return out


def scrub(text: str, keep=()) -> str:
    keep = {k.strip() for k in keep if k}
    out = str(text or "")
    for pattern in PATTERNS:
        out = pattern.sub(lambda m: m.group(0) if m.group(0).strip() in keep else HIDDEN, out)
    return out


def _walk(value, keep):
    if isinstance(value, str):
        return scrub(value, keep)
    if isinstance(value, list):
        return [_walk(x, keep) for x in value]
    if isinstance(value, dict):
        return {k: _walk(v, keep) for k, v in value.items()}
    return value


def scrub_context(ctx: dict) -> dict:
    """The data for the model of a person who may not see other people's personal data: hidden everywhere but in
    their own card and conversation (in place; returned for convenience)."""
    own = set(found(str({k: ctx.get(k) for k in OWN_KEYS | OPEN_KEYS if k in ctx})))
    for key in list(ctx):
        if key not in OWN_KEYS | OPEN_KEYS:
            ctx[key] = _walk(ctx[key], own)
    return ctx


def open_values(ctx: dict) -> list:
    """What the answer may repeat although it is not the person's own: the contacts of the client and object cards."""
    return found(str({k: ctx.get(k) for k in OPEN_KEYS if k in ctx}))


def scrub_reply(reply: str, own_text: str) -> tuple:
    """(the reply without other people's personal data, what was taken out)."""
    own = set(found(own_text))
    taken = [x for x in found(reply) if x.strip() not in own]
    return (scrub(reply, own), taken) if taken else (reply, [])
