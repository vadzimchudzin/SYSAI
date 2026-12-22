"""End-to-end check of the SYSAI 1C connector against the local mock 1C service."""
import importlib.util
import json
from pathlib import Path
from threading import Thread
from http.server import ThreadingHTTPServer

from openpyxl import Workbook
import pytest

from app import one_c_connector as connector

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("mock_1c", ROOT / "scripts" / "mock_1c.py")
mock_1c = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mock_1c)


@pytest.fixture
def mock_server():
    state = {"token": "dev-token-1c", "items": mock_1c.DEMO_ITEMS, "page_size": 5,
             "invoices": {}, "documents": {}}
    server = ThreadingHTTPServer(("127.0.0.1", 0), mock_1c.make_handler(state))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield connector.OneCSettings(url=f"http://127.0.0.1:{server.server_port}",
                                     token="dev-token-1c", timeout=5)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _package(exchange_char, *, document="a" * 32, revision=1):
    return {"format": connector.EXCHANGE_FORMAT, "version": connector.EXCHANGE_VERSION,
            "source_document_id": document, "revision": revision,
            "exchange_id": exchange_char * 64,
            "draft": {"supplier": "Тестовый поставщик", "total": "11.00", "items": [{"name": "Муфта"}]}}


def test_mock_1c_catalog_pagination_through_connector(mock_server):
    items = connector.fetch_catalog(settings=mock_server)
    assert len(items) == len(mock_1c.DEMO_ITEMS) == 15
    assert items[0]["code"] == "000001" and items[0]["gross_mass"] == "0.14"
    assert items[-1]["name"] == "Шайба М12 оцинкованная"


def test_mock_1c_invoice_create_exists_conflict_and_auth(mock_server):
    created = connector.send_invoice(_package("b"), settings=mock_server)
    assert created["status"] == "created" and created["document"]["number"] == "МОК-0001"
    again = connector.send_invoice(_package("b"), settings=mock_server)
    assert again["status"] == "exists" and again["document"] == created["document"]
    with pytest.raises(connector.OneCError) as error:
        connector.send_invoice(_package("c", revision=2), settings=mock_server)
    assert error.value.code == "rejected" and "ручная сверка" in error.value.message
    wrong = connector.OneCSettings(url=mock_server.url, token="wrong", timeout=5)
    with pytest.raises(connector.OneCError) as error:
        connector.send_invoice(_package("d"), settings=wrong)
    assert error.value.code == "auth"


def test_mock_1c_loads_real_catalog_workbook(tmp_path):
    path = tmp_path / "catalog.xlsx"
    book = Workbook()
    book.active.append(["Код", "Наименование", "Базовая ед. изм.", "Вес брутто", "Вес нетто"])
    book.active.append(["X-1", "Тройник ПП 25", "шт", "0.13", "0.11"])
    book.save(path)
    items = mock_1c.load_items(str(path))
    assert items == [{"code": "X-1", "article": "", "name": "Тройник ПП 25", "full_name": "", "unit": "шт",
                      "item_class": "", "purchase_location": "", "gross_mass": "0.13", "net_mass": "0.11"}]
    assert json.dumps(items, ensure_ascii=False)
