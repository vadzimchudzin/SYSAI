"""Local, read-only invoice catalog. XLSX import requires openpyxl (dev dependency).

The first row is the header; the active sheet is used unless sheet_name is given.
No source rows or manual decisions are written to disk. Pass manually reviewed
code-to-bool decisions at import time; missing or ambiguous decisions are None.
"""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal
from functools import cached_property, lru_cache
from hashlib import sha256
from heapq import nsmallest
import json
from pathlib import Path
import re
from types import MappingProxyType
from typing import BinaryIO, Mapping
import unicodedata


_COLUMNS = {
    "code": "Код", "article": "Артикул", "name": "Наименование",
    "full_name": "Полное наименование", "unit": "Базовая ед. изм.",
    "item_class": "Класс ТМЦ", "purchase_location": "Место приобретения",
}
_GROUP_FIELDS = {"Код", "Артикул", "Наименование", "Код во внешней ИБ", "Ставка НДС"}
_NUM = r"[0-9]+(?:[.,][0-9]+)?"
_CHAIN = rf"{_NUM}(?:\s*[xх×*]\s*{_NUM})*"
_DIM = re.compile(
    rf"(?<![^\W_])(?:(?P<thread>[mм])\s*(?P<thread_size>{_CHAIN})|"
    rf"(?P<diameter>[ø⌀ф])\s*(?P<diam_size>{_CHAIN})(?:\s*(?:мм|mm))?|"
    rf"(?P<size>{_CHAIN})(?:\s*(?P<unit>мм|mm|см|cm|м|m|дюйм(?:а|ов)?|inch|\"))?)(?![^\W_])"
)
_TOKEN = re.compile(r"[^\W_]+")
_EMPTY_DIMENSIONS = frozenset()


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")


def _features(text: str, vocabulary: dict[str, str] | None = None):
    dimensions = set()

    def extract(match):
        raw = match['thread_size'] or match['diam_size'] or match['size']
        unit = match['unit']
        parts = re.findall(_NUM, raw)
        if not (unit or match['thread'] or match['diameter'] or len(parts) > 1):
            return match[0]
        kind = 'thread' if match['thread'] else 'diameter' if match['diameter'] else 'size'
        multiplier = {'см': 10, 'cm': 10, 'м': 1000, 'm': 1000,
                      'inch': Decimal('25.4'), '"': Decimal('25.4'),
                      'дюйм': Decimal('25.4'), 'дюйма': Decimal('25.4'),
                      'дюймов': Decimal('25.4')}.get(unit, 1)
        values = tuple(format((Decimal(p.replace(',', '.')) * multiplier).normalize(), 'f') for p in parts)
        dimensions.add((kind, '×'.join(values)))
        return ' '

    folded = _fold(text)
    words = _TOKEN.findall(_DIM.sub(extract, folded))
    if vocabulary is not None:
        words = [vocabulary.setdefault(word, word) for word in words]
    return ' '.join(_TOKEN.findall(folded)), frozenset(words), (
        frozenset(dimensions) if dimensions else _EMPTY_DIMENSIONS)


def _text(cell, *, identifier=False) -> str:
    value = cell.value
    if value is None:
        return ''
    if identifier and type(value) in (int, float) and int(value) == value:
        # Excel stores numeric identifiers without padding. Recover it only when
        # the cell explicitly uses a simple all-zero number format.
        fmt = cell.number_format or ''
        return str(int(value)).zfill(len(fmt) if re.fullmatch(r'0+', fmt) else 0)
    return str(value).strip()


@dataclass(frozen=True, slots=True)
class CatalogRecord:
    code: str
    article: str
    name: str
    full_name: str
    unit: str
    item_class: str
    purchase_location: str
    source_row: int


@dataclass(frozen=True)
class ImportIssue:
    kind: str
    code: str
    source_rows: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _Entry:
    record: CatalogRecord
    names: tuple[str, ...]
    words: frozenset[str]
    dimensions: frozenset[tuple[str, str]]


@dataclass(frozen=True)
class Catalog:
    records: tuple[CatalogRecord, ...]
    issues: tuple[ImportIssue, ...]
    rows_read: int
    code_status: Mapping[str, str]
    material_confirmations: Mapping[str, bool]
    _entries: tuple[_Entry, ...]
    _exact: Mapping[str, tuple[int, ...]]
    _families: Mapping[str, tuple[int, ...]]
    _articles: tuple[str, ...]
    _record_versions: tuple[str, ...]

    @cached_property
    def invoice_row_match(self):
        # This cache belongs to one immutable workbook snapshot, so neither a
        # replaced workbook nor a separate department reuses cached matches.
        return lru_cache(maxsize=512)(lambda query: match_invoice_row(self, query))


