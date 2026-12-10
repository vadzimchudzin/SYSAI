"""Exercise the actual native LD archive with offline semantic scan traces.

The interpreter below supports only the generated ST FB subset; it is neither
an IEC compiler nor a simulation of vendor timing/retention. Test inputs are
logical scans, not connected devices. The interpreter and network runner read
only declarations/body and wiring from the reopened `.project`.
"""
import json
import operator
import re
from copy import deepcopy

import pytest

from test_hub_seed_plc_contract_gen import _controller, _instance

import mearchive as M
import meld
import meldtyped
import mekit
import meproject
import plcbuild
import plccontractgen as gen
import plcproj
import plcld
import plcreviewedmeld as ld
import plcst


POLICY = gen._validator().__globals__['run_trace']
EDGE = [('Belt', 'Lift', 'enable')]


def _begin():
    belt, lift = _instance('Belt'), _instance('Lift', True)
    belt['inputs']['stops']['local'] = {'symbol': 'BeltLocal', 'invert': True}
    lift['inputs']['Feedback'] = {'symbol': 'LiftFeedback', 'invert': True}
    return {'controllers': [dict(_controller('UnitA', belt, lift), language='LD')]}


def _assemble(tmp_path, project, edges=()):
    files = ld.render(project, reviewed_running_permits=edges)
    gen._write_new(files, tmp_path / 'source')
    cid = project['controllers'][0]['id']
    src = plcbuild.load_dir(tmp_path / 'source' / cid)
    assert src.check() == []
    src.controller = 'TM241CE40T'
    template, output = tmp_path / 'template.project', tmp_path / 'unit.project'
    mekit.compose(src.controller, [], str(template))
    report = plcproj.create(src, str(template), str(output), io_mode='clear')
    assert report['verify'] == []
    back = meproject.MEProject.open(output)
    node = next(n for n in back.objects() if n.name == 'Main')
    assert back.text(node)[1:] == (None, meld.T_LD)
    native_body = back.object(node)['Implementation']
    return files, src, back, native_body


def test_native_calls_preserve_formals_outputs_enable_flags_and_order(tmp_path):
    project = _begin()
    files, src, native, body = _assemble(tmp_path, project, EDGE)
    assert files == ld.render(project, reviewed_running_permits=EDGE)
    st_project = deepcopy(project)
    st_project['controllers'][0]['language'] = 'ST'
    st_files = gen.render(st_project, reviewed_running_permits=EDGE)
    for key in ('UnitA/FB/FB_Belt.st', 'UnitA/FB/FB_Lift.st', 'UnitA/IO/ContractInputs.st',
                'UnitA/IO/ContractOutputs.st', 'UnitA/project.json'):
        assert files[key] == st_files[key]
    manifest = json.loads(files['UnitA/draft.json'])
    assert manifest['language'] == 'LD' and manifest['target'] == 'Machine Expert'
    assert manifest['reviewed_running_permits'] == [['Belt', 'Lift', 'enable']]
    assert not manifest['compiled'] and not manifest['deployment_approved']
    source_ld = next(x['ladder'] for x in src.pous if x['name'] == 'Main')
    assert meldtyped.from_readback(meld.read(body)) == plcld.parse(source_ld)
    assert plcld.render(plcld.parse(source_ld)) == source_ld.strip()
    assert plcld.render(meld.read(body)) == source_ld.strip()
    assert [(t['pous'], t['interval'], t['priority']) for t in native.tasks()] == [(['Main'], '10ms', '15')]

    sample, lift, belt = [r['NetworkItems'] for r in body['NetworkList']]
    assert [i.type_guid for i in sample] == [meld.T_BRANCH, meld.T_ASSIGN]
    assert [i.type_guid for i in lift] == [meld.T_BOX]
    assert [i.type_guid for i in belt] == [meld.T_BOX]
    for name, call, program_type in [('Lift', lift[0], 'FB_Lift'), ('Belt', belt[0], 'FB_Belt')]:
        assert call['BoxType'] == program_type and call['Instance']['Operand'] == name
        assert call['Instance']['Type'] == program_type and call['Instance']['IsInstance']
        assert call['EN'] is call['ENO'] is False
        assert all(call.tags[call.names.index(k)] == (M.F_BOOL, None) for k in ('EN', 'ENO'))
        input_params = call['InputParam']
        assert list(input_params['Types'])[:2] == ['USINT', 'USINT']
        assert list(input_params['Names'])[:5] == ['Mode', 'Restart', 'ManualStart', 'AutoStart', 'Reset']
        input_nodes = dict(zip(input_params['Names'], call['InputItems']))
        for pin, typ, operand in [('Mode', 'USINT', 'ContractInputs.OperatingMode'),
                                  ('ScanMs', 'UDINT', 'UDINT#10'), ('ClearWarm', 'BOOL', 'FALSE')]:
            var = input_nodes[pin]['Operand']
            assert (var['Type'], var['Operand'], var['Boolean']) == (typ, operand, typ == 'BOOL')
        assert list(call['OutputParam']['Names']) == ['DriveCommand', 'FaultLatched']
        assert list(call['OutputParam']['Types']) == ['BOOL', 'BOOL']
        out_nodes = list(call['OutputItems']['OutputItems'])
        assert [(n['Operand'], n['Type'], n['LValue'], n['Boolean']) for n in out_nodes] == [
            (f'ContractOutputs.{name}Drive', 'BOOL', True, False),
            (f'ContractOutputs.{name}Alarm', 'BOOL', True, False)]
        assert out_nodes[0]['Id'] != out_nodes[1]['Id'] != call['Id']


