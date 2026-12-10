"""Deterministic Machine Expert ST drafts from executable engineering contracts.

This emitter does not compile, qualify donors, or deploy to a controller.
"""

from contextlib import ExitStack
import os
from pathlib import Path, PurePosixPath
import re


class DraftError(ValueError):
    """The contract or output location cannot safely be emitted."""


_ARTIFACT_COMPONENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]*')


def _artifact_paths(files):
    paths = sorted(files)
    seen = set()
    for name in paths:
        path = PurePosixPath(name)
        if (not path.parts or str(path) != name or
                any(not _ARTIFACT_COMPONENT.fullmatch(part) for part in path.parts)):
            raise DraftError(f'Invalid artifact path: {name!r}')
        key = name.lower()
        if key in seen:
            raise DraftError(f'Duplicate artifact path: {name!r}')
        seen.add(key)
    for name in paths:
        if any(str(parent).lower() in seen for parent in PurePosixPath(name).parents):
            raise DraftError(f'Artifact path collides with a directory: {name!r}')

    return paths


def _write_new(files: dict[str, bytes], out_dir) -> tuple[str, ...]:
    """Write pre-rendered files into a fresh directory, never reuse an output root."""
    paths = _artifact_paths(files)
    root = Path(out_dir)
    try:
        root.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise DraftError(f'Draft output directory already exists: {root}') from exc
    for name in paths:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as handle:
            handle.write(files[name])
    return tuple(paths)



def _write_reviewed_new(files, parent_fd, leaf):
    """Create a private fresh tree relative to an already verified directory."""
    paths = _artifact_paths(files)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        def new_directory(parent, name):
            os.mkdir(name, 0o700, dir_fd=parent)
            fd = os.open(name, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        try:
            dirs = {(): new_directory(parent_fd, leaf)}
        except FileExistsError as exc:
            raise DraftError(f'Draft output directory already exists: {leaf}') from exc
        for name in paths:
            parts = PurePosixPath(name).parts
            for depth in range(1, len(parts)):
                key = parts[:depth]
                if key not in dirs:
                    dirs[key] = new_directory(dirs[key[:-1]], key[-1])
            fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=dirs[parts[:-1]])
            with os.fdopen(fd, 'wb') as handle:
                handle.write(files[name])
    return tuple(paths)


# ST consumes logical assertions, not physical channel polarity. A caller must
# supply mode and restart images explicitly; neither is derived from vendor state.
_MARK = '// GENERATED POLICY DRAFT — not donor replay, compiled, or deployment approved\n'
_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,62}')
_FIXED = {'Mode': 'USINT', 'Restart': 'USINT', 'ManualStart': 'BOOL',
          'AutoStart': 'BOOL', 'Reset': 'BOOL'}
_RESULTS = {'DriveCommand': 'BOOL', 'FaultLatched': 'BOOL'}


def _identifier(value):
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise DraftError(f'Invalid IEC identifier: {value!r}')
    # Reject common IEC reserved words and Windows device paths.
    if value.upper() in set('PROGRAM FUNCTION FUNCTION_BLOCK END_PROGRAM END_FUNCTION END_FUNCTION_BLOCK VAR VAR_INPUT VAR_OUTPUT VAR_GLOBAL VAR_TEMP VAR_IN_OUT END_VAR IF THEN ELSE ELSIF END_IF CASE OF END_CASE WHILE DO END_WHILE FOR TO BY END_FOR REPEAT UNTIL END_REPEAT RETURN EXIT AND OR XOR NOT MOD TRUE FALSE BOOL BYTE WORD DWORD LWORD SINT USINT INT UINT DINT UDINT LINT ULINT REAL LREAL TIME DATE STRING WSTRING TYPE END_TYPE STRUCT END_STRUCT ARRAY AT RETAIN CONSTANT CON PRN AUX NUL'.split()) or re.fullmatch(r'(COM|LPT)[1-9]', value.upper()):
        raise DraftError(f'Reserved identifier: {value!r}')
    return value


