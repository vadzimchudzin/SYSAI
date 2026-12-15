"""Transactional hosted invoice storage. The filesystem workspace is independent."""
from contextlib import contextmanager
from datetime import timezone
import hashlib
import os
from pathlib import PurePosixPath
from threading import Event, Thread
import time
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import BigInteger, Column, LargeBinary, String, Table, and_, delete, literal, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from .db import Base


# Non-hex prefix distinguishes versions written after successful workbook validation.
VALIDATED_CATALOG_VERSION = "v"


FILES = Table(
    "supply_invoice_files", Base.metadata,
    Column("tenant", String(100), primary_key=True),
    Column("kind", String(8), primary_key=True),
    Column("object_id", String(32), primary_key=True),
    Column("name", String(32), primary_key=True),
    Column("content", LargeBinary, nullable=False),
    Column("version", String(32), nullable=False),
)
CLAIMS = Table(
    "supply_invoice_claims", Base.metadata,
    Column("tenant", String(100), primary_key=True),
    Column("resource", String(64), primary_key=True),
    Column("owner", String(32), nullable=False),
    Column("expires_ms", BigInteger, nullable=False),
)
LEASE_MS = 90_000
RENEW_SECONDS = 20
LOCK_WAIT_SECONDS = 5


def invoice_tenant(department_id, created):
    # A recycled integer department ID must never see its predecessor's data.
    if created is None:
        return None
    created = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created.astimezone(timezone.utc)
    identity = f"{department_id}:{created.isoformat()}"
    return f"{department_id}-" + hashlib.sha256(identity.encode()).hexdigest()


def use_database(engine):
    mode = os.getenv("SUPPLY_INVOICE_STORAGE", "").strip().lower()
    if mode not in {"", "filesystem", "database"}:
        raise ValueError("Unknown Supply invoice storage backend")
    return engine.dialect.name == "postgresql" or mode == "database"


def _now_ms(connection):
    # Use the database clock, not clocks on potentially different workers.
    query = ("SELECT FLOOR(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)"
             if connection.dialect.name == "postgresql" else
             "SELECT CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)")
    return int(connection.scalar(text(query)))


def _busy():
    return HTTPException(409, "Invoice is being processed. Please try again.")


class InvoiceClaimLost(HTTPException):
    def __init__(self):
        super().__init__(409, "Invoice processing claim expired. Please try again.")