def load_catalog(
    path: str | Path | BinaryIO, *, sheet_name: str | None = None,
    material_confirmations: Mapping[str, bool] | None = None,
) -> Catalog:
    """Import item rows and retain diagnostics with Excel row numbers.

    The export has no row-kind column. Sparse named rows with only code,
    article, name, external code and/or VAT are flagged `possible_group`
    and not searched. Missing code/name rows are also flagged and excluded.
    Duplicate codes are checked across all nonblank rows, including excluded
    rows. Differences in any populated column make a duplicate conflicting.
    """
    confirmations = dict(material_confirmations or {})
    if any(type(k) is not str or not k or k != k.strip() or type(v) is not bool
           for k, v in confirmations.items()):
        raise ValueError('material_confirmations must map nonempty stable code strings to booleans')
    records, issues, count, statuses, versions = _scan_catalog(path, sheet_name, record_versions=True)
    vocabulary = {}
    entries = []
    for record in records:
        short, short_words, short_dims = _features(record.name, vocabulary)
        if not record.full_name or record.full_name == record.name:
            entries.append(_Entry(record, (short,) if short else (), short_words, short_dims))
        else:
            full, full_words, full_dims = _features(record.full_name, vocabulary)
            entries.append(_Entry(record, tuple(filter(None, (short, full))),
                                  short_words | full_words,
                                  short_dims | full_dims if short_dims and full_dims else short_dims or full_dims))
    exact, families, articles = defaultdict(list), defaultdict(list), []
    for i, record in enumerate(records):
        article = _label_key(record.article)
        articles.append(article)
        for value in {_label_key(record.name), _label_key(record.full_name),
                      _label_key(record.code), article} - {''}:
            exact[value].append(i)
        family = _family(record.name)
        if family:
            families[family].append(i)
    return Catalog(tuple(records), tuple(issues), count, MappingProxyType(statuses),
                   MappingProxyType(confirmations), tuple(entries),
                   MappingProxyType({key: tuple(indices) for key, indices in exact.items()}),
                   MappingProxyType({key: tuple(indices) for key, indices in families.items()}),
                   tuple(articles), tuple(versions))


def catalog_import_summary(path: str | Path | BinaryIO) -> dict[str, int]:
    """Validate an upload without building a search index that will be discarded."""
    records, issues, _, statuses, _ = _scan_catalog(path, None)
    if not any(statuses.get(record.code) != 'conflicting_code' for record in records):
        raise ValueError('No usable catalog records')
    return {'records': len(records), 'issues': len(issues)}


def _signature(row, identifiers):
    # Keep values and type names separately to avoid allocating a tuple for
    # every cell. Excel identifiers compare by their normalized text instead.
    kinds, values = [], []
    for i, cell in enumerate(row):
        if i in identifiers:
            kinds.append(None)
            values.append(_text(cell, identifier=True))
        else:
            value = cell.value
            kinds.append(type(value).__name__)
            values.append(value)
    return tuple(kinds), tuple(values)


def _fingerprint(row, identifiers):
    return hash(_signature(row, identifiers))


