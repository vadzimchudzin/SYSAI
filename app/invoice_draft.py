"""Pure invoice draft validation and generic exports (not a 1C import format).

Inputs are flat header fields plus a list of ``items``. Line ``unit_price`` is
exclusive of VAT; all ``total`` fields are inclusive of VAT. Unknown values are
None, blank, or the OCR marker [неразборчиво]/[unreadable]. Text is kept verbatim.
Confirmation is an explicit application action, not an authorization mechanism:
the caller must authorize it and store/bind approval to the reviewed revision.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, ROUND_HALF_UP, localcontext
import io
import json
import re
import unicodedata
from collections.abc import Mapping


SCHEMA_VERSION = 1
_BASE_HEADER_FIELDS = ("number", "date", "supplier", "supplier_tax_id", "currency", "subtotal", "vat", "total")
_BASE_ITEM_FIELDS = ("name", "country", "code", "unit", "quantity", "unit_price", "subtotal", "vat_rate", "vat", "total",
               "material_id", "material_status")
# Additive source metadata. Keep it distinct from financial/item quantities.
_MEASURE_FIELDS = ("gross_mass", "gross_mass_unit", "net_mass", "net_mass_unit", "cargo_places")
_MEASURE_NUMBERS = {"gross_mass", "net_mass", "cargo_places"}
HEADER_METADATA_FIELDS = (
    "document_type", "supplier_address", "supplier_bank_details",
    "consignee", "consignee_tax_id", "consignee_address", "consignee_bank_details",
    "payer", "payer_tax_id", "payer_address", "payer_bank_details",
    "carrier", "carrier_tax_id", "carrier_address", "driver", "vehicle",
    "vehicle_registration", "trailer_registration", "waybill_number", "waybill_date",
    "transport_customer", "transport_contract", "shipment_basis",
    "loading_address", "unloading_address", "accompanying_documents",
    *_MEASURE_FIELDS, "cargo_places_in_words", "gross_mass_in_words",
    "dispatch_authorized_by", "dispatched_by", "accepted_by", "received_by",
    "additional_requisites",
)
ITEM_METADATA_FIELDS = (*_MEASURE_FIELDS, "packaging", "additional_requisites")
HEADER_FIELDS = (*_BASE_HEADER_FIELDS, *HEADER_METADATA_FIELDS)
ITEM_FIELDS = (*_BASE_ITEM_FIELDS, *ITEM_METADATA_FIELDS)
_UNKNOWN = re.compile(r"\[(?:неразборчиво|unreadable)\]", re.IGNORECASE)
_CENT = Decimal("0.01")


def parse_decimal(value: str | int | Decimal) -> Decimal:
    """Parse exact localized numbers, without extracting a token from prose.

    A lone comma/dot is decimal (including for fractional quantities/prices).
    Repeated punctuation may group thousands, and with both punctuation marks
    the rightmost is decimal. Spaces (incl. NBSP) and apostrophes can also
    group thousands. Group sizes must be exact; grouping styles may not mix
    within the integer part. Use strings for fractional JSON inputs, not floats.
    """
    if isinstance(value, Decimal):
        if not value.is_finite() or value.adjusted() >= 24 or value.as_tuple().exponent < -12:
            raise ValueError("number outside supported precision")
        raw = format(value, "f")
    elif isinstance(value, int) and not isinstance(value, bool):
        if value.bit_length() > 80:
            raise ValueError("number outside supported precision")
        raw = str(value)
    elif isinstance(value, str):
        raw = value.strip()
    else:
        raise ValueError("expected exact numeric text")
    if len(raw) > 100:
        raise ValueError("number outside supported precision")
    raw = raw.translate(str.maketrans({"−": "-", "\u00a0": " ", "\u202f": " ", "’": "'"}))
    sign = ""
    if raw.startswith("(") and raw.endswith(")"):
        sign, raw = "-", raw[1:-1].strip()
    elif raw[:1] in ("-", "+"):
        sign, raw = raw[0], raw[1:].lstrip()
    decimal_sep = None
    if "." in raw and "," in raw:
        decimal_sep = raw[max(raw.rfind("."), raw.rfind(","))]
    else:
        decimal_sep = next((c for c in ".," if raw.count(c) == 1), None)
    fraction = None
    if decimal_sep:
        if raw.count(decimal_sep) != 1:
            raise ValueError("repeated decimal separator")
        raw, fraction = raw.split(decimal_sep)
        if not re.fullmatch(r"[0-9]{1,12}", fraction):
            raise ValueError("invalid fractional part")
    if not re.fullmatch(r"[0-9]+", raw):
        if not re.fullmatch(r"[0-9]{1,3}([., '])[0-9]{3}(?:\1[0-9]{3})*", raw):
            raise ValueError("invalid digit grouping")
        raw = re.sub(r"[., ']", "", raw)
    if len(raw) > 24:
        raise ValueError("number outside supported precision")
    result = Decimal(sign + raw + ("." + fraction if fraction is not None else ""))
    return result.copy_abs() if not result else result


def item_display_label(item: Mapping) -> str:
    """For display only: never replace the source label with a catalog label."""
    name, code = item.get("name"), item.get("code")
    if not name:
        return ""
    suffix = f" ({code})"
    return name if not code or name.rstrip().endswith(suffix) else name + suffix


def material_selection_issue(row: Mapping) -> tuple[str, str] | None:
    """Validate the raw selection pair, independently of catalog existence.

    ``confirmed`` means the operator selected a catalog code, not that the
    catalog record's type is known to be Material.
    """
    code, status = row.get("material_id"), row.get("material_status")
    if status not in (None, "needs_confirmation", "confirmed"):
        return "material_status", "invalid_material_status"
    if status != "confirmed":
        return ("material_id", "unconfirmed_material_id") if code is not None else None
    if code is None or isinstance(code, str) and not code.strip():
        return "material_id", "confirmed_material_missing_id"
    if not isinstance(code, str) or len(code) > 300 or code != code.strip() or _UNKNOWN.search(code):
        return "material_id", "invalid_material_id"
    return None


def validate_draft(payload: Mapping) -> dict:
    """Return JSON-ready snapshot with ordered issues (path/code/severity).

    Required fields and inconsistent arithmetic block confirmation. Optional
    missing/unreadable fields remain null with warnings. No fields are filled
    using arithmetic or inferred material matches. Amounts are decimal strings.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("invoice draft must be an object")
    issues = []

    def issue(path, code, error=True):
        issues.append({"path": path, "code": code, "severity": "error" if error else "warning"})

    def field(obj, key, prefix="", *, required=False, numeric=False):
        value = obj.get(key)
        path = prefix + key
        if value is None or isinstance(value, str) and not value.strip():
            issue(path, "missing", required)
            return None
        if isinstance(value, str) and _UNKNOWN.search(value):
            issue(path, "unreadable", required)
            # Retain a partially readable text label verbatim for review.
            return value if key in {"name", "additional_requisites"} else None
        if not numeric:
            if isinstance(value, str):
                return value
            issue(path, "invalid_text")
            return None
        if key == "vat_rate" and isinstance(value, str) and value.rstrip().endswith("%"):
            value = value.rstrip()[:-1]
        try:
            return format(parse_decimal(value), "f")
        except ValueError:
            issue(path, "invalid_number")
            return None

    def metadata(obj, keys, prefix=""):
        result = {}
        for key in keys:
            # Absence is normal on older drafts and on forms without these fields.
            if key not in obj:
                continue
            value = obj[key]
            if value is None or isinstance(value, str) and not value.strip():
                result[key] = None
                continue
            result[key] = field(obj, key, prefix, numeric=key in _MEASURE_NUMBERS)
            if key in _MEASURE_NUMBERS and result[key] is not None:
                number = Decimal(result[key])
                if number < 0 or (key == "cargo_places" and number != number.to_integral_value()):
                    issue(prefix + key, "invalid_cargo_places" if key == "cargo_places" else "negative_mass")
                    result[key] = None
        for key in ("gross_mass", "net_mass"):
            unit = key + "_unit"
            if result.get(key) is not None and not result.get(unit):
                if obj.get(unit) is None or isinstance(obj[unit], str) and not obj[unit].strip():
                    issue(prefix + unit, "missing_mass_unit", False)
        return result

    header = {key: field(payload, key, required=key in {"number", "date", "supplier", "currency", "total"},
                         numeric=key in {"subtotal", "vat", "total"}) for key in _BASE_HEADER_FIELDS}
    header.update(metadata(payload, HEADER_METADATA_FIELDS))
    if header["date"] is not None:
        try:
            source = header["date"].strip()
            if re.fullmatch(r"[0-9]{2}[.][0-9]{2}[.][0-9]{4}", source):
                day, month, year = source.split(".")
                source = f"{year}-{month}-{day}"
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", source):
                raise ValueError
            header["date"] = date.fromisoformat(source).isoformat()
        except ValueError:
            issue("date", "invalid_date")
    if header["currency"] is not None and not re.fullmatch(r"[A-Z]{3}", header["currency"]):
        issue("currency", "invalid_currency_format")

    rows = payload.get("items")
    items = []
    if not isinstance(rows, list) or not rows:
        issue("items", "missing" if rows is None or rows == [] else "invalid_items")
        rows = []
    for index, row in enumerate(rows):
        prefix = f"items[{index}]."
        if not isinstance(row, Mapping):
            issue(prefix[:-1], "invalid_item")
            row = {}
        item = {key: field(row, key, prefix, required=key in {"name", "quantity", "unit_price", "total"},
                           numeric=key in {"quantity", "unit_price", "subtotal", "vat_rate", "vat", "total"})
                for key in _BASE_ITEM_FIELDS if key not in {"material_id", "material_status"}}
        item.update(metadata(row, ITEM_METADATA_FIELDS, prefix))
        problem = material_selection_issue(row)
        item["material_id"] = None if problem else row.get("material_id")
        item["material_status"] = None if problem and problem[0] == "material_status" else row.get("material_status")
        if problem:
            key, code = problem
            issue(prefix + key, code)
        items.append(item)

    def number(obj, key):
        return Decimal(obj[key]) if obj[key] is not None else None

    def equals(actual, expected, path, code):
        if actual != expected:
            issue(path, code)

    # Bound input to 24 integer and 12 fractional digits; this precision
    # fits multiplication and accumulation without caller-context rounding.
    with localcontext(Context(prec=90, rounding=ROUND_HALF_UP)):
        for index, item in enumerate(items):
            prefix = f"items[{index}]."
            qty, price, net, rate, tax, gross = (number(item, k) for k in
                                                  ("quantity", "unit_price", "subtotal", "vat_rate", "vat", "total"))
            if rate is not None and not 0 <= rate <= 100:
                issue(prefix + "vat_rate", "vat_rate_out_of_range")
                rate = None
            base = net
            if qty is not None and price is not None:
                computed = (qty * price).quantize(_CENT, rounding=ROUND_HALF_UP)
                if net is not None:
                    equals(net, computed, prefix + "subtotal", "line_subtotal_mismatch")
                else:
                    base = computed
            expected_tax = tax
            if base is not None and rate is not None:
                computed_tax = (base * rate / 100).quantize(_CENT, rounding=ROUND_HALF_UP)
                if tax is not None:
                    equals(tax, computed_tax, prefix + "vat", "line_vat_mismatch")
                else:
                    expected_tax = computed_tax
            if base is not None and expected_tax is not None and gross is not None:
                equals(gross, base + expected_tax, prefix + "total", "line_total_mismatch")
        net, tax, gross = (number(header, k) for k in ("subtotal", "vat", "total"))
        if None not in (net, tax, gross):
            equals(gross, net + tax, "total", "invoice_total_mismatch")
        for key in ("subtotal", "vat", "total"):
            values = [number(item, key) for item in items]
            stated = number(header, key)
            if stated is not None and values and None not in values:
                equals(stated, sum(values), key, "line_sum_mismatch")
    return {"schema_version": SCHEMA_VERSION, **header, "items": items, "issues": issues}


