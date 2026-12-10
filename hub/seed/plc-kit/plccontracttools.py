"""MCP bindings for offline contracts; never open caller-provided evidence files."""
import importlib.util
from pathlib import Path
import sys

import plccontractgen
import plccontractplan
import plcmechanisms


def _runtime():
    here = Path(__file__).resolve().parent
    packaged = here / '_contract_runtime'
    path = (packaged if packaged.is_dir() else here.parent / 'plc-mechanisms') / 'executable_contracts.py'
    # plccontractgen uses this module identity for its validator. Load it from
    # the bundle first so standalone installs need no external sibling package.
    name = '_sysai_contractgen_executable_contracts'
    spec = importlib.util.spec_from_file_location(name, path)
    runtime = importlib.util.module_from_spec(spec)
    sys.modules[name] = runtime
    try:
        spec.loader.exec_module(runtime)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return runtime


_RUNTIME = _runtime()


def _object(**props):
    return dict(type='object', properties=props, required=list(props), additionalProperties=False)


def _array(items):
    return dict(type='array', items=items, minItems=1)


_BOOL = {'type': 'boolean'}
_STR = {'type': 'string'}
_POSITIVE = {'type': 'integer', 'minimum': 1}
_BOOL_MAP = dict(type='object', additionalProperties=_BOOL)
_TAG_MAP = dict(type='object', additionalProperties=_STR)
_CONTRACT = {k: v for k, v in _RUNTIME.SCHEMA.items() if k != '$schema'}
_SCAN = _object(duration_ms=_POSITIVE, restart={'enum': ['none', 'warm', 'cold']},
                mode={'enum': ['off', 'manual', 'auto']}, manual_start=_BOOL, auto_start=_BOOL,
                reset=_BOOL, feedback={'type': ['boolean', 'null']}, stops=_BOOL_MAP,
                permits=_BOOL_MAP, faults=_BOOL_MAP)
_INPUTS = _object(Mode=_STR, Restart=_STR, ManualStart=_STR, AutoStart=_STR, Reset=_STR,
                  stops=_TAG_MAP, permits=_TAG_MAP, faults=_TAG_MAP)
_INPUTS['properties']['Feedback'] = _STR  # Required only for the feedback profile.
_INSTANCE = _object(name=_STR, fb_type=_STR, contract=_CONTRACT, inputs=_INPUTS,
                    results=_object(DriveCommand=_STR, FaultLatched=_STR))
_TASK = _object(name=_STR, program=_STR, period_ms={**_POSITIVE, 'maximum': 2147483647},
                priority={'type': 'integer', 'minimum': 0, 'maximum': 31}, instances=_array(_INSTANCE))
_PROJECT = _object(controllers=_array(_object(id=_STR, target={'enum': ['Machine Expert']},
                                              language={'enum': ['ST']}, tasks=_array(_TASK))))

_PORT_REF = {'oneOf': [_object(role=_STR), _object(offline=_STR)]}
_PORT_GROUP = dict(type='object', additionalProperties=_PORT_REF)
_PLAN_INPUTS = _object(Mode=_object(offline=_STR), Restart=_object(offline=_STR),
                       ManualStart=_PORT_REF, AutoStart=_PORT_REF, Reset=_PORT_REF,
                       stops=_PORT_GROUP, permits=_PORT_GROUP, faults=_PORT_GROUP)
_PLAN_INPUTS['properties']['Feedback'] = _object(role=_STR)
_PLAN_TASK = _object(**{k: v for k, v in _TASK['properties'].items() if k != 'instances'})
_EXECUTABLE = _object(schema_version={'type': 'integer', 'enum': [1]}, project_id=_STR,
    controllers=_array(_object(id=_STR, target={'enum': ['Machine Expert']}, language={'enum': ['ST']},
                              tasks=_array(_PLAN_TASK))),
    instances=_array(_object(id=_STR, task=_STR, fb_type=_STR, contract=_CONTRACT,
                            inputs=_PLAN_INPUTS,
                            results=_object(DriveCommand=_object(role=_STR), FaultLatched=_PORT_REF))))
