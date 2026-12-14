"""Startup-only import of a quiesced legacy hosted invoice filesystem."""
import json
import logging
import os
import re
import stat

from fastapi import HTTPException
from sqlalchemy import select

from . import config, db
from .invoice_service import DOC_ID, MAX_BATCH_PAGES, MAX_PAGES, MAX_PHOTO, _original_name, _pages
from .invoice_storage import DatabaseInvoiceStorage, invoice_tenant, use_database


log = logging.getLogger("sysai.invoice_storage")
_MANIFEST_LIMIT = 16 * 1024 * 1024
_CATALOG_LIMIT = 8 * 1024 * 1024


def _contained_directory(path, *, private=True):
    # Do not follow symlinks into a different tenant or outside the volume.
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or (private and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
        raise ValueError("Invalid legacy invoice directory")


def _snapshot_file(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Invalid legacy invoice file")
        contents = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if len(contents) != info.st_size or info.st_mtime_ns != after.st_mtime_ns:
            raise ValueError("Legacy invoice file changed during import")
        return contents


def _objects(directory, *, batches):
    if not directory.exists() and not directory.is_symlink():
        return
    _contained_directory(directory)
    marker_name = "batch.json" if batches else "card.json"
    for folder in directory.iterdir():
        if not re.fullmatch(DOC_ID, folder.name):
            continue
        _contained_directory(folder)
        marker = folder / marker_name
        if marker.exists() or marker.is_symlink():
            yield folder, marker


def _import_objects(storage, objects, *, batches):
    destination = storage.root / "batches" if batches else storage.root
    for folder, marker in objects:
        target = destination / folder.name
        if storage.exists(target / marker.name):
            # Previously imported or already superseded. Never overwrite DB
            # edits with a filesystem snapshot, even on a repeated import.
            continue
        metadata = _snapshot_file(marker, _MANIFEST_LIMIT)
        record = json.loads(metadata)
        if record["batch_id" if batches else "id"] != folder.name:
            raise ValueError("Legacy invoice record has inconsistent identity")
        pages = record["pages"] if batches else _pages(record)
        if not isinstance(pages, list) or not 1 <= len(pages) <= (MAX_BATCH_PAGES if batches else MAX_PAGES):
            raise ValueError("Invalid legacy invoice page count")
        originals = ((target / name, _snapshot_file(folder / name, MAX_PHOTO))
                     for name in map(_original_name, range(1, len(pages) + 1)))
        storage.publish(target / marker.name, metadata, originals, operation="import_legacy")


def prepare_legacy_invoices():
    """Called after the schema is ready and before serving hosted requests.

    Leave source bytes untouched. Without explicit maintenance authorization,
    report an affected tenant as blocked rather than present an empty inbox.
    """
    try:
        database = use_database(db.engine)
    except ValueError:
        return frozenset()  # The hosted API reports the invalid setting.
    if not database:
        return frozenset()
    root = config.DATA_DIR.resolve() / "supply-invoices"
    if not root.exists() and not root.is_symlink():
        return frozenset()
    import_enabled = os.getenv("SUPPLY_INVOICE_IMPORT_LEGACY", "").strip() == "1"
    with db.SessionLocal() as session:
        departments = session.execute(select(db.Department.id, db.Department.created_at)).all()
    blocked = set()
    unsafe_root = False
    try:
        _contained_directory(root, private=False)
    except (OSError, ValueError):
        unsafe_root = True
    for department_id, created_at in departments:
        tenant = invoice_tenant(department_id, created_at)
        if tenant is None:
            continue
        try:
            if unsafe_root:
                raise ValueError("Unsafe legacy invoice root")
            source = root / tenant
            if not source.exists() and not source.is_symlink():
                continue
            storage = DatabaseInvoiceStorage(db.engine, tenant)
            if storage.exists(storage.legacy_imported):
                continue
            cards = list(_objects(source, batches=False))
            batches = list(_objects(source / "batches", batches=True))
            catalog = source / "catalog.xlsx"
            has_catalog = catalog.exists() or catalog.is_symlink()
            if not (cards or batches or has_catalog):
                continue
            if not import_enabled:
                blocked.add(tenant)
                log.warning("Supply department %s has legacy invoice files; quiesce old writers and enable legacy import", department_id)
                continue
            _import_objects(storage, cards, batches=False)
            _import_objects(storage, batches, batches=True)
            if has_catalog and not storage.exists(storage.catalog):
                storage.publish(storage.catalog, _snapshot_file(catalog, _CATALOG_LIMIT), (), operation="import_legacy")
            storage.write(storage.legacy_imported, b"1", operation="finish_legacy_import")
            log.info("Imported legacy invoice storage for Supply department %s", department_id)
        except (OSError, ValueError, TypeError, KeyError, HTTPException) as exc:
            blocked.add(tenant)
            log.error("Legacy invoice storage unavailable for Supply department %s (%s); original files kept",
                      department_id, type(exc).__name__)
    return frozenset(blocked)
