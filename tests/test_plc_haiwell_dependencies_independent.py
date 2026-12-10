"""Private Haiwell running-permit proof: decode scan images, not adapter output.

This is offline evidence only: sampled inputs and elapsed time are injected,
not a demonstration of vendor runtime, physical I/O, or clock qualification.
"""
from collections import Counter
from copy import deepcopy
import json
from random import Random

import pytest

from test_hub_seed_plc_contract_gen import _controller, _instance
from test_plc_haiwell_feedback_independent import _feedback_instance, _timing, _write_feedback
from test_plc_haiwell_timer_independent import _decoded, _execute
from test_plc_reviewed_haiwell import _scan, gen, hh
from test_plc_reviewed_haiwell_independent import _write_inputs
from test_plc_reviewed_me_ld import _scan as _me_scan


def _plain(name):
    inst = _instance(name)
    inst['contract']['policy'].update(start_delay_ms=0, warm_fault='clear')
    return inst


def _rows(instances, script):
    """An explicit hand vector lists all commands and all alarms per scan."""
    for shared, stimuli, drives, alarms in script:
        images = {}
        for name, inst in instances.items():
            individual = dict(stimuli.get(name, {}))
            feedback = individual.pop('feedback', 'Feedback' in inst['inputs'])
            permit_overrides = individual.pop('permits', {})
            image = _scan(**shared, **individual)
            for permit in inst['inputs']['permits']:
                image['permits'].setdefault(permit, True)
            image['permits'].update(permit_overrides)
            if 'Feedback' in inst['inputs']:
                image['feedback'] = feedback
            images[name] = image
        yield images, {name: (name in drives, name in alarms) for name in instances}


def _reference(instances, rows, prerequisites):
    """Compose independent mechanism traces in a hand-selected DAG order.

    Feed the current producer's command plus normalized sampled feedback into
    the consumer's enable, never copy generator schedules or extracted IR.
    """
    run_trace = gen._validator().__globals__['run_trace']
    outputs = {}
    for name, producers in prerequisites.items():
        scans = []
        for index, (images, _) in enumerate(rows):
            image = deepcopy(images[name])
            for j, producer in enumerate(producers):
                image['permits'][_permit_label(j)] &= (
                    outputs[producer][index][0] and images[producer]['feedback']
                )
            scans.append(image)
        result = run_trace(instances[name]['contract'], scans)
        assert result['validation']['runnable'], result['validation']
        assert not result['scan_errors'], result['scan_errors']
        outputs[name] = [(frame['outputs']['drive_command'], frame['outputs']['fault_latched'])
                         for frame in result['frames']]
    return [{name: frames[i] for name, frames in outputs.items()} for i in range(len(rows))]


