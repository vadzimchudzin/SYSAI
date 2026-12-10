"""Deterministic, offline executable specifications for one conveyor/elevator drive.

This is not an implementation of an observed donor. Donor candidates may be
validated as documents, but never executed. No output of this module authorizes
code generation for deployment, verifies electrical wiring, or qualifies safety.

All inputs are logical assertions, not electrical levels. A stop/fault True
means asserted; a permit True means healthy. Signal IDs are exact and local to a
contract. Each scan consumes a complete input image and commits one output image.
No I/O, real clock, hardware timer, or target-PLC task ordering is inferred.
"""
from dataclasses import dataclass, asdict
from enum import Enum
import json
from pathlib import Path
import re
from typing import Any, Literal, TypedDict

SCHEMA = json.loads(Path(__file__).with_name('executable-contracts.schema.json').read_text(encoding='utf-8'))


class Issue(TypedDict):
    path: str
    code: str
    message: str


class Validation(TypedDict):
    valid: bool
    runnable: bool
    errors: list[Issue]
    blockers: list[Issue]
    donor_equivalence: Literal['not_established']
    engineering_qualified: Literal[False]
    deployment_approved: Literal[False]


class Scan(TypedDict):
    duration_ms: int
    restart: Literal['none', 'warm', 'cold']
    mode: Literal['off', 'manual', 'auto']
    manual_start: bool
    auto_start: bool
    reset: bool
    stops: dict[str, bool]
    permits: dict[str, bool]
    faults: dict[str, bool]
    feedback: bool | None


class Phase(str, Enum):
    STOPPED = 'stopped'
    START_DELAY = 'start_delay'
    RUNNING = 'running'  # Commanded, not necessarily proven by feedback.
    FAULTED = 'faulted'


@dataclass(frozen=True)
class _State:
    phase: Phase = Phase.STOPPED
    fault_latched: bool = False
    start_elapsed_ms: int = 0
    feedback_elapsed_ms: int = 0
    ready: bool = False
    mode: str = 'off'
    manual_start: bool = False
    auto_start: bool = False
    reset: bool = False


def _issue(path: str, code: str, message: str) -> Issue:
    return {'path': path, 'code': code, 'message': message}


def _shape(value: Any, schema: dict, path: str = '$') -> list[Issue]:
    """Validate the closed schema subset used by this module, without dependencies."""
    if 'anyOf' in schema:
        if any(not _shape(value, variant, path) for variant in schema['anyOf']):
            return []
        return [_issue(path, 'invalid_value', 'Value does not match any allowed shape')]
    if 'enum' in schema and not any(type(value) is type(item) and value == item for item in schema['enum']):
        return [_issue(path, 'invalid_value', 'Value is not an allowed choice')]
    kind = schema.get('type')
    types = {'object': dict, 'array': list, 'integer': int, 'boolean': bool, 'string': str, 'null': type(None)}
    if kind is not None and type(value) is not types[kind]:
        return [_issue(path, 'invalid_type', f'Expected {kind}')]
    errors = []
    if kind == 'object':
        fields = schema['properties']
        for key in schema['required']:
            if key not in value:
                errors.append(_issue(f'{path}.{key}', 'missing_field', 'Required field is missing'))
        for key in sorted(value, key=lambda k: (type(k).__name__, str(k))):
            if type(key) is not str or key not in fields:
                errors.append(_issue(f'{path}.{key}', 'unexpected_field', 'Unexpected field'))
            else:
                errors.extend(_shape(value[key], fields[key], f'{path}.{key}'))
    elif kind == 'array':
        for index, item in enumerate(value):
            errors.extend(_shape(item, schema['items'], f'{path}[{index}]'))
    elif kind == 'string':
        if not value.strip() or ('pattern' in schema and not re.fullmatch(schema['pattern'], value)):
            errors.append(_issue(path, 'invalid_value', 'Expected a nonblank string matching the schema'))
    elif kind == 'integer' and value < schema.get('minimum', 0):
        errors.append(_issue(path, 'invalid_value', f"Minimum is {schema.get('minimum', 0)}"))
    return errors