class DatabaseInvoiceStorage:
    root = PurePosixPath("/")
    catalog = root / "catalog.xlsx"
    legacy_imported = root / ".legacy-imported"

    def __init__(self, engine, tenant):
        self.engine = engine
        self.tenant = tenant
        if engine.dialect.name not in {"postgresql", "sqlite"}:
            raise ValueError("Unsupported invoice storage database")
        self.insert = pg_insert if engine.dialect.name == "postgresql" else sqlite_insert

    def _before_commit(self, operation):
        """Fault-injection hook; called after staging writes, before commit."""

    @contextmanager
    def _transaction(self, operation):
        try:
            with self.engine.begin() as conn:
                yield conn
                if operation:
                    self._before_commit(operation)
        except (SQLAlchemyError, OSError):
            raise HTTPException(503, "Invoice storage unavailable") from None

    def _key(self, path):
        parts = path.relative_to(self.root).parts
        if parts == ("catalog.xlsx",):
            kind, object_id, name = "catalog", "", "catalog.xlsx"
        elif parts == (".legacy-imported",):
            kind, object_id, name = "internal", "", "legacy-imported"
        elif len(parts) == 3 and parts[0] == ".catalog-memory":
            kind, object_id, name = "memory", parts[1], parts[2]
        elif len(parts) == 3 and parts[0] == "batches":
            kind, object_id, name = "batch", parts[1], parts[2]
        elif len(parts) == 2:
            kind, object_id, name = "invoice", *parts
        else:
            raise ValueError("Unknown invoice storage path")
        return dict(tenant=self.tenant, kind=kind, object_id=object_id, name=name)

    def _where(self, path):
        return and_(*(FILES.c[k] == v for k, v in self._key(path).items()))

    def exists(self, path):
        with self._transaction(None) as conn:
            return conn.scalar(select(FILES.c.name).where(self._where(path))) is not None

    def folders(self, *, batches=False, after="", limit=None):
        kind, marker = ("batch", "batch.json") if batches else ("invoice", "card.json")
        query = (select(FILES.c.object_id).where(FILES.c.tenant == self.tenant, FILES.c.kind == kind,
                                               FILES.c.name == marker, FILES.c.object_id > after)
                 .order_by(FILES.c.object_id))
        if limit is not None:
            query = query.limit(limit)
        with self._transaction(None) as conn:
            root = self.root / "batches" if batches else self.root
            return [root / object_id for object_id in conn.scalars(query)]

    def read(self, path):
        with self._transaction(None) as conn:
            data = conn.scalar(select(FILES.c.content).where(self._where(path)))
            if data is None:
                raise FileNotFoundError(path.name)
            return bytes(data)

    @staticmethod
    def catalog_version_validated(version):
        return version.startswith(VALIDATED_CATALOG_VERSION)

    def catalog_version(self):
        with self._transaction(None) as conn:
            return conn.scalar(select(FILES.c.version).where(self._where(self.catalog)))

    def catalog_source(self, version):
        # Do not transfer a replacement blob when a queued warmup references
        # an older version. The two columns are from one committed row.
        with self._transaction(None) as conn:
            data = conn.scalar(select(FILES.c.content).where(self._where(self.catalog), FILES.c.version == version))
            if data is None:
                raise FileNotFoundError(self.catalog.name)
            return bytes(data)

    def read_catalog_memory(self, paths):
        keys = {(path.parent.name, path.name): path for path in paths}
        if not keys:
            return {}
        query = select(FILES.c.object_id, FILES.c.name, FILES.c.content).where(
            FILES.c.tenant == self.tenant, FILES.c.kind == "memory",
            tuple_(FILES.c.object_id, FILES.c.name).in_(keys))
        with self._transaction(None) as conn:
            return {keys[object_id, name]: bytes(content) for object_id, name, content in conn.execute(query)}

    def _upsert(self, conn, path, data, version):
        insert = self.insert(FILES).values(**self._key(path), content=data, version=version)
        conn.execute(insert.on_conflict_do_update(index_elements=list(FILES.primary_key.columns),
                                                 set_={"content": insert.excluded.content,
                                                       "version": insert.excluded.version}))

    def write(self, path, data, *, claims=(), operation="write", validated_catalog=False, memory=()):
        version = uuid4().hex
        if validated_catalog:
            if path != self.catalog:
                raise ValueError("Expected a catalog path")
            version = VALIDATED_CATALOG_VERSION + version[1:]
        with self._transaction(operation) as conn:
            self._fence(conn, claims)
            self._upsert(conn, path, data, version)
            for memory_path, payload in sorted(memory):
                self._upsert(conn, memory_path, payload, uuid4().hex)
        return version

    def publish(self, marker, metadata, originals, *, links=(), claims=(), operation):
        """Publish an entire new card/batch, or return False if already published."""
        with self._transaction(operation) as conn:
            self._fence(conn, claims)
            insert = self.insert(FILES).values(**self._key(marker), content=metadata, version=uuid4().hex)
            created = conn.scalar(insert.on_conflict_do_nothing().returning(FILES.c.name))
            if created is None:
                return False
            for path, data in originals:
                conn.execute(FILES.insert().values(**self._key(path), content=data, version=uuid4().hex))
            for path, source in links:
                # Copy immutable bytes entirely within the database. Both
                # resources belong to this exact tenant; no extra photo read.
                key = self._key(path)
                columns = list(key) + ["version", "content"]
                query = select(*(literal(v) for v in key.values()), literal(uuid4().hex), FILES.c.content).where(self._where(source))
                result = conn.scalar(FILES.insert().from_select(columns, query).returning(FILES.c.name))
                if result is None:
                    raise HTTPException(503, "Invoice original unavailable")
            return True

    def _owned(self, resource, owner):
        return and_(CLAIMS.c.tenant == self.tenant, CLAIMS.c.resource == resource, CLAIMS.c.owner == owner)

    def _fence(self, conn, claims):
        for claim in sorted((c for c in claims if c is not None), key=lambda c: c.resource):
            # Acquire the claim row lock in the same transaction as the
            # write; no old worker can commit after a successor owns the row.
            owned = self._owned(claim.resource, claim.owner)
            held = conn.scalar(update(CLAIMS).where(owned, CLAIMS.c.expires_ms > _now_ms(conn))
                               .values(expires_ms=CLAIMS.c.expires_ms).returning(CLAIMS.c.owner))
            if held is None:
                raise InvoiceClaimLost()

    def ensure(self, *claims):
        with self._transaction(None) as conn:
            self._fence(conn, claims)

    @contextmanager
    def locked(self, path, *, nonblocking=False):
        resource = str(path.relative_to(self.root))
        owner = uuid4().hex
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            with self._transaction(None) as conn:
                now = _now_ms(conn)
                insert = self.insert(CLAIMS).values(tenant=self.tenant, resource=resource, owner=owner,
                                                   expires_ms=now + LEASE_MS)
                claimed = conn.scalar(insert.on_conflict_do_update(
                    index_elements=list(CLAIMS.primary_key.columns), where=CLAIMS.c.expires_ms <= now,
                    set_={"owner": owner, "expires_ms": now + LEASE_MS}).returning(CLAIMS.c.owner))
            if claimed is not None:
                break
            if nonblocking or time.monotonic() >= deadline:
                raise _busy()
            time.sleep(0.05)
        stopped = Event()
        claim = _Claim(resource, owner)
        heartbeat = Thread(target=self._renew, args=(claim, stopped), daemon=True, name="invoice-lease")
        try:
            heartbeat.start()
            yield claim
        finally:
            stopped.set()
            try:
                with self._transaction(None) as conn:
                    conn.execute(delete(CLAIMS).where(self._owned(resource, owner)))
            except HTTPException:
                # The lease remains recoverable after expiry if the database
                # is temporarily unavailable during cleanup.
                pass

    def _renew(self, claim, stopped):
        while not stopped.wait(RENEW_SECONDS):
            try:
                with self._transaction(None) as conn:
                    now = _now_ms(conn)
                    renewed = conn.scalar(update(CLAIMS).where(self._owned(claim.resource, claim.owner),
                                                               CLAIMS.c.expires_ms > now)
                                          .values(expires_ms=now + LEASE_MS).returning(CLAIMS.c.owner))
                    if renewed is None:
                        return
            except HTTPException:
                # Continue to try until expiry; all writes still fence.
                pass


class _Claim:
    def __init__(self, resource, owner):
        self.resource = resource
        self.owner = owner
