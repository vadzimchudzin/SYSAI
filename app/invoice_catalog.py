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
    "gross_mass": "Вес брутто", "net_mass": "Вес нетто",
}
_MASS_FIELDS = frozenset(("gross_mass", "net_mass"))
_GROUP_FIELDS = {"Код", "Артикул", "Наименование", "Код во внешней ИБ", "Ставка НДС"}
_NUM = r"[0-9]+(?:[.,][0-9]+)?"
_CHAIN = rf"{_NUM}(?:\s*[xх×*]\s*{_NUM})*"
_DIM = re.compile(
    rf"(?<![^\W_])(?:(?P<thread>[mм])\s*(?P<thread_size>{_CHAIN})|"
    rf"(?P<diameter>[ø⌀ф]\s*|[оo](?=\d))(?P<diam_size>{_CHAIN})(?:\s*(?:мм|mm))?|"
    rf"(?P<length>l)\s*=?\s*(?P<length_size>{_NUM})(?:\s*(?P<length_unit>мм|mm|см|cm|м|m))?|"
    rf"(?P<base>осн(?:ование|ования|\.)?)\s*(?P<base_size>{_NUM})(?:\s*(?:мм|mm))?|"
    rf"(?P<size>{_CHAIN})(?:\s*(?P<unit>мм|mm|см|cm|м|m|дюйм(?:а|ов)?|inch|\"))?)(?![^\W_])"
)
_TOKEN = re.compile(r"[^\W_]+")
_EMPTY_DIMENSIONS = frozenset()


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")


def _features(text: str, vocabulary: dict[str, str] | None = None):
    dimensions = set()

    def extract(match):
        raw = (match['thread_size'] or match['diam_size'] or match['length_size'] or match['base_size']
               or match['size'])
        unit = match['length_unit'] if match['length'] else match['unit']
        parts = re.findall(_NUM, raw)
        if not (unit or match['thread'] or match['diameter'] or match['length'] or match['base'] or len(parts) > 1):
            return match[0]
        kind = ('thread' if match['thread'] else 'diameter' if match['diameter']
                else 'length' if match['length'] else 'base' if match['base'] else 'size')
        multiplier = {'см': 10, 'cm': 10, 'м': 1000, 'm': 1000,
                      'inch': Decimal('25.4'), '"': Decimal('25.4'),
                      'дюйм': Decimal('25.4'), 'дюйма': Decimal('25.4'),
                      'дюймов': Decimal('25.4')}.get(unit, 1)
        values = [(Decimal(p.replace(',', '.')) * multiplier).normalize() for p in parts]
        if kind == 'size':
            # 50×100 and 100×50 describe one cross-section.
            values.sort(reverse=True)
        dimensions.add((kind, '×'.join(format(value, 'f') for value in values)))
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


def _mass_text(cell) -> str:
    value = cell.value
    if value is None:
        return ''
    if type(value) in (int, float):
        if value == 0:
            return ''
        return format(Decimal(str(value)).normalize(), 'f')
    text = str(value).strip().replace(',', '.')
    if not text:
        return ''
    try:
        number = Decimal(text)
    except ArithmeticError:
        return text
    return '' if number == 0 else format(number.normalize(), 'f')