def _record_version(row, header, identifiers):
    # Fingerprint all populated columns, not only the search fields: a new
    # technical attribute may invalidate a previous selection. Row/column
    # reordering does not change the meaning of a record.
    fields = sorted((header[i] or f'unnamed:{i}', 'identifier' if i in identifiers else type(cell.value).__name__,
                     _text(cell, identifier=i in identifiers))
                    for i, cell in enumerate(row) if cell.value not in (None, ''))
    return sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def _scan_catalog(path, sheet_name, *, record_versions=False):
    from openpyxl import load_workbook

    records = []
    versions = []
    issues = []
    first_seen = {}
    repeats = {}
    count = 0
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.active if sheet_name is None else workbook[sheet_name]
        rows = iter(sheet.iter_rows())
        header = [_text(cell) for cell in next(rows, ())]
        for label in ('Код', 'Наименование'):
            if label not in header:
                raise ValueError(f'Missing catalog column: {label}')
        if any(n > 1 for col, n in Counter(header).items() if col):
            raise ValueError('Duplicate catalog column names')
        columns = {field: header.index(label) for field, label in _COLUMNS.items() if label in header}
        identifiers = (columns['code'], columns.get('article'))
        has_item_schema = 'unit' in columns or 'full_name' in columns or 'item_class' in columns
        for row_number, row in enumerate(rows, 2):
            if not any(cell.value is not None and cell.value != '' for cell in row):
                continue
            count += 1
            fields = {field: _text(row[columns[field]], identifier=field in ('code', 'article'))
                      if field in columns else '' for field in _COLUMNS}
            code = fields['code']
            if code:
                fingerprint = _fingerprint(row, identifiers)
                first = first_seen.setdefault(code, (row_number, fingerprint))
                if first[0] != row_number:
                    repeated_rows, differs = repeats.setdefault(code, ([first[0]], False))
                    repeated_rows.append(row_number)
                    if not differs and fingerprint != first[1]:
                        repeats[code] = (repeated_rows, True)
            if not code or not fields['name']:
                issues.append(ImportIssue('missing_code_or_name', code, (row_number,)))
            elif has_item_schema and all(column in _GROUP_FIELDS or not _text(cell)
                                         for column, cell in zip(header, row)):
                issues.append(ImportIssue('possible_group', code, (row_number,)))
            else:
                records.append(CatalogRecord(**fields, source_row=row_number))
                if record_versions:
                    versions.append(_record_version(row, header, identifiers))
        # Hashes provide a cheap negative test only. Verify equal hashes
        # against the original values to keep exact duplicate semantics,
        # including collisions and changes in otherwise unused columns.
        verify = {row: code for code, (numbers, differs) in repeats.items()
                  if not differs for row in numbers}
        signatures = {}
        if verify:
            for row_number, row in enumerate(sheet.iter_rows(min_row=2, max_row=max(verify)), 2):
                code = verify.get(row_number)
                if code is not None and not repeats[code][1]:
                    signature = _signature(row, identifiers)
                    numbers, _ = repeats[code]
                    if signatures.setdefault(code, signature) != signature:
                        repeats[code] = (numbers, True)
                        signatures.pop(code)
                    elif row_number == numbers[-1]:
                        signatures.pop(code)
    finally:
        workbook.close()

    statuses = {}
    for code in sorted(repeats, key=lambda code: first_seen[code][0]):
        numbers, differs = repeats[code]
        status = 'conflicting_code' if differs else 'duplicate_code'
        statuses[code] = status
        issues.append(ImportIssue(status, code, tuple(numbers)))
    return records, issues, count, statuses, versions


