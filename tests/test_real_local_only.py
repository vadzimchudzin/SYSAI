import json, os, time
from pathlib import Path
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("SYSAI_REAL_PLC_SMOKE") != "1", reason="Requires private operator fixtures")
from app.net import plc_library, hub

def test_real(client, net_on, monkeypatch, tmp_path):
    url='/hub/plc-library'
    monkeypatch.delenv('SYSAI_PLC_FAMILY_LIBRARY', raising=False)
    assert 'Библиотека не настроена' in client.get(url).text
    path=Path(os.environ.get('SYSAI_REAL_PLC_LIBRARY', '/home/user/plc-family-styles.json'))
    monkeypatch.setenv('SYSAI_PLC_FAMILY_LIBRARY', str(path))
    monkeypatch.setenv('SYSAI_PLC_DEEP_EVIDENCE_REGISTRY',os.environ.get('SYSAI_REAL_PLC_REGISTRY', '/home/user/plc-deep-operator-registry.json'))
    t=time.monotonic(); data=plc_library.read('family_list'); print('list seconds',time.monotonic()-t)
    rows=data['variants']; print('families',len({r['family'] for r in rows}),'variants',len(rows))
    assert rows and not data['generation_allowed'] and data['status']=='observed_unqualified'
    page=client.get(url); assert page.status_code==200 and 'Семейства механизмов' in page.text
    source=json.loads(path.read_text())
    for family in source['families'][:3]:
        style=next((v for v in family['variants'] if v['gaps']),family['variants'][0]); pin=dict(family=family['family'],revision=family['revision'],variant=style['id'])
        detail=client.get(url,params=pin); assert detail.status_code==200 and 'observed_unqualified' in detail.text and 'aria-current="true"' in detail.text
        api=plc_library.read('style_detail',**pin); assert api['style']==style and not api['generation_allowed']
        for citation in style['clauses'][0]['citations']: assert all(e in detail.text for e in citation['evidence_ids'])
        review=plc_library.read('style_review',**pin,environment='Haiwell Happy',language='LD',features=[],signals=[])
        assert review['questions'] and set(style['gaps'])<=set(review['questions']) and not review['generation_allowed']
        print('style evidence citations',sum(len(c['citations']) for c in style['clauses']),'gaps',len(style['gaps']),'questions',len(review['questions']))
    assert 'Точный вариант не найден' in client.get(url,params=dict(pin,revision=999999)).text
    archive=client.get('/hub/bundled/plc-mechanisms.zip'); assert archive.status_code==200
    files=hub.read_zip(archive.content); assert {'family_library.py','deep_evidence.py','deep-evidence.schema.json'}<=files.keys(); assert len(files)==11
    print('archive entries',len(files))
    empty=tmp_path/'empty.json'; empty.write_text('{"schema_version":"1.0.0","families":[]}'); monkeypatch.setenv('SYSAI_PLC_FAMILY_LIBRARY', str(empty)); assert 'ещё нет стилей' in client.get(url).text