def _sample_name(name):
    stem = 'RunFb_' + name
    if len(stem) <= 63:
        return stem
    from hashlib import sha256
    suffix = sha256(name.lower().encode('ascii')).hexdigest()[:16]
    return f'{stem[:46]}_{suffix}'


def _object(obj, *keys):
    if type(obj) is not dict or obj.keys() != set(keys):
        raise DraftError(f'Expected exactly these fields: {", ".join(keys)}')
    return obj


def _sequence(value):
    if type(value) is not list or not value:
        raise DraftError('Expected a nonempty list')
    return value


def _validator():
    import importlib.util
    import sys
    name = '_sysai_contractgen_executable_contracts'
    if name not in sys.modules:
        here = Path(__file__).resolve().parent
        path = here.parent / 'plc-mechanisms/executable_contracts.py'
        # Source checkouts use the sibling runtime. Installed tools ship an
        # exact copy; use it only when the source candidate does not exist.
        try:
            path.lstat()
        except FileNotFoundError:
            path = here / '_contract_runtime/executable_contracts.py'
        except OSError as exc:
            raise DraftError('Executable contract validator is unavailable') from exc
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            if not callable(getattr(module, 'validate_contract', None)):
                raise ImportError('Executable contract validator is missing validate_contract')
        except Exception as exc:
            # A partially imported runtime must never remain usable.
            sys.modules.pop(name, None)
            raise DraftError('Executable contract validator is unavailable') from exc
    return sys.modules[name].validate_contract


def _validate_policy(contract, validate, name):
    checked = validate(contract)
    if not checked['runnable']:
        issues = checked['errors'] + checked['blockers']
        raise DraftError(f'{name}: contract not runnable: ' + ', '.join(f'{i["path"]}: {i["code"]}' for i in issues))
    if contract['origin']['kind'] != 'specified_policy' or contract['family'] not in ('conveyor', 'bucket-elevator'):
        raise DraftError(f'{name}: only specified conveyor/elevator policies are supported')
    profile = contract['profile']
    if profile not in ('single_drive', 'single_drive_feedback'):
        raise DraftError(f'{name}: unsupported drive profile')
    p = contract['policy']
    supported = dict(authority='selected_start_all_stop', startup='fresh_edge_after_ready',
                     stop='immediate', fault='latch_until_reset', reset='clear_only_when_inactive',
                     permit_loss='drop_and_require_fresh_edge', mode_change='drop_and_require_fresh_edge',
                     run_retention='never')
    if (p.keys() != supported.keys() | {'warm_fault', 'cold_fault', 'start_delay_ms', 'feedback_timeout_ms'}
            or any(p[k] != v for k, v in supported.items())
            or any(p[k] not in ('retain', 'clear') for k in ('warm_fault', 'cold_fault'))):
        raise DraftError(f'{name}: unsupported policy')
    for key in ('start_delay_ms', 'feedback_timeout_ms'):
        if p[key] is not None and p[key] > 4294967295:
            raise DraftError(f'{name}: {key} exceeds UDINT')
    return profile == 'single_drive_feedback'


def _json(value):
    import json
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def _vars(kind, declarations):
    return f'{kind}\n' + ''.join(f'    {n} : {t};\n' for n, t in declarations.items()) + 'END_VAR\n'


def _fb_inputs(feedback):
    inputs = dict(_FIXED, StopAsserted='BOOL', Permitted='BOOL', PhysicalFault='BOOL',
                  ScanMs='UDINT', DelayMs='UDINT', ClearWarm='BOOL', ClearCold='BOOL')
    if feedback:
        inputs.update(Feedback='BOOL', TimeoutMs='UDINT')
    return inputs


