import io
from types import SimpleNamespace

import pytest
from PIL import Image

from app import invoice_ocr


def photo():
    out = io.BytesIO()
    Image.new('RGB', (100, 80), 'white').save(out, format='PNG')
    return out.getvalue()


def test_rejects_empty_and_pdf():
    with pytest.raises(ValueError):
        invoice_ocr.recognize(b'', 'image/png')
    with pytest.raises(ValueError):
        invoice_ocr.recognize(b'pdf', 'application/pdf')


def test_missing_engine_is_not_success(monkeypatch):
    monkeypatch.setattr(invoice_ocr.shutil, 'which', lambda _: None)
    with pytest.raises(RuntimeError):
        invoice_ocr.recognize(photo(), 'image/png')


def test_invalid_photo_rejected(monkeypatch):
    monkeypatch.setattr(invoice_ocr.shutil, 'which', lambda _: '/usr/bin/tesseract')
    with pytest.raises(ValueError):
        invoice_ocr.recognize(b'not a photo', 'image/png')


def test_orientation_output_stays_unreviewed(monkeypatch):
    monkeypatch.setattr(invoice_ocr.shutil, 'which', lambda _: '/usr/bin/tesseract')
    header = 'page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n'
    calls = []
    def run(*args, **kwargs):
        calls.append(args)
        conf = 95 if len(calls) == 2 else 10
        return SimpleNamespace(returncode=0, stdout=header + f'1\t1\t1\t1\t{conf}\tТовар\n')
    monkeypatch.setattr(invoice_ocr.subprocess, 'run', run)
    result = invoice_ocr.recognize(photo(), 'image/png')
    assert result['rotation_degrees'] == 90
    assert result['text'] == 'Товар'
    assert result['reviewed'] is False
    assert result['warnings'] and len(calls) == 4
