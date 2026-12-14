"""Replay synthetic digit transcription errors without a Vision provider."""
import json

import pytest

from app.invoice_draft import validate_draft
from app.invoice_vision import recheck_pages


PHOTOS = [(b'header', 'image/png'), (b'items', 'image/png')]
MODEL = 'synthetic/vision'


def proposal():
    draft = {'number': 'TEST', 'date': '2025-01-01', 'supplier': 'Synthetic', 'currency': 'BYN',
             'subtotal': '30.00', 'vat': '6.00', 'total': '36.00', 'items': [
                 {'name': 'Part A', 'quantity': '1', 'unit_price': '10', 'subtotal': '10',
                  'vat_rate': '20', 'vat': '2', 'total': '11'},
                 {'name': 'Part B', 'quantity': '9', 'unit_price': '10', 'subtotal': '90',
                  'vat_rate': '20', 'vat': '18', 'total': '108'},
             ]}
    return {'draft': draft, 'validation': {'issues': []}, 'item_source_pages': [2, 2],
            'reviewed': False, 'warnings': ['Original warning'], 'engine': f'openrouter:{MODEL}'}


def patch(row, field, printed, page=2):
    return {'row': row, 'field': field, 'printed': printed, 'page': page}


GOOD_PATCHES = [patch(0, 'total', '12'), patch(1, 'quantity', '2'), patch(1, 'subtotal', '20'),
                patch(1, 'vat', '4'), patch(1, 'total', '24')]


def test_recheck_reads_originals_and_exact_issues_and_retains_audit():
    first = proposal()
    calls = []

    def gateway(model, messages, **options):
        calls.append(model)
        assert model == MODEL and options['max_tokens'] == 4096
        parts = messages[1]['content']
        diagnostics = json.loads(parts[0]['text'])
        assert diagnostics['draft'] == first['draft']
        assert diagnostics['validation_issues'] == validate_draft(first['draft'])['issues']
        assert diagnostics['item_source_pages'] == [2, 2]
        assert [p['image_url']['url'].split(',')[1] for p in parts if p['type'] == 'image_url'] == ['aGVhZGVy', 'aXRlbXM=']
        return json.dumps({'changes': GOOD_PATCHES})

    corrected = recheck_pages(PHOTOS, first, model=MODEL, chat=gateway)
    assert calls == [MODEL]
    assert first['draft']['items'][1]['quantity'] == '9'
    assert corrected['draft']['items'][1]['quantity'] == '2'
    assert [row['name'] for row in corrected['draft']['items']] == ['Part A', 'Part B']
    assert not [i for i in corrected['validation']['issues'] if i['severity'] == 'error']
    assert corrected['reviewed'] is False and corrected['warnings'][0] == 'Original warning'
    assert corrected['recheck']['changes'][0] == {**GOOD_PATCHES[0], 'previous': '11'}
    assert recheck_pages(PHOTOS, corrected, model=MODEL, chat=gateway) is corrected
    assert len(calls) == 1


@pytest.mark.parametrize('changes', [[], [patch(0, 'total', '13')], [patch(0, 'total', '12', page=1)],
    [*GOOD_PATCHES, patch(1, 'name', 'Other')], [*GOOD_PATCHES, patch(1, 'subtotal', '20')],
    [patch(0, 'total', 'calculated: 12')], [patch(True, 'total', '12')], [patch(0, 'total', '12', page=True)]])
def test_unsafe_or_non_improving_response_preserves_first_pass(changes):
    first = proposal()
    assert recheck_pages(PHOTOS, first, model=MODEL,
                         chat=lambda *_a, **_k: json.dumps({'changes': changes})) is first


@pytest.mark.parametrize('mode', ['clean', 'reviewed', 'wrong model', 'missing provenance'])
def test_ineligible_recheck_never_calls_gateway(mode):
    first = proposal()
    model = MODEL
    if mode == 'clean':
        for p in GOOD_PATCHES:
            first['draft']['items'][p['row']][p['field']] = p['printed']
    elif mode == 'reviewed':
        first['reviewed'] = True
    elif mode == 'wrong model':
        model = 'synthetic/different'
    else:
        del first['item_source_pages']
    assert recheck_pages(PHOTOS, first, model=model, chat=lambda *_a, **_k: pytest.fail('paid call')) is first


def test_single_photo_recheck_assigns_the_only_possible_source():
    first = proposal()
    first['text'] = 'Single page with a complete table'
    del first['item_source_pages']

    def gateway(_model, messages, **_options):
        diagnostics = json.loads(messages[1]['content'][0]['text'])
        assert diagnostics['item_source_pages'] == [1, 1]
        return json.dumps({'changes': [{**p, 'page': 1} for p in GOOD_PATCHES]})

    corrected = recheck_pages(PHOTOS[:1], first, model=MODEL, chat=gateway)
    assert corrected['reviewed'] is False
    assert [row['total'] for row in corrected['draft']['items']] == ['12', '24']
    assert all(p['page'] == 1 for p in corrected['recheck']['changes'])


def test_recheck_prompt_requires_full_visual_sweep_and_partial_subtotal_does_not_replace_draft():
    first = proposal()

    def gateway(_model, messages, **_options):
        prompt = messages[0]['content']
        assert 'ВСЮ строку' in prompt and 'все шесть её чисел' in prompt
        assert 'При line_sum_mismatch' in prompt and 'КАЖДОЙ товарной строки' in prompt
        assert 'Не останавливайся после первого расхождения' in prompt
        assert 'Ничего не вычисляй' in prompt
        return json.dumps({'changes': [patch(1, 'subtotal', '20')]})

    assert recheck_pages(PHOTOS, first, model=MODEL, chat=gateway) is first
