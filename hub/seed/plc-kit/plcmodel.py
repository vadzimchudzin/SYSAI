"""The level of the model the PLC agent works on: by the stage and by the project (owner 07.12).

Writing the blocks of a program is where a weak model fails, so the program stage goes on the strong level when the
project gives a reason: several cabinets, a kind of mechanism without a reference block, a ladder program for
Machine Expert (the generator writes none), many mechanisms. Reading the materials, the decisions, the build, the
screens, the documents and the program of a simple project stay on the level the profile gives the agent.

The levels are the ones the access rules of the agent allow (SYSAI → Агенты → Доступы → «Нейронки»); which model
stands behind a level is set on the server, not here. The administrator pins a level there (`models.plc_tier`):
then nothing is chosen.

`pick` is the rule; `project_of` and `models_now` read what it needs; `choose` puts them together for
`plc_stage_update`, which writes the choice and its reason into pipeline.json (`model`). `plc_spec_check` chooses
again by the specification it has just read and says when the written level no longer holds (`stale_note`). The model of a conversation
changes only between two messages, and only the window «Агент SYSAI» can set it (ACP session/set_config_option):
this tool names the level, it does not switch anything.
"""
import json
import os

import plcrefs
import plcspec
import plcstage
import plcunits

TEXT_TIERS = ('cheap', 'mid', 'strong')   # the same as TEXT_TIERS of app/net/access.py (a test compares)
STRONG = 'strong'
PROGRAM_STAGE = 'plc'
MANY_MECHANISMS = 20   # a judgement, not a measurement: from here on one pass over the program does not hold it all
# what a block does around the mechanisms, not a kind of mechanism: no reference block is looked for by these
NOT_A_MECHANISM = frozenset(('modes', 'route', 'alarm', 'motohours', 'io', 'hmi'))
SHOWN = 5


def models_now() -> dict:
    """`rules.models` of the agent from the file the synchronizer keeps; {} — the rules are not there to read."""
    home = os.environ.get('SYSAI_HOME') or ''
    path = os.environ.get('SYSAI_ACCESS_FILE') or (os.path.join(home, 'access.json') if home else '')
    try:
        with open(path, encoding='utf-8') as f:
            models = json.load(f)['doc']['rules']['models']
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return models if isinstance(models, dict) else {}


def _kinds(spec: dict) -> dict:
    """{kind: title} of the kinds of mechanism the specification uses."""
    types = spec.get('types') if isinstance(spec.get('types'), dict) else {}
    out = {}
    for m in spec.get('mechanisms') if isinstance(spec.get('mechanisms'), list) else []:
        kind = str(m.get('type') or '').strip() if isinstance(m, dict) else ''
        if kind:
            row = types.get(kind) if isinstance(types.get(kind), dict) else {}
            out[kind] = str(row.get('title') or kind)
    return out


def _has_block(examples: list, tags: set, program: str) -> bool:
    """A reference block about one of `tags`. In Machine Expert a kind of mechanism is a function block; a Haiwell
    project has no blocks of its own, there any network about the mechanism is the reference."""
    for e in examples:
        if program == 'machine_expert' and e.get('kind') != 'function_block':
            continue
        if tags & set(e.get('tags') or ()):
            return True
    return False


def uncovered(kinds: dict, projects: list, program: str = '') -> list:
    """The titles of the kinds of mechanism no reference project of this program has a block for."""
    examples = [e for p in projects if not program or plcrefs.program_of(p) == program for e in p.get('examples') or []]
    out = []
    for kind, title in kinds.items():
        tags = set(plcrefs.tags_of(kind, title)) - NOT_A_MECHANISM
        if not tags or not _has_block(examples, tags, program):
            out.append(title)
    return out


def _program_of(unit: dict) -> str:
    if unit.get('program'):
        return str(unit['program'])
    return plcunits.program_of(unit.get('controller') or '')['program']


def project_of(project_dir: str, facts: dict, library: str = '') -> dict:
    """What the choice looks at: {cabinets, spec, mechanisms, library, uncovered: [title], ladder}."""
    units = facts.get('units') or [{'id': '', 'controller': facts.get('controller') or '', 'language': facts.get('language') or ''}]
    try:
        projects = plcrefs.load(library)['projects']
    except (plcrefs.RefsError, OSError, ValueError, KeyError):
        projects = None   # no library built on this computer: every block is written without a reference
    specs = dict(plcspec.files(project_dir, [u['id'] for u in units if u.get('id')]))
    out = {'cabinets': len(units), 'spec': bool(specs), 'mechanisms': 0, 'library': projects is not None,
           'uncovered': [], 'ladder': False}
    read = set()   # cabinets written into one common specification: its mechanisms are counted once
    for u in units:
        program = _program_of(u)
        language = str(u.get('language') or facts.get('language') or '').lower()
        out['ladder'] = out['ladder'] or (program == 'machine_expert' and language == 'ld')
        file = specs.get(u.get('id') or '') or specs.get('')
        if not file or file in read:
            continue
        read.add(file)
        try:
            spec = plcspec.load(file)
        except plcspec.SpecError:
            continue   # plc_stage_update says it does not read (spec_note); the choice goes by what is known
        kinds = _kinds(spec)
        out['mechanisms'] += len([m for m in spec.get('mechanisms') or [] if isinstance(m, dict)])
        out['uncovered'] += [t for t in uncovered(kinds, projects or [], program) if t not in out['uncovered']]
    return out