def _fb(name, feedback):
    inputs = _fb_inputs(feedback)
    state = dict(phase='USINT', prevMode='USINT', prevManual='BOOL', prevAuto='BOOL',
                 prevReset='BOOL', prevReady='BOOL', delayElapsed='UDINT', feedbackElapsed='UDINT',
                 inhibit='BOOL', faultNow='BOOL', wasFaulted='BOOL', readyNow='BOOL')
    monitor = '''IF NOT inhibit AND NOT faultNow AND NOT FaultLatched AND (phase = 2) AND NOT Feedback THEN
    IF ScanMs >= TimeoutMs - feedbackElapsed THEN
        feedbackElapsed := TimeoutMs;
        faultNow := TRUE;
    ELSE
        feedbackElapsed := feedbackElapsed + ScanMs;
    END_IF;
ELSE
    feedbackElapsed := 0;
END_IF;
''' if feedback else ''
    return (_MARK + f'FUNCTION_BLOCK {name}\n' + _vars('VAR_INPUT', inputs) +
            _vars('VAR_OUTPUT', _RESULTS) + _vars('VAR', state) + '''
(* Mode: 0 off, 1 manual, 2 auto. Restart: 0 none, 1 warm, 2 cold. *)
wasFaulted := phase = 3;
IF Restart <> 0 THEN
    IF ((Restart = 1) AND ClearWarm) OR ((Restart = 2) AND ClearCold) THEN
        FaultLatched := FALSE;
    END_IF;
    phase := 0;
    delayElapsed := 0;
    feedbackElapsed := 0;
END_IF;
inhibit := (Restart <> 0) OR (Mode <> prevMode) OR ((Mode <> 1) AND (Mode <> 2)) OR StopAsserted OR NOT Permitted;
faultNow := PhysicalFault;
''' + monitor + '''IF faultNow THEN
    FaultLatched := TRUE;
ELSIF Reset AND NOT prevReset AND (Restart = 0) THEN
    FaultLatched := FALSE;
END_IF;
readyNow := ((Mode = 1) OR (Mode = 2)) AND NOT StopAsserted AND Permitted AND NOT FaultLatched AND NOT Reset;
IF inhibit OR FaultLatched OR Reset OR wasFaulted THEN
    IF FaultLatched THEN phase := 3; ELSE phase := 0; END_IF;
    delayElapsed := 0;
    feedbackElapsed := 0;
ELSIF phase = 1 THEN
    IF ScanMs >= DelayMs - delayElapsed THEN
        delayElapsed := DelayMs;
        phase := 2;
    ELSE
        delayElapsed := delayElapsed + ScanMs;
    END_IF;
ELSIF (phase = 0) AND prevReady THEN
    IF ((Mode = 1) AND ManualStart AND NOT prevManual) OR ((Mode = 2) AND AutoStart AND NOT prevAuto) THEN
        IF DelayMs = 0 THEN phase := 2; ELSE phase := 1; END_IF;
    END_IF;
END_IF;
DriveCommand := phase = 2;
prevMode := Mode;
prevManual := ManualStart;
prevAuto := AutoStart;
prevReset := Reset;
prevReady := readyNow;
''')


def require_fixed_period(scans, period_ms):
    """Reject trace durations outside the draft's fixed-cycle comparison domain.

    This does not replace runtime scan validation or establish target equivalence.
    """
    if type(period_ms) is not int or not 1 <= period_ms <= 2147483647:
        raise DraftError('Invalid cyclic task period')
    for i, scan in enumerate(_sequence(scans)):
        duration = scan.get('duration_ms') if type(scan) is dict else None
        if type(duration) is not int or duration != period_ms:
            raise DraftError(f'Scan {i}: duration_ms must equal fixed task period {period_ms} ms')


def _input_binding(value, typ):
    """Return the declared symbol and whether to negate its Boolean value."""
    if typ == 'BOOL' and type(value) is dict:
        _object(value, 'symbol', 'invert')
        if type(value['invert']) is not bool:
            raise DraftError('Boolean binding invert must be a bool')
        return _identifier(value['symbol']), value['invert']
    return _identifier(value), False


