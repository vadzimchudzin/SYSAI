"""Private offline running-permit proof over read-back LD, not vendor execution."""
import json

import pytest

from test_hub_seed_plc_contract_gen import _instance
from test_plc_implementation_plan import run_trace
from test_plc_reviewed_haiwell_feedback_adapter import _feedback_fixture
from test_plc_reviewed_haiwell_timing import _simulate
from test_plc_reviewed_me_ld import _scan as _me_scan
import plccontractgen as gen
import plcreviewedhaiwell as hh


def _dependency(consumer, producer, permit='enable', relationship='confirmed-running'):
    return dict(consumer=consumer, producer=producer, permit=permit, relationship=relationship)


def _fixture(*, delay=0, chain=False):
    project, config, timing = _feedback_fixture(delay=delay, timeout=20)
    task = project['controllers'][0]['tasks'][0]
    consumer = _instance('Tail', chain)
    consumer['contract']['policy'].update(start_delay_ms=0, warm_fault='clear')
    config['addresses'].update({f'Tail{suffix}': f'M{i}' for i, suffix in enumerate(
        ('Manual', 'Auto', 'Reset', 'Local', 'Remote', 'Enable', 'Trip', 'Drive', 'Alarm'), 20)})
    consumer['inputs']['stops']['local'] = dict(symbol='TailLocal', invert=True)
    task['instances'].insert(0, consumer)  # Deliberately reverse dependency order.
    dependencies = [_dependency('Tail', 'Belt')]
    approvals = [('Tail', 'Belt', 'enable')]
    samples = {'Belt': 'M40'}
    if chain:
        end = _instance('End')
        end['contract']['policy'].update(start_delay_ms=0, warm_fault='clear')
        config['addresses'].update({f'End{suffix}': f'M{i}' for i, suffix in enumerate(
            ('Manual', 'Auto', 'Reset', 'Local', 'Remote', 'Enable', 'Trip', 'Drive', 'Alarm'), 50)})
        config['addresses']['TailFeedback'] = 'M29'
        timing['instances']['Tail'] = dict(monitor_bit='M98', feedback_remaining_ms_word='V10')
        task['instances'].insert(0, end)
        dependencies.append(_dependency('End', 'Tail'))
        approvals.append(('End', 'Tail', 'enable'))
        samples['Tail'] = 'M41'
    config['scratch_bits'] = [f'M{i}' for i in range(120, 120 + 11 * len(task['instances']))]
    return project, dict(dependencies=dependencies, reviewed_running_permits=approvals,
                         feedback_sample_bits=samples, native_config=config, offline_timing=timing)


def _decode(project, kwargs):
    files = hh._render_offline_running_permits(project, **kwargs)
    assert set(files) == {'offline-running-permit.gpc', 'offline-running-permit.json'}
    reopened = hh._gpcprog().read(files['offline-running-permit.gpc'])
    assert reopened['complete']
    block, = reopened['blocks']
    manifest = json.loads(files['offline-running-permit.json'])
    assert manifest['schema'] == 'sysai.haiwell.offline-running-permit.v1'
    assert manifest['status'] == 'offline_proof'
    for key in ('compiled', 'deployment_approved', 'engineering_qualified', 'native_feedback_qualified',
                'native_clock_qualified', 'native_retention_qualified'):
        assert manifest[key] is False
    return block['networks'], manifest


def _scan(*, start=False, auto=False, permit=True, stop=False, fault=False,
          feedback=None, reset=False, restart='none', elapsed=10, mode='manual'):
    return dict(duration_ms=elapsed, restart=restart, mode=mode, manual_start=start,
                auto_start=auto, reset=reset, stops=dict(local=stop, remote=False),
                permits=dict(enable=permit), faults=dict(trip=fault), feedback=feedback)


def _step(networks, mem, producer, consumer, *, sm2=False):
    mem.update(SM0=True, SM2=sm2,
               V0={'off': 0, 'manual': 1, 'auto': 2}[producer['mode']],
               V1={'none': 0, 'warm': 1, 'cold': 2}[producer['restart']], V2=producer['duration_ms'],
               X0=not producer['manual_start'], X1=producer['auto_start'], X2=not producer['reset'],
               X3=not producer['stops']['local'], X4=producer['stops']['remote'], M1=producer['permits']['enable'],
               X5=producer['faults']['trip'], M3=not producer['feedback'],
               M20=consumer['manual_start'], M21=consumer['auto_start'], M22=consumer['reset'],
               M23=not consumer['stops']['local'], M24=consumer['stops']['remote'], M25=consumer['permits']['enable'],
               M26=consumer['faults']['trip'])
    _simulate(networks, mem)
    return mem['Y0'], mem['M2'], mem['M27'], mem['M28']


