from app.net import hub, hub_bundles, plc_library


def test_library_discoverable_without_operator_data(client, net_on, monkeypatch):
    monkeypatch.delenv('SYSAI_PLC_FAMILY_LIBRARY', raising=False)
    assert 'href="/hub/plc-library"' in client.get('/hub').text
    page = client.get('/hub/plc-library')
    assert page.status_code == 200
    assert page.headers['cache-control'] == 'no-store'
    assert 'Библиотека не настроена' in page.text
    assert 'Наблюдения, не утверждённые шаблоны' in page.text
    client.cookies.clear()
    assert client.get('/hub/plc-library', follow_redirects=False).status_code in (302, 303, 401)


def test_exact_style_and_evidence(client, net_on, monkeypatch):
    pin = dict(family='conveyor', revision=2, variant='dual-stop')
    calls = []

    def read(operation, **args):
        calls.append((operation, args))
        if operation == 'family_list':
            return {'variants': [pin, dict(pin, revision=3)]}
        return {'status': 'observed_unqualified', 'style': dict(
            clauses=[dict(id='stop', phase='stop', guard='<test>', effects=['observe stop'],
                          citations=[dict(donor_id='d1', evidence_ids=['e1'])])],
            donors=[dict(id='d1', project_id='test-project', mechanism_id='CV[2]')],
            gaps=['Confirm channel mapping.'])}

    monkeypatch.setattr(plc_library, 'read', read)
    page = client.get('/hub/plc-library', params=pin)
    assert page.status_code == 200
    assert calls == [('family_list', {}), ('style_detail', pin)]
    for text in ('observed_unqualified', 'Не квалифицирован', 'test-project', 'CV[2]', 'e1',
                 'Confirm channel mapping.', '&lt;test&gt;', 'aria-current="true"'):
        assert text in page.text
    assert '<test>' not in page.text
    calls.clear()
    wrong = client.get('/hub/plc-library', params=dict(pin, revision=1))
    assert 'Точный вариант не найден' in wrong.text and calls == [('family_list', {})]
    partial = client.get('/hub/plc-library', params={'family': pin['family']})
    assert 'Нужны семейство, ревизия и вариант' in partial.text


def test_library_invalid_operator_data_does_not_leak_paths(client, net_on, monkeypatch):
    def read(*args, **kwargs):
        raise plc_library.LibraryUnavailable('/private/operator.json')
    monkeypatch.setattr(plc_library, 'read', read)
    response = client.get('/hub/plc-library')
    assert 'Не удалось прочитать или проверить библиотеку' in response.text
    assert '/private/operator.json' not in response.text


def test_family_bundle_contains_only_runtime_not_operator_artifacts(tmp_path, monkeypatch):
    import shutil
    root = tmp_path / 'plc-mechanisms'
    shutil.copytree(hub_bundles.ROOT / root.name, root)
    for name in hub_bundles._PLC_LIBRARY_RUNTIME:
        (root / name).touch()
    doc = root / 'TOOL.md'
    text = doc.read_text()
    if 'plc_mechanism_family_list' not in text:
        doc.write_text(text.replace('tools: ', 'tools: plc_mechanism_family_list, ', 1))
    for name in ('family-library.json', 'private-registry.json', 'observations.json', 'donor.project'):
        (root / name).write_text('not for distribution')
    monkeypatch.setattr(hub_bundles, 'ROOT', tmp_path)
    files = hub.read_zip(hub_bundles.package(root.name)['blob'])
    assert set(files) == set(hub_bundles._MECHANISM_FILES[root.name] + hub_bundles._PLC_LIBRARY_RUNTIME
                             + ("implementation_plan.py",) + hub_bundles._EXECUTABLE_CONTRACT_RUNTIME)