def strong_reasons(project: dict) -> list:
    """Why the program of this project is not a mechanical step; [] — it is."""
    out = []
    if project.get('cabinets', 1) > 1:
        out.append(f'шкафов на объекте {project["cabinets"]}')
    if not project.get('library'):
        out.append('библиотеки образцов нет (plc_refs_build): блоки пишутся без образца')
    elif project.get('uncovered'):
        names = project['uncovered']
        out.append('нет образца для: ' + ', '.join(names[:SHOWN]) + (f' и ещё {len(names) - SHOWN}' if len(names) > SHOWN else ''))
    if project.get('ladder'):
        out.append('программа Machine Expert на LD: генератор её не пишет')
    if project.get('mechanisms', 0) >= MANY_MECHANISMS:
        out.append(f'механизмов {project["mechanisms"]}')
    return out


def _levels(before: dict, choice: dict, models: dict) -> tuple:
    """(was, now) — the level for the next stage is another one than the level before it; () — the level stays."""
    was = (before or {}).get('tier') or (models or {}).get('main') or ''
    now = choice.get('tier') or ''
    return (was, now) if now and was and now != was and choice.get('stage') else ()


def stale_note(written: dict, choice: dict, models: dict) -> str:
    """What plc_spec_check tells the agent when the specification as it is now asks for another level than
    pipeline.json holds: the specification is often written after «Решения» is closed, so the level for the program
    was chosen without it. The check writes nothing — plc_stage_update writes the level, and the window sets the
    model after that call. '' — the written level holds."""
    levels = _levels(written, choice, models)
    if not levels:
        return ''
    was, now = levels
    return (f'По этой спецификации уровень модели для этапа «{_stage_title(choice["stage"])}» — sysai/{now}, а записан '
            f'sysai/{was}: {choice["reason"]}. Вызовите plc_stage_update с одной project_dir: он запишет уровень, и '
            'окно «Агент SYSAI» сменит модель разговора. Сами ход не заканчивайте и модель не меняйте.')


def switch_note(before: dict, choice: dict, models: dict) -> str:
    """What the agent is told when the level for the next stage is another one than the level before it. The agent
    switches nothing and stops nothing: a turn ended on its own would leave a run without the window standing.
    '' — the level stays."""
    levels = _levels(before, choice, models)
    if not levels:
        return ''
    was, now = levels
    return (f'Уровень модели для этапа «{_stage_title(choice["stage"])}» — sysai/{now} (до этого sysai/{was}): '
            f'{choice["reason"]}. Модель разговора меняется только между сообщениями, и ставит её окно «Агент SYSAI»: '
            'оно само остановит ход на этом месте, поставит модель и напишет «продолжай». Сами ход не заканчивайте и '
            'модель не меняйте: ход не остановлен — работайте дальше на прежней модели.')


def _stage_title(stage: str) -> str:
    return next((title for key, title, _ in plcstage.STAGES if key == stage), stage)


def allowed_tiers(models: dict) -> list:
    """The levels the profile allows; [] — the rules were not read, or `tiers` is not the list the server writes."""
    tiers = models.get('tiers')
    return [t for t in tiers if isinstance(t, str)] if isinstance(tiers, list) else []


def pinned_tier(models: dict) -> str:
    """The level the administrator pinned for the PLC agent; '' — none, or one the profile does not allow."""
    pin = models.get('plc_tier')
    return pin if isinstance(pin, str) and pin in TEXT_TIERS and pin in allowed_tiers(models) else ''


def pick(stage: str, project: dict, models: dict) -> dict:
    """-> {tier, stage, pinned, reason} and `wanted` when the level the project asks for is not allowed.
    `tier` '' — the rules of the agent were not read: the choice is known, the level to ask for is not."""
    models = models if isinstance(models, dict) else {}
    tiers = allowed_tiers(models)
    out = {'tier': '', 'stage': stage, 'pinned': False, 'reason': ''}
    pin = pinned_tier(models)
    if pin:
        return dict(out, tier=pin, pinned=True, reason='уровень закреплён администратором (SYSAI → Агенты → Доступы → «Нейронки»)')
    usual = models.get('main') if models.get('main') in tiers else ''
    if not stage:
        return dict(out, tier=usual, reason='этапы проекта закрыты')
    if stage != PROGRAM_STAGE:
        return dict(out, tier=usual, reason=f'этап «{_stage_title(stage)}» — не написание программы: обычный уровень')
    why = strong_reasons(project)
    if not why:
        known = f'механизмов {project.get("mechanisms", 0)}, образцы есть для всех видов' if project.get('spec') \
            else 'спецификации ещё нет, виды механизмов не известны'
        return dict(out, tier=usual, reason=f'программа простого проекта: шкаф один, {known}')
    reason = 'программа: ' + '; '.join(why)
    if not tiers:
        return dict(out, wanted=STRONG, reason=reason + ' — правила доступа агента не прочитаны, модель разговора не меняется')
    if STRONG not in tiers:
        return dict(out, tier=usual, wanted=STRONG,
                    reason=reason + ' — сильный уровень профилю не разрешён (SYSAI → Агенты → Доступы → «Нейронки»)')
    return dict(out, tier=STRONG, reason=reason)


def choose(project_dir: str, view: dict, models=None, library: str = '') -> dict:
    """The level for the stage the project does next (`view` — what plcstage.update gave back). The specification
    and the library of references are read only when the next stage is the program and no level is pinned."""
    models = models_now() if models is None else models
    models = models if isinstance(models, dict) else {}
    stage = view.get('next') or ''
    reads = stage == PROGRAM_STAGE and not pinned_tier(models)
    project = project_of(project_dir, view.get('facts') or {}, library) if reads else {}
    return pick(stage, project, models)
