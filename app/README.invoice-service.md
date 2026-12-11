# Local supplier invoice workspace

This is a separate FastAPI application. It is not mounted on SYSAI’s main app.
It stores originals and review cards in a private directory, reads an optional
catalog workbook, and produces generic CSV/JSON. It does not update the catalog
or send anything to 1C. The exports are **not 1C import files**.

## Run on this machine

From the repository root, install the invoice service dependencies in your Python environment:

```bash
python -m pip install -r requirements-invoice.txt
install -d -m 700 "$HOME/.sysai-invoice-workspace"
export INVOICE_STORAGE="$HOME/.sysai-invoice-workspace"
export INVOICE_CATALOG=/absolute/path/to/catalog.xlsx  # optional; original read-only
export INVOICE_LOCAL_DEV=1
python -m uvicorn app.invoice_service:create_from_env --factory \
  --host 127.0.0.1 --port 8085 --no-proxy-headers
```

Open `http://127.0.0.1:8085/`. The workspace accepts one JPEG or PNG per card
(up to 8 MiB and 20 megapixels). PDF and HEIC uploads are not supported. Keep the
storage directory outside the checkout; do not copy real photos into the repo.

`INVOICE_LOCAL_DEV=1` only allows unauthenticated access from a loopback peer
using a loopback hostname. Do not put this mode behind a proxy. For authenticated
access, unset `INVOICE_LOCAL_DEV` and provide a strong `INVOICE_TOKEN` through
your secret manager. The UI uses HTTP Basic (user `invoice`, password the token);
MCP uses that token as a Bearer credential. Use TLS off loopback. The token
protects one shared workspace; there are no separate user roles or tenants.

## Recognition modes

- **Default: off.** Upload and review work without recognition. Manually enter
  fields and line items in the review card.
- **Configured OpenRouter mode:** set `INVOICE_OCR_ENABLED=1` (or
  `INVOICE_OCR_MODE=openrouter`) and `INVOICE_SETTINGS_DATABASE_URL`.
  Recognition uses `vision_model` from the existing SYSAI settings, not a
  hard-coded model. Use a read-only PostgreSQL account with the permissions
  needed for settings and budget reads, or a read-only SQLite URI such as
  `sqlite:///file:/absolute/path/to/sysai.db?mode=ro&uri=true`. Provide
  `OPENROUTER_API_KEY` if the existing settings do not provide the key. The
  isolated worker reads the existing settings/budget but does not write usage
  records into SYSAI. Use a provider-side spend limit for this prototype.
- **Local alternative:** set `INVOICE_OCR_MODE=local` and install Tesseract
  with `rus` and `eng` language data (e.g. `tesseract-ocr-rus` and
  `tesseract-ocr-eng` on Debian). Local recognition returns unreviewed text and
  confidence warnings, not structured fields, and sends nothing off-machine.

Uploading alone never calls either recognizer. In OpenRouter mode the operator
must explicitly consent to sending that individual photo to OpenRouter.
Do not approve that transfer for documents you are not authorized to share.
An initial structured result may prefill and save a **new, unconfirmed** draft
with validation messages; it never overwrites a saved manual draft. Read the
original to verify every line and amount. Choose catalog matches manually from
up to four candidates. Save corrections, fix blocking validation errors, and
explicitly approve the saved revision before downloading. Every edit revokes
that revision’s approval. A selected catalog code must still exist and not be
conflicting at validation, approval, and export. If the selected code becomes
invalid, reselect a valid code or clear the selection and approve the corrected
revision. Unmatched lines can be exported without a catalog code. Selecting a
code confirms only the match; it does not establish the item's type as Material.

API clients send `material_id` with `material_status: "confirmed"` only after
an explicit selection. Omit both (or send null values) for unmatched lines;
`"needs_confirmation"` is also accepted without an ID. On read, use the
`validation.items` entries and `validation.issues` to distinguish currently
valid selections from raw saved values that need correction.

## MCP and tests

The stateless `/mcp` endpoint accepts JSON-RPC POSTs (`initialize`, `tools/list`,
`tools/call`). The tools are `catalog_lookup(query)`, `draft_read(document_id)`,
`draft_validate(document_id)`, and `draft_export(document_id, revision, format)`.
Export supports `json` or `csv` and returns UTF-8 contents of an already approved
revision. Upload, recognition, correcting and approving are workspace actions.

```bash
python -m pytest -q tests/test_invoice_service.py
```

Service tests generate synthetic photos/catalogs and use mocked recognition.
They do not call OpenRouter or use production data.