def search_candidates(catalog: Catalog, query: str, limit: int = 4) -> list[dict]:
    """Return at most four JSON-ready matches, with evidence rather than probabilities.

    Exact whole-query identifiers outrank name matches. Name lookup requires
    all normalized word tokens and rejects explicitly incompatible dimensions
    of the same kind. Dimension-only queries require an actual dimension match.
    Duplicate rows remain visible; conflicting codes cannot confirm material.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError('limit must be a nonnegative integer')
    identifier = _fold(query.strip())
    if not identifier or not limit:
        return []
    name, words, dims = _features(query)
    ranked = []
    for entry in catalog._entries:
        record = entry.record
        reasons = []
        exact_code = identifier == _fold(record.code)
        exact_article = bool(record.article) and identifier == _fold(record.article)
        exact_name = bool(name) and name in entry.names
        word_match = bool(words) and words <= entry.words
        shared_dims = dims & entry.dimensions
        incompatible = any(d not in entry.dimensions and any(k == d[0] for k, _ in entry.dimensions) for d in dims)
        if not (exact_code or exact_article or (not incompatible and (
            exact_name or word_match or (not words and dims and dims <= entry.dimensions)
        ))):
            continue
        if exact_code:
            reasons.append('exact_code')
        if exact_article:
            reasons.append('exact_article')
        if exact_name:
            reasons.append('normalized_name_exact')
        elif word_match:
            reasons.append('normalized_name_tokens: ' + ', '.join(sorted(words)))
        reasons.extend(f'technical_dimension: {kind} {value}' for kind, value in sorted(shared_dims))
        if incompatible:
            reasons.append('technical_dimension_conflict')
        rank = (-exact_code, -exact_article, -exact_name, -len(shared_dims),
                len(entry.words - words), record.source_row)
        ranked.append((rank, record, reasons))
    result = []
    for _, record, reasons in sorted(ranked, key=lambda hit: hit[0])[:min(4, limit)]:
        status = catalog.code_status.get(record.code, 'unique')
        result.append({**asdict(record), 'code_status': status, 'reasons': reasons,
                       'confirmed_material': (None if status == 'conflicting_code'
                                              else catalog.material_confirmations.get(record.code))})
    return result


def _label_key(text: str) -> str:
    # Preserve meaningful punctuation (e.g. АБ-12 versus АБ/12).
    return ' '.join(_fold(text).split())


# Lexical inflections, not inferred product categories. Everything else must
# share its literal leading noun; when evidence is missing, abstain.
_STAND_FORMS = frozenset({'стойка', 'стойки', 'стойку', 'стойке', 'стойкой',
                          'стоек', 'стойкам', 'стойками', 'стойках'})
_UNREADABLE = re.compile(r'\[(?:неразборчиво|unreadable)\]', re.IGNORECASE)
_ARTICLE_FRAGMENT = re.compile(r'[^\W_]+(?:[-./_][^\W_]+)*')
_FAMILY_HEAD = re.compile(r'^[^\W\d_]+(?=\s|$)')


def _family(name: str) -> str:
    head = _FAMILY_HEAD.match(_fold(name).lstrip())
    if not head:
        return ''
    first = head[0]
    if first in _STAND_FORMS:
        return 'стойка'
    # Shared leading descriptors (e.g. «металлическая») are not evidence
    # of item type. Deliberately abstain rather than guess the head noun.
    if first.endswith(('ая', 'яя', 'ое', 'ее', 'ые', 'ие', 'ный', 'ний', 'ский', 'овый', 'енный')):
        return ''
    return first


def _candidate(catalog: Catalog, i: int, reasons: list[str]) -> dict:
    record = catalog.records[i]
    status = catalog.code_status.get(record.code, 'unique')
    return {**asdict(record), 'code_status': status, 'reasons': reasons,
            'confirmed_material': (None if status == 'conflicting_code'
                                   else catalog.material_confirmations.get(record.code))}


def match_invoice_row(catalog: Catalog, query: str) -> dict:
    """Conservative, read-only invoice suggestions; never a material selection."""
    key = _label_key(query)
    if not key or not _TOKEN.search(key) or _UNREADABLE.search(query):
        return {'status': 'no_match', 'candidates': []}

    hits = {}
    for i in catalog._exact.get(key, ()):
        record = catalog.records[i]
        # Identical duplicate rows with one code are one logical choice.
        # Conflicting copies remain distinct evidence, even for one code.
        identity = i if catalog.code_status.get(record.code) == 'conflicting_code' else record.code
        hits.setdefault(identity, i)
    if hits:
        exact = (len(hits) == 1 and all(catalog.code_status.get(catalog.records[i].code) != 'conflicting_code'
                                        for i in hits.values()))
        candidates = []
        for i in list(hits.values())[:4]:
            record = catalog.records[i]
            reasons = []
            if _label_key(record.code) == key:
                reasons.append('exact_code')
            if catalog._articles[i] == key:
                reasons.append('exact_article')
            if key in (_label_key(record.name), _label_key(record.full_name)):
                reasons.append('normalized_name_exact')
            candidates.append(_candidate(catalog, i, reasons))
        return {'status': 'exact' if exact else 'ambiguous', 'candidates': candidates}

    family = _family(query)
    indices = catalog._families.get(family, ())
    if not indices:
        return {'status': 'no_match', 'candidates': []}
    _, words, dims = _features(query)
    fragments = frozenset(_ARTICLE_FRAGMENT.findall(key))
    query_words = words - {word for word in words if _family(word) == family}
    seen = set()

    def ranked():
        for i in indices:
            entry = catalog._entries[i]
            record = entry.record
            code_status = catalog.code_status.get(record.code)
            if code_status == 'conflicting_code' or record.code in seen:
                continue
            seen.add(record.code)
            article = catalog._articles[i]
            article_match = article in fragments and any(char.isdigit() for char in article)
            common_dims = dims & entry.dimensions
            conflicts = {d for d in dims - entry.dimensions if any(k == d[0] for k, _ in entry.dimensions)}
            characteristics = query_words & entry.words
            rank = (len(conflicts), -article_match, -len(common_dims), -len(characteristics),
                    abs(len(entry.words) - len(words)), i)
            yield rank, i, article_match, common_dims, conflicts, characteristics

    candidates = []
    for _, i, article_match, common_dims, conflicts, characteristics in nsmallest(4, ranked()):
        reasons = [f'shared_leading_name: {family}']
        if article_match:
            reasons.append('article_in_name')
        reasons.extend(f'technical_dimension: {kind} {value}' for kind, value in sorted(common_dims))
        if conflicts:
            reasons.append('technical_dimension_conflict')
        if characteristics:
            reasons.append('normalized_name_tokens: ' + ', '.join(sorted(characteristics)))
        candidates.append(_candidate(catalog, i, reasons))
    return {'status': 'approximate' if candidates else 'no_match', 'candidates': candidates}
