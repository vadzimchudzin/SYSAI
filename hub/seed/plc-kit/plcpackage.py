"""«Пакет заказчику»: one folder and one zip with everything the customer gets, and the report of what was checked.

The package takes what the project already holds: the program (plc/), the panel project (hmi/), the documents (docs/),
the specification and the notes — and writes _package/<name>/ with a manifest (sha256 of every file), PACKAGE.md (what
is in it, what the machine checked, what the engineer must still check by hand) and <name>.zip. The status is decided
from the pipeline: «готов к отправке» only when every stage in the scope is done, the compilation in Machine Expert is
confirmed, and the specification, tests, connection and equipment are verified for each PLC; otherwise it is a draft.
"""
import datetime
import hashlib
import importlib
import json
import os
import re
import shutil
import zipfile

import plcstage
import plcrecord
import plcspec

PACKAGE_DIR = '_package'
ARTIFACTS = {
    'plc': ('.project', '.projectarchive', '.st'),
    'hmi': ('.cmtp', '.emtp', '.cxob', '.exob'),
    'docs': ('.docx', '.pdf', '.xlsx'),
}
NOTES = ('project.md', 'project.spec.json')
# Things nothing in the tool can prove: the customer hears about them in the report, not as a green tick.
MANUAL = {
    'build': 'Компиляция проекта Machine Expert в самой программе (инженер нажал «Скомпилировать», ошибок нет).',
    'hmi': 'Открытие проекта панели в EasyBuilder / ONI и проверка тегов на панели.',
    'plc': 'Проверка логики программы на контроллере или в симуляторе.',
}
STAGE_TITLES = {k: t for k, t, _ in plcstage.STAGES}
GATE_TITLES = dict(STAGE_TITLES, spec='Спецификация', verification='Подтверждения ПЛК',
                   test='Испытания ПЛК', connection='Подключение ПЛК')


class PackageError(ValueError):
    pass


def _name(project_dir: str, name: str) -> str:
    base = name or os.path.basename(os.path.normpath(project_dir)) or 'project'
    safe = re.sub(r'[^0-9A-Za-zА-Яа-яЁё._-]+', '_', base).strip('._') or 'project'
    # «release.zip» and «release» would share one archive: the suffix is not part of the name
    safe = re.sub(r'\.zip$', '', safe, flags=re.IGNORECASE).strip('._') or 'project'
    return safe[:80]


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def collect(project_dir: str) -> dict:
    """What the project holds for the customer: result files by folder, and the notes. Drafts (_work/) are left out."""
    found = {'plc': [], 'hmi': [], 'docs': [], 'notes': []}
    for part, exts in ARTIFACTS.items():
        root = os.path.join(project_dir, part)
        if not os.path.isdir(root):
            continue
        for base, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '_')))
            for name in sorted(files):
                if name.startswith(('.', '~$')) or not name.lower().endswith(exts):
                    continue
                found[part].append(os.path.relpath(os.path.join(base, name), project_dir).replace(os.sep, '/'))
    for base, dirs, names in os.walk(os.path.join(project_dir, 'hawell')):
        dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '_')))
        found['plc'].extend(os.path.relpath(os.path.join(base, n), project_dir).replace(os.sep, '/')
                            for n in sorted(names) if n.lower().endswith('.gpc'))
    for note in NOTES:
        # the working copy of a note wins: the verdict checks _work/spec/project.spec.json, so the customer gets
        # exactly the specification that was checked
        if os.path.isfile(os.path.join(project_dir, '_work', 'spec', note)):
            found['notes'].append('_work/spec/' + note)
        elif os.path.isfile(os.path.join(project_dir, note)):
            found['notes'].append(note)
    spec_dir = os.path.join(project_dir, '_work', 'spec')   # one specification per controller: PLC1.spec.json …
    if os.path.isdir(spec_dir):
        for name in sorted(os.listdir(spec_dir)):
            if name.endswith('.spec.json') and name != 'project.spec.json':
                found['notes'].append('_work/spec/' + name)
    return found


# What the customer must find in the package for each scope: the program for a PLC project, the panel project for
# the screens, both for the whole project. A package without them is never «готов к отправке».
REQUIRED = {'full': ('plc', 'hmi'), 'plc': ('plc',), 'hmi': ('hmi',)}
PART_TITLES = {'plc': 'программа ПЛК (plc/: .project, .projectarchive или .st)',
               'hmi': 'проект панели (hmi/: .cmtp, .emtp, .cxob или .exob)'}


_EQUIPMENT_DIGESTS = ('configuration_sha256', 'engineering_input_sha256', 'catalog_revision',
                      'claim_bundle_revision', 'binding_sha256')
_PACKAGE_GATES = ('plc_ready', 'plc_evidence_ready', 'hmi_allowed', 'equipment_ready',
                  'equipment_reviews', 'plc_gates')


