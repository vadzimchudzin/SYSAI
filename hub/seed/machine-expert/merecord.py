"""The record of a clean build: a file next to the project file, one per cabinet.

    plc/Elevator-PLC1.project.build.json
    {"file": "Elevator-PLC1.project", "sha256": "9c1e…", "at": "2026-12-08T14:20:11+03:00", "source": "me_build",
     "verdict": "clean", "errors": 0, "warnings": 3}

It is written by the one who saw the build end: this tool, after a build Machine Expert called clean, or the window of
the agent when the engineer presses «Скомпилировалось» (source `engineer`). plc-kit (`plcstage`) and the window read
it and compare `sha256` with the bytes of the project file: the stage «Компиляция» of a cabinet is done only while
such a record stands, and a file changed after the record is not a compiled one.

The record lies next to the project and not in `pipeline.json`: this tool gets the path of a project file and knows
neither the cabinet nor the format and the lock of `pipeline.json`. The format is repeated in plc-kit and in the
window because every tool of the hub is a folder of its own on the engineer's computer.
"""
import datetime
import hashlib
import json
import os

SUFFIX = '.build.json'
SOURCE = 'me_build'


def path_of(project_file: str) -> str:
    return str(project_file) + SUFFIX


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def record_of(project_file: str, build: dict) -> dict:
    """The record of the build `build` (a result of `me_job.build`) for the file as it lies on the disk now — so it is
    asked for after the job of Machine Expert has ended and the file is saved. Only a clean build has a record."""
    if build.get('verdict') != 'clean':
        raise ValueError('запись о сборке пишется только при вердикте clean')
    counts = build.get('counts') or {}
    return {'file': os.path.basename(project_file), 'sha256': sha256_of(project_file),
            'at': datetime.datetime.now().astimezone().isoformat(timespec='seconds'), 'source': SOURCE,
            'verdict': 'clean', 'errors': int(counts.get('error') or 0), 'warnings': int(counts.get('warning') or 0)}


def write(project_file: str, build: dict) -> dict:
    """Write the record and return it. OSError when the file is not read or the folder is not written to: the build
    was clean, the record is not there, and the caller says exactly that."""
    record = record_of(project_file, build)
    path = path_of(project_file)
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(record, ensure_ascii=False, indent=2) + '\n')
        os.replace(tmp, path)             # a reader sees the old record or the new one, never a half
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return record


def drop(project_file: str) -> bool:
    """Remove the record: the build of this file was not clean. -> whether there was one. OSError when it stays."""
    path = path_of(project_file)
    if not os.path.lexists(path):
        return False
    os.remove(path)
    return True