_PAIR = {'A': (), 'B': ('A',)}
_PAIR_SCRIPT = [
    ({'restart': 'cold'}, {}, '', ''),
    # Feedback alone cannot start B while A is idle.
    ({}, {'B': {'manual': True}}, '', ''),
    ({}, {}, '', ''),
    # A commands, but there is no physical feedback yet.
    ({}, {'A': {'manual': True, 'feedback': False}, 'B': {'manual': True}}, 'A', ''),
    # Permit becoming true cannot replay B's held start.
    ({}, {'B': {'manual': True}}, 'A', ''),
    ({}, {}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    # Feedback drops immediately, before A's 11ms watchdog expires.
    ({'duration_ms': 1}, {'A': {'feedback': False}, 'B': {'manual': True}}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'A', ''),
    ({}, {}, 'A', ''),
    # Valid upstream cannot override B's physical enable.
    ({}, {'B': {'manual': True, 'permit': False}}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'A', ''),
    ({}, {}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    ({}, {'B': {'permit': False}}, 'A', ''),
    ({}, {}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    # Stop the producer with feedback still present: no one-scan lag.
    ({}, {'A': {'stop': True}}, '', ''),
    ({}, {}, '', ''),
    # A starts with feedback. B synchronizes, then starts on the next scan.
    ({}, {'A': {'manual': True}}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    ({}, {'A': {'fault': True, 'reset': True}}, '', 'A'),
    ({}, {'A': {'reset': True}}, '', 'A'),
    ({}, {}, '', 'A'),
    ({}, {'A': {'reset': True}, 'B': {'manual': True}}, '', ''),
    ({}, {'B': {'manual': True}}, '', ''),
    ({}, {'A': {'manual': True}, 'B': {'manual': True}}, 'A', ''),
    ({}, {}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    # Reset of an already-running producer also removes the current permit.
    ({}, {'A': {'reset': True}}, '', ''),
    ({}, {}, '', ''),
    ({}, {'A': {'manual': True}}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    # Consumer reset and stop affect only the consumer.
    ({}, {'B': {'reset': True}}, 'A', ''),
    ({}, {}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    ({}, {'B': {'stop': True}}, 'A', ''),
    ({}, {}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    # Changing authority while both are running decommands both immediately.
    ({'mode': 'auto'}, {'A': {'auto': True}, 'B': {'auto': True}}, '', ''),
    ({'mode': 'auto'}, {'A': {'auto': True}, 'B': {'auto': True}}, '', ''),
    ({}, {}, '', ''),
    ({}, {'A': {'manual': True}}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    ({'restart': 'warm'}, {'A': {'manual': True}, 'B': {'manual': True}}, '', ''),
    ({}, {'A': {'manual': True}, 'B': {'manual': True}}, '', ''),
]

_DELAY_SCRIPT = [
    ({'restart': 'cold'}, {}, '', ''),
    ({'duration_ms': 40}, {'A': {'manual': True}, 'B': {'manual': True}}, '', ''),
    ({'duration_ms': 6}, {}, '', ''),
    # B gets its ready image as A's delay completes, then a fresh edge.
    ({'duration_ms': 1}, {}, 'A', ''),
    ({}, {'B': {'manual': True}}, 'AB', ''),
    ({'duration_ms': 10}, {'A': {'feedback': False}}, 'A', ''),
    ({'duration_ms': 1}, {'A': {'feedback': False}}, '', 'A'),
    ({}, {'A': {'reset': True}, 'B': {'manual': True}}, '', ''),
]

_DAG = {'A': (), 'E': (), 'B': ('A',), 'C': ('B',), 'D': ('A', 'B', 'E')}
_DAG_SCRIPT = [
    ({'restart': 'cold'}, {}, '', ''),
    ({}, {name: {'manual': True} for name in 'AE'}, 'AE', ''),
    ({}, {'B': {'manual': True}}, 'ABE', ''),
    ({}, {name: {'manual': True} for name in 'CD'}, 'ABCDE', ''),
    # E alone can veto D, without touching the chain or either other producer.
    ({'duration_ms': 1}, {'E': {'feedback': False}}, 'ABCE', ''),
    ({}, {}, 'ABCE', ''),
    ({}, {'D': {'manual': True}}, 'ABCDE', ''),
    # A different physical permit remains a gate even on a multi-parent join.
    ({}, {'D': {'permits': {'enable_2': False}}}, 'ABCE', ''),
    ({}, {}, 'ABCE', ''),
    ({}, {'D': {'manual': True}}, 'ABCDE', ''),
    # One loss propagates through B to C and D in the same scan.
    ({'duration_ms': 1}, {'A': {'feedback': False}}, 'AE', ''),
    ({}, {}, 'AE', ''),
    ({}, {'B': {'manual': True}}, 'ABE', ''),
    ({}, {name: {'manual': True} for name in 'CD'}, 'ABCDE', ''),
    ({'duration_ms': 1}, {'B': {'feedback': False}}, 'ABE', ''),
    ({}, {}, 'ABE', ''),
    ({}, {'C': {'manual': True}, 'D': {'manual': True}}, 'ABCDE', ''),
    ({}, {'B': {'stop': True}}, 'AE', ''),
]


def _permit_label(i):
    return 'enable' if not i else f'enable_{i + 1}'


def _instances(prerequisites, *, delay=0, inverted=False):
    producers = {producer for upstream in prerequisites.values() for producer in upstream}
    result = {}
    for name, upstream in prerequisites.items():
        inst = (_feedback_instance(name, delay=delay if name == 'A' else 0, inverted=inverted)
                if name in producers else _plain(name))
        for j in range(1, len(upstream)):
            permit = _permit_label(j)
            inst['contract']['signals']['permits'].append(permit)
            inst['inputs']['permits'][permit] = f'{name}Enable{j + 1}'
        result[name] = inst
    return result


@pytest.mark.parametrize('prerequisites,delay,script', [
    pytest.param(_PAIR, 0, _PAIR_SCRIPT, id='feedback-physical-permit-stop-fault-reset'),
    pytest.param(_PAIR, 7, _DELAY_SCRIPT, id='start-delay-and-watchdog'),
    pytest.param(_DAG, 0, _DAG_SCRIPT, id='chain-fanout-join'),
])
def test_hand_vectors_match_independently_composed_mechanisms(prerequisites, delay, script):
    instances = _instances(prerequisites, delay=delay)
    rows = list(_rows(instances, script))
    assert _reference(instances, rows, prerequisites) == [expected for _, expected in rows]


def _site(instances, *, reverse=False):
    """Bind sampled feedback to distinct physical input points."""
    ctl = _controller('Cabinet', *(reversed(list(instances.values())) if reverse else instances.values()))
    ctl.update(target='Haiwell Happy', language='LD')
    points = {'OperatingMode': 'V0', 'RestartImage': 'V1'}
    x = iter(f'X{i}' for i in range(36))
    y = iter(f'Y{i}' for i in range(24))
    m = iter(f'M{i}' for i in range(1, 100))
    for inst in instances.values():
        inputs = inst['inputs']
        if 'Feedback' in inputs:
            binding = inputs['Feedback']
            points[binding['symbol'] if isinstance(binding, dict) else binding] = next(x)
    for inst in instances.values():
        inputs = inst['inputs']
        for pin in ('ManualStart', 'AutoStart', 'Reset'):
            points[inputs[pin]] = next(m)
        for group in ('stops', 'faults'):
            for symbol in inputs[group].values():
                points[symbol['symbol'] if isinstance(symbol, dict) else symbol] = next(x)
        for binding in inputs['permits'].values():
            symbol = binding['symbol'] if isinstance(binding, dict) else binding
            points[symbol] = next(x)
        points[inst['results']['DriveCommand']] = next(y)
        points[inst['results']['FaultLatched']] = next(m)
    config = dict(cpu='T60S0T', modules=[], addresses=points,
                  scratch_bits=[f'M{i}' for i in range(200, 200 + 11 * len(instances))])
    return {'controllers': [ctl]}, config


def _drive_edges(prerequisites):
    return tuple((consumer, producer, _permit_label(j))
                 for consumer, producers in prerequisites.items()
                 for j, producer in enumerate(producers))


class _ScanMemory(dict):
    def __init__(self, initialized, tracked):
        super().__init__(initialized)
        self.tracked = set(tracked)
        self.reads = Counter()
        self.writes = Counter()

    def __getitem__(self, address):
        if address in self.tracked:
            self.reads[address] += 1
        return super().__getitem__(address)

    def __setitem__(self, address, value):
        if address in self.tracked:
            self.writes[address] += 1
        super().__setitem__(address, value)


def _raw_feedback_points(instances, addresses):
    for inst in instances.values():
        if (binding := inst['inputs'].get('Feedback')) is not None:
            yield addresses[binding['symbol'] if isinstance(binding, dict) else binding]


def _replay(networks, instances, rows, config, timing, *, initialized=(), before_scan=None):
    addresses = config['addresses']
    feedback_points = list(_raw_feedback_points(instances, addresses))
    elapsed = timing['elapsed_ms_input']
    tracked_inputs = [elapsed, *feedback_points]
    dirty = dict.fromkeys(config['scratch_bits'], True)
    dirty[timing['elapsed_ms_snapshot']] = 0x8000
    for inst in instances.values():
        for symbol in inst['results'].values():
            dirty[addresses[symbol]] = True
        for address in timing['instances'].get(inst['name'], {}).values():
            dirty[address] = 0x7fff if address.startswith('V') else True
    dirty.update(initialized)
    memory = _ScanMemory(dirty, tracked_inputs)
    observed_frames = []
    for i, (images, _) in enumerate(rows):
        common = next(iter(images.values()))
        memory.update(SM0=True, SM2=i == 0, V0={'manual': 1, 'auto': 2, 'off': 0}[common['mode']],
                      V1={'none': 0, 'warm': 1, 'cold': 2}[common['restart']])
        memory[elapsed] = common['duration_ms'] & 0xffff
        for name, inst in instances.items():
            _write_inputs(memory, images[name], inst, addresses)
            _write_feedback(memory, images[name], inst, addresses)
        if before_scan is not None:
            before_scan(i, memory)
        memory.reads.clear()
        memory.writes.clear()
        _execute(networks, memory)
        observed = {name: tuple(memory[addresses[inst['results'][key]]]
                                for key in ('DriveCommand', 'FaultLatched'))
                    for name, inst in instances.items()}
        observed_frames.append(observed)
        assert not memory.writes, (i, 'IL must not overwrite the sampled inputs', memory.writes)
        assert memory.reads == Counter(tracked_inputs), (i, memory.reads)
    return observed_frames


# Exact fixed-10 ms scan fixture from test_plc_reviewed_me_ld.py. The literal
# results are checked against both the decoded LD and independent composition.
_ME_STEPS = [  # Lift input, Belt overrides, four expected wired outputs.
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


_ME_EDGES = {'Lift': (), 'Belt': ('Lift',)}


def _exact_me_fixture():
    lift, belt = _instance('Lift', True), _instance('Belt')
    lift['inputs']['Feedback'] = {'symbol': 'LiftFeedback', 'invert': True}
    belt['inputs']['stops']['local'] = {'symbol': 'BeltLocal', 'invert': True}
    instances = {inst['name']: inst for inst in (lift, belt)}
    rows = [({'Lift': producer, 'Belt': _me_scan(restart=producer['restart'], mode=producer['mode'], **overrides)},
             {'Lift': tuple(bool(v) for v in expected[:2]), 'Belt': tuple(bool(v) for v in expected[2:])})
            for producer, overrides, expected in _ME_STEPS]
    assert len(rows) == 38
    return instances, rows


def _retention(instances):
    return dict(schema='sysai.haiwell.offline-retention.v1', instances={
        name: dict(retained_fault_input=f'V{40 + 2*i}', retained_fault_snapshot=f'V{41 + 2*i}',
                   fault_state_bit=f'M{180 + i}', restore_pending_bit=f'M{190 + i}')
        for i, name in enumerate(instances)
    })


def _retention_image(retention):
    # Explicit handoff words for fixture scans 1, 29, 32 and 37, respectively.
    # No output from the system under test is used as the input oracle.
    words = {1: (0, 0), 29: (1, 0), 32: (1, 1), 37: (0, 0)}
    bindings = retention['instances']
    initialized = {address: True if address.startswith('M') else 0x7fff
                   for binding in bindings.values() for address in binding.values()}

    def inject(i, memory):
        for name, value in zip(('Lift', 'Belt'), words.get(i + 1, (0x8000, 0x8000)), strict=True):
            memory[bindings[name]['retained_fault_input']] = value
    return initialized, inject


def _assert_frames(actual, rows):
    assert len(actual) == len(rows)
    for i, (outputs, (images, expected)) in enumerate(zip(actual, rows, strict=True)):
        assert outputs == expected, (f'scan {i + 1}', images, outputs, expected)


def _late_lift(networks, config):
    """Reorder readback only: [prefix,sample,Lift,Belt] -> [prefix,sample,Belt,Lift]."""
    points = config['addresses']
    at_sample, = [i for i, rung in enumerate(networks) if f'LDI {points["LiftFeedback"]}' in rung]
    at_lift, = [i for i, rung in enumerate(networks) if f'LD {points["LiftLocal"]}' in rung]
    at_belt, = [i for i, rung in enumerate(networks) if f'LDI {points["BeltLocal"]}' in rung]
    assert at_sample < at_lift < at_belt
    lift, belt = networks[at_lift:at_belt], networks[at_belt:]
    assert sum(f'OUT {points["LiftDrive"]}' in rung for rung in lift) == 1
    assert sum(f'OUT {points["BeltDrive"]}' in rung for rung in belt) == 1
    return networks[:at_lift] + belt + lift


def test_exact_machine_expert_literals_agree_with_composition():
    instances, rows = _exact_me_fixture()
    _assert_frames(_reference(instances, rows, _ME_EDGES), rows)


def _arguments(instances, prerequisites, config, *, reverse=False, retention=None):
    edges = _drive_edges(prerequisites)
    if reverse:
        edges = edges[::-1]
    producers = sorted({producer for _, producer, _ in edges})
    return dict(dependencies=[dict(consumer=c, producer=p, permit=k, relationship='confirmed-running')
                              for c, p, k in edges],
                reviewed_running_permits=edges,
                feedback_sample_bits={name: f'M{280+i}' for i, name in enumerate(producers)},
                native_config=config, offline_timing=_timing(list(instances.values())),
                offline_retention=retention)


def _render_decoded(project, kwargs):
    files = hh._render_offline_running_permits(project, **kwargs)
    assert set(files) == {'offline-running-permit.gpc', 'offline-running-permit.json'}
    audit = json.loads(files['offline-running-permit.json'])
    assert audit['status'] == 'offline_proof'
    for flag in ('compiled', 'engineering_qualified', 'deployment_approved',
                 'native_clock_qualified', 'native_feedback_qualified', 'native_retention_qualified'):
        assert audit[flag] is False
    return _decoded(files['offline-running-permit.gpc'])


@pytest.mark.parametrize('reverse', [False, True], ids=['producer-first', 'consumer-first'])
@pytest.mark.parametrize('prerequisites,delay,script,inverted', [
    pytest.param(_PAIR, 0, _PAIR_SCRIPT, True, id='active-low-feedback-stop-fault-reset'),
    pytest.param(_PAIR, 7, _DELAY_SCRIPT, False, id='delay-and-watchdog'),
    pytest.param(_DAG, 0, _DAG_SCRIPT, True, id='chain-fanout-join'),
])
def test_decoded_dependencies_match_hand_vectors(prerequisites, delay, script, inverted, reverse):
    instances = _instances(prerequisites, delay=delay, inverted=inverted)
    if prerequisites == _PAIR:
        instances['B']['inputs']['permits']['enable'] = dict(symbol='BEnable', invert=True)
    rows = list(_rows(instances, script))
    project, config = _site(instances, reverse=reverse)
    kwargs = _arguments(instances, prerequisites, config, reverse=reverse)
    networks = _render_decoded(project, kwargs)
    _assert_frames(_replay(networks, instances, rows, config, kwargs['offline_timing']), rows)


def test_decoded_me_fixture_with_warm_retention_detects_late_producer():
    instances, rows = _exact_me_fixture()
    project, config = _site(instances, reverse=True)
    retention = _retention(instances)
    kwargs = _arguments(instances, _ME_EDGES, config, retention=retention)
    networks = _render_decoded(project, kwargs)
    initialized, inject = _retention_image(retention)

    def replay(program):
        return _replay(program, instances, rows, config, kwargs['offline_timing'],
                       initialized=initialized, before_scan=inject)

    _assert_frames(replay(networks), rows)
    # Scan 17: stale producer command leaves the consumer on despite remote
    # stop of the producer. Fresh feedback is still asserted in this image.
    assert replay(_late_lift(networks, config))[16] == {'Lift': (False, False), 'Belt': (True, False)}


@pytest.mark.parametrize('case', ['cycle', 'cross-task', 'cross-controller'])
def test_private_dependency_proof_rejects_unschedulable_edges(case):
    prerequisites = {'A': ('B',), 'B': ('A',)} if case == 'cycle' else _PAIR
    instances = _instances(prerequisites)
    project, config = _site(instances, reverse=True)
    kwargs = _arguments(instances, prerequisites, config)
    task, = project['controllers'][0]['tasks']
    if case == 'cross-task':
        task2 = dict(task, name='FAST', program='Fast', instances=[task['instances'].pop()])
        project['controllers'][0]['tasks'].append(task2)
    elif case == 'cross-controller':
        ctl2 = dict(project['controllers'][0], id='Other')
        ctl2['tasks'] = [dict(task, instances=[task['instances'].pop()])]
        project['controllers'].append(ctl2)
    with pytest.raises(gen.DraftError, match={'cycle': 'cycle', 'cross-task': 'cyclic task',
                                             'cross-controller': 'one exact Haiwell'}[case]):
        hh._render_offline_running_permits(project, **kwargs)


@pytest.mark.parametrize('seed', [981, 2048])
def test_decoded_join_matches_reference_over_seeded_mixed_scan_images(seed):
    random = Random(seed)
    instances = _instances(_DAG, delay=5, inverted=True)
    instances['B']['contract']['policy']['start_delay_ms'] = 13
    # Keep a known fully-running prelude, then mix scan-wide authority/restart
    # changes with distinct physical input sequences and elapsed boundaries.
    script = [({'restart': 'cold'}, {}, '', ''),
              ({}, {n: {'manual': True} for n in 'AE'}, '', ''),
              ({}, {}, '', ''), ({}, {'B': {'manual': True}}, '', ''),
              ({}, {}, '', ''), ({}, {}, '', ''),
              ({}, {n: {'manual': True} for n in 'CD'}, '', '')]
    mode = 'manual'
    for _ in range(256):
        if random.random() < .035:
            mode = random.choice(['manual', 'auto', 'off'])
        elapsed = random.choice([1, 2, 4, 10, 11, 13, 32767])
        restart = random.choices(['none', 'warm', 'cold'], weights=[97, 2, 1])[0]
        image = {}
        for name in instances:
            image[name] = dict(manual=random.random() < .28, auto=random.random() < .28,
                               permit=random.random() > .08, stop=random.random() < .05,
                               reset=random.random() < .10, fault=random.random() < .025,
                               feedback=random.random() > .15)
        script.append((dict(mode=mode, duration_ms=elapsed, restart=restart), image, '', ''))
    rows = list(_rows(instances, script))
    expected = _reference(instances, rows, _DAG)
    assert all(command and not alarm for command, alarm in expected[6].values()), expected[6]
    assert all(any(frame[name][1] for frame in expected) for name in instances)
    rows = [(images, outputs) for (images, _), outputs in zip(rows, expected, strict=True)]
    project, config = _site(instances, reverse=True)
    kwargs = _arguments(instances, _DAG, config, reverse=True)
    networks = _render_decoded(project, kwargs)
    _assert_frames(_replay(networks, instances, rows, config, kwargs['offline_timing']), rows)