def test_typed_output_hole_is_not_compacted_and_en_eno_are_not_inferred(tmp_path):
    _, _, _, body = _assemble(tmp_path, _begin(), EDGE)
    nets = meldtyped.from_readback(meld.read(body))
    spec = nets[-1]['call'][1]
    spec['outputs'][0] = None
    spec['output_types'][0] = ''
    native, _, _ = meld.build(plcld.parse(plcld.render(nets)))
    storage = M.SharedStorage()
    saved = M.Archive.parse(M.dump(native, storage), storage).root
    assert meldtyped.from_readback(meld.read(saved)) == nets
    last_call = saved['NetworkList'][-1]['NetworkItems'][0]
    slots = last_call['OutputItems']['OutputItems']
    assert slots[0] is None or slots[0].is_null
    assert slots[1]['Operand'] == 'ContractOutputs.BeltAlarm'
    # For generated policies an enable gate would let stops or faults go
    # unevaluated. Do not silently reinterpret an enabled-pin FB as unconditional.
    spec['en'] = True
    with pytest.raises(meldtyped.TypedLDError, match='EN/ENO'):
        meldtyped.dumps(nets)
    native_with_en, _, _ = meld.build(nets)
    raw = M.Archive.parse(M.dump(native_with_en, storage), storage).root
    assert meld.read(raw)[-1]['call'][1]['en'] is True
    assert meld.read(raw)[-1]['call'][1]['eno'] is False


def test_unsupported_target_policy_and_cross_task_permits_fail_closed():
    project = _begin()
    lift, belt = reversed(project['controllers'][0]['tasks'][0]['instances'])
    assert ld.validate_policy(lift['contract']) is None
    policy = deepcopy(lift['contract'])
    policy['policy']['start_delay_ms'] = 4294967296
    with pytest.raises(ValueError):
        ld.validate_policy(policy)
    for target, lang in [('Machine Expert', 'ST'), ('Haiwell Happy', 'LD')]:
        wrong = deepcopy(project)
        wrong['controllers'][0].update(target=target, language=lang)
        with pytest.raises(gen.DraftError):
            ld.render(wrong)
    with pytest.raises(gen.DraftError, match='same cyclic task'):
        ld.render(project, reviewed_running_permits=[('Belt', 'OtherPLC', 'enable')])
    with pytest.raises(gen.DraftError, match='physical feedback'):
        ld.render(project, reviewed_running_permits=[('Lift', 'Belt', 'enable')])
    project['controllers'][0]['tasks'].append(dict(name='Aux', program='AuxProg', period_ms=20, priority=20,
                                                   instances=[belt]))
    project['controllers'][0]['tasks'][0]['instances'] = [lift]
    with pytest.raises(gen.DraftError, match='one PLC and one cyclic task'):
        ld.render(project, reviewed_running_permits=EDGE)