def _check_roles(name, inputs, feedback):
    required = {}

    def require(binding, logical):
        symbol, invert = binding
        raw = logical ^ invert
        if symbol in required and required[symbol] != raw:
            raise DraftError(f'{name}: contradictory logical bindings: {symbol}')
        required[symbol] = raw

    for group, logical in [('permits', True), ('stops', False), ('faults', False)]:
        for binding in inputs[group].values():
            require(binding, logical)
    require(inputs['Reset'], False)
    if all(inputs[pin][0] in required for pin in ('ManualStart', 'AutoStart')):
        raise DraftError(f'{name}: neither start edge can coexist with readiness')
    if feedback:
        symbol, invert = inputs['Feedback']
        if symbol in required and required[symbol] == invert:
            raise DraftError(f'{name}: asserted feedback contradicts healthy running')


def _running_permit_order(instances, edges):
    """Order one cyclic task by exact producer dependencies; no external signal."""
    by_name = {row['name']: row for row in instances}
    incoming = {name: {} for name in by_name}
    for consumer, producer, permit in edges:
        if consumer == producer or consumer not in by_name or producer not in by_name:
            raise DraftError('Running permit requires distinct endpoints in the same cyclic task')
        if permit in incoming[consumer] or permit not in by_name[consumer]['contract']['signals']['permits']:
            raise DraftError('Running permit needs a distinct consumer permit')
        if by_name[producer]['contract']['profile'] != 'single_drive_feedback':
            raise DraftError('Running permit producer requires reviewed physical feedback')
        incoming[consumer][permit] = producer
    remaining = list(by_name)
    order = []
    while remaining:
        ready = next((name for name in remaining if all(p in order for p in incoming[name].values())), None)
        if ready is None:
            raise DraftError('Running permit dependency cycle')
        order.append(ready)
        remaining.remove(ready)
    if len(by_name) != len(instances):
        raise DraftError('Duplicate running permit instance')
    return [by_name[name] for name in order], incoming


def render(project, *, reviewed_running_permits=()):
    """Render a closed project envelope as relative paths and UTF-8 bytes.

    Each instance owns a runtime contract and explicit logical bindings. BOOL
    inputs allow an identifier or a closed {symbol, invert} expression. Task
    period_ms is the explicit draft scan duration, *not* measured execution time.
    Call require_fixed_period before comparing an interpreter trace to this draft.
    No physical hardware, retain-memory configuration, or vendor build is inferred.
    """
    return _render(project, reviewed_running_permits, 'ST', _st_body)


def _render(project, reviewed_running_permits, adapter_language, emit_body):
    """Render validated binding and schedule IR for a Machine Expert adapter."""
    def check_target(target, language):
        if target == 'Haiwell Happy' and language == 'ST':
            raise DraftError('Haiwell Happy does not support ST')
        if target not in ('Machine Expert', 'Haiwell Happy'):
            raise DraftError(f'Unsupported target: {target!r}')
        if language == 'LD' and adapter_language == 'ST':
            raise DraftError('LD draft serialization is unavailable')
        if language != adapter_language or target != 'Machine Expert':
            raise DraftError(f'Unsupported draft language: {language!r}')

    files = {}
    for ir in _binding_schedule(project, reviewed_running_permits, check_target):
        cid, target, language = ir['id'], ir['target'], ir['language']
        for fb_type, (_, profile) in ir['fb_types'].items():
            files[f'{cid}/FB/{fb_type}.st'] = _fb(fb_type, profile == 'single_drive_feedback').encode('utf-8')
        for program, locals_, calls in ir['programs']:
            files[f'{cid}/Programs/{program}.st'] = (_MARK + f'PROGRAM {program}\n' + _vars('VAR', locals_) +
                                                    '\n' + emit_body(calls)).encode('utf-8')
        for gvl, declarations in [('ContractInputs', ir['inputs']), ('ContractOutputs', ir['outputs'])]:
            files[f'{cid}/IO/{gvl}.st'] = (_MARK + _vars('VAR_GLOBAL', declarations)).encode('utf-8')
        files[f'{cid}/project.json'] = _json(dict(name=cid, controller=cid, tasks=ir['tasks'], generated=True))
        files[f'{cid}/draft.json'] = _json(dict(generated=True, status='draft', origin='specified_policy',
            target=target, language=language, reviewed_running_permits=list(reviewed_running_permits), compiled=False, donor_equivalence='not_established',
            engineering_qualified=False, deployment_approved=False, instances=ir['audit'],
            qualification_gaps=['No vendor compilation or verification', 'No physical channel/polarity mapping',
                                'Restart inputs and fault retention require target commissioning evidence',
                                'Fixed cyclic period substitutes for elapsed scan duration',
                                'No donor replay or equivalence established']))
    return dict(sorted(files.items()))


