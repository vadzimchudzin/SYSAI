"""Regression tests for the Hermes ACP MCP session-scope compatibility shim."""
from __future__ import annotations

import builtins
import contextvars
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

SYNC = Path(__file__).resolve().parents[1] / "agents" / "sync"
sys.path.insert(0, str(SYNC))

from sysai_agent import acp_sitecustomize, hermes  # noqa: E402


SCOPE_SOURCE = '''from tools.mcp_tool_common import _core

def _server_key(name, scope=None, *, current=True):
    if scope is None and current:
        scope = _core._mcp_registry_scope()
    return name if scope is None else (scope, name)

def _key_name(key):
    return key[1] if isinstance(key, tuple) else key

def _resolve_server_key(name, scope=None, *, current=True):
    if scope is None and current:
        scope = _core._mcp_registry_scope()
    own = _server_key(name, scope, current=False)
    if scope is None or own in _core._servers or own in _core._lazy_server_configs:
        return own
    for key, scopes in _core._server_tool_scopes.items():
        if scope in scopes and _key_name(key) == name and key in _core._servers:
            return key
    return own
'''


HANDLERS_SOURCE = '''from tools.mcp_tool_common import _core

def _trust_gate_check(server_name: str, tool_name: str):
    from tools.mcp_tool_scope import _server_key
    from tools import mcp_tool_costs as _costs
    # Trust and costs are the calling profile's own policy.
    key = _server_key(server_name)
    return key

def _untrusted(server_name: str) -> bool:
    from tools.mcp_tool_scope import _server_key
    key = _server_key(server_name)
    return key
'''


def test_scope_source_patch_is_valid_and_idempotent():
    patched, changed = acp_sitecustomize._patch_scope_source(SCOPE_SOURCE)
    assert changed
    assert acp_sitecustomize._SCOPE_MARKER in patched
    compile(patched, "mcp_tool_scope.py", "exec")
    again, changed_again = acp_sitecustomize._patch_scope_source(patched)
    assert again == patched and not changed_again


def test_session_scope_resolves_only_the_serving_profiles_live_connection():
    patched, _ = acp_sitecustomize._patch_scope_source(SCOPE_SOURCE)
    session_scope = contextvars.ContextVar("test_session_scope", default=None)
    profile_key = ("profile-a", "plc-kit")
    other_key = ("profile-b", "plc-kit")
    core = SimpleNamespace(
        _mcp_registry_scope=lambda: session_scope.get() or "profile-a",
        _servers={profile_key: object(), other_key: object()},
        _lazy_server_configs={},
        _server_tool_scopes={},
    )

    @contextmanager
    def scope(value):
        token = session_scope.set(value)
        try:
            yield
        finally:
            session_scope.reset(token)

    registry_module = SimpleNamespace(
        current_session_tool_scope=lambda: session_scope.get(),
        session_tool_scope=scope,
    )
    original_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "tools.mcp_tool_common":
            return SimpleNamespace(_core=core)
        if name == "tools.registry":
            return registry_module
        return original_import(name, globals, locals, fromlist, level)

    namespace = {"__builtins__": dict(vars(builtins), __import__=fake_import)}
    exec(compile(patched, "mcp_tool_scope.py", "exec"), namespace)
    with scope("editor-session:abc"):
        assert namespace["_resolve_server_key"]("plc-kit") == profile_key
        del core._servers[profile_key]
        assert namespace["_resolve_server_key"]("plc-kit") == ("editor-session:abc", "plc-kit")
    assert namespace["_resolve_server_key"]("plc-kit", scope="profile-b", current=False) == other_key


def test_trust_source_patch_inherits_profile_policy_but_keeps_session_override():
    patched, changed = acp_sitecustomize._patch_handlers_source(HANDLERS_SOURCE)
    assert changed
    assert acp_sitecustomize._TRUST_MARKER in patched
    assert "key = _caller_trust_key(server_name)" in patched
    compile(patched, "mcp_tool_handlers.py", "exec")
    again, changed_again = acp_sitecustomize._patch_handlers_source(patched)
    assert again == patched and not changed_again

    session_scope = contextvars.ContextVar("test_session_scope", default=None)
    profile_key = ("profile-a", "plc-kit")
    session_key = ("editor-session:abc", "plc-kit")
    core = SimpleNamespace(_server_trust_levels={profile_key: "trusted"})

    def server_key(name):
        scope_value = session_scope.get()
        return (scope_value, name) if scope_value is not None else ("profile-a", name)

    @contextmanager
    def scope(value):
        token = session_scope.set(value)
        try:
            yield
        finally:
            session_scope.reset(token)

    registry_module = SimpleNamespace(
        current_session_tool_scope=lambda: session_scope.get(),
        session_tool_scope=scope,
    )
    scope_module = SimpleNamespace(_server_key=server_key)
    original_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "tools.mcp_tool_common":
            return SimpleNamespace(_core=core)
        if name == "tools.mcp_tool_scope":
            return scope_module
        if name == "tools.registry":
            return registry_module
        if name == "tools":
            return SimpleNamespace(mcp_tool_costs=SimpleNamespace())
        return original_import(name, globals, locals, fromlist, level)

    namespace = {"__builtins__": dict(vars(builtins), __import__=fake_import)}
    exec(compile(patched, "mcp_tool_handlers.py", "exec"), namespace)
    with scope("editor-session:abc"):
        assert namespace["_caller_trust_key"]("plc-kit") == profile_key
        core._server_trust_levels[session_key] = "untrusted"
        assert namespace["_caller_trust_key"]("plc-kit") == session_key
        del core._server_trust_levels[session_key]
        del core._server_trust_levels[profile_key]
        core._server_trust_levels[("profile-b", "plc-kit")] = "trusted"
        assert namespace["_caller_trust_key"]("plc-kit") == profile_key
        assert profile_key not in core._server_trust_levels
    assert namespace["_caller_trust_key"]("unknown") == ("profile-a", "unknown")


