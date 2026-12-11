"""Local photo OCR. Output is evidence for review, never an approved invoice."""
from __future__ import annotations

import csv
import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 24_000_000


def recognize(data: bytes, mime: str, filename: str = "photo.jpg") -> dict:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Фото пустое или превышает 20 МБ")
    if not mime.startswith("image/"):
        raise ValueError("Локальный OCR пока принимает только изображения")
    if not shutil.which("tesseract"):
        raise RuntimeError("Установите Tesseract OCR с языками rus и eng")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            if opened.width * opened.height > MAX_PIXELS:
                raise ValueError("Изображение превышает 24 мегапикселя")
            image = ImageOps.exif_transpose(opened).convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError("Не удалось прочитать изображение") from exc
    image.thumbnail((3000, 3000))
    best = None
    with tempfile.TemporaryDirectory(prefix="sysai-invoice-ocr-") as folder:
        path = Path(folder) / "photo.png"
        for angle in (0, 90, 180, 270):
            ImageOps.autocontrast(ImageOps.grayscale(image.rotate(angle, expand=True))).save(path)
            result = subprocess.run(
                ["tesseract", str(path), "stdout", "-l", "rus+eng", "--psm", "3", "tsv"],
                capture_output=True, text=True, timeout=60, check=False,
            )
            if result.returncode:
                raise RuntimeError("Локальный OCR не завершился. Проверьте установку языков rus и eng")
            words = []
            lines = {}
            for row in csv.DictReader(io.StringIO(result.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
                text = (row.get("text") or "").strip()
                if not text:
                    continue
                try:
                    confidence = float(row["conf"])
                except (ValueError, KeyError):
                    continue
                if confidence < 0:
                    continue
                words.append((text, confidence))
                key = tuple(row.get(k) for k in ("page_num", "block_num", "par_num", "line_num"))
                lines.setdefault(key, []).append(text)
            # This selects orientation, not probability that invoice fields are correct.
            score = sum(min(len(text), 24) * max(confidence - 45, 0) for text, confidence in words)
            candidate = {"text": "\n".join(" ".join(line) for line in lines.values()),
                         "rotation_degrees": angle, "low_confidence_words": sum(c < 60 for _, c in words),
                         "word_count": len(words)}
            if best is None or score > best[0]:
                best = (score, candidate)
    output = best[1]
    output.update(engine="tesseract-rus-eng", reviewed=False, warnings=[
        "OCR может перепутать строки и цифры. Сверьте с оригиналом перед экспортом.",
        "Перекрытые или обрезанные области нельзя восстановить надёжно.",
    ])
    if not output["text"]:
        output["warnings"].append("Текст не найден — нужен новый снимок или ручной ввод")
    elif output["low_confidence_words"] > output["word_count"] * 0.25:
        output["warnings"].append("Низкое качество распознавания: требуется повторное фото или другой OCR-движок")
    return output
