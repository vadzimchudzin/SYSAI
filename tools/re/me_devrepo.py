"""Read the Machine Expert 2.2 device repository (`...\\V2.2\\Devices`) and print model -> device identification.

The repository is Schneider's and is not kept in this repo. This tool reads it where it is installed
(`C:\\ProgramData\\Schneider Electric\\...\\V2.2\\Devices` or an unpacked copy) and prints JSON:
{"MODEL": {"type": 4096, "id": "101a 0706", "version": "5.2.11.18"}, ...}

Only models that start with one of PREFIXES are kept. When a model has several versions, the highest wins.

Usage: python tools/re/me_devrepo.py <Devices folder> [--prefix TM241 --prefix TM3]
"""
import argparse
import json
import os
import re
import sys

PREFIXES = ('TM241', 'TM3')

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


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--prefix', action='append')
    a = ap.parse_args(argv)
    json.dump(scan(a.root, tuple(a.prefix or PREFIXES)), sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == '__main__':
    main()