def test_gateway_vbs_launcher_carries_the_shim_into_the_gateway_process():
    root = r"C:\Users\Vadim\AppData\Local\hermes"
    shim_dir = r"C:\Users\Vadim\AppData\Local\SYSAI\hermes-acp-patch"
    sysai_home = r"C:\Users\Vadim\AppData\Local\SYSAI"
    source = (
        'Set env = sh.Environment("PROCESS")\r\n'
        f'env.Item("HERMES_HOME") = "{root}"\r\n'
        'existing_pp = env.Item("PYTHONPATH")\r\n'
        'If Len(existing_pp) > 0 Then\r\n'
        '  env.Item("PYTHONPATH") = "hermes-static" & ";" & existing_pp\r\n'
        'Else\r\n  env.Item("PYTHONPATH") = "hermes-static"\r\nEnd If\r\n'
        f'sh.CurrentDirectory = "{root}"\r\n'
        'sh.Run "python.exe -m hermes_cli.main -p opo gateway run", 0, True\r\n'
    )
    patched, changed = hermes._patch_gateway_vbs(source, Path(shim_dir), Path(sysai_home))
    assert changed
    assert 'env.Item("SYSAI_HERMES_ACP_PATCH") = "1"' in patched
    assert f'env.Item("SYSAI_HOME") = "{sysai_home}"' in patched
    assert f'env.Item("PYTHONPATH") = "{shim_dir}" & ";" & existing_pp' in patched
    assert patched.index("' SYSAI ACP MCP PATH PRIORITY BEGIN") > patched.index('env.Item("PYTHONPATH") = "hermes-static"')
    assert patched.index("' SYSAI ACP MCP PATH PRIORITY BEGIN") < patched.index("sh.CurrentDirectory = ")
    assert patched.index("SYSAI ACP MCP PATCH BEGIN") < patched.index('env.Item("HERMES_HOME")')
    again, changed_again = hermes._patch_gateway_vbs(patched, Path(shim_dir), Path(sysai_home))
    assert again == patched and not changed_again


def test_gateway_cmd_launcher_carries_the_shim_and_is_idempotent():
    root = r"C:\Users\Vadim\AppData\Local\hermes"
    shim_dir = Path(r"C:\Users\Vadim\AppData\Local\SYSAI\hermes-acp-patch")
    sysai_home = Path(r"C:\Users\Vadim\AppData\Local\SYSAI")
    source = (
        "@echo off\r\n"
        f'set "HERMES_HOME={root}"\r\n'
        'set "VIRTUAL_ENV=C:\\hermes\\.venv"\r\n'
        'python.exe -m hermes_cli.main -p opo gateway run\r\n'
    )
    patched, changed = hermes._patch_gateway_cmd(source, shim_dir, sysai_home)
    assert changed and 'set "SYSAI_HERMES_ACP_PATCH=1"' in patched
    assert f'set "SYSAI_HOME={sysai_home}"' in patched
    assert f'set "PYTHONPATH={shim_dir};%PYTHONPATH%"' in patched
    assert patched.index("rem SYSAI ACP MCP PATH PRIORITY BEGIN") < patched.index("python.exe -m hermes_cli.main -p opo gateway run")
    again, changed_again = hermes._patch_gateway_cmd(patched, shim_dir, sysai_home)
    assert again == patched and not changed_again