def validate_contract(contract: object) -> Validation:
    """Return syntax/semantic errors separately from local execution blockers.

    A valid draft is not necessarily runnable. A runnable specification is not
    a donor qualification; those flags are deliberately never set here.
    """
    errors = _shape(contract, SCHEMA)
    blockers: list[Issue] = []
    if not errors:
        seen = set()
        for group, ids in contract['signals'].items():
            for index, signal in enumerate(ids):
                if signal in seen:
                    errors.append(_issue(f'$.signals.{group}[{index}]', 'duplicate_signal', signal))
                seen.add(signal)
        for group in ('stops', 'permits', 'faults'):
            if not contract['signals'][group]:
                blockers.append(_issue(f'$.signals.{group}', 'unresolved_signals', 'At least one explicit signal required'))
        origin = contract['origin']
        style = origin['style']
        if origin['kind'] == 'donor_candidate':
            if style is None or not origin['evidence']:
                errors.append(_issue('$.origin', 'missing_donor_reference', 'Donor candidates need a style pin and evidence'))
            blockers.append(_issue('$.origin.kind', 'donor_unqualified', 'This interpreter cannot establish donor equivalence'))
        elif style is not None:
            errors.append(_issue('$.origin.style', 'unexpected_style_pin', 'Specified policies are not pinned to donor styles'))
        if style is not None and style['family'] != contract['family']:
            errors.append(_issue('$.origin.style.family', 'family_mismatch', 'Style and contract family must match'))
        for index, ref in enumerate(origin['evidence']):
            ids = ref['evidence_ids']
            if not ids or len(ids) != len(set(ids)):
                errors.append(_issue(f'$.origin.evidence[{index}].evidence_ids', 'invalid_evidence_ids',
                                     'Evidence IDs must be nonempty and unique; references are not verified here'))
        for index, gap in enumerate(origin['gaps']):
            blockers.append(_issue(f'$.origin.gaps[{index}]', 'critical_gap', gap))
        policy = contract['policy']
        for key in SCHEMA['properties']['policy']['properties']:
            if policy[key] == 'unknown':
                blockers.append(_issue(f'$.policy.{key}', 'unknown_policy', 'Explicit supported policy required'))
        profile = contract['profile']
        if profile == 'unknown':
            blockers.append(_issue('$.profile', 'unknown_profile', 'Explicit supported drive profile required'))
        if policy['start_delay_ms'] is None:
            blockers.append(_issue('$.policy.start_delay_ms', 'unknown_timing', 'Explicit startup delay required'))
        timeout = policy['feedback_timeout_ms']
        if profile == 'single_drive_feedback':
            if timeout is None:
                blockers.append(_issue('$.policy.feedback_timeout_ms', 'unknown_timing', 'Explicit feedback timeout required'))
            elif timeout == 0:
                errors.append(_issue('$.policy.feedback_timeout_ms', 'invalid_value', 'Feedback timeout must be positive'))
        elif profile == 'single_drive' and timeout is not None:
            errors.append(_issue('$.policy.feedback_timeout_ms', 'unexpected_timing', 'Must be null when feedback is not modeled'))
    return {'valid': not errors, 'runnable': not errors and not blockers, 'errors': errors, 'blockers': blockers,
            'donor_equivalence': 'not_established', 'engineering_qualified': False, 'deployment_approved': False}


def _scan_errors(scan: object, path: str, contract: dict) -> list[Issue]:
    boolean = {'type': 'boolean'}
    props = {'duration_ms': {'type': 'integer', 'minimum': 1}, 'restart': {'enum': ['none', 'warm', 'cold']},
             'mode': {'enum': ['off', 'manual', 'auto']}, 'manual_start': boolean, 'auto_start': boolean,
             'reset': boolean, 'feedback': boolean if contract['profile'] == 'single_drive_feedback' else {'type': 'null'}}
    for group in ('stops', 'permits', 'faults'):
        signals = contract['signals'][group]
        props[group] = {'type': 'object', 'properties': dict.fromkeys(signals, boolean), 'required': signals}
    return _shape(scan, {'type': 'object', 'properties': props, 'required': list(props)}, path)


