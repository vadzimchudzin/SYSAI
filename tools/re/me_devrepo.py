"""Read the Machine Expert 2.2 device repository (`...\\V2.2\\Devices`) and print model -> device identification.

The repository is Schneider's and is not kept in this repo. This tool reads it where it is installed
(`C:\\ProgramData\\Schneider Electric\\...\\V2.2\\Devices` or an unpacked copy) and prints JSON:
{"MODEL": {"type": 4096, "id": "101a 0706", "version": "5.2.11.18"}, ...}

Only models that start with one of PREFIXES are kept: controllers TM241/TM251/TM262, TM3 modules, and the other devices
of the local bus the catalog keeps in `me_other_devices` (TM2, TM200, TWDNOI, TMC4 cartridges, TM4). When a model has
several versions, the highest wins.

With --check <catalog plc_schneider.json> it compares the repository with the catalog instead of printing it: every
`me_device` of the catalog must be the device of the repository, a model of the repository (by PREFIXES) must be in the
catalog. Prints the differences and exits with 1 when there are any.

Usage: python tools/re/me_devrepo.py <Devices folder> [--prefix TM241 --prefix TM3] [--check plc_schneider.json]
"""
import argparse
import json
import os
import re
import sys

PREFIXES = ('TM241', 'TM251', 'TM262', 'TM3', 'TM2', 'TWDNOI', 'TMC4', 'TM4')

_IDENT = re.compile(r'<DeviceIdentification>\s*<Type>(\d+)</Type>.*?<Id>([^<]+)</Id>\s*<Version>([^<]+)</Version>', re.S)
_ORDER = re.compile(r'<OrderNumber>([^<]+)</OrderNumber>')


def expand(order):
    """`TM241CEC24T/U` -> TM241CEC24T, TM241CEC24U; `TM3DI16/G` -> TM3DI16, TM3DI16G."""
    base, *alts = [x.strip() for x in order.split('/')]
    out = [base]
    for a in alts:
        out.append(base + a if a == 'G' else base[:-len(a)] + a)
    return out


def _ver(v):
    return tuple(int(x) if x.isdigit() else 0 for x in v.split('.'))


def parse_device(text):
    """Return (order number, ident) from one device.xml text, or None."""
    m, n = _IDENT.search(text), _ORDER.search(text)
    if not m or not n:
        return None
    return n.group(1).strip(), {'type': int(m.group(1)), 'id': m.group(2).strip(), 'version': m.group(3).strip()}


def scan(root, prefixes=PREFIXES):
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        if 'device.xml' not in files:
            continue
        with open(os.path.join(dirpath, 'device.xml'), encoding='utf-8', errors='replace') as f:
            got = parse_device(f.read())
        if not got:
            continue
        order, ident = got
        for model in expand(order):
            if not model.startswith(tuple(prefixes)):
                continue
            old = out.get(model)
            if old is None or _ver(ident['version']) > _ver(old['version']):
                out[model] = dict(ident, order=order)
    return dict(sorted(out.items()))


def check(repo, catalog):
    """Differences between the scanned repository ({model: ident}) and the catalog (plc_schneider.json): a list of
    lines, empty when they agree."""
    out, seen = [], set()
    rows = [(r, sec) for sec in ('cpus', 'modules', 'me_other_devices') for r in catalog.get(sec, [])]
    for row, sec in rows:
        model, have, got = row['model'], row.get('me_device'), repo.get(row['model'])
        seen.add(model)
        if have is None:
            if got:
                out.append(f"{model}: в каталоге нет me_device, в репозитории есть {got['type']} {got['id']} {got['version']}")
            elif row.get('me_see') and row['me_see'] not in repo:
                out.append(f"{model}: me_see {row['me_see']} — такого устройства в репозитории нет")
            continue
        if got is None:
            out.append(f"{model} ({sec}): в каталоге {have['type']} {have['id']} {have['version']}, в репозитории нет")
        elif (have['type'], have['id'], have['version']) != (got['type'], got['id'], got['version']):
            out.append(f"{model} ({sec}): в каталоге {have['type']} {have['id']} {have['version']}, "
                       f"в репозитории {got['type']} {got['id']} {got['version']}")
    out += [f"{m}: в репозитории есть ({repo[m]['type']} {repo[m]['id']} {repo[m]['version']}), в каталоге нет"
            for m in sorted(set(repo) - seen)]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--prefix', action='append')
    ap.add_argument('--check', metavar='CATALOG')
    a = ap.parse_args(argv)
    repo = scan(a.root, tuple(a.prefix or PREFIXES))
    if a.check:
        with open(a.check, encoding='utf-8') as f:
            diff = check(repo, json.load(f))
        print('\n'.join(diff) if diff else f'каталог и репозиторий совпадают, устройств в репозитории: {len(repo)}')
        return 1 if diff else 0
    json.dump(repo, sys.stdout, ensure_ascii=False, indent=1)
    print()
    return 0


if __name__ == '__main__':
    sys.exit(main())