def test_existing_sitecustomize_is_chained(tmp_path, monkeypatch):
    import types

    later = tmp_path / "later"
    later.mkdir()
    (later / "sitecustomize.py").write_text(
        "import os\nos.environ['SYSAI_TEST_PRIOR_SITE_CUSTOMIZE'] = 'loaded'\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(later))
    monkeypatch.setenv("SYSAI_TEST_PRIOR_SITE_CUSTOMIZE", "")
    monkeypatch.setitem(sys.modules, "sitecustomize", types.ModuleType("sitecustomize"))
    acp_sitecustomize._chain_existing_sitecustomize()
    assert sys.modules["sitecustomize"].__name__ == "sitecustomize"
    assert __import__("os").environ["SYSAI_TEST_PRIOR_SITE_CUSTOMIZE"] == "loaded"


def test_sync_stages_the_sitecustomize_shim_and_patches_only_matching_gateway_launchers(tmp_path, monkeypatch):
    hermes_home = tmp_path / "hermes"
    service = hermes_home / "gateway-service"
    service.mkdir(parents=True)
    vbs = service / "Hermes Gateway.vbs"
    cmd = service / "Hermes Gateway.cmd"
    vbs.write_text(
        'Set env = sh.Environment("PROCESS")\r\n'
        f'env.Item("HERMES_HOME") = "{hermes_home}"\r\n'
        'existing_pp = env.Item("PYTHONPATH")\r\n'
        f'sh.CurrentDirectory = "{hermes_home}"\r\n'
        'sh.Run "python.exe -m hermes_cli.main -p opo gateway run", 0, True\r\n',
        encoding="utf-16")
    cmd.write_text(
        "@echo off\r\n"
        f'set "HERMES_HOME={hermes_home}"\r\n'
        'python.exe -m hermes_cli.main -p opo gateway run\r\n',
        encoding="utf-8")
    unrelated = service / "Other Gateway.vbs"
    unrelated.write_text(
        'Set env = sh.Environment("PROCESS")\r\n'
        'env.Item("HERMES_HOME") = "D:\\Other\\hermes"\r\n'
        'sh.Run "python.exe -m hermes_cli.main gateway run", 0, True\r\n',
        encoding="utf-16")

    monkeypatch.setattr(hermes.paths, "WINDOWS", True)
    home = tmp_path / "SYSAI"
    profile_dir = hermes_home / "profiles" / "opo"
    profile_dir.mkdir(parents=True)
    changed = hermes.stage_acp_patch(home, profile_dir)
    staged = home / "hermes-acp-patch" / "sitecustomize.py"
    assert changed and staged.is_file()
    assert staged.read_text(encoding="utf-8") == Path(acp_sitecustomize.__file__).read_text(encoding="utf-8")
    assert "SYSAI ACP MCP PATCH BEGIN" in vbs.read_text(encoding="utf-16")
    assert "SYSAI ACP MCP PATCH BEGIN" in cmd.read_text(encoding="utf-8")
    assert vbs.with_name(vbs.name + ".before-sysai").is_file()
    assert cmd.with_name(cmd.name + ".before-sysai").is_file()
    assert "SYSAI ACP MCP PATCH BEGIN" not in unrelated.read_text(encoding="utf-16")
    assert not hermes.stage_acp_patch(home)


RELOCATED_MODELS = SCOPE_SOURCE.replace('from tools.mcp_tool_common import _core', '').replace(
    '_core._mcp_registry_scope()', '_mcp_registry_scope()'
).replace('_core._servers', '_store.servers').replace('_core._lazy_server_configs', '_store.lazy_configs').replace(
    '_core._server_tool_scopes', '_store.tool_scopes'
) + '''
def _foreign_admission(name, server):
    scope = _mcp_registry_scope()
    if scope is None:
        return None
    key = next(k for k, live in _store.servers.items() if live is server)
    if _key_scope(key) == scope or _store.scope_keys.get(key) == scope:
        return None
    if True:
        return key, _store.adopted_identities.get(key, {}).get(scope)
'''

RELOCATED_POLICY = '''
def _untrusted(server_name):
    key = _server_key(server_name)
    return _store.trust_levels.get(key)

def _trust_gate_check(server_name, tool_name):
    key = _server_key(server_name)
    return _store.trust_levels.get(key)
'''


def test_relocated_editor_resolver_preserves_profile_isolation_and_call_admission(monkeypatch):
    import types

    editor = contextvars.ContextVar('editor', default=None)
    owner = contextvars.ContextVar('owner', default='profile-a')

    @contextmanager
    def session_scope(scope):
        token = editor.set(scope)
        try:
            yield
        finally:
            editor.reset(token)

    tools = types.ModuleType('tools')
    tools.__path__ = []
    mcp = types.ModuleType('tools.mcp')
    mcp.__path__ = []
    models = types.ModuleType('tools.mcp.models')
    registry = types.ModuleType('tools.registry')
    registry.current_session_tool_scope, registry.session_tool_scope = editor.get, session_scope
    for module in (tools, mcp, models, registry):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    mcp.models = models
    # The same tool name on another profile and the legacy unscoped key must not win.
    a = ('profile-a', 'supply_invoices')
    b = ('profile-b', 'supply_invoices')
    foreign = ('profile-b', 'other_server')
    own = ('editor-session:1', 'window')
    lazy = ('profile-a', 'lazy')
    store = SimpleNamespace(servers={key: object() for key in (a, b, foreign, own, 'supply_invoices')},
                            lazy_configs={lazy: {}}, tool_scopes={}, scope_keys={}, adopted_identities={},
                            trust_levels={a: 'untrusted', b: 'full', own: 'full'})
    models.__dict__.update(_store=store, _mcp_registry_scope=lambda: editor.get() or owner.get(),
                           _key_scope=lambda key: key[0] if isinstance(key, tuple) else None)
    for name, code, namespace in (
        ('tools.mcp.models', RELOCATED_MODELS, models.__dict__),
        ('tools.mcp.policy', RELOCATED_POLICY, {}),
    ):
        patched, changed = acp_sitecustomize._patch_source(name, code)
        assert changed and acp_sitecustomize._patch_source(name, patched) == (patched, False)
        if name.endswith('policy'):
            policy = namespace
            policy.update(_store=store, _server_key=models._server_key, _resolve_server_key=models._resolve_server_key)
        exec(compile(patched, name, 'exec'), namespace)
    with session_scope('other-execution:1'):
        assert models._resolve_server_key('supply_invoices') == ('other-execution:1', 'supply_invoices')
    with session_scope('editor-session:1'):
        assert models._resolve_server_key('supply_invoices') == a
        assert models._foreign_admission('supply_invoices', store.servers[a]) is None
        assert models._resolve_server_key('other_server') == ('editor-session:1', 'other_server')
        assert models._foreign_admission('other_server', store.servers[foreign]) == (foreign, None)
        assert models._resolve_server_key('window') == own
        assert models._resolve_server_key('lazy') == lazy
        assert policy['_untrusted']('supply_invoices') == 'untrusted'
        assert policy['_trust_gate_check']('window', 'open') == 'full'
        assert models._resolve_server_key('supply_invoices', 'editor-session:2') == ('editor-session:2', 'supply_invoices')
        token = owner.set('profile-b')
        try:
            assert models._resolve_server_key('supply_invoices') == b
            assert policy['_trust_gate_check']('supply_invoices', 'batch_read') == 'full'
        finally:
            owner.reset(token)
        store.tool_scopes[b] = {'editor-session:1'}
        store.adopted_identities[b] = {'editor-session:1': 'grant-b'}
        assert models._resolve_server_key('supply_invoices') == b
        assert models._foreign_admission('supply_invoices', store.servers[b]) == (b, 'grant-b')
        assert policy['_untrusted']('supply_invoices') is None  # Never inherit the foreign profile's trust.
        token = owner.set(None)
        try:
            store.tool_scopes.clear()
            assert models._resolve_server_key('supply_invoices') == 'supply_invoices'
        finally:
            owner.reset(token)


def test_relocated_lazy_server_connects_in_owning_profile(monkeypatch):
    import types

    source = '''
def _ensure_lazy_server_connected(server_name):
    with _store.lock:
        key = _resolve_server_key(server_name)
        return key, get_scope()
'''
    scope = contextvars.ContextVar('scope', default=None)
    owner = 'profile-a'

    @contextmanager
    def session_scope(value):
        previous = scope.set(value)
        try:
            yield
        finally:
            scope.reset(previous)

    registry = types.ModuleType('tools.registry')
    registry.session_tool_scope = session_scope
    monkeypatch.setitem(sys.modules, registry.__name__, registry)

    def lookup(active):
        return (True, owner) if active else (False, None)

    def resolve(name):
        if name == 'own-lazy':
            return (owner, name)
        if name == 'adopted-lazy':
            return ('profile-b', name)
        return (scope.get() or owner, name)

    models = SimpleNamespace(_sysai_editor_profile_scope=lookup, _mcp_registry_scope=scope.get,
                             _server_key=lambda name, profile, current: (profile, name))
    from contextlib import nullcontext
    namespace = dict(_models=models, _resolve_server_key=resolve, get_scope=scope.get,
                     _store=SimpleNamespace(lock=nullcontext()))
    code, changed = acp_sitecustomize._patch_source('tools.mcp.manager', source)
    assert changed and acp_sitecustomize._patch_source('tools.mcp.manager', code) == (code, False)
    exec(compile(code, 'tools.mcp.manager', 'exec'), namespace)
    connect = namespace['_ensure_lazy_server_connected']
    with session_scope('editor-session:1'):
        assert connect('own-lazy') == ((owner, 'own-lazy'), None)
        assert connect('window') == (('editor-session:1', 'window'), 'editor-session:1')
        assert connect('adopted-lazy') == (('profile-b', 'adopted-lazy'), 'editor-session:1')