@pytest.mark.parametrize('mode', ['manual', 'auto'])
@pytest.mark.parametrize('delay', [0, 10])
def test_decoded_trace_matches_current_scan_reference_and_never_self_starts(mode, delay):
    project, kwargs = _fixture(delay=delay)
    networks, manifest = _decode(project, kwargs)
    assert manifest['execution_order'] == ['Belt', 'Tail']
    assert networks[1] == ['LDI M3', 'OUT M40']
    assert [line for rung in networks for line in rung if 'M3' in line.split()] == ['LDI M3']
    assert [line for rung in networks for line in rung if line == 'ANDI M40']  # producer monitor
    gate = next(i for i, rung in enumerate(networks) if 'LD M25' in rung)
    assert networks[gate] == ['LD M25', 'LD Y0', 'LD M40', 'ANDB', 'ANDB', 'OUT M132']
    assert next(i for i, rung in enumerate(networks) if 'OUT Y0' in rung) < gate

    # Simultaneous requests at startup and on recovery cannot substitute for
    # a selected fresh edge after prior readiness. Physical enable remains separate.
    steps = [
        ({'restart': 'cold'}, False, True),
        ({'start': True}, True, True),
        ({}, True, True),
        ({'feedback': True}, True, True),
        ({'feedback': True}, False, True),
        ({'feedback': True}, True, True),     # consumer starts
        ({}, True, True),                    # feedback loss, producer still driven
        ({'feedback': True}, True, True),     # held request through restore
        ({'feedback': True}, False, True),
        ({'feedback': True}, True, False),    # physical permit still required
        ({'feedback': True}, False, True),
        ({'feedback': True}, True, True),     # consumer starts again
        ({'feedback': True, 'stop': True}, True, True),  # current drive off despite feedback
        ({'feedback': True}, True, True),
        ({'feedback': True, 'start': True}, True, True),
        ({'feedback': True}, True, True),
        ({'feedback': True}, False, True),
        ({'feedback': True}, True, True),
        ({}, True, True),
        ({}, True, True),                    # run feedback timeout
        ({'feedback': True, 'reset': True}, True, True),
        ({'feedback': True}, True, True),
    ]
    producer_scans, consumer_scans = [], []
    for options, request, enabled in steps:
        options = dict({'feedback': False}, **options)
        if mode == 'auto':
            options['auto'] = options.pop('start', False)
        producer_scans.append(_scan(mode=mode, **options))
        consumer_scans.append(_scan(mode=mode, start=request and mode == 'manual', auto=request and mode == 'auto',
                                    permit=enabled, restart=options.get('restart', 'none')))
    consumer, producer = project['controllers'][0]['tasks'][0]['instances']
    up = run_trace(producer['contract'], producer_scans)
    assert not up['scan_errors']
    up = [f['outputs'] for f in up['frames']]
    down = run_trace(consumer['contract'], [scan | {'permits': {'enable': scan['permits']['enable'] and
                     output['drive_command'] and ps['feedback']}}
                     for scan, output, ps in zip(consumer_scans, up, producer_scans, strict=True)])
    assert not down['scan_errors']
    down = [f['outputs'] for f in down['frames']]
    assert [i for i, v in enumerate(down) if v['drive_command']][:2] == [5, 11]
    assert up[6]['drive_command'] and not down[6]['drive_command']
    assert not up[12]['drive_command'] and not down[12]['drive_command']
    assert up[19]['fault_latched']
    mem = dict.fromkeys(kwargs['native_config']['scratch_bits'], True) | dict(
        Y0=True, M2=True, M27=True, M28=True, V4=1234, V5=1234, M40=True)
    for i, (ps, cs, u, d) in enumerate(zip(producer_scans, consumer_scans, up, down, strict=True)):
        assert _step(networks, mem, ps, cs, sm2=i == 0) == (
            u['drive_command'], u['fault_latched'], d['drive_command'], d['fault_latched']), i