@dataclass(frozen=True, slots=True, init=False)
class ConfirmedDraft:
    """Immutable content snapshot produced only through confirmation."""

    _json: str

    def __new__(cls):
        raise TypeError("use confirm_draft")


def confirm_draft(payload: Mapping, *, confirmed: bool) -> ConfirmedDraft:
    """Explicitly confirm raw input after review; never trust supplied status/issues."""
    if confirmed is not True:
        raise ValueError("explicit confirmation required")
    snapshot = validate_draft(payload)
    if any(issue["severity"] == "error" for issue in snapshot["issues"]):
        raise ValueError("draft has blocking validation issues")
    draft = object.__new__(ConfirmedDraft)
    object.__setattr__(draft, "_json", json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    return draft


def export_json(draft: ConfirmedDraft) -> str:
    """Stable JSON with decimal strings and original source labels."""
    if not isinstance(draft, ConfirmedDraft):
        raise TypeError("export requires a confirmed draft")
    return draft._json


def _csv_text(value: str | None) -> str:
    if value is None:
        return ""
    # Some spreadsheet readers ignore leading whitespace, controls or format
    # characters when detecting a formula. Check the first significant char.
    normalized = unicodedata.normalize("NFKC", value)
    significant = next((c for c in normalized if not c.isspace() and unicodedata.category(c) not in {"Cc", "Cf"}), "")
    if significant in {"=", "+", "-", "@"} or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def _export_rows(draft: ConfirmedDraft, escape_text):
    snapshot = json.loads(export_json(draft))
    # Preserve the original column positions, including issues. Append only
    # source columns present in this draft; old drafts retain their CSV layout.
    extra_header = [key for key in HEADER_METADATA_FIELDS if key in snapshot]
    extra_items = [key for key in ITEM_METADATA_FIELDS if any(key in row for row in snapshot["items"])]
    yield ["schema_version", *_BASE_HEADER_FIELDS, *(f"item_{key}" for key in _BASE_ITEM_FIELDS), "issues",
                     *extra_header, *(f"item_{key}" for key in extra_items)]
    header_numeric = {"subtotal", "vat", "total"}
    item_numeric = header_numeric | {"quantity", "unit_price", "vat_rate"}
    by_line = [[] for _ in snapshot["items"]]
    invoice_issues = []
    for warning in snapshot["issues"]:
        line = re.match(r"items\[([0-9]+)\]", warning["path"])
        if line:
            by_line[int(line[1])].append(warning)
        else:
            invoice_issues.append(warning)
    for item, line_issues in zip(snapshot["items"], by_line):
        yield [snapshot["schema_version"],
                         *(snapshot[k] if k in header_numeric else escape_text(snapshot[k]) for k in _BASE_HEADER_FIELDS),
                         *(item[k] if k in item_numeric else escape_text(item[k]) for k in _BASE_ITEM_FIELDS),
                         json.dumps(invoice_issues + line_issues, ensure_ascii=False, separators=(",", ":")),
                         *(snapshot.get(k) if k in _MEASURE_NUMBERS else escape_text(snapshot.get(k)) for k in extra_header),
                         *(item.get(k) if k in _MEASURE_NUMBERS else escape_text(item.get(k)) for k in extra_items)]


def export_csv(draft: ConfirmedDraft) -> str:
    """Fixed column order, with spreadsheet formula prefixes escaped."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerows(_export_rows(draft, _csv_text))
    return stream.getvalue()


def export_xlsx(draft: ConfirmedDraft) -> bytes:
    """Use explicit text cells to preserve decimals, leading zeros and raw labels."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title="Invoice")
    sheet.freeze_panes = "A2"

    invalid_xml = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]")

    def excel_cell(value):
        if value is None or type(value) is int:
            return value
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = "s"
        return cell

    # Validate before starting the streamed worksheet, so a rejected field
    # cannot leave a partially written workbook.
    rows = list(_export_rows(draft, lambda value: value))
    for row in rows:
        for value in row:
            # Reject XML-invalid or too long values rather than silently truncating.
            if isinstance(value, str) and (len(value) > 32767 or invalid_xml.search(value)):
                raise ValueError("A field cannot be represented in Excel")
    for row in rows:
        sheet.append([excel_cell(value) for value in row])
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()