def _step(contract: dict, state: _State, scan: Scan) -> tuple[_State, dict]:
    policy = contract['policy']
    effects = []
    dt = scan['duration_ms']
    restart = scan['restart']
    mode = scan['mode']
    stopped = any(scan['stops'].values())
    permitted = all(scan['permits'].values())
    fault_now = any(scan['faults'].values())
    phase = state.phase
    latched = state.fault_latched
    start_ms = state.start_elapsed_ms
    feedback_ms = state.feedback_elapsed_ms
    reset_edge = scan['reset'] and not state.reset
    mode_changed = mode != state.mode
    if restart != 'none':
        effects.append(f'{restart}_restart')
        if latched and policy[f'{restart}_fault'] == 'clear':
            latched = False
            effects.append('clear_retained_fault')
        phase, start_ms, feedback_ms = Phase.STOPPED, 0, 0
    # A safe inhibit always decommands before the next output image. Independent
    # physical faults still latch while stopped or during restart.
    inhibited = restart != 'none' or mode_changed or mode == 'off' or stopped or not permitted
    if stopped:
        effects.append('stop_asserted')
    if not permitted:
        effects.append('permit_missing')
    if mode_changed:
        effects.append('mode_changed')
    if not inhibited and not fault_now and not latched and phase == Phase.RUNNING and scan['feedback'] is False:
        feedback_ms = min(feedback_ms + dt, policy['feedback_timeout_ms'])
        if feedback_ms >= policy['feedback_timeout_ms']:
            fault_now = True
            effects.append('feedback_timeout')
    else:
        feedback_ms = 0
    if fault_now:
        if not latched:
            effects.append('latch_fault')
        latched = True
    if reset_edge and restart == 'none':
        if fault_now:
            effects.append('reject_reset_standing_fault')
        elif latched:
            latched = False
            effects.append('clear_fault')
    # Reset held high never starts a mechanism (and a rejected reset is not queued).
    ready = mode != 'off' and not stopped and permitted and not latched and not scan['reset']
    if inhibited or latched or scan['reset'] or state.phase == Phase.FAULTED:
        phase = Phase.FAULTED if latched else Phase.STOPPED
        start_ms = feedback_ms = 0
    elif phase == Phase.START_DELAY:
        start_ms = min(start_ms + dt, policy['start_delay_ms'])
        if start_ms >= policy['start_delay_ms']:
            phase = Phase.RUNNING
            effects.append('start_delay_complete')
    elif phase == Phase.STOPPED and state.ready:
        start_edge = ((mode == 'manual' and scan['manual_start'] and not state.manual_start) or
                      (mode == 'auto' and scan['auto_start'] and not state.auto_start))
        if start_edge:
            effects.append('accept_start')
            phase = Phase.START_DELAY if policy['start_delay_ms'] else Phase.RUNNING
    command = phase == Phase.RUNNING
    if command != (state.phase == Phase.RUNNING):
        effects.append('drive_on' if command else 'drive_off')
    next_state = _State(phase, latched, start_ms, feedback_ms, ready, mode, scan['manual_start'],
                        scan['auto_start'], scan['reset'])
    public_state = asdict(next_state)
    public_state['phase'] = phase.value
    return next_state, {'state': public_state, 'outputs': {'drive_command': command, 'fault_latched': latched},
                        'effects': effects}


def run_trace(contract: object, scans: object) -> dict:
    """Simulate a JSON-list trace; return validation, scan_errors, and ordered frames.

    Initial state has no retained data and requires a cold first scan. Later
    warm/cold restarts retain only the fault latch if explicitly configured.
    Every restart discards the command, timers, and previous start authority;
    input history is synchronized to the restart image to prevent false edges.

    Duration is elapsed integer milliseconds since the preceding image. Timers
    start at zero in the accepting/commanding scan and count only later scans.
    The current image is evaluated before awarding elapsed time: stop, fault,
    permit loss, restart and mode change win over delay expiry; present feedback
    wins over timeout on the exact boundary. This is a local policy, not vendor
    timer semantics. A held start is never queued; reset and startup are separate.

    The entire input is validated before execution: malformed or unresolved
    data yields no partial frames or commands. Inputs are never mutated.
    """
    validation = validate_contract(contract)
    result = {'validation': validation, 'scan_errors': [], 'frames': []}
    if not validation['runnable']:
        return result
    if type(scans) is not list or not scans:
        result['scan_errors'].append(_issue('$.scans', 'invalid_trace', 'Expected a nonempty scan array'))
        return result
    for index, scan in enumerate(scans):
        path = f'$.scans[{index}]'
        errors = _scan_errors(scan, path, contract)
        result['scan_errors'].extend(errors)
        if index == 0 and not errors and scan['restart'] != 'cold':
            result['scan_errors'].append(_issue(f'{path}.restart', 'cold_start_required', 'First scan must be cold'))
    if result['scan_errors']:
        return result
    state = _State()
    for index, scan in enumerate(scans):
        state, frame = _step(contract, state, scan)
        result['frames'].append({'scan_index': index, **frame})
    return result