def test_exact_38_scan_me_fixture_including_warm_retain_and_reversed_order():
    project, kwargs = _fixture(delay=10)
    tail, belt = project['controllers'][0]['tasks'][0]['instances']
    belt['contract']['policy']['warm_fault'] = 'retain'
    tail['contract']['policy'].update(warm_fault='retain', start_delay_ms=10)
    kwargs['offline_timing']['instances']['Tail'] = dict(eligible_bit='M99', remaining_ms_word='V9')
    kwargs['offline_retention'] = dict(schema='sysai.haiwell.offline-retention.v1', instances={
        'Belt': dict(retained_fault_input='V20', retained_fault_snapshot='V21', fault_state_bit='M200',
                     restore_pending_bit='M201'),
        'Tail': dict(retained_fault_input='V22', retained_fault_snapshot='V23', fault_state_bit='M202',
                     restore_pending_bit='M203'),
    })
    networks, _ = _decode(project, kwargs)
    # Same literals as test_native_network_and_reopened_st_fb_follow_reviewed_scan_policy.
    steps = [  # Lift input, Belt overrides, four expected wired outputs.
        (_me_scan(restart='cold', feedback=False), {}, (0, 0, 0, 0)),
        (_me_scan(start=True, feedback=False), {'start': True}, (0, 0, 0, 0)),
        (_me_scan(feedback=False), {'start': True}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),  # held through permit return
        (_me_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_me_scan(feedback=False), {}, (1, 0, 0, 0)),  # feedback alone removes permit before producer timeout
        (_me_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),  # permit restoration does not accept this edge
        (_me_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_me_scan(feedback=True), {'enable': False}, (1, 0, 0, 0)),  # physical permit still required
        (_me_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_me_scan(feedback=True, remote=True), {}, (0, 0, 0, 0)),  # producer stop in same scan
        (_me_scan(start=True, feedback=True), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True), {}, (0, 0, 0, 0)),
        (_me_scan(start=True, feedback=True), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True), {}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {'start': True}, (1, 0, 0, 0)),
        (_me_scan(feedback=True), {}, (1, 0, 1, 0)),
        (_me_scan(feedback=True), {'local': True}, (1, 0, 0, 0)),  # active-low local stop
        (_me_scan(feedback=False), {}, (1, 0, 0, 0)),
        (_me_scan(feedback=False), {}, (0, 1, 0, 0)),  # exact feedback timeout
        (_me_scan(feedback=True, reset=True, trip=True), {}, (0, 1, 0, 0)),
        (_me_scan(feedback=True, reset=True), {}, (0, 1, 0, 0)),  # held reset is not a fresh edge
        (_me_scan(feedback=True, restart='warm', start=True), {}, (0, 1, 0, 0)),
        (_me_scan(feedback=True, reset=True), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True, trip=True), {'trip': True}, (0, 1, 0, 1)),
        (_me_scan(feedback=True, restart='cold'), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True, mode='auto', auto=True), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True, mode='auto'), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True, mode='auto', auto=True), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True, mode='auto'), {}, (1, 0, 0, 0)),
        (_me_scan(feedback=True, mode='auto', restart='warm', auto=True), {}, (0, 0, 0, 0)),
        (_me_scan(feedback=True, mode='auto', auto=True), {}, (0, 0, 0, 0)),
    ]
    upstream = [row[0] for row in steps]
    downstream = [_me_scan(restart=lift['restart'], mode=lift['mode'], **overrides) for lift, overrides, _ in steps]
    expected = [row[2] for row in steps]

    def frames(contract, scans):
        result = run_trace(contract, scans)
        assert not result['scan_errors']
        return [(f['outputs']['drive_command'], f['outputs']['fault_latched']) for f in result['frames']]

    producer = frames(belt['contract'], upstream)
    consumer = frames(tail['contract'], [scan | {'permits': {'enable': scan['permits']['enable'] and
                      command and ps['feedback']}}
                      for scan, (command, _), ps in zip(downstream, producer, upstream, strict=True)])
    assert [u+d for u, d in zip(producer, consumer, strict=True)] == expected

    def scan_image(program):
        mem = dict.fromkeys(kwargs['native_config']['scratch_bits'], True) | dict(
            Y0=True, M2=True, M27=True, M28=True, V4=321, V5=321, V9=321,
            M40=True, V21=-1, V23=-1, M200=True, M202=True)
        observed = []
        for i, (ps, cs) in enumerate(zip(upstream, downstream, strict=True)):
            # Inject the pre-restart latch as an external harness would. At
            # logical RUN entry no earlier history exists in this fixture.
            if ps['restart'] != 'none':
                mem['V20'], mem['V22'] = (int(v) for v in (observed[-1][1::2] if i else (0, 0)))
            observed.append(_step(program, mem, ps, cs, sm2=i == 0))
        return observed

    assert scan_image(networks) == expected
    producer_start = next(i for i, rung in enumerate(networks) if 'OUT M120' in rung)
    consumer_start = next(i for i, rung in enumerate(networks) if 'OUT M131' in rung)
    reversed_order = networks[:producer_start] + networks[consumer_start:] + networks[producer_start:consumer_start]
    assert scan_image(reversed_order)[16] == (False, False, True, False)


