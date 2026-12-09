"""Offline PLC intake contract: generated PDFs, parser digest rows, real pipeline persistence."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from test_hub_seed_drawings import _pdf

SEED = Path(__file__).resolve().parents[1] / 'hub/seed/plc-kit'
sys.path.insert(0, str(SEED))
import plcintake
import plcstage
import plcunits


def _source(root, pages, name='two.pdf'):
    folder = root / 'materials'
    folder.mkdir(exist_ok=True)
    p = folder / name
    p.write_bytes(_pdf(pages))
    return p


def _sheet(name, model, io, devices=()):
    return [(900, 790, name), (100, 80, model), (550, 80, 'Electrical equipment installation wiring diagram'), *io, *devices]


def _mixed():
    return [
        _sheet('CABINET 1 LINE 10', 'TM241CE40T', [(100, 300, 'I0'), (220, 560, 'Q0')],
               [(100, 250, '10SQ1'), (220, 610, '10KM1'), (500, 700, '10M1')]),
        _sheet('CABINET 2 LINE 20', 'T60S0T', [(100, 300, 'X0'), (220, 560, 'Y0')],
               [(100, 250, '20SQ1'), (220, 610, '20KM1'), (500, 700, '20M1')]),
        _sheet('CABINET 1 LINE 10', 'Module 2 TM3DQ16TK', [(100, 300, 'Q7')],
               [(100, 250, '11KM1'), (500, 700, '11M1')]),
        _sheet('CABINET 1 LINE 10', 'Module 1 TM3DI16', [(100, 300, 'I7')],
               [(100, 250, '11SQ1'), (500, 700, '11M1')]),
        _sheet('CABINET 2 LINE 20', 'Module 1 H16DI', [(100, 300, 'X7')],
               [(100, 250, '21SQ1'), (500, 700, '21M1')]),
    ]


def test_mixed_pdf_start_read_choice_and_source_change(tmp_path):
    pytest.importorskip('pypdfium2')
    assert plcintake.read(tmp_path)['status'] == 'not_started'
    pages = _mixed()
    _source(tmp_path, pages)
    first = plcintake.start(tmp_path)
    assert first == plcintake.read(tmp_path)
    a, b = first['units']
    assert [(u['cabinet_id'], u['line_id']) for u in (a, b)] == [('CABINET-1', '10'), ('CABINET-2', '20')]
    assert a['controller'] == 'TM241CE40T + TM3DI16 + TM3DQ16TK'
    assert b['controller'] == 'T60S0T + H16DI'
    assert [m['source']['pages'] for m in a['evidence']['modules']] == [[4], [3]]
    assert {m['mechanism'] for m in a['evidence']['mechanisms']} == {'10', '11'}
    assert {m['mechanism'] for m in b['evidence']['mechanisms']} == {'20', '21'}
    assert {r['channel'] for r in a['evidence']['io']['di']} == {'I0', 'I7'}
    assert {r['channel'] for r in b['evidence']['io']['do']} == {'Y0'}
    assert [r['language'] for r in a['languages']] == ['st', 'ld']
    assert [r['language'] for r in b['languages']] == ['ld']
    assert b['language'] == 'ld'
    assert first['status'] == 'needs_clarification'
    with pytest.raises(plcintake.IntakeError, match='недоступен'):
        plcintake.clarify(tmp_path, b['id'], first['snapshot'], {'language': 'st'})
    selected = plcintake.clarify(tmp_path, a['id'], first['snapshot'], {'language': 'st'})
    assert selected['units'][0]['language'] == 'st'
    assert selected['status'] == 'needs_clarification'
    assert {q['unit'] for q in selected['questions'] if q['key'] == 'ide'} == {a['id'], b['id']}
    assert [o['ide'] for o in b['ide_options']] == ['haiwell_happy']
    with pytest.raises(plcintake.IntakeError, match='недоступна'):
        plcintake.clarify(tmp_path, b['id'], selected['snapshot'], {'ide': 'machine_expert'})
    selected = plcintake.clarify(tmp_path, a['id'], selected['snapshot'], {'ide': 'machine_expert'})
    assert [u['ide'] for u in selected['units']] == ['machine_expert', '']
    assert selected == plcintake.read(tmp_path)
    selected = plcintake.clarify(tmp_path, b['id'], selected['snapshot'], {'ide': 'haiwell_happy'})
    assert selected['status'] == 'ready', selected['questions']
    assert plcstage.checked(str(tmp_path))['facts']['units'][0]['language'] == 'st'
    assert plcintake.start(tmp_path)['snapshot'] == selected['snapshot']
    with pytest.raises(plcintake.IntakeError, match='снимок устарел'):
        plcintake.clarify(tmp_path, a['id'], first['snapshot'], {'language': 'ld'})
    _source(tmp_path, [pages[1], pages[0], *pages[2:]])
    assert plcintake.read(tmp_path)['status'] == 'stale'
    with pytest.raises(plcintake.IntakeError, match='снимок устарел'):
        plcintake.clarify(tmp_path, a['id'], selected['snapshot'], {'ide': 'machine_expert'})
    again = plcintake.start(tmp_path)
    assert [(r['line_id'], r['id']) for r in again['units']] == [('20', b['id']), ('10', a['id'])]
    assert again['units'][1]['language'] == ''
    assert all(not row['ide'] for row in again['units'])
    assert not next(r for r in plcstage.checked(str(tmp_path))['facts']['units'] if r['id'] == a['id']).get('language')
    assert again['units'][1]['revision'] != a['revision']


def test_same_model_refs_are_not_physical_cabinets_and_bus_order_is_local():
    f = {'file': 'materials/real-shaped.pdf', 'sha256': 'a'*64, 'parts': {
        'TM241CE40T': {'pages': [1, 2], 'locations': [{'page': 1, 'x': 10, 'y': 20}]},
        'TM3DI16': {'pages': [3]}, 'TM3DQ16TK': {'pages': [4]}, 'TM3AI4': {'pages': [5]}},
         'sheets': [{'page': p, 'title': 'ШУ-551-1, линия 1'} for p in range(1, 6)],
         'controller_anchors': [{'ref': 'A1', 'model': 'TM241CE40T', 'page': 1},
                                {'ref': 'A2', 'model': 'TM241CE40T', 'page': 2}],
         'module_slots': [{'owner': 'A1', 'slot': 2, 'model': 'TM3DQ16TK', 'page': 4},
                          {'owner': 'A2', 'slot': 1, 'model': 'TM3AI4', 'page': 5},
                          {'owner': 'A1', 'slot': 1, 'model': 'TM3DI16', 'page': 3}],
         'channels': [{'page': 3, 'channel': 'I7', 'device': '10SQ1'}, {'page': 4, 'channel': 'Q5', 'device': '10KM1'},
                      {'page': 5, 'channel': 'IW0', 'device': 'Gauge'}, {'page': 5, 'channel': 'QW1'}]}
    a, b = plcunits.from_digest({'files': [f]}, source_bound=True)['units']
    assert [a['controller_ref'], b['controller_ref']] == ['A1', 'A2']
    assert [a['controller'], b['controller']] == ['TM241CE40T + TM3DI16 + TM3DQ16TK', 'TM241CE40T + TM3AI4']
    for c in (a, b):
        assert 'cabinet_id' not in c and 'line_id' not in c
        assert any(q['key'].startswith('physical-ownership:') for q in c['intake_questions'])
    assert not a['evidence']['io']['ai']
    assert b['evidence']['io']['ai'][0]['source']['pages'] == [5]
    assert b['evidence']['io']['ao'][0]['channel'] == 'QW1'
    assert b['evidence']['controller']['pages'] == [2]


def test_unordered_bus_can_be_clarified_only_with_observed_models(tmp_path):
    pytest.importorskip('pypdfium2')
    _source(tmp_path, [_mixed()[0], _sheet('CABINET 1 LINE 10', 'TM3DI16', [(100, 300, 'I7')],
                                         [(100, 250, '11SQ1'), (500, 700, '11M1')])])
    first = plcintake.start(tmp_path)
    unit, = first['units']
    q, = [q for q in unit['intake_questions'] if q['key'].startswith('modules:')]
    assert unit['controller'] == 'TM241CE40T'
    assert q['allowed_models'] == ['TM3DI16']
    with pytest.raises(plcintake.IntakeError, match='отсутствует среди кандидатов'):
        plcintake.clarify(tmp_path, unit['id'], first['snapshot'], {'question': q['key'], 'answer': ['TM3DI32K']})
    second = plcintake.clarify(tmp_path, unit['id'], first['snapshot'], {'question': q['key'], 'answer': ['TM3DI16']})
    new, = second['units']
    assert new['controller'] == 'TM241CE40T + TM3DI16'
    assert new['evidence']['modules'][0]['source'] == {'finding': q['key']}
    assert new['revision'] != unit['revision']
    assert not any(q['key'].startswith('modules:') for q in new['intake_questions'])


def test_cli_rejects_no_snapshot_and_reports_empty_project(tmp_path):
    cli = [sys.executable, str(SEED / 'plcintake.py')]
    err = subprocess.run([*cli, 'clarify', str(tmp_path), '--unit', 'PLC1', '--answers', '{"language":"st"}'],
                         capture_output=True, text=True)
    assert err.returncode == 2 and json.loads(err.stdout)['status'] == 'error'
    out = subprocess.check_output([*cli, 'start', str(tmp_path)], text=True)
    data = json.loads(out)
    assert not data['units'] and data['status'] == 'needs_clarification'
    assert data['questions'][0]['key'].startswith('sources:')


def test_prepared_full_digest_uses_no_drawing_runtime_and_checks_hashes(tmp_path, monkeypatch):
    import hashlib
    doc = tmp_path / 'materials' / 'spec.docx'
    doc.parent.mkdir()
    doc.write_bytes(b'parser-owned bytes')
    rel = 'materials/spec.docx'
    sha = hashlib.sha256(doc.read_bytes()).hexdigest()
    work = tmp_path / '_work' / 'drawing'
    work.mkdir(parents=True)
    (work / 'scheme.json').write_text(json.dumps({'version': 2, 'scope': 'materials', 'sources': [
        {'file': rel, 'sha256': sha}], 'files': [{'kind': 'docx', 'file': rel, 'sha256': sha,
         'references': [{'model': 'TM241CE40T', 'block': 3, 'row': 1, 'column': 0}]}], 'errors': []}), encoding='utf-8')

    def not_called():
        raise AssertionError('managed digest was already extracted')

    monkeypatch.setattr(plcintake, '_drawkit', not_called)
    out = plcintake.start(tmp_path, prepared=True)
    assert out['units'] == [] and out['status'] == 'needs_clarification'
    assert out['references'] == [{'model': 'TM241CE40T', 'block': 3, 'row': 1, 'column': 0,
                                  'source': {'file': rel, 'sha256': sha, 'pages': []}}]
    doc.write_bytes(b'changed after managed extraction')
    assert plcintake.read(tmp_path)['status'] == 'stale'
    with pytest.raises(plcintake.IntakeError, match='устарел'):
        plcintake.start(tmp_path, prepared=True)


def test_duplicate_cabinet_and_conflicting_cpus_are_not_joined(tmp_path):
    pytest.importorskip('pypdfium2')
    pages = _mixed()[:2]
    _source(tmp_path, [pages[0]], name='drawing.pdf')
    _source(tmp_path, [[p if p[2] != 'CABINET 2 LINE 20' else (*p[:2], 'CABINET 1 LINE 10')
                       for p in pages[1]]], name='spec.pdf')
    state = plcintake.start(tmp_path)
    assert state['status'] == 'needs_clarification'
    assert len(state['units']) == 2
    assert {u['controller'] for u in state['units']} == {'TM241CE40T', 'T60S0T'}
    assert any(q['key'].startswith('duplicate:') for q in state['questions'])
    assert all(u['status'] == 'needs_clarification' for u in state['units'])


def test_missing_cpu_or_io_does_not_claim_readiness(tmp_path):
    pytest.importorskip('pypdfium2')
    _source(tmp_path, [_sheet('CABINET 1 LINE 10', 'TM241CE40T', [])], name='cpu.pdf')
    _source(tmp_path, [_sheet('CABINET 2 LINE 20', 'TM3DI16', [(100, 300, 'I0')])], name='io.pdf')
    found = plcintake.start(tmp_path)
    assert len(found['units']) == 1
    assert {'io', 'unmapped-source'} <= {q['key'].split(':', 1)[0] for q in found['questions']}
    picked = plcintake.clarify(tmp_path, 'PLC1', found['snapshot'], {'language': 'ld'})
    assert picked['status'] == 'needs_clarification'
    assert picked['units'][0]['evidence']['io'] == {kind: [] for kind in plcunits._IO_GROUPS}


def test_prepared_cabinet_line_and_slot_literals(tmp_path, monkeypatch):
    pytest.importorskip('pypdfium2')
    _source(tmp_path, _mixed())
    dk = plcintake._drawkit()
    digest = dk.project_digest(str(tmp_path))
    assert digest['files'][0].get('module_slots')
    monkeypatch.setattr(plcintake, '_drawkit', lambda: pytest.fail('prepared mode must not import drawing-kit'))
    state = plcintake.start(tmp_path, prepared=True)
    monkeypatch.setattr(plcintake, '_drawkit', lambda: dk)
    monkeypatch.setattr(plcintake, '_supplement', lambda *_: pytest.fail('v2 digest is authoritative'))
    assert plcintake.start(tmp_path) == state
    a, b = sorted(state['units'], key=lambda u: u['line_id'])
    assert (a['cabinet_id'], a['line_id'], b['cabinet_id'], b['line_id']) == ('CABINET-1', '10', 'CABINET-2', '20')
    assert {r['language'] for r in a['languages']} == {'st', 'ld'}
    assert [r['language'] for r in b['languages']] == ['ld']
    assert [m['model'] for m in a['evidence']['modules']] == ['TM3DI16', 'TM3DQ16TK']
    assert [m['model'] for m in b['evidence']['modules']] == ['H16DI']
    assert all(loc['literal'] for m in a['evidence']['modules'] for loc in m['locations'])
    assert a['evidence']['line']['locations'] and b['evidence']['cabinet']['locations']
    assert {r['channel'] for r in b['evidence']['io']['di']} == {'X0', 'X7'}
    assert all('x' in r and 'y' in r for r in b['evidence']['io']['di'])


def test_dotted_slots_require_exact_records_and_review_cannot_swap(tmp_path):
    import hashlib
    source = tmp_path / 'materials' / 'two.pdf'
    source.parent.mkdir()
    source.write_bytes(b'managed parser fixture')
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    rel = 'materials/two.pdf'
    f = {'kind': 'pdf', 'file': rel, 'sha256': sha, 'parts': {
        'TM241CE40T': {'pages': [1, 2]}, 'TM3DQ16TK': {'pages': [3]}, 'TM3AI4': {'pages': [3]}},
        'controller_anchors': [{'ref': 'A1', 'model': 'TM241CE40T', 'page': 1},
                               {'ref': 'A2', 'model': 'TM241CE40T', 'page': 2}],
        'sheets': [{'page': 3, 'component_refs': [{'ref': 'A2.1', 'x': 10, 'y': 20},
                                                   {'ref': 'A2.2', 'x': 20, 'y': 20}]}]}
    path = tmp_path / '_work' / 'drawing' / 'scheme.json'
    path.parent.mkdir(parents=True)

    def start():
        path.write_text(json.dumps({'version': 2, 'scope': 'materials', 'files': [f], 'errors': [],
                                    'sources': [{'file': rel, 'sha256': sha}]}))
        st = plcintake.start(tmp_path, prepared=True)
        return st, next(u for u in st['units'] if u['controller_ref'] == 'A2')

    before, card = start()
    pending = next(q for q in card['intake_questions'] if q.get('requires_source'))
    with pytest.raises(plcintake.IntakeError, match='не подтверждается'):
        plcintake.clarify(tmp_path, card['id'], before['snapshot'],
                          {'question': pending['key'], 'answer': ['TM3AI4', 'TM3DQ16TK']})
    assert plcintake.read(tmp_path) == before
    assert not card['evidence']['modules']
    f['module_slots'] = [{'owner': 'A2', 'slot': i, 'model': m, 'page': 3, 'x': i * 10, 'y': 20,
                          'literal': f'A2.{i} {m}'} for i, m in enumerate(['TM3DQ16TK', 'TM3AI4'], 1)]
    f['wiring_rows'] = [{'owner': 'A2', 'page': 3, 'channel': 'IW1', 'x': 10, 'y': 40, 'device': '20B1',
                         'pin': 'AI1', 'wire': '300'}]
    after, card = start()
    q = next(q for q in card['intake_questions'] if 'expected_models' in q)
    with pytest.raises(plcintake.IntakeError, match='противоречит'):
        plcintake.clarify(tmp_path, card['id'], after['snapshot'],
                          {'question': q['key'], 'answer': q['expected_models'][::-1]})
    reviewed = plcintake.clarify(tmp_path, card['id'], after['snapshot'],
                                {'question': q['key'], 'answer': q['expected_models']})
    card = next(u for u in reviewed['units'] if u['controller_ref'] == 'A2')
    assert card['evidence']['modules_reviewed']
    assert all(r['source'] == {'file': rel, 'sha256': sha, 'pages': [3]} and r['locations'][0]['literal']
               for r in card['evidence']['modules'])
    assert card['evidence']['io']['ai'][0]['association'] == 'printed_table'
    assert not next(u for u in reviewed['units'] if u['controller_ref'] == 'A1')['evidence']['wiring_rows']
    assert plcintake.read(tmp_path) == reviewed

    left = next(u for u in reviewed['units'] if u['controller_ref'] == 'A1')
    first_map = plcintake.clarify(tmp_path, card['id'], reviewed['snapshot'],
                                  {'cabinet_id': ' Panel B ', 'line_id': 'Line 2'})
    mapped = next(u for u in first_map['units'] if u['id'] == card['id'])
    assert mapped['cabinet_id'] == 'Panel B' and mapped['line_id'] == 'Line 2'
    assert mapped['evidence']['ownership']['kind'] == 'engineer_confirmation'
    assert mapped['evidence']['ownership']['basis']['sha256'] == sha
    assert not mapped['evidence']['cabinet']['pages']
    assert not any(q.get('accepts_ownership') for q in mapped['intake_questions'])
    assert mapped['revision'] != card['revision']
    assert next(u for u in first_map['units'] if u['id'] == left['id']) == left
    with pytest.raises(plcintake.IntakeError, match='уже используется'):
        plcintake.clarify(tmp_path, left['id'], first_map['snapshot'],
                          {'cabinet_id': 'panel b', 'line_id': 'Line 1'})
    changed = plcintake.clarify(tmp_path, card['id'], first_map['snapshot'],
                                {'cabinet_id': 'Panel C', 'line_id': 'Line 2'})
    assert plcintake.read(tmp_path) == changed
    assert next(u for u in changed['units'] if u['id'] == card['id'])['revision'] != mapped['revision']
    source.write_bytes(b'changed source')
    with pytest.raises(plcintake.IntakeError, match='устарел'):
        plcintake.clarify(tmp_path, card['id'], changed['snapshot'],
                          {'cabinet_id': 'Panel D', 'line_id': 'Line 2'})


def test_cpu_candidate_review_requires_exact_model_and_preserves_other_choices(tmp_path):
    import hashlib
    source = tmp_path / 'materials' / 'candidate.pdf'
    source.parent.mkdir()
    source.write_bytes(b'managed parser test')
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    rel = 'materials/candidate.pdf'
    work = tmp_path / '_work' / 'drawing'
    work.mkdir(parents=True)
    f = {'file': rel, 'sha256': sha, 'parts': {'TM241CE40T': {'pages': [1, 2]}},
         'controller_anchors': [{'ref': ref, 'model': 'TM241CE40T', 'page': n, 'association': 'candidate'}
                                for n, ref in enumerate(('A1', 'A2'), 1)]}
    (work / 'scheme.json').write_text(json.dumps({'version': 2, 'scope': 'materials', 'files': [f], 'errors': [],
                                                'sources': [{'file': rel, 'sha256': sha}]}))
    state = plcintake.start(tmp_path, prepared=True)
    a, b = state['units']
    state = plcintake.clarify(tmp_path, a['id'], state['snapshot'], {'ide': 'machine_expert'})
    q = next(q for q in a['intake_questions'] if 'expected_cpu' in q)
    with pytest.raises(plcintake.IntakeError, match='не совпадает'):
        plcintake.clarify(tmp_path, a['id'], state['snapshot'], {'question': q['key'], 'answer': 'T60S0T'})
    assert plcintake.read(tmp_path) == state
    state = plcintake.clarify(tmp_path, a['id'], state['snapshot'], {'question': q['key'], 'answer': q['expected_cpu']})
    a_after, b_after = state['units']
    assert a_after['ide'] == 'machine_expert'
    assert a_after['evidence']['controller_review']['source']['sha256'] == sha
    assert any('expected_cpu' in q for q in b_after['intake_questions'])
    assert b_after['id'] == b['id']
    assert state['status'] == 'needs_clarification'  # no wiring or physical ownership evidence
