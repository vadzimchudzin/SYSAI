#!/usr/bin/env python3
"""Локальный эмулятор HTTP-сервиса 1С /hs/sysai для проверки коннектора SYSAI.

Не заменяет настоящую 1С: притворяется её HTTP-сервисом по контракту из
integrations/1c/README.md — принимает накладные и отдаёт каталог страницами.

Запуск из корня репозитория (на том же компьютере, где открыта рабочая
область снабжения):

    python scripts/mock_1c.py
    python scripts/mock_1c.py --catalog "/путь/База данных 1С.xlsx"
    python scripts/mock_1c.py --token мой-токен --port 8090 --page-size 500

В настройках SYSAI («1С»): адрес http://127.0.0.1:8090, токен как в --token.
"""
from __future__ import annotations

import argparse
from datetime import date
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent

SERVICE = "/hs/sysai"
MAX_PACKAGE_BYTES = 4 * 1024 * 1024
EXCHANGE_FORMAT = "sysai.invoice.exchange"
EXCHANGE_VERSION = 1
EXCHANGE_ID = re.compile(r"[0-9a-f]{64}")
DOCUMENT_ID = re.compile(r"[0-9a-f]{32}")

DEMO_ITEMS = [
    {"code": "000001", "name": "Уголок ПП 20х2,0", "unit": "шт", "gross_mass": "0.14"},
    {"code": "000002", "name": "Уголок ПП 25х2,5", "unit": "шт", "gross_mass": "0.22"},
    {"code": "000003", "name": "Тройник ПП 20", "unit": "шт", "gross_mass": "0.09"},
    {"code": "000004", "name": "Тройник ПП 25", "unit": "шт", "gross_mass": "0.13"},
    {"code": "000005", "name": "Муфта ПП 20", "unit": "шт", "gross_mass": "0.05"},
    {"code": "000006", "name": "Муфта ПП 25", "unit": "шт", "gross_mass": "0.08"},
    {"code": "000007", "name": "Кран шаровой ПП 20 мм", "unit": "шт", "gross_mass": "0.11"},
    {"code": "000008", "name": "Кран шаровой ПП 25 мм", "unit": "шт", "gross_mass": "0.18"},
    {"code": "000009", "name": "Труба ПП 20х1,9 мм", "unit": "м", "gross_mass": "0.36"},
    {"code": "000010", "name": "Труба ПП 25х2,3 мм", "unit": "м", "gross_mass": "0.52"},
    {"code": "000011", "name": "Фланец стальной Ду 50", "unit": "шт", "gross_mass": "1.70"},
    {"code": "000012", "name": "Прокладка паронитовая Ду 50", "unit": "шт", "gross_mass": "0.05"},
    {"code": "000013", "name": "Болт М12х60 оцинкованный", "unit": "шт", "gross_mass": "0.07"},
    {"code": "000014", "name": "Гайка М12 оцинкованная", "unit": "шт", "gross_mass": "0.03"},
    {"code": "000015", "name": "Шайба М12 оцинкованная", "unit": "шт", "gross_mass": "0.01"},
]


def load_items(path: str | None) -> list[dict]:
    if not path:
        return [dict(item, article="", full_name="", item_class="", purchase_location="", net_mass="") for item in DEMO_ITEMS]
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from app import invoice_catalog

    catalog = invoice_catalog.load_catalog(path)
    items = []
    for record in catalog.records:
        items.append({
            "code": record.code,
            "article": record.article,
            "name": record.name,
            "full_name": record.full_name,
            "unit": record.unit,
            "item_class": record.item_class,
            "purchase_location": record.purchase_location,
            "gross_mass": record.gross_mass,
            "net_mass": record.net_mass,
        })
    return items