def test_chain_captures_every_producer_before_any_call_and_composes_retention():
    project, kwargs = _fixture(chain=True)
    instances = project['controllers'][0]['tasks'][0]['instances']
    instances[-1]['contract']['policy']['warm_fault'] = 'retain'
    kwargs['offline_retention'] = dict(schema='sysai.haiwell.offline-retention.v1', instances={
        row['name']: dict(retained_fault_input=f'V{20+i*2}', retained_fault_snapshot=f'V{21+i*2}',
                          fault_state_bit=f'M{200+i*2}', restore_pending_bit=f'M{201+i*2}')
        for i, row in enumerate(instances)})
    networks, manifest = _decode(project, kwargs)
    assert manifest['execution_order'] == ['Belt', 'Tail', 'End']
    assert manifest['offline_retention'] == kwargs['offline_retention']
    assert networks[1:3] == [['LDI M3', 'OUT M40'], ['LD M29', 'OUT M41']]
    end_permit = next(i for i, rung in enumerate(networks) if 'LD M55' in rung)
    assert networks[end_permit] == ['LD M55', 'LD M27', 'LD M41', 'ANDB', 'ANDB', 'OUT M143']
    assert next(i for i, rung in enumerate(networks) if 'OUT M27' in rung) < end_permit
    mem = dict.fromkeys(kwargs['native_config']['scratch_bits'], True) | dict(
        Y0=True, M2=True, M27=True, M28=True, M57=True, M58=True, V4=0, V5=0, V10=0,
        M29=True, M50=False, M51=False, M52=False, M53=False, M54=False, M55=True, M56=False,
        V20=0, V21=0, V22=0, V23=0, V24=1, V25=0, M200=True, M202=True, M204=True)
    assert _step(networks, mem, _scan(restart='warm', feedback=True), _scan(), sm2=True) == (
        False, True, False, False)
    assert (mem['M57'], mem['M58'], mem['V25']) == (False, False, 1)


@pytest.mark.parametrize('case, error', [
    ('missing', 'exact declared'), ('extra', 'exact declared'), ('duplicate', 'Duplicate.*approval'),
    ('duplicate_request', 'Duplicate.*dependency'), ('relationship', 'relationship'),
    ('self', 'distinct endpoints'), ('unknown', 'distinct endpoints'), ('cycle', 'cycle'),
    ('same_pin', 'distinct consumer permit'), ('wrong_pin', 'distinct consumer permit'),
    ('cross_task', 'one logical cyclic task'), ('wrong_target', 'exact Haiwell Happy LD'),
    ('no_profile', 'reviewed physical feedback'), ('missing_sample', 'exactly these fields'),
    ('extra_sample', 'exactly these fields'), ('sample_collision', 'already reserved|overlap'),
    ('sample_area', 'not allowed|expected|requires'), ('no_timing', 'elapsed time'),
])
def test_rejects_unsupported_or_inexact_private_proof(case, error):
    project, kwargs = _fixture(chain=case in ('cycle', 'same_pin'))
    controller = project['controllers'][0]
    task = controller['tasks'][0]
    deps, approvals = kwargs['dependencies'], kwargs['reviewed_running_permits']
    samples = kwargs['feedback_sample_bits']
    if case == 'missing':
        approvals.clear()
    elif case == 'extra':
        approvals.append(('Belt', 'Tail', 'enable'))
    elif case == 'duplicate':
        approvals.extend(approvals[:])
    elif case == 'duplicate_request':
        deps.extend(deps[:])
    elif case == 'relationship':
        deps[0]['relationship'] = 'start-after'
    elif case in ('self', 'unknown', 'wrong_pin', 'no_profile'):
        consumer, producer, permit = {
            'self': ('Tail', 'Tail', 'enable'), 'unknown': ('Tail', 'Other', 'enable'),
            'wrong_pin': ('Tail', 'Belt', 'missing'), 'no_profile': ('Belt', 'Tail', 'enable'),
        }[case]
        deps[:] = [_dependency(consumer, producer, permit)]
        approvals[:] = [(consumer, producer, permit)]
        samples.clear()
        samples[producer] = 'M40'
    elif case in ('cycle', 'same_pin'):
        c, p = ('Belt', 'Tail') if case == 'cycle' else ('End', 'Belt')
        deps.append(_dependency(c, p))
        approvals.append((c, p, 'enable'))
    elif case == 'cross_task':
        ctl2 = task | {'name': 'Second', 'program': 'Side', 'instances': [task['instances'].pop()]}
        controller['tasks'].append(ctl2)
    elif case == 'wrong_target':
        controller['target'] = 'Machine Expert'
    elif case == 'missing_sample':
        samples.clear()
    elif case == 'extra_sample':
        samples['Tail'] = 'M41'
    elif case == 'sample_collision':
        samples['Belt'] = 'M3'
    elif case == 'sample_area':
        samples['Belt'] = 'X5'
    elif case == 'no_timing':
        kwargs.pop('offline_timing')
    with pytest.raises(gen.DraftError, match=error):
        hh._render_offline_running_permits(project, **kwargs)


