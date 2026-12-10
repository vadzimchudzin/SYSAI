"""Project-approved raw BOOL wiring for reviewed Machine Expert drafts.

IEC addresses identify source points only. The native channel comes exclusively
from the pinned operator proof, and is checked against the approved ordered BOM.
The build must still resolve labels against the actual template and read back
its bindings: catalog availability is not evidence about an archive.
"""
from hashlib import sha256
import re

import plcbehavior_evidence
import plcchan
import plccontractgen as gen
from plccontractplan import _point_symbol
import plcst


_GVLS = {'read': ('ContractInputs', 'input'), 'write': ('ContractOutputs', 'output')}
_IEC_BOOL = re.compile(r'%([IQ])X[0-9]{1,9}\.[0-7]', re.ASCII | re.IGNORECASE)
_LABEL = re.compile(r'(DI|DQ|Module_[1-9][0-9]*)\.([IQ](?:0|[1-9][0-9]*))', re.ASCII | re.IGNORECASE)


def mapping(files, evidence, handoff):
    """Return the existing native-map rows and a trace from points to channels."""
    try:
        return _mapping(files, evidence, handoff)
    except (KeyError, TypeError, AttributeError, UnicodeError) as exc:
        raise gen.DraftError('Invalid reviewed Machine Expert I/O provenance or declaration') from exc


def _mapping(files, evidence, handoff):
    unit, artifact = handoff['unit'], evidence['artifact_controller']
    provenance = evidence['provenance']
    if unit != evidence['controller'] or set(provenance) != {unit} or provenance[unit]['scope']['controller'] != unit:
        raise gen.DraftError('Reviewed I/O provenance belongs to another PLC')
    try:
        source, digest = plcbehavior_evidence._pinned('SYSAI_PLC_PROJECT_EVIDENCE')
    except (plcbehavior_evidence.EvidenceError, UnicodeError) as exc:
        raise gen.DraftError('Cannot verify the pinned Machine Expert source point evidence') from exc
    if (type(source) is not dict or source.keys() != {'project_id', 'sources', 'points'} or source.get('project_id') != evidence['project_id']
            or type(source.get('points')) is not dict):
        raise gen.DraftError('Reviewed Machine Expert mapping requires exact pinned source point evidence')

    try:
        hardware = plcchan.channels(handoff['hardware'])
    except plcchan.ChannelError as exc:
        raise gen.DraftError(f'Cannot resolve the approved Machine Expert hardware: {exc}') from exc
    if not hardware['ok'] or hardware['program'] != 'machine_expert':
        raise gen.DraftError(f'Cannot resolve exact Machine Expert channels: {hardware["problems"]}')
    devices = {d['device']: d for d in hardware['devices']}
    channels = {r['spec'].casefold(): r for r in hardware['rows'] if _LABEL.fullmatch(r['spec'])}

    declarations = {}
    for gvl, _ in _GVLS.values():
        path = f'{artifact}/IO/{gvl}.st'
        if path not in files:
            raise gen.DraftError(f'Reviewed renderer omitted {gvl}')
        declared = plcst.parse_declaration(files[path].decode('utf-8'))['vars']
        declarations[gvl] = {v['name']: v['type'] for v in declared}
        if len({v['name'].casefold() for v in declared}) != len(declared):
            raise gen.DraftError(f'Duplicate reviewed variable in {gvl}')

    rows, trace, occupied, points, variables = [], {}, set(), set(), set()
    for signal in sorted(provenance[unit]['signals'].values(), key=lambda s: s['symbol'].casefold()):
        if signal['kind'] != 'actual_plan_point':
            continue
        point, symbol = signal['point_id'], signal['symbol']
        proof = source['points'].get(point)
        expected = dict(unit=unit, address=signal['source_address'], plc_type='BOOL', polarity=signal['polarity'])
        if (type(proof) is not dict or proof.keys() != expected.keys() | {'ide_channel'}
                or any(proof[k] != v for k, v in expected.items()) or signal['plc_type'] != 'BOOL'):
            raise gen.DraftError(f'{point}: no exact same-PLC BOOL source channel proof')
        gvl, direction = _GVLS[signal['access']]
        area = _IEC_BOOL.fullmatch(proof['address'].strip())
        if area is None or area[1].upper() != ('I' if direction == 'input' else 'Q'):
            raise gen.DraftError(f'{point}: IEC source point disagrees with the reviewed {direction} BOOL')
        if _point_symbol(point) != symbol:
            raise gen.DraftError(f'{point}: reviewed I/O provenance disagrees with its generated symbol')
        label = proof['ide_channel']
        channel = channels.get(label.casefold()) if isinstance(label, str) and _LABEL.fullmatch(label) else None
        if not channel or channel['direction'] != direction:
            raise gen.DraftError(f'{point}: {label!r} is not an exact {direction} BOOL channel of the approved PLC')
        if declarations[gvl].get(symbol) != 'BOOL':
            raise gen.DraftError(f'{point}: expected the generated BOOL declaration {gvl}.{symbol}')
        polarity = signal['polarity']
        if direction == 'input':
            if (polarity not in ('high', 'low') or signal.get('semantics_explicit') is not True
                    or signal.get('source_semantics') != dict(kind='electrical_level', active_when='active_' + polarity)
                    or signal.get('inverted') is not (polarity == 'low')):
                raise gen.DraftError(f'{point}: native mapping requires reviewed raw electrical input semantics')
        elif polarity != 'high':
            raise gen.DraftError(f'{point}: native mapping requires a reviewed active-high output')

        variable = f'{gvl}.{symbol}'
        if channel['spec'] in occupied or point.casefold() in points or variable.casefold() in variables:
            raise gen.DraftError(f'{point}: duplicate native channel, source point, or generated variable')
        occupied.add(channel['spec'])
        points.add(point.casefold())
        variables.add(variable.casefold())
        device = devices[channel['device']]
        row = dict(device=channel['device'], channel=channel['channel'], variable=variable)
        rows.append(row)
        trace[point] = dict(**row, model=device['model'], slot=device.get('slot', 0), direction=direction,
                            plc_type='BOOL', polarity=polarity, source_address=expected['address'])
    physical_declarations = {f'{gvl}.{name}'.casefold() for gvl, declared in declarations.items()
                             for name in declared if name.lower().startswith('point_')}
    if physical_declarations != variables:
        raise gen.DraftError('Reviewed I/O provenance must cover all generated physical point declarations exactly')
    if not rows:
        raise gen.DraftError('No approved physical source points to map')
    return rows, dict(source_point_evidence_sha256=digest, cpu=hardware['controller'], modules=hardware['modules'],
                      io_map_sha256=sha256(gen._json(rows)).hexdigest(), points=trace)