def _equipment_reviews(project_dir, pipeline):
    """Run the trusted local bridge, not a cached/caller-supplied verdict."""
    units = {u['id']: u for u in pipeline['facts'].get('units') or []}
    reviews = []
    for gate in pipeline.get('plc_gates', []):
        uid = gate['unit']
        raw = {}
        reason = 'нет актуальной привязки ПЛК для проверки оборудования'
        if gate.get('ready') and gate.get('binding'):
            try:
                bridge = importlib.import_module('plcequipmentgate')
                raw = bridge.review(project_dir, binding=dict(gate['binding']), unit=dict(units.get(uid, {})))
                if not isinstance(raw, dict):
                    raw = {}
                reason = 'нет действующих подтверждений совместимости оборудования'
            except Exception:
                # Missing implementation, operator bundle or failed evaluation never approves delivery.
                reason = 'локальная проверка оборудования недоступна или завершилась ошибкой'
        status = raw.get('status')
        approved = (status == 'compatible' and raw.get('approved') is True and all(
            isinstance(raw.get(k), str) and re.fullmatch(r'[0-9a-f]{64}', raw[k]) for k in _EQUIPMENT_DIGESTS))
        if not approved and status != 'incompatible':
            status = 'needs_evidence'
        row = dict(unit=uid, status=status, approved=approved, reason=raw.get('reason') or reason)
        if not isinstance(row['reason'], str):
            row['reason'] = reason
        if approved:
            row.update({key: raw[key] for key in _EQUIPMENT_DIGESTS})
        reviews.append(row)
    return reviews


def _equipment_snapshot(reviews):
    return [tuple(r.get(k) for k in ('unit', 'status', 'approved', *_EQUIPMENT_DIGESTS)) for r in reviews]


def _equipment_snapshot_current(project_dir, reviews):
    try:
        bridge = importlib.import_module('plcequipmentgate')
        return bridge.verify_snapshot(project_dir, reviews=[dict(row) for row in reviews]) is True
    except Exception:
        return False


def check(project_dir: str, pipeline: dict, found: dict | None = None) -> dict:
    """The verdict: what is ready, what is open, what only the engineer can confirm."""
    facts = pipeline['facts']
    skip = plcstage.skipped(facts)
    scope = facts.get('scope') or 'full'
    issues, manual = [], []
    found = collect(project_dir) if found is None else found
    for part in REQUIRED.get(scope, REQUIRED['full']):
        if not found.get(part):
            issues.append({'stage': part, 'title': STAGE_TITLES.get(part, part), 'state': 'problem',
                           'note': f'в пакете нет результата: {PART_TITLES[part]}'})
    for key, title, _ in plcstage.STAGES:
        if key in skip:
            continue
        st = pipeline['stages'][key]
        if st['state'] != 'done':
            issues.append({'stage': key, 'title': title, 'state': st['state'], 'note': st['note']})
        if key in MANUAL and st['state'] == 'done':
            manual.append(MANUAL[key])
    units = [u['id'] for u in pipeline['facts'].get('units') or []]
    specs = plcspec.files(project_dir, units)
    spec = None
    for unit, spec_file in specs:   # one for the project, or one per controller (_work/spec/PLC1.spec.json)
        who = f' {unit}' if unit else ''
        try:
            got = plcspec.check(plcspec.load(spec_file))['summary']
        except plcspec.SpecError as exc:
            issues.append({'stage': 'materials', 'title': STAGE_TITLES['materials'], 'state': 'problem',
                           'note': f'спецификация{who} не читается: {exc}'})
            continue
        spec = got if spec is None else {**spec, 'complete': spec.get('complete') and got.get('complete')}
        if not got.get('complete'):
            issues.append({'stage': 'materials', 'title': STAGE_TITLES['materials'], 'state': 'problem',
                           'note': f'спецификация{who} неполная: plc_spec_check покажет, чего не хватает'})
    if not specs:
        issues.append({'stage': 'materials', 'title': STAGE_TITLES['materials'], 'state': 'problem',
                       'note': 'нет спецификации (_work/spec/project.spec.json)'})
    for gate in pipeline.get('plc_gates', []):
        who = gate['unit']
        for issue in gate['issues']:
            key = issue['stage']
            issues.append(dict(issue, unit=who, title=GATE_TITLES[key],
                               note=f'{who}: {issue["note"]}' if who else issue['note']))
    if 'build' not in skip:
        bound = {g['binding']['file'] for g in pipeline.get('plc_gates', []) if g['ready'] and g['binding']}
        for path in found.get('plc', []):
            if path.lower().endswith(('.project', '.projectarchive', '.gpc')) and path not in bound:
                issues.append({'stage': 'verification', 'title': GATE_TITLES['verification'], 'state': 'problem',
                               'note': f'файл ПЛК в пакете не привязан к подтверждённому шкафу: {path}'})
    plc_evidence_ready = pipeline.get('plc_ready', False)
    equipment_required = 'build' not in skip
    reviews = _equipment_reviews(project_dir, pipeline) if equipment_required else []
    equipment_ready = bool(reviews) and all(r['approved'] for r in reviews) if equipment_required else None
    if equipment_ready and len({(r['catalog_revision'], r['claim_bundle_revision']) for r in reviews}) != 1:
        equipment_ready = False
        issues.append(dict(stage='equipment', title='Совместимость оборудования', state='problem',
                           note='шкафы проверены по разным снимкам каталога или операторского пакета'))
    if equipment_required and not equipment_ready:
        for row in (r for r in reviews if not r['approved']):
            issues.append(dict(stage='equipment', title='Совместимость оборудования', state='problem',
                               unit=row['unit'], note=f'{row["unit"]}: {row["reason"]}' if row['unit'] else row['reason']))
        if not reviews:
            issues.append(dict(stage='equipment', title='Совместимость оборудования', state='problem',
                               note='нет проверок оборудования для шкафов ПЛК'))
    plc_ready = bool(plc_evidence_ready and equipment_ready)
    ready = not issues and (not equipment_required or plc_ready)
    return {'ready': ready, 'status': 'готов к отправке' if ready else 'черновик', 'scope': scope,
            'issues': issues, 'manual': manual, 'spec': spec, 'plc_ready': plc_ready,
            'plc_evidence_ready': plc_evidence_ready, 'equipment_ready': equipment_ready, 'equipment_reviews': reviews,
            'hmi_allowed': pipeline.get('hmi_allowed', False) and (not equipment_required or plc_ready),
            'plc_gates': pipeline.get('plc_gates', [])}