def test_public_renderer_still_rejects_permits_before_feedback_policy():
    project, kwargs = _fixture()
    with pytest.raises(hh.HaiwellQualificationError, match='qualified feedback producer'):
        hh.render(project, native_config=kwargs['native_config'],
                  reviewed_running_permits=kwargs['reviewed_running_permits'])


@pytest.mark.parametrize('approvals', [None, 'Tail,Belt,enable', {}, ['Belt'],
                                      [['Tail', 'Belt', 'enable']], [('Tail', 'Belt')], [('Tail', 'Belt', [])],
                                      [('Tail', 'Belt', 'enable', 'extra')]])
def test_malformed_approval_rows_raise_draft_error(approvals):
    project, kwargs = _fixture()
    kwargs['reviewed_running_permits'] = approvals
    with pytest.raises(gen.DraftError, match='reviewed running permit triple|three nonempty strings'):
        hh._render_offline_running_permits(project, **kwargs)


def test_distinct_targets_on_consumer_are_conjoined_using_exact_contract_keys():
    project, kwargs = _fixture(chain=True)
    end = project['controllers'][0]['tasks'][0]['instances'][0]
    end['contract']['signals']['permits'] += ['lift.ready', 'plant-enable']
    end['inputs']['permits'].update({'lift.ready': {'symbol': 'LiftPermit', 'invert': True},
                                    'plant-enable': 'PlantPermit'})
    kwargs['native_config']['addresses'].update(LiftPermit='M59', PlantPermit='M60')
    kwargs['dependencies'].append(_dependency('End', 'Belt', 'lift.ready'))
    kwargs['reviewed_running_permits'].append(('End', 'Belt', 'lift.ready'))
    networks, _ = _decode(project, kwargs)
    gate, = (rung for rung in networks if 'OUT M143' in rung)
    assert gate == ['LD M55', 'LD M27', 'LD M41', 'ANDB', 'ANDB',
                    'LDI M59', 'LD Y0', 'LD M40', 'ANDB', 'ANDB', 'ANDB',
                    'LD M60', 'ANDB', 'OUT M143']
    for missing in (None, 'M55', 'M27', 'M41', 'M59', 'Y0', 'M40', 'M60'):
        mem = dict(M55=True, M27=True, M41=True, M59=False, Y0=True, M40=True, M60=True,
                   M2=False, V4=0)
        if missing is not None:
            mem[missing] = not mem[missing]
        _simulate([gate], mem)
        assert mem['M143'] is (missing is None)


@pytest.mark.parametrize('bit', ['M41', 'M112', 'M120', 'M27'])
def test_sample_addresses_exclude_other_samples_timing_scratch_and_outputs(bit):
    project, kwargs = _fixture(chain=True)
    kwargs['feedback_sample_bits']['Belt'] = bit
    with pytest.raises(gen.DraftError, match='already reserved|overlap'):
        hh._render_offline_running_permits(project, **kwargs)
