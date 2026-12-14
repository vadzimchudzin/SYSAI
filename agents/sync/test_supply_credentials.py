"""The desktop pipe uses only the credential actually linked by the synchronizer."""
from sysai_agent import fsutil, secret, signing
from sysai_agent.supply_credentials import registered_agent, registered_supply

from test_desktop_bootstrap import fixture


def test_registered_supply_ignores_environment_and_reads_rotation(tmp_path, monkeypatch):
    monkeypatch.setenv('SYSAI_KEYRING', '0')
    monkeypatch.setenv('SYSAI_AGENT_TOKEN', 'unrelated-hermes-token')
    signed, cfg, _ = fixture()
    cfg.update(server='https://server.test/prefix')
    fsutil.write_json(tmp_path / 'agent.json', cfg)
    signing.cache_verified(tmp_path, signed)
    assert registered_supply(tmp_path) is None
    for token in ('registered-token', 'rotated-token'):
        secret.save(tmp_path, cfg['agent'], token)
        assert registered_supply(tmp_path) == dict(agent=cfg['agent'], server=cfg['server'],
                                                    public_key=cfg['public_key'], token=token, department_id=13)
    secret.forget(tmp_path, cfg['agent'])
    assert registered_supply(tmp_path) is None


def test_registered_supply_fails_closed_without_verified_invoice_capability(tmp_path, monkeypatch):
    monkeypatch.setenv('SYSAI_KEYRING', '0')
    for overrides in (dict(mode='plc'), dict(mode='general'), dict(agent='other'), dict(valid=False), {}):
        signed, cfg, _ = fixture(**overrides)
        cfg.update(server='https://server.test')
        fsutil.write_json(tmp_path / 'agent.json', cfg)
        secret.save(tmp_path, cfg['agent'], 'registered-token')
        signing.cache_verified(tmp_path, signed)
        if not overrides:
            fsutil.write_json(tmp_path / 'state.json', {})
        assert registered_supply(tmp_path) is None


def test_registered_supply_uses_keyring_without_credential_file(tmp_path, monkeypatch):
    class Keyring:
        def get_password(self, service, account):
            assert (service, account) == (secret.SERVICE, 'registered')
            return 'credential-manager-token'

    monkeypatch.setattr(secret, '_keyring', Keyring)
    signed, cfg, _ = fixture()
    cfg.update(server='https://server.test')
    fsutil.write_json(tmp_path / 'agent.json', cfg)
    signing.cache_verified(tmp_path, signed)
    assert registered_supply(tmp_path)['token'] == 'credential-manager-token'
    assert not (tmp_path / 'token').exists()


def test_registered_agent_does_not_require_hermes_or_supply(tmp_path, monkeypatch):
    monkeypatch.setenv('SYSAI_KEYRING', '0')
    monkeypatch.setenv('SYSAI_AGENT_TOKEN', 'ambient-not-registered')
    cfg = dict(agent='optional-hermes', server='https://server.test/prefix', public_key='pinned-key')
    fsutil.write_json(tmp_path / 'agent.json', cfg)
    assert registered_agent(tmp_path) is None
    secret.save(tmp_path, cfg['agent'], 'enrolled-token')
    assert registered_agent(tmp_path) == dict(cfg, token='enrolled-token')
    assert registered_supply(tmp_path) is None