class _ST:
    """Parse and run the narrow subset emitted inside the reopened ST FBs."""

    OPS = {'OR': (1, operator.or_), 'AND': (2, operator.and_),
           '=': (3, operator.eq), '<>': (3, operator.ne), '>=': (3, operator.ge),
           '+': (4, operator.add), '-': (4, operator.sub)}

    def __init__(self, code):
        code = re.sub(r'\(\*.*?\*\)', '', code, flags=re.S)
        tokens = r':=|<>|>=|[=()+;\-]|[A-Za-z_]\w*|\d+'
        assert not re.sub(tokens, '', code).strip(), code
        self.tokens = iter(re.findall(tokens, code))
        self.advance()
        self.code = self.statements({None})

    def advance(self, required=None):
        if required is not None:
            assert required == self.token, (required, self.token)
        self.token = next(self.tokens, None)

    def expr(self, min_prec=1):
        tok = self.token
        self.advance()
        if tok == '(':
            left = self.expr()
            self.advance(')')
        elif tok == 'NOT':
            inner = self.expr(5)
            left = lambda state: not inner(state)
        elif tok in ('TRUE', 'FALSE') or tok.isdecimal():
            left = lambda state: int(tok) if tok.isdecimal() else tok == 'TRUE'
        else:
            left = lambda state: state[tok]
        while self.token in self.OPS and self.OPS[self.token][0] >= min_prec:
            precedence, fn = self.OPS[self.token]
            self.advance()
            right = self.expr(precedence + 1)
            left = lambda state, l=left, r=right, f=fn: f(l(state), r(state))
        return left

    def statements(self, terminators):
        result = []
        while self.token not in terminators:
            assert self.token is not None
            if self.token == 'IF':
                branches = []
                while self.token in ('IF', 'ELSIF'):
                    self.advance()
                    condition = self.expr()
                    self.advance('THEN')
                    branches.append((condition, self.statements({'ELSE', 'ELSIF', 'END_IF'})))
                if self.token == 'ELSE':
                    self.advance()
                    branches.append((lambda _: True, self.statements({'END_IF'})))
                self.advance('END_IF')
                result.append((None, branches))
            else:
                var = self.token
                self.advance()
                self.advance(':=')
                result.append((var, self.expr()))
            self.advance(';')
        return result

    @staticmethod
    def run(statements, state):
        for var, value in statements:
            if var is not None:
                assert var in state
                state[var] = value(state)
            else:
                for condition, branch in value:
                    if condition(state):
                        _ST.run(branch, state)
                        break


def _native_frames(project, body, inputs, *, networks=None):
    nets = meldtyped.from_readback(meld.read(body)) if networks is None else networks
    programs = {}
    for node in project.objects():
        if node.name in ('FB_Lift', 'FB_Belt'):
            declaration, st, ladder = project.text(node)
            assert ladder == 'st' and st
            variables = plcst.parse_declaration(declaration)['vars']
            assert all(v['type'] in ('BOOL', 'USINT', 'UDINT') and not v['init'] for v in variables)
            programs[node.name] = (_ST(st).code, {v['name']: False if v['type'] == 'BOOL' else 0 for v in variables})
    volatile, states = {}, {}

    def eval_ld(expr):
        kind, value = expr[:2]
        if kind == 'var':
            return volatile.get(value, False) if '.' not in value or not value.startswith('ContractInputs.') else volatile[value]
        if kind == 'not':
            return not volatile[value]
        if kind == 'value':
            if value.startswith('UDINT#'):
                return int(value.split('#')[1])
            return volatile[value]
        if kind == 'const':
            return value
        if kind in ('and', 'or'):
            return (all if kind == 'and' else any)(map(eval_ld, value))
        raise AssertionError(expr)

    result = []
    for raw in inputs:
        volatile.update(raw)
        frame = {}
        for net in nets:
            if 'call' not in net:
                for coil in net['coils']:
                    volatile[coil['var']] = eval_ld(coil['expr'])
                continue
            _, call = net['call']
            assert call['en'] is call['eno'] is False
            code, defaults = programs[call['type']]
            instance = call['instance']
            state = states.setdefault(instance, defaults.copy())
            state.update(zip(call['pins'], map(eval_ld, call['inputs'])))
            _ST.run(code, state)
            for pin, destination in zip(call['out_pins'], call['outputs']):
                volatile[f'{instance}.{pin}'] = state[pin]
                frame[destination] = state[pin]
        result.append(frame)
    return result


