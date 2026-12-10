"""Offline Machine Expert packaging of ST contracts. Not vendor build evidence."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

import mekit
import plcbuild
import plccontractgen
import plcproj
import plctpl


class NativeError(ValueError):
    """A unit cannot be packaged without losing engineering claims."""


_MODEL = re.compile(r'[A-Za-z0-9]+(?:/U)?', re.IGNORECASE)


def _model(value):
    if not isinstance(value, str) or not _MODEL.fullmatch(value):
        raise NativeError(f'Expected a single hardware model, got {value!r}')
    return plctpl.model(value)


def _hardware(path, cpu, modules):
    have = plctpl.describe(str(path))
    if (not have['order_known'] or plctpl.model(have['controller']) != cpu or
            [plctpl.model(m) for m in have['modules']] != modules):
        raise NativeError(f'Native hardware mismatch: expected {cpu} + {modules}, '
                          f'found {have["controller"]} + {have["modules"]}')


def _claims(rows, source, native):
    """Resolve labels and identifiers to one unambiguous physical channel each."""
    if not isinstance(rows, list) or not rows:
        raise NativeError('Explicit nonempty io_map required')
    gvl_direction = {'contractinputs': 'input', 'contractoutputs': 'output'}
    symbols = {f'{v["scope"]}.{v["name"]}'.lower(): (v['type'], gvl_direction[v['scope'].lower()])
               for v in source.variables() if v['scope_kind'] == 'gvl' and v['scope'].lower() in gvl_direction}
    apps = native.applications()
    if len(apps) != 1:
        raise NativeError('Expected exactly one Machine Expert application')
    app = apps[0].name
    channels = native.io_channels()
    used_variables = set()
    expected = {}
    bindings = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'device', 'channel', 'variable'} or
                any(not isinstance(v, str) or not v or v.strip() != v for v in row.values())):
            raise NativeError(f'Invalid I/O claim: {row!r}')
        name = row['variable'].lower()
        typ, direction = symbols.get(name, (None, None))
        choices = [c for c in channels if c['device'].lower() == row['device'].lower() and
                   row['channel'].lower() in (c['channel'].lower(), c['id'].lower())]
        if len(choices) != 1:
            raise NativeError(f'Missing or ambiguous I/O channel: {row["device"]}.{row["channel"]}')
        c = choices[0]
        if typ != 'BOOL' or str(c['type']).upper() != 'BOOL' or c['direction'] != direction:
            raise NativeError(f'Expected a declared BOOL and matching I/O direction: {row!r}')
        key = (c['path'], c['id'])
        if key in expected or name in used_variables:
            raise NativeError(f'Duplicate I/O channel or variable: {row!r}')
        used_variables.add(name)
        qualified = f'{app}.{row["variable"]}'
        expected[key] = (qualified, False)
        bindings.append(dict(row, variable=qualified))
    return bindings, expected


def _tasks(project):
    return sorted((t['name'], t['kind'], t['priority'], t['interval'], tuple(t['pous'])) for t in project.tasks)


def _unit(source, spec, staging, target):
    if (not isinstance(spec, dict) or not {'model', 'modules', 'io_map'} <= spec.keys() or
            spec.keys() - {'model', 'modules', 'io_map', 'template_file'} or not isinstance(spec['modules'], list)):
        raise NativeError('Expected model, ordered modules, io_map, and optional template_file')
    cpu, modules = _model(spec['model']), [_model(m) for m in spec['modules']]
    source.controller = ' + '.join([spec['model'], *spec['modules']])
    partial = []
    if 'template_file' in spec:
        template = Path(spec['template_file']).resolve(strict=True)
        if not template.is_file() or template.suffix.lower() != '.project':
            raise NativeError('Expected a native .project template')
        origin = {'kind': 'template', 'name': template.name}
    else:
        template = staging / f'{target.stem}-kit.project'
        kit = mekit.compose(cpu, modules, str(template))
        partial = kit['partial']
        origin = {'kind': 'kit'}
    origin['sha256'] = hashlib.sha256(template.read_bytes()).hexdigest()
    _hardware(template, cpu, modules)
    bindings, expected = _claims(spec['io_map'], source, plcproj.open_project(str(template)))
    issues = [i['text'] for i in source.check() if i['level'] == 'error']
    if issues:
        raise NativeError(f'Source checks failed: {issues}')
    result = plcproj.create(source, str(template), str(target), io_mode='clear', io_map=bindings)
    if result['verify'] or result['io_bind']['failed']:
        raise NativeError(f'Native assembly discrepancies: {result["verify"] + result["io_bind"]["failed"]}')
    _hardware(target, cpu, modules)
    reopened = plcproj.open_project(str(target))
    back = plcproj.model(reopened)
    if _tasks(back) != _tasks(source):
        raise NativeError('Cyclic tasks did not survive native readback')
    held = [((c['path'], c['id']), (c['variable'], c['new_variable'])) for c in reopened.io_channels() if c['variable']]
    if len(held) != len(expected) or dict(held) != expected:
        raise NativeError('I/O bindings did not survive native readback exactly')
    return dict(path=target.name, model=cpu, modules=modules, template=origin, kit_partial_channels=partial,
                io_map=bindings, sha256=hashlib.sha256(target.read_bytes()).hexdigest())


def package(project, engineering, out_dir):
    """Package a contract envelope as one .project per unit in a fresh directory.

    engineering: {unit_id: {model, modules: [...], io_map: [ claims ],
                            template_file?: native project path}}.
    A claim has device name, channel label/identifier and GVL-qualified variable
    (e.g. ContractInputs.BeltLocal). Only explicit BOOL bindings are supported;
    not every contract symbol is physical. This validates supplied claims, not
    their completeness against field wiring, polarity, or commissioning needs.
    """
    output = Path(out_dir)
    if output.exists() or output.is_symlink():
        raise NativeError(f'Output already exists: {output}')
    files = plccontractgen.render(project)
    ids = sorted(unit['id'] for unit in project['controllers'])
    if not ids or not isinstance(engineering, dict) or set(engineering) != set(ids):
        raise NativeError('Engineering metadata must match every contract unit exactly')
    with tempfile.TemporaryDirectory(prefix='contract-native-') as scratch:
        root = Path(scratch)
        draft = root / 'draft'
        plccontractgen._write_new(files, draft)
        native_dir = root / 'native'
        native_dir.mkdir()
        manifest = {'target': 'Machine Expert', 'assembly': 'offline_readback_verified',
                    'compilation': 'not_run', 'units': {}}
        for uid in ids:
            try:
                source = plcbuild.load_dir(str(draft / uid))
                manifest['units'][uid] = _unit(source, engineering[uid], root, native_dir / f'{uid}.project')
            except (ValueError, OSError, TypeError) as exc:
                raise NativeError(f'{uid}: {exc}') from exc
        # Create exclusively, only once every unit has passed its readback.
        try:
            output.mkdir()
        except OSError as exc:
            raise NativeError(f'Cannot create output: {output}') from exc
        try:
            for row in manifest['units'].values():
                shutil.copyfile(native_dir / row['path'], output / row['path'])
            (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        except BaseException:
            shutil.rmtree(output)
            raise
    return manifest
