"""Pictures of people: the employees' avatars and the AI employee's own picture, kept in the S3 storage.

An avatar is uploaded on the employee card (or taken from the AI employee's Telegram account), checked to be a real
JPEG, PNG or WebP picture of a sane size, and put to the storage under avatars/. The panel never links the bucket: it
asks /avatars/... and is redirected to a short-lived signed link. Without the storage nothing is uploaded and the panel
shows initials.
"""
import hashlib

from . import settings_store, storage

MAX_BYTES = 5 * 1024 * 1024
KINDS = {"jpeg": ("image/jpeg", "jpg"), "png": ("image/png", "png"), "webp": ("image/webp", "webp")}


class AvatarError(ValueError):
    """The picture cannot be kept (Russian text for the person)."""


def kind_of(data: bytes) -> str:
    """jpeg | png | webp by the file's own bytes (the name and the browser's type are not trusted); "" otherwise."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def whole(data: bytes, kind: str) -> bool:
    """Is the picture complete, not only its first bytes? (No image library on the server: the structure is checked —
    a JPEG has a frame and its end marker, a PNG its header and end chunk, a WebP the size its RIFF header says.)"""
    if kind == "jpeg":
        tail = data[-64:].rstrip(b"\0")
        return len(data) > 64 and tail.endswith(b"\xff\xd9") and any(
            b"\xff" + bytes([m]) in data for m in (0xC0, 0xC1, 0xC2))
    if kind == "png":
        return len(data) > 45 and data[12:16] == b"IHDR" and b"IEND" in data[-12:]
    if kind == "webp":
        size = int.from_bytes(data[4:8], "little")
        return len(data) > 20 and size + 8 in (len(data), len(data) - 1) and data[12:15] == b"VP8"
    return False


def check(data: bytes) -> str:
    if not data:
        raise AvatarError("Файл пустой")
    if len(data) > MAX_BYTES:
        raise AvatarError("Фото больше 5 МБ: уменьшите его")
    kind = kind_of(data)
    if not kind:
        raise AvatarError("Нужна картинка JPEG, PNG или WebP")
    if not whole(data, kind):
        raise AvatarError("Картинка повреждена или загрузилась не до конца")
    return kind


def key_for(owner: str, data: bytes, kind: str) -> str:
    digest = hashlib.sha256(data).hexdigest()[:16]
    return f"avatars/{owner}-{digest}.{KINDS[kind][1]}"


def put(owner: str, data: bytes) -> str:
    """Keeps the picture and returns its storage key."""
    kind = check(data)
    if not storage.configured():
        raise AvatarError("Хранилище S3 не настроено: фото негде хранить")
    key = key_for(owner, data, kind)
    storage.put_bytes(key, data, KINDS[kind][0])
    return key


def drop(key: str) -> None:
    if key and storage.configured():
        try:
            storage.delete(key)
        except storage.StorageError:
            pass


def url(key: str, expires: int = 3600) -> str:
    return storage.download_url(key, expires=expires) if key and storage.configured() else ""


def photo_version(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def employee_url(employee) -> str:
    """Stable until the photo changes. Never put storage keys or signed links in page data."""
    if not employee or not employee.photo_key:
        return ""
    return f"/avatars/employee/{employee.id}?v={photo_version(employee.photo_key)}"


def ai_key() -> str:
    return str(settings_store.get("ai_photo_key") or "")


def set_ai_photo(data: bytes) -> str:
    old = ai_key()
    key = put("ai-employee", data)
    settings_store.set_many({"ai_photo_key": key})
    if old and old != key:
        drop(old)
    return key


def ai_photo_from_telegram() -> str:
    """Takes the picture of the AI employee's Telegram account; "" when there is none."""
    from . import userbot
    data = userbot.own_photo()
    return set_ai_photo(data) if data else ""


def initials(name: str) -> str:
    parts = [p for p in str(name or "").replace("«", "").split() if p[:1].isalpha()]
    return "".join(p[0] for p in parts[:2]).upper() or "?"
