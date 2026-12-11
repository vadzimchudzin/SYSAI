"""Local, read-only invoice catalog. XLSX import requires openpyxl (dev dependency).

The first row is the header; the active sheet is used unless sheet_name is given.
No source rows or manual decisions are written to disk. Pass manually reviewed
code-to-bool decisions at import time; missing or ambiguous decisions are None.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping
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


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")


def _features(text: str):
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
    words = tuple(_TOKEN.findall(_DIM.sub(extract, folded)))
    return ' '.join(_TOKEN.findall(folded)), frozenset(words), frozenset(dimensions)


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


@dataclass(frozen=True)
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


@dataclass(frozen=True)
class _Entry:
    record: CatalogRecord
    names: frozenset[str]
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


def load_catalog(
    path: str | Path, *, sheet_name: str | None = None,
    material_confirmations: Mapping[str, bool] | None = None,
) -> Catalog:
    """Import item rows and retain diagnostics with Excel row numbers.

    The export has no row-kind column. Sparse named rows with only code,
    article, name, external code and/or VAT are flagged `possible_group`
    and not searched. Missing code/name rows are also flagged and excluded.
    Duplicate codes are checked across all nonblank rows, including excluded
    rows. Differences in any populated column make a duplicate conflicting.
    """
    from openpyxl import load_workbook

    confirmations = dict(material_confirmations or {})
    if any(type(k) is not str or not k or k != k.strip() or type(v) is not bool
           for k, v in confirmations.items()):
        raise ValueError('material_confirmations must map nonempty stable code strings to booleans')
    records = []
    issues = []
    seen = defaultdict(list)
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
        has_item_schema = 'unit' in columns or 'full_name' in columns or 'item_class' in columns
        for row_number, row in enumerate(rows, 2):
            if not any(cell.value is not None and cell.value != '' for cell in row):
                continue
            count += 1
            fields = {field: _text(row[columns[field]], identifier=field in ('code', 'article'))
                      if field in columns else '' for field in _COLUMNS}
            code = fields['code']
            if code:
                signature = tuple((type(c.value).__name__, c.value) if i not in (columns['code'], columns.get('article'))
                                  else _text(c, identifier=True) for i, c in enumerate(row))
                seen[code].append((row_number, signature))
            if not code or not fields['name']:
                issues.append(ImportIssue('missing_code_or_name', code, (row_number,)))
            elif has_item_schema and all(not _text(cell) or column in _GROUP_FIELDS
                                         for column, cell in zip(header, row)):
                issues.append(ImportIssue('possible_group', code, (row_number,)))
            else:
                records.append(CatalogRecord(**fields, source_row=row_number))
    finally:
        workbook.close()

    statuses = {}
    for code, occurrences in seen.items():
        if len(occurrences) > 1:
            status = ('duplicate_code' if len({signature for _, signature in occurrences}) == 1
                      else 'conflicting_code')
            statuses[code] = status
            issues.append(ImportIssue(status, code, tuple(row for row, _ in occurrences)))
    entries = []
    for record in records:
        short, short_words, short_dims = _features(record.name)
        full, full_words, full_dims = _features(record.full_name)
        entries.append(_Entry(record, frozenset(filter(None, (short, full))),
                              short_words | full_words, short_dims | full_dims))
    return Catalog(tuple(records), tuple(issues), count, MappingProxyType(statuses),
                   MappingProxyType(confirmations), tuple(entries))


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
        result.append({**vars(record), 'code_status': status, 'reasons': reasons,
                       'confirmed_material': (None if status == 'conflicting_code'
                                              else catalog.material_confirmations.get(record.code))})
    return result
