"""Native-drawing drafts for an exact reviewed Machine Expert LD target.

The caller owns the source-bound registry, style and binding approval checks.
This adapter shares the ST policy FB and the renderer's validated binding and
schedule IR, not a reparse/relabelling of a generated ST program. In the native
project each cyclic LD program contains standalone typed FB calls, backed by
ordinary ST FB declarations and bodies. No vendor build has been run.
"""

import meldtyped
import plccontractgen as gen


def validate_policy(executable_contract):
    """Validate the supported exact policy/profile, raising ValueError if blocked."""
    gen._validate_policy(executable_contract, gen._validator(), 'Machine Expert LD')


def _emit_body(operations):
    networks = []
    for kind, instance, *args in operations:
        if kind == 'sample':
            networks.append({'coils': [{'var': instance, 'expr': args[0]}]})
            continue
        fb_type, bindings, input_types, outputs = args
        # Use declaration order (not construction order) for formal pins.
        # EN/ENO false means the optional pins are absent, not that the
        # function block is skipped. It must be invoked on every task scan.
        spec = dict(type=fb_type, instance=instance, instance_type=fb_type, call='FunctionBlock',
                    pins=list(input_types), pin_types=list(input_types.values()),
                    inputs=[bindings[pin] for pin in input_types],
                    out_pins=list(outputs), out_pin_types=[gen._RESULTS[p] for p in outputs],
                    outputs=list(outputs.values()), output_types=[gen._RESULTS[p] for p in outputs],
                    bits=0, en=False, eno=False)
        networks.append({'call': ('box', spec), 'coils': []})
    return '{LD}\n' + meldtyped.dumps(networks) + '\n{/LD}\n'


def render(project, *, reviewed_running_permits=()):
    """Return draft files for the validated exact Machine Expert LD project."""
    return gen._render(project, reviewed_running_permits, 'LD', _emit_body)