def _report(name: str, verdict: dict, files: list, now: str) -> str:
    lines = [f'# Пакет заказчику — {name}', '', f'Собран: {now}', '',
             f'**Статус: {verdict["status"]}** (объём проекта: {verdict["scope"]})', '']
    if verdict['issues']:
        lines += ['## Открыто', '']
        for it in verdict['issues']:
            note = f' — {it["note"]}' if it['note'] else ''
            lines.append(f'- {it["title"]}: {it["state"]}{note}')
        lines.append('')
    lines += ['## Что проверено машиной', '',
              f'- Файлов в пакете: {len(files)}, у каждого контрольная сумма SHA-256 в manifest.json.',
              f'- Спецификация: {"механизмов " + str(verdict["spec"]["mechanisms"]) + ", сигналов " + str(verdict["spec"]["signals"]) if verdict["spec"] else "нет"}.',
              '']
    lines += ['## Что инженеру проверить вручную', '']
    lines += [f'- {m}' for m in verdict['manual']] or ['- Ничего не отмечено. Пакет не отправлять без проверки.']
    lines += ['', '## Что в пакете', '']
    for f in files:
        lines.append(f'- `{f["path"]}` ({f["bytes"]} байт)')
    return '\n'.join(lines) + '\n'


def build(project_dir: str, name: str = '') -> dict:
    if not os.path.isdir(project_dir):
        raise PackageError(f'нет папки проекта {project_dir}')
    # the build as it stands against the record of its clean build: a project file changed after the compilation is
    # not a compiled one, whatever pipeline.json holds (plcstage.seen), and the package stays a draft
    pipeline = plcstage.seen(project_dir)
    found = collect(project_dir)
    if not any(found[p] for p in ('plc', 'hmi', 'docs')):
        raise PackageError('в папках plc/, hmi/, docs/ нет результатов: собирать нечего')
    verdict = check(project_dir, pipeline, found)
    audit = []
    ids = [str(u.get('id') or '').casefold() for u in pipeline['facts'].get('units') or []]
    duplicate_units = len(ids) != len(set(ids))
    if 'build' not in plcstage.skipped(pipeline['facts']):
        units = plcstage.units_of(pipeline)
        for uid in ([u['id'] for u in units] if units else ['']):
            try:
                rel = plcrecord.unit_file(project_dir, pipeline['facts'], uid)
            except plcrecord.RecordError:
                continue
            got = plcrecord.check(os.path.join(project_dir, rel))
            if got['state'] == 'fresh':
                rec = got['record']
                audit.append(dict(unit=uid, path=rel, sha256=rec['sha256'].strip().lower(), source=rec['source']))
    pname = _name(project_dir, name)
    out_root = os.path.join(project_dir, PACKAGE_DIR)
    out = os.path.join(out_root, pname)
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    now = datetime.datetime.now().replace(microsecond=0).isoformat()

    files = []
    parts = ('hmi', 'docs') if verdict['scope'] == 'hmi' else ('plc', 'hmi', 'docs')
    sources = [(p, os.path.join(project_dir, p)) for part in parts for p in found[part]]
    sources += [(n, os.path.join(project_dir, n)) for n in found['notes']]
    for rel, src in sources:
        dst_rel = rel.replace('_work/spec/', 'spec/')
        dst = os.path.join(out, dst_rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        files.append({'path': dst_rel, 'bytes': os.path.getsize(dst), 'sha256': _sha256(dst)})

    copied = {f['path']: f['sha256'] for f in files}
    audit = [dict(row, copied_match=copied.get(row['path']) == row['sha256']) for row in audit]
    expected = len(plcstage.units_of(pipeline)) or 1
    if 'build' not in plcstage.skipped(pipeline['facts']) and (duplicate_units or len(audit) != expected or len({row['path'] for row in audit}) != len(audit) or not all(row['copied_match'] for row in audit)):
        if not any(i['stage'] == 'build' for i in verdict['issues']):
            verdict['issues'].append(dict(stage='build', title=STAGE_TITLES['build'], state='problem',
                                         note='копия проекта не соответствует записи о чистой сборке'))
        verdict.update(ready=False, status='черновик')
    snapshots_match = all(copied.get(g.get('file')) == g.get('sha256')
                          and copied.get(g.get('spec_file', '').replace('_work/spec/', 'spec/')) == g.get('spec_sha256')
                          and any(row['path'] == g.get('file') and row['sha256'] == g.get('sha256') for row in audit)
                          for g in verdict['plc_gates'])
    final_reviews = []
    if verdict['plc_ready']:
        final_reviews = _equipment_reviews(project_dir, pipeline)
        if _equipment_snapshot(final_reviews) != _equipment_snapshot(verdict['equipment_reviews']):
            verdict['issues'].append(dict(stage='equipment', title='Совместимость оборудования', state='problem',
                                          note='снимок проверки оборудования изменился до выпуска пакета'))
            verdict.update(ready=False, status='черновик', equipment_ready=False, plc_ready=False, hmi_allowed=False,
                           equipment_reviews=[dict(r, status='needs_evidence', approved=False) if r['approved'] else r
                                              for r in final_reviews])
    if verdict['plc_evidence_ready']:
        current = plcstage.seen(project_dir)
        snapshots_match = (snapshots_match and current['plc_ready'] and
                           current['plc_gates'] == verdict['plc_gates'] and
                           (not verdict['ready'] or all(st['state'] == 'done' for key, st in current['stages'].items()
                               if key not in plcstage.skipped(current['facts']))))
    if verdict['plc_evidence_ready'] and not snapshots_match:
        verdict['issues'].append(dict(stage='verification', title=GATE_TITLES['verification'], state='problem',
                                     note='копия или текущие подтверждения проекта не соответствуют проверенным данным'))
        verdict.update(ready=False, status='черновик', plc_ready=False, hmi_allowed=False, plc_evidence_ready=False,
                       equipment_ready=False, equipment_reviews=[dict(r, status='needs_evidence', approved=False)
                                                                   for r in verdict['equipment_reviews']],
                       plc_gates=[dict(g, ready=False) for g in verdict['plc_gates']])
    if verdict['equipment_ready'] and not _equipment_snapshot_current(project_dir, final_reviews):
        reason = 'общий снимок оборудования изменился или больше недоступен до выпуска пакета'
        verdict['issues'].append(dict(stage='equipment', title='Совместимость оборудования', state='problem', note=reason))
        verdict.update(ready=False, status='черновик', equipment_ready=False, plc_ready=False, hmi_allowed=False,
                       equipment_reviews=[dict(r, status='needs_evidence', approved=False, reason=reason)
                                          for r in verdict['equipment_reviews']])
    report = _report(pname, verdict, files, now)
    with open(os.path.join(out, 'PACKAGE.md'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(report)
    manifest = {'name': pname, 'built': now, 'status': verdict['status'], 'scope': verdict['scope'],
                'issues': verdict['issues'], 'manual': verdict['manual'], 'files': files, 'build_evidence': audit,
                **{k: verdict[k] for k in _PACKAGE_GATES}}
    with open(os.path.join(out, 'manifest.json'), 'w', encoding='utf-8', newline='\n') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write('\n')

    archive = os.path.join(out_root, pname + '.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for base, _, names in os.walk(out):
            for n in sorted(names):
                full = os.path.join(base, n)
                z.write(full, os.path.join(pname, os.path.relpath(full, out)).replace(os.sep, '/'))
    return {'status': verdict['status'], 'ready': verdict['ready'], 'folder': os.path.join(PACKAGE_DIR, pname),
            'archive': os.path.join(PACKAGE_DIR, pname + '.zip'), 'files': len(files), 'issues': verdict['issues'],
            'manual': verdict['manual'], **{k: verdict[k] for k in _PACKAGE_GATES}}