@dataclass(frozen=True, slots=True)
class CatalogRecord:
    code: str
    article: str
    name: str
    full_name: str
    unit: str
    item_class: str
    purchase_location: str
    gross_mass: str
    net_mass: str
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
    def code_records(self) -> Mapping[str, CatalogRecord]:
        records = {}
        for record in self.records:
            records.setdefault(record.code, record)
        return records

    @cached_property
    def invoice_row_match(self):
        # This cache belongs to one immutable workbook snapshot, so neither a
        # replaced workbook nor a separate department reuses cached matches.
        return lru_cache(maxsize=512)(lambda query: match_invoice_row(self, query))

    @cached_property
    def _lexicon(self):
        # Supplier articles, word stems and head nouns for invoice rows.
        return _build_lexicon(self)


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
    catalog = Catalog(tuple(records), tuple(issues), count, MappingProxyType(statuses),
                      MappingProxyType(confirmations), tuple(entries),
                      MappingProxyType({key: tuple(indices) for key, indices in exact.items()}),
                      MappingProxyType({key: tuple(indices) for key, indices in families.items()}),
                      tuple(articles), tuple(versions))
    catalog._lexicon  # build while the workbook loads, not on the first card
    return catalog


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
            fields = {field: (_mass_text(row[columns[field]]) if field in _MASS_FIELDS else
                              _text(row[columns[field]], identifier=field in ('code', 'article')))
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
        shared_dims, conflicts = _dims_match(dims, entry.dimensions)
        incompatible = bool(conflicts)
        if not (exact_code or exact_article or (not incompatible and (
            exact_name or word_match or (not words and dims and shared_dims == dims)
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
    if not result:
        # Inflected words («лотки»), leading descriptors or an article inside the
        # name: offer the closest compatible items instead of an empty list.
        for hit in _ranked(catalog, query):
            if hit.conflicts:
                continue
            result.append(_candidate(catalog, hit.index, hit.reasons()))
            if len(result) == min(4, limit):
                break
    return result


def _label_key(text: str) -> str:
    # Preserve meaningful punctuation (e.g. АБ-12 versus АБ/12).
    return ' '.join(_fold(text).split())


# Lexical inflections, not inferred product categories. Everything else must
# share its literal head noun; when evidence is missing, abstain.
_STAND_FORMS = frozenset({'стойка', 'стойки', 'стойку', 'стойке', 'стойкой',
                          'стоек', 'стойкам', 'стойками', 'стойках'})
_UNREADABLE = re.compile(r'\[(?:неразборчиво|unreadable)\]', re.IGNORECASE)
# Customs invoices append «Страна происхождения: …» to the item name.
_ORIGIN_TAIL = re.compile(r'\s*[.,;]?\s*страна\s+про[ие]\w*\.?\s*:?.*$', re.IGNORECASE | re.DOTALL)
_ARTICLE_TOKEN = re.compile(r'[^\W_]+(?:[-/][^\W_]+)*')
# Cyrillic letters that are routinely typed or recognized instead of Latin ones.
_LATIN_TWINS = str.maketrans('авекмнорстухі', 'abekmhopctyxi')
_SIZE_LIKE = re.compile(r'(?:m|dn|l|d)?\d+(?:[x*]\d+)*(?:mm|cm|m)?')
_STANDARD_PREFIXES = frozenset({'ip', 'dn', 'pn', 'aisi', 'din', 'iso', 'ral', 'awg', 'sdr', 'en'})
_STOP_WORDS = frozenset({'для', 'под', 'без', 'при', 'над', 'или', 'тип', 'вид', 'арт'})
_ADJECTIVE_ENDINGS = ('ая', 'яя', 'ое', 'ее', 'ые', 'ие', 'ый', 'ий', 'ой', 'ых', 'их',
                      'ую', 'юю', 'ого', 'его', 'ому', 'ему', 'ыми', 'ими')
_NOUN_EXCEPTIONS = ('ение', 'ание', 'тие', 'лие')  # «соединение», «покрытие», «изделие»
_CASE_ENDINGS = ('ами', 'ями', 'ов', 'ев', 'ам', 'ям', 'ах', 'ях', 'ой', 'ей', 'ом', 'ем')
_VOWELS = frozenset('аеиоуыэюяьй')
_MAX_ARTICLE_ROWS = 8
_MAX_PREFIX_ROWS = 50


def _strip_origin(text: str) -> str:
    return _ORIGIN_TAIL.sub('', text)


def _stem(word: str) -> str:
    for ending in _CASE_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[:-len(ending)]
            break
    if len(word) > 3 and word[-1] in _VOWELS:
        word = word[:-1]
    if len(word) > 4 and word.endswith('ок'):
        word = word[:-2] + 'к'
    return word


def _is_adjective(word: str) -> bool:
    if len(word) <= 4 or not word.endswith(_ADJECTIVE_ENDINGS):
        return False
    if word.endswith('ой') and len(word) <= 5:
        return False
    return not (word.endswith(_NOUN_EXCEPTIONS) and not word.endswith('тние'))


def _family(name: str) -> str:
    """Head noun of an item name: «Лестничный лоток» and «Лотки» share «лотк»."""
    seen = 0
    for token in _TOKEN.findall(_fold(_strip_origin(name))):
        if seen == 3:
            break
        if not token.isalpha() or any('a' <= char <= 'z' for char in token):
            continue  # article, size or Latin brand before the name
        seen += 1
        if token in _STAND_FORMS:
            return 'стойка'
        if len(token) < 3 or token in _STOP_WORDS or _is_adjective(token):
            continue
        return _stem(token)
    return ''


def _stems(text: str) -> set[str]:
    return {_stem(token)[:6] for token in _TOKEN.findall(_fold(text))
            if len(token) >= 3 and token.isalpha() and token not in _STOP_WORDS}


def _article_tokens(text: str):
    """Supplier articles inside free text: 35020, 6008-16L3, KIT6014-20A, CM120800HDZ."""
    for raw in _ARTICLE_TOKEN.findall(_fold(text)):
        token = raw.translate(_LATIN_TWINS)
        compact = token.replace('-', '').replace('/', '')
        if len(compact) < 5:
            continue
        if compact.isdigit():
            yield token
            continue
        letters = [char for char in compact if not char.isdigit()]
        if (not letters or len(letters) == len(compact) or
                not all('a' <= char <= 'z' for char in letters) or _SIZE_LIKE.fullmatch(token)):
            continue
        if re.match(r'[a-z]*', token)[0] in _STANDARD_PREFIXES:
            continue  # IP65, DN20, AISI304: standards, not supplier articles
        yield token


def _article_head(token: str) -> str:
    head = re.split(r'[-/]', token, maxsplit=1)[0]
    if head == token or len(head) < 5:
        return ''
    if head.isdigit() or (any(char.isdigit() for char in head) and any(char.isalpha() for char in head)):
        return head
    return ''


@dataclass(frozen=True)
class _Lexicon:
    articles: Mapping[str, tuple[int, ...]]
    prefixes: Mapping[str, tuple[int, ...]]
    stems: Mapping[str, tuple[int, ...]]
    idf: Mapping[str, float]
    entry_stems: tuple[frozenset[str], ...]
    families: tuple[str, ...]


def _build_lexicon(catalog: 'Catalog') -> _Lexicon:
    from math import log

    articles, prefixes, stems = defaultdict(set), defaultdict(set), defaultdict(set)
    entry_stems = []
    for i, record in enumerate(catalog.records):
        text = ' '.join(filter(None, (record.name, record.full_name)))
        for token in _article_tokens(f'{record.article} {text}'):
            articles[token].add(i)
            head = _article_head(token)
            if head:
                prefixes[head].add(i)
        own = frozenset(_stems(text))
        entry_stems.append(own)
        for stem in own:
            stems[stem].add(i)
    families = [''] * len(catalog.records)
    for family, indices in catalog._families.items():
        for i in indices:
            families[i] = family
    total = len(catalog.records)
    informative = max(total // 10, 3)
    return _Lexicon(
        {key: tuple(sorted(rows)) for key, rows in articles.items() if len(rows) <= _MAX_ARTICLE_ROWS},
        {key: tuple(sorted(rows)) for key, rows in prefixes.items() if len(rows) <= _MAX_PREFIX_ROWS},
        {key: tuple(sorted(rows)) for key, rows in stems.items() if len(rows) <= informative},
        {key: log((total + 1) / len(rows)) for key, rows in stems.items() if len(rows) <= informative},
        tuple(entry_stems), tuple(families))


def _dims_match(query, entry):
    """Shared and conflicting dimensions of one kind; 50×50 fits a 50 mm query."""
    common, conflicts = set(), set()
    for kind, value in query:
        same = [other for other_kind, other in entry if other_kind == kind]
        if not same:
            continue
        if value in same:
            common.add((kind, value))
            continue
        if kind == 'size':
            parts = Counter(value.split('×'))
            if any(parts <= Counter(other.split('×')) or Counter(other.split('×')) <= parts for other in same):
                common.add((kind, value))
                continue
        conflicts.add((kind, value))
    return common, conflicts


@dataclass(frozen=True, slots=True)
class _Hit:
    index: int
    level: int  # 2: whole supplier article in the name, 1: article series (KIT6014-…)
    family: str
    common_dims: frozenset
    conflicts: frozenset
    words: tuple[str, ...]

    def reasons(self, *, exact=False) -> list[str]:
        reasons = ['exact_article'] if exact else (
            ['article_in_name'] if self.level == 2 else ['article_series'] if self.level == 1 else [])
        if self.family:
            reasons.append(f'shared_leading_name: {self.family}')
        reasons.extend(f'technical_dimension: {kind} {value}' for kind, value in sorted(self.common_dims))
        if self.conflicts:
            reasons.append('technical_dimension_conflict')
        if self.words:
            reasons.append('normalized_name_tokens: ' + ', '.join(self.words))
        return reasons


def _ranked(catalog: 'Catalog', query: str) -> list[_Hit]:
    """All plausible items, best first, one per code; conflicting codes are skipped."""
    lexicon = catalog._lexicon
    text = _strip_origin(query) or query
    family = _family(text)
    _, words, dims = _features(text)
    query_words = sorted({token for token in _TOKEN.findall(_fold(text))
                          if len(token) >= 3 and token.isalpha() and token not in _STOP_WORDS})
    query_stems = {_stem(word)[:6] for word in query_words}
    levels = {}
    for token in set(_article_tokens(text)):
        for i in lexicon.articles.get(token, ()):
            levels[i] = 2
        head = _article_head(token)
        for key in filter(None, (head, token)):
            for i in (*lexicon.prefixes.get(key, ()), *(lexicon.articles.get(head, ()) if head else ())):
                levels.setdefault(i, 1)
    pool = set(levels)
    if family:
        pool.update(catalog._families.get(family, ()))
    overlap = Counter(i for stem in query_stems for i in lexicon.stems.get(stem, ()))
    pool.update(i for i, count in overlap.items() if count >= 2)

    ranked = []
    for i in pool:
        record = catalog.records[i]
        if catalog.code_status.get(record.code) == 'conflicting_code':
            continue
        entry = catalog._entries[i]
        common_dims, conflicts = _dims_match(dims, entry.dimensions)
        same_family = bool(family) and lexicon.families[i] == family
        shared = query_stems & lexicon.entry_stems[i] & lexicon.idf.keys()
        weight = sum(lexicon.idf[stem] for stem in shared)
        level = levels.get(i, 0)
        tier = (0 if same_family else 2) + bool(conflicts)
        rank = (-level, tier, -len(common_dims), -len(shared), -weight,
                abs(len(entry.words) - len(words)), i)
        ranked.append((rank, _Hit(i, level, family if same_family else '', frozenset(common_dims),
                                  frozenset(conflicts),
                                  tuple(word for word in query_words if _stem(word)[:6] in shared))))
    ranked.sort(key=lambda item: item[0])
    seen, hits = set(), []
    for _, hit in ranked:
        code = catalog.records[hit.index].code
        if code not in seen:
            seen.add(code)
            hits.append(hit)
    return hits


def _candidate(catalog: Catalog, i: int, reasons: list[str]) -> dict:
    record = catalog.records[i]
    status = catalog.code_status.get(record.code, 'unique')
    return {**asdict(record), 'code_status': status, 'reasons': reasons,
            'confirmed_material': (None if status == 'conflicting_code'
                                   else catalog.material_confirmations.get(record.code))}


def _exact_lookup(catalog: Catalog, key: str):
    hits = {}
    for i in catalog._exact.get(key, ()):
        record = catalog.records[i]
        # Identical duplicate rows with one code are one logical choice.
        # Conflicting copies remain distinct evidence, even for one code.
        identity = i if catalog.code_status.get(record.code) == 'conflicting_code' else record.code
        hits.setdefault(identity, i)
    if not hits:
        return None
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


# «Товар (продукция) согласно приложения на 2 листах» refers to the appendix, it is not a product.
_SUMMARY_ROW = re.compile(r"\W*(?:(?:товары?|продукция)\W*(?:\((?:товары?|продукция)\)\W*)?)?"
                          r"(?:согласно|по)\s+(?:приложени|перечн)")


def match_invoice_row(catalog: Catalog, query: str) -> dict:
    """Read-only invoice suggestions; never a material selection.

    `exact` means one catalog item: the whole name, code or article matches, or
    the supplier article printed in the row (35020, KIT6014-20A) is found in one
    item of the same kind with compatible dimensions. Several such items are
    `ambiguous`. Otherwise up to four closest items are `approximate`.
    """
    key = _label_key(query)
    if not key or not _TOKEN.search(key) or _UNREADABLE.search(query) or _SUMMARY_ROW.match(_fold(query)):
        return {'status': 'no_match', 'candidates': []}
    for lookup in dict.fromkeys((key, _label_key(_strip_origin(query)))):
        found = lookup and _exact_lookup(catalog, lookup)
        if found:
            return found

    hits = _ranked(catalog, query)
    family = _family(_strip_origin(query) or query)
    lexicon = catalog._lexicon
    proven = [hit for hit in hits if hit.level == 2 and not hit.conflicts and (
        not family or not lexicon.families[hit.index] or hit.family)]
    if proven:
        return {'status': 'exact' if len(proven) == 1 else 'ambiguous',
                'candidates': [_candidate(catalog, hit.index, hit.reasons(exact=True)) for hit in proven[:4]]}
    candidates = [_candidate(catalog, hit.index, hit.reasons()) for hit in hits[:4]]
    return {'status': 'approximate' if candidates else 'no_match', 'candidates': candidates}