_PLAN_ARGS = _object(plan=plcmechanisms.PLAN)
_PLAN_ARGS['properties']['executable'] = _EXECUTABLE

VALIDATE = 'plc_contract_validate'
TRACE = 'plc_contract_trace'
DRAFT = 'plc_contract_generate_draft'
PLAN_REVIEW = 'plc_contract_plan_review'
_LIMIT = 'Not donor equivalence, engineering qualification, compilation, or deployment approval.'
_SPECS = {
    VALIDATE: ('Offline PLC contract policy review',
               'Validate a caller-supplied executable contract and explain local execution blockers.',
               _object(contract=_CONTRACT)),
    TRACE: ('Offline PLC contract scan trace',
            'Trace complete logical input images against an executable policy. Start with a cold scan. '
            'No hardware I/O or vendor timer emulation.', _object(contract=_CONTRACT, scans=_array(_SCAN))),
    PLAN_REVIEW: ('Offline PLC plan-to-draft candidate review',
                  'Preserve mandatory mechanism qualification and review a candidate only when the inline '
                  'executable specification is supplied. Requires the trusted plc-mechanisms companion bundle. '
                  'No files are generated. For a separate draft write, pass candidate.project to '
                  'plc_contract_generate_draft explicitly.', _PLAN_ARGS),
    DRAFT: ('Generate Machine Expert ST draft only',
            'Generate local draft files in a fresh absolute directory. Only Machine Expert ST is supported. '
            'Haiwell Happy ST is rejected and LD draft generation is unsupported.',
            _object(project=_PROJECT, out_dir=dict(type='string', description='Absolute path of a new draft folder'))),
}
TOOLS = [dict(name=name, title=title, description=f'{description} {_LIMIT}', inputSchema=schema,
              annotations={'readOnlyHint': name != DRAFT, 'openWorldHint': False, 'destructiveHint': False})
         for name, (title, description, schema) in _SPECS.items()]


def call(name, args):
    """Return text, MCP argument/I/O error flag, and optional structured data."""
    schema = _SPECS[name][2]
    required = schema['required']
    if type(args) is not dict or not set(required) <= args.keys() <= schema['properties'].keys():
        optional = schema['properties'].keys() - set(required)
        extra = f' Optional: {", ".join(sorted(optional))}.' if optional else ''
        return f'Expected required arguments: {", ".join(required)}.{extra}', True, None
    if name == VALIDATE:
        data = _RUNTIME.validate_contract(args['contract'])
        status = 'Runnable offline' if data['runnable'] else 'Not runnable offline'
    elif name == TRACE:
        data = _RUNTIME.run_trace(args['contract'], args['scans'])
        status = f"Offline policy trace: {len(data['frames'])} frames"
    elif name == PLAN_REVIEW:
        if 'executable' in args and type(args['executable']) is not dict:
            return 'executable must be an inline object, or omitted to skip candidate review.', True, None
        try:
            data = plccontractplan.build_draft(args['plan'], args.get('executable'))
        except plcmechanisms.BindingError as exc:
            return f'Offline plan review failed: {exc}', True, None
        status = f"Offline plan-to-draft review: {data['review']['status']}. No files generated"
    else:
        dest = args['out_dir']
        if (not isinstance(dest, str) or '\0' in dest or dest.startswith(('//', '\\\\'))
                or not Path(dest).is_absolute() or '..' in Path(dest).parts):
            return 'out_dir must be an absolute path to a fresh local directory.', True, None
        try:
            if any(p.is_symlink() or getattr(p, 'is_junction', lambda: False)() for p in Path(dest).parents):
                return 'Draft directory cannot have a symbolic link or junction ancestor.', True, None
            files = plccontractgen.generate(args['project'], dest)
        except (plccontractgen.DraftError, OSError) as exc:
            return f'Draft generation failed: {exc}', True, None
        data = dict(out_dir=dest, files=list(files), compiled=False, deployment_approved=False,
                    engineering_qualified=False, donor_equivalence='not_established')
        status = f'Machine Expert ST draft: {len(files)} new files'
    return f'{status}. {_LIMIT}', False, data
