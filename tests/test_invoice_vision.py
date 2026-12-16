"""Synthetic OpenRouter adapter checks. No network or settings database required."""
import base64
import json

import pytest

from app import invoice_vision as vision


def test_vision_uses_cabinet_model_and_never_confirms_catalog_matches(monkeypatch):
    def setting(key):
        if key == 'agents_models':
            return {}
        assert key == 'vision_model'
        return '  test/configured-vision  '

    def provider(model, messages, **options):
        assert model == 'test/configured-vision'
        mime, encoded = messages[1]['content'][1]['image_url']['url'].split(',', 1)
        assert mime == 'data:image/png;base64'
        assert base64.b64decode(encoded) == b'synthetic fixture'
        assert options['temperature'] == 0
        proposal = {'number': 'TEST-1', 'items': [
            {'name': 'Деталь из накладной', 'quantity': '1,25', 'total': None,
             'material_id': 'hallucinated-catalog-code', 'material_status': 'confirmed'},
        ]}
        return '```json\n' + json.dumps({'text': 'TEST-1', 'draft': proposal, 'warnings': ['Размыт итог']}) + '\n```'

    monkeypatch.setattr(vision.settings_store, 'get', setting)
    monkeypatch.setattr(vision.llm, 'chat', provider)
    result = vision.recognize(b'synthetic fixture', 'image/png')
    assert result['engine'] == 'openrouter:test/configured-vision'
    assert result['reviewed'] is False
    assert result['text'] == 'TEST-1'
    assert result['warnings'][0] == 'Размыт итог'
    assert result['draft']['items'] == [{'name': 'Деталь из накладной', 'quantity': '1,25', 'total': None}]
    assert result['validation']['items'][0]['quantity'] == '1.25'
    assert any(issue['path'] == 'items[0].total' and issue['severity'] == 'error'
               for issue in result['validation']['issues'])


@pytest.mark.parametrize('reply', ['not JSON', '[]', '{"text":"recognized","draft":null}'])
def test_malformed_provider_response_is_not_a_reviewed_draft(monkeypatch, reply):
    monkeypatch.setattr(vision.settings_store, 'get', lambda _: 'test/configured-vision')
    monkeypatch.setattr(vision.llm, 'chat', lambda *args, **kwargs: reply)
    with pytest.raises(ValueError):
        vision.recognize(b'synthetic fixture', 'image/png')


def test_odd_warning_types_are_salvaged_instead_of_failing_the_draft(monkeypatch):
    reply = '{"text":"recognized","draft":{"items":[{"name":"Болт М16"}]},"warnings":[42]}'
    monkeypatch.setattr(vision.settings_store, 'get', lambda _: 'test/configured-vision')
    monkeypatch.setattr(vision.llm, 'chat', lambda *args, **kwargs: reply)
    result = vision.recognize(b'synthetic fixture', 'image/png')
    assert result['reviewed'] is False
    assert result['draft']['items'][0]['name'] == 'Болт М16'
    assert any('42' in str(warning) for warning in result['warnings'])


def test_missing_vision_model_does_not_call_provider(monkeypatch):
    monkeypatch.setattr(vision.settings_store, 'get', lambda _: '  ')
    monkeypatch.setattr(vision.llm, 'chat', lambda *a, **kw: pytest.fail('unexpected provider call'))
    with pytest.raises(RuntimeError, match='Выберите модель'):
        vision.recognize(b'synthetic fixture', 'image/png')