def _binding_schedule(project, reviewed_running_permits, check_target):
    """Validate bindings, task order and contract policy without emitting source."""
    _object(project, 'controllers')
    if reviewed_running_permits and (len(project['controllers']) != 1 or
                                      len(project['controllers'][0]['tasks']) != 1):
        raise DraftError('Running permits currently require one PLC and one cyclic task')
    validate = _validator()
    controller_names = set()
    for controller in _sequence(project['controllers']):
        _object(controller, 'id', 'target', 'language', 'tasks')
        cid = _identifier(controller['id'])
        if cid.lower() in controller_names:
            raise DraftError(f'Duplicate controller: {cid}')
        controller_names.add(cid.lower())
        target, language = controller['target'], controller['language']
        check_target(target, language)
        names = {'contractinputs', 'contractoutputs'}
        variables, outputs, fb_types, tasks, audit = {}, {}, {}, [], []
        enum_roles, programs = {}, []

        def claim(name):
            key = name.lower()
            if key in names:
                raise DraftError(f'Duplicate controller symbol: {name}')
            names.add(key)

        def bind(name, typ, output=False):
            _identifier(name)
            if not output and variables.get(name) == typ:
                return f'ContractInputs.{name}'
            claim(name)
            (outputs if output else variables)[name] = typ
            return f'Contract{"Outputs" if output else "Inputs"}.{name}'

        for task in _sequence(controller['tasks']):
            _object(task, 'name', 'program', 'period_ms', 'priority', 'instances')
            tname, program = _identifier(task['name']), _identifier(task['program'])
            claim(tname)
            claim(program)
            period, priority = task['period_ms'], task['priority']
            if type(period) is not int or not 1 <= period <= 2147483647 or type(priority) is not int or not 0 <= priority <= 31:
                raise DraftError('Invalid cyclic task period or priority')
            tasks.append(dict(name=tname, pous=[program], interval=f'{period}ms', priority=priority))
            locals_, calls = {}, []
            instances = _sequence(task['instances'])
            running = {}
            incoming = {}
            if reviewed_running_permits:
                instances, incoming = _running_permit_order(instances, reviewed_running_permits)
            producers_used = {p for producers in incoming.values() for p in producers.values()}
            for inst in instances:
                _object(inst, 'name', 'fb_type', 'contract', 'inputs', 'results')
                name, fb_type = _identifier(inst['name']), _identifier(inst['fb_type'])
                claim(name)
                contract = inst['contract']
                feedback = _validate_policy(contract, validate, name)
                signature = (contract['family'], contract['profile'])
                if fb_type not in fb_types:
                    claim(fb_type)
                    fb_types[fb_type] = signature
                elif fb_types[fb_type] != signature:
                    raise DraftError(f'{fb_type}: conflicting FB types')
                locals_[name] = fb_type
                fixed = dict(_FIXED, Feedback='BOOL') if feedback else _FIXED
                inputs = _object(inst['inputs'], *fixed, 'stops', 'permits', 'faults')
                normalized = {pin: _input_binding(inputs[pin], typ) for pin, typ in fixed.items()}
                # Mode and Restart share an IEC representation, not a meaning.
                # In particular, manual/auto (1/2) would request warm/cold restart.
                for pin in ('Mode', 'Restart'):
                    symbol, _ = normalized[pin]
                    prior_role, prior_instance = enum_roles.setdefault(symbol.lower(), (pin, name))
                    if prior_role != pin:
                        raise DraftError(f'{name}/{pin}: contradictory logical bindings: {symbol} '
                                         f'is already bound to {prior_instance}/{prior_role}; '
                                         'Mode and Restart require separate symbols')

                def expression(binding, typ):
                    symbol, invert = binding
                    ref = bind(symbol, typ)
                    return ('not' if invert else 'var', ref) if typ == 'BOOL' else ('value', ref, typ)

                args = {pin: expression(normalized[pin], typ) for pin, typ in fixed.items()}
                for group, pin, op in [('stops', 'StopAsserted', 'or'), ('permits', 'Permitted', 'and'), ('faults', 'PhysicalFault', 'or')]:
                    ids = contract['signals'][group]
                    group_bindings = _object(inputs[group], *ids)
                    normalized[group] = {i: _input_binding(group_bindings[i], 'BOOL') for i in ids}
                    terms = []
                    for i in ids:
                        term = expression(normalized[group][i], 'BOOL')
                        if group == 'permits' and (producer := incoming.get(name, {}).get(i)) is not None:
                            term = ('and', [term, running[producer]])
                        terms.append(term)
                    args[pin] = (op, terms)
                _check_roles(name, normalized, feedback)
                if name in producers_used:
                    # Sample the same assertion used by the producer FB once.
                    sampled = _sample_name(name)
                    claim(sampled)
                    locals_[sampled] = 'BOOL'
                    calls.append(('sample', sampled, args['Feedback']))
                    args['Feedback'] = ('var', sampled)
                    running[name] = ('and', [('var', f'{name}.DriveCommand'), ('var', sampled)])
                p = contract['policy']
                args.update(ScanMs=('value', f'UDINT#{period}', 'UDINT'),
                            DelayMs=('value', f'UDINT#{p["start_delay_ms"]}', 'UDINT'),
                            ClearWarm=('const', p['warm_fault'] == 'clear'), ClearCold=('const', p['cold_fault'] == 'clear'))
                if feedback:
                    args['TimeoutMs'] = ('value', f'UDINT#{p["feedback_timeout_ms"]}', 'UDINT')
                result = _object(inst['results'], *_RESULTS)
                outputs_bound = {pin: bind(result[pin], typ, output=True) for pin, typ in _RESULTS.items()}
                calls.append(('call', name, fb_type, args, _fb_inputs(feedback), outputs_bound))
                audit.append(dict(task=tname, program=program, timing=dict(kind='fixed_task_period',
                                  duration_ms=period, requires_matching_trace_durations=True), **inst))
            programs.append((program, locals_, calls))
        yield dict(id=cid, target=target, language=language, inputs=variables, outputs=outputs,
                   fb_types=fb_types, tasks=tasks, programs=programs, audit=audit)


def _st_expr(expr):
    kind, *values = expr
    if kind == 'not':
        return 'NOT ' + values[0]
    if kind == 'const':
        return str(values[0]).upper()
    if kind in ('and', 'or'):
        return '(' + f' {kind.upper()} '.join(_st_expr(t) for t in values[0]) + ')'
    return values[0]


def _st_body(operations):
    lines = []
    for kind, name, *args in operations:
        if kind == 'sample':
            lines.append(f'{name} := {_st_expr(args[0])};\n')
        else:
            _, inputs, _, outputs = args
            lines.append(f'{name}(' + ', '.join(f'{pin} := {_st_expr(expr)}' for pin, expr in inputs.items()) + ');\n')
            lines.extend(f'{dest} := {name}.{pin};\n' for pin, dest in outputs.items())
    return ''.join(lines)


def generate(project, out_dir):
    """Render fully before writing; never overwrite an existing output root."""
    return _write_new(render(project), out_dir)
