"""Rebuild the device kit of plc-kit (hub/seed/plc-kit/catalog/me_kit/<controller>.project) from Machine Expert projects.

    python tools/re/me_kit.py BASE.project [MORE.project ...]

BASE gives the controller (its children, Plc Logic, Application, tasks, libraries). Every project adds one module of
each model it has and the kit lacks. The program is taken out, the channels are cleared, the project information is
blanked, the modules are named by their model: no customer data goes into the repository.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'hub', 'seed', 'plc-kit'))
import mearchive as M  # noqa: E402
import mekit  # noqa: E402
import meproject  # noqa: E402


def build(base: str, more: list) -> str:
    p = meproject.MEProject.open(base)
    p.strip_program()
    for r in [r for r in p.io_channels() if r['variable']]:
        p.set_io(r['device'], r['id'], '')
    for n in p.objects():
        if n.kind == 'project_information':
            o = p.object(n)
            props = o['Properties']
            for kv in props.items:
                if kv[0] in ('Author', 'Title', 'Project', 'Company', 'Description'):
                    kv[1] = ''
            p.a.store(n.guid + '.object', o)
    c, bus = mekit._bus(p)
    ctl = mekit.model(mekit._order(p, c))
    for n in list(p.children(bus, kind='device')):
        p.remove(n)
    best = {}      # model -> (score, project, node): Machine Expert keeps only the channels a project touched, so
    for f in [base] + list(more):                      # take the copy that holds every channel of the model
        src = meproject.MEProject.open(f)
        for n in mekit._bus_modules(src):
            m = mekit.model(mekit._order(src, n))
            if not m:
                continue
            got, want = mekit.bool_channels(src, n), mekit.expected(m)
            score = (got == want, got % want == 0 if want else 0, got)
            if m not in best or score > best[m][0]:
                best[m] = (score, src, n)
    have = set(best)
    for m in sorted(best):
        _, src, n = best[m]
        mekit.add_module(p, bus, src, n, m)
        print(m, mekit.bool_channels(src, n), 'of', mekit.expected(m))
    compact(p)
    out = os.path.join(mekit.KIT_DIR, ctl + '.project')
    os.makedirs(mekit.KIT_DIR, exist_ok=True)
    p.save(out)
    print(out, ctl, sorted(have), os.path.getsize(out))
    return out


def compact(p):
    """Leave nothing of the source projects: caches of objects that are gone, editor state, and a string table holding
    only the strings the remaining objects use."""
    live = set(p.nodes)
    a = p.a
    for name in list(a.entries):
        low = name.lower()
        if low.endswith(('.meta', '.object')) or low in (M.STRING_TABLE_ENTRY, M.SCHEMA_TABLE_ENTRY):
            continue
        guid = next((g for g in __import__('re').findall(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
                                                         low)), None)
        if (guid and guid not in live and not low.startswith('deviceobject')) or low.endswith('lineids.auxiliary') or \
                low.startswith(('savecontext', 'constraintchecker', 'applicationcontext', 'poolcontext',
                                'redundantproject', 'logging_project')):
            a.remove(name)
    objs = {n: a.load(n) for n in a.entries if M.classify(n, a.entries[n]) == 'archive'}
    a._storage = M.SharedStorage()
    for n, o in objs.items():
        a.store(n, o)
    a.mark_dirty()


if __name__ == '__main__':
    build(sys.argv[1], sys.argv[2:])