def _scan(*, start=False, local=False, remote=False, restart='none', reset=False,
          trip=False, feedback=None, enable=True, mode='manual', auto=False):
    return dict(duration_ms=10, restart=restart, mode=mode, manual_start=start, auto_start=auto, reset=reset,
                stops=dict(local=local, remote=remote), permits=dict(enable=enable), faults=dict(trip=trip),
                feedback=feedback)


def _raw(lift, belt):
    values = dict(OperatingMode={'off': 0, 'manual': 1, 'auto': 2}[lift['mode']],
                  RestartImage={'none': 0, 'warm': 1, 'cold': 2}[lift['restart']],
                  LiftFeedback=not lift['feedback'])
    for name, row in (('Lift', lift), ('Belt', belt)):
        values.update({f'{name}{label}': val for label, val in [('Manual', row['manual_start']),
                       ('Auto', row['auto_start']), ('Reset', row['reset']),
                       ('Local', row['stops']['local'] ^ (name == 'Belt')), ('Remote', row['stops']['remote']),
                       ('Enable', row['permits']['enable']), ('Trip', row['faults']['trip'])]})
    return {f'ContractInputs.{k}': v for k, v in values.items()}


def test_native_network_and_reopened_st_fb_follow_reviewed_scan_policy(tmp_path):
    _, _, back, body = _assemble(tmp_path, _begin(), EDGE)
    steps = [  # Lift input, Belt overrides, four expected wired outputs.
        (_scan(restart='cold', feedback=False), {}, (0, 0, 0, 0)),
        (_scan(start=True, feedback=False), {'start': True}, (0, 0, 0, 0)),
        (_scan(feedback=False), {'start': True}, (1, 0, 0, 0)),
        (_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),  # held through permit return
        (_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_scan(feedback=False), {}, (1, 0, 0, 0)),  # feedback alone removes permit before producer timeout
        (_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),  # permit restoration does not accept this edge
        (_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_scan(feedback=True), {'enable': False}, (1, 0, 0, 0)),  # physical permit still required
        (_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_scan(feedback=True, remote=True), {}, (0, 0, 0, 0)),  # producer stop in same scan
        (_scan(start=True, feedback=True), {}, (0, 0, 0, 0)),
        (_scan(feedback=True), {}, (0, 0, 0, 0)),
        (_scan(start=True, feedback=True), {}, (0, 0, 0, 0)),
        (_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_scan(feedback=True), {'local': True}, (1, 0, 0, 0)),  # active-low local stop
        (_scan(feedback=False), {}, (1, 0, 0, 0)),
        (_scan(feedback=False), {}, (0, 1, 0, 0)),  # exact feedback timeout
        (_scan(feedback=True, reset=True, trip=True), {}, (0, 1, 0, 0)),
        (_scan(feedback=True, reset=True), {}, (0, 1, 0, 0)),  # held reset is not a fresh edge
        (_scan(feedback=True, restart='warm', start=True), {}, (0, 1, 0, 0)),
        (_scan(feedback=True, reset=True), {}, (0, 0, 0, 0)),
        (_scan(feedback=True, trip=True), {'trip': True}, (0, 1, 0, 1)),
        (_scan(feedback=True, restart='cold'), {}, (0, 0, 0, 0)),
        (_scan(feedback=True, mode='auto', auto=True), {}, (0, 0, 0, 0)),
        (_scan(feedback=True, mode='auto'), {}, (0, 0, 0, 0)),
        (_scan(feedback=True, mode='auto', auto=True), {}, (0, 0, 0, 0)),
        (_scan(feedback=True, mode='auto'), {}, (1, 0, 0, 0)),
        (_scan(feedback=True, mode='auto', restart='warm', auto=True), {}, (0, 0, 0, 0)),
        (_scan(feedback=True, mode='auto', auto=True), {}, (0, 0, 0, 0)),
    ]
    upstream = [row[0] for row in steps]
    downstream = [_scan(restart=lift['restart'], mode=lift['mode'], **overrides) for lift, overrides, _ in steps]
    raw = [_raw(lift, belt) for lift, belt in zip(upstream, downstream)]
    actual = _native_frames(back, body, raw)
    output_keys = [f'ContractOutputs.{n}' for n in ('LiftDrive', 'LiftAlarm', 'BeltDrive', 'BeltAlarm')]
    assert [tuple(row[k] for k in output_keys) for row in actual] == [row[2] for row in steps]

    def reference(name, scans):
        result = POLICY(_instance(name, name == 'Lift')['contract'], scans)
        assert result['scan_errors'] == []
        return [(f['outputs']['drive_command'], f['outputs']['fault_latched']) for f in result['frames']]

    lift_results = reference('Lift', upstream)
    for (drive, _), lift, belt in zip(lift_results, upstream, downstream):
        belt['permits']['enable'] &= drive and lift['feedback']
    belt_results = reference('Belt', downstream)
    assert [tuple(row[k] for k in output_keys) for row in actual] == [a + b for a, b in zip(lift_results, belt_results)]
    sample, lift, belt = meldtyped.from_readback(meld.read(body))
    assert _native_frames(back, body, raw, networks=[sample, belt, lift]) != actual  # late producer is observable