def valid_package(data) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("format") != EXCHANGE_FORMAT or data.get("version") != EXCHANGE_VERSION:
        return False
    exchange_id = data.get("exchange_id")
    document_id = data.get("source_document_id")
    revision = data.get("revision")
    draft = data.get("draft")
    if not isinstance(exchange_id, str) or not EXCHANGE_ID.fullmatch(exchange_id):
        return False
    if not isinstance(document_id, str) or not DOCUMENT_ID.fullmatch(document_id):
        return False
    if type(revision) is not int or revision < 1:
        return False
    if not isinstance(draft, dict) or not isinstance(draft.get("items"), list):
        return False
    return True


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Mock1C/1.0"

        def log_message(self, fmt, *args):
            sys.stdout.write("  " + (fmt % args) + "\n")
            sys.stdout.flush()

        def send_json(self, status: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authorized(self) -> bool:
            header = self.headers.get("Authorization") or ""
            if not header.startswith("Bearer "):
                return False
            return header[7:].strip() == state["token"]

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == SERVICE + "/ping":
                self.send_json(200, {"status": "ok", "service": "mock-1c"})
                return
            if parsed.path != SERVICE + "/catalog":
                self.send_json(404, {"status": "error", "message": "Неизвестный путь"})
                return
            if not self.authorized():
                self.send_json(401, {"status": "error", "message": "Неверный токен коннектора"})
                return
            raw_cursor = (parse_qs(parsed.query).get("cursor") or [""])[0].strip()
            if raw_cursor:
                if not raw_cursor.isdigit():
                    self.send_json(400, {"status": "error", "message": "Некорректный курсор"})
                    return
                offset = int(raw_cursor)
            else:
                offset = 0
            items = state["items"]
            if offset < 0 or offset > len(items):
                self.send_json(400, {"status": "error", "message": "Курсор за пределами каталога"})
                return
            end = offset + state["page_size"]
            page = items[offset:end]
            following = str(end) if end < len(items) else None
            print(f"[{time.strftime('%H:%M:%S')}] КАТАЛОГ: страница {offset}..{end} из {len(items)}")
            self.send_json(200, {"status": "ok", "items": page, "next_cursor": following})

        def do_POST(self):
            if urlparse(self.path).path != SERVICE + "/invoice":
                self.send_json(404, {"status": "error", "message": "Неизвестный путь"})
                return
            if not self.authorized():
                self.send_json(401, {"status": "error", "message": "Неверный токен коннектора"})
                return
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type != "application/json":
                self.send_json(415, {"status": "error", "message": "Ожидается application/json"})
                return
            declared = self.headers.get("Content-Length")
            try:
                length = int(declared) if declared else 0
            except ValueError:
                length = 0
            if length > MAX_PACKAGE_BYTES:
                self.send_json(413, {"status": "error", "message": "Пакет больше 4 МБ"})
                return
            body = self.rfile.read(length) if length > 0 else b""
            if not body:
                self.send_json(400, {"status": "error", "message": "Пустой пакет"})
                return
            if len(body) > MAX_PACKAGE_BYTES:
                self.send_json(413, {"status": "error", "message": "Пакет больше 4 МБ"})
                return
            try:
                package = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self.send_json(400, {"status": "error", "message": "Некорректный пакет обмена"})
                return
            if not valid_package(package):
                self.send_json(400, {"status": "error", "message": "Некорректный пакет обмена"})
                return
            exchange_id = package["exchange_id"]
            known = state["invoices"].get(exchange_id)
            if known is not None:
                print(f"[{time.strftime('%H:%M:%S')}] НАКЛАДНАЯ: повтор {exchange_id[:8]} -> {known['number']}")
                self.send_json(200, {"status": "exists", "exchange_id": exchange_id,
                                     "document": known, "message": "Документ уже создан ранее"})
                return
            document_id = package["source_document_id"]
            if document_id in state["documents"]:
                print(f"[{time.strftime('%H:%M:%S')}] НАКЛАДНАЯ: другая ревизия {document_id[:8]}, версия "
                      f"{package['revision']} — нужна ручная сверка")
                self.send_json(409, {"status": "error",
                                     "message": "По этой накладной уже есть другая ревизия — нужна ручная сверка"})
                return
            number = f"МОК-{len(state['invoices']) + 1:04d}"
            document = {"number": number, "date": date.today().isoformat(), "ref": f"MOCK-{number}"}
            state["invoices"][exchange_id] = document
            state["documents"][document_id] = exchange_id
            draft = package["draft"]
            lines = len(draft.get("items", []))
            print(f"[{time.strftime('%H:%M:%S')}] НАКЛАДНАЯ: {number} · {draft.get('supplier') or 'без поставщика'} · "
                  f"позиций {lines} · сумма {draft.get('total') or '—'} · версия {package['revision']}")
            self.send_json(201, {"status": "created", "exchange_id": exchange_id,
                                 "document": document, "message": "Документ создан (эмулятор)"})

    return Handler


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Эмулятор HTTP-сервиса 1С для SYSAI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--token", default="dev-token-1c", help="токен коннектора (по умолчанию dev-token-1c)")
    parser.add_argument("--catalog", help="XLSX-каталог 1С; без него отдаются 15 демо-позиций")
    parser.add_argument("--page-size", type=int, default=500)
    args = parser.parse_args(argv)
    if not (1 <= args.page_size <= 500):
        parser.error("--page-size должен быть от 1 до 500")
    items = load_items(args.catalog)
    if not items:
        parser.error("в каталоге нет позиций")
    state = {"token": args.token, "items": items, "page_size": args.page_size, "invoices": {}, "documents": {}}
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    print(f"Эмулятор 1С запущен: http://{args.host}:{args.port}")
    print(f"В настройках SYSAI укажите адрес http://{args.host}:{args.port} и токен {args.token}")
    print(f"Каталог: {len(items)} позиций, страница по {args.page_size}")
    print("Остановить: Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nЭмулятор остановлен")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