def test_event_template_cannot_masquerade_as_planned_cyclic_task(tmp_path):
    _, src, native, _ = _assemble(tmp_path, _begin(), EDGE)
    task = native.find('MAST', 'task')[0]
    obj = native.object(task)
    assert obj['Kindoftask'] == 'Cyclic'
    obj['Kindoftask'] = 'Event'
    obj['Event'] = 'Trigger'
    native.a.store(task.guid + '.object', obj)
    template = tmp_path / 'event.project'
    native.save(template)
    assert plcproj.load(str(template)).tasks[0]['kind'] == 'Event'
    assert plcproj._read_back(str(template), src)['verify'] == [
        'Task MAST: native kind, period, priority, or program order differs from plan']
    destination = tmp_path / 'rejected.project'
    with pytest.raises(plcproj.ProjectFileError, match='Task MAST: template kind Event differs from planned Cyclic'):
        plcproj.create(src, str(template), str(destination), io_mode='clear')
    assert not destination.exists()


def test_long_producer_has_deterministic_native_sample_name(tmp_path):
    project = _begin()
    long_name = 'Lift' + 'A' * 54
    other = 'Lift' + 'A' * 53 + 'B'
    project['controllers'][0]['tasks'][0]['instances'][1]['name'] = long_name
    edges = [('Belt', long_name, 'enable')]
    files, _, _, body = _assemble(tmp_path, project, edges)
    assert files == ld.render(project, reviewed_running_permits=edges)
    sample, producer, consumer = meldtyped.from_readback(meld.read(body))
    local = sample['coils'][0]['var']
    assert len(local) == 63 and local != gen._sample_name(other)
    assert producer['call'][1]['instance'] == long_name
    assert ('var', local) in producer['call'][1]['inputs']
    permit = consumer['call'][1]['inputs'][consumer['call'][1]['pins'].index('Permitted')]
    assert permit == ('and', [('var', 'ContractInputs.BeltEnable'),
                              ('and', [('var', f'{long_name}.DriveCommand'), ('var', local)])])
