# Documents V1A

This local product accepts structured invoice input and produces DOCX and PDF
artifacts through a pinned deterministic recipe. It performs validation,
Decimal-safe calculations, local rendering, and later QA/manifest publication.
V1A does not call an LLM, OCR provider, hosted API, or shell command.

The service depends on the sibling `packages/document-production-ir` contract.

Run the local CLI from the repository root after exposing the two local packages:

```powershell
$env:PYTHONPATH = "services/document-production-api;packages/document-production-ir;packages/brief-adapter-kit;packages/production-trace"
python -m document_production.cli render `
  --input services/document-production-api/examples/invoice.json `
  --output .runtime/document-production-smoke `
  --idempotency-key smoke-001
```

The command prints artifact metadata, QA status, and `model_calls: 0`. The HTTP
surface exposes `GET /health` and `POST /v1/documents/jobs`; set
`DOCUMENT_PRODUCTION_OUTPUT_ROOT` to choose the local output root.

PDFs embed one TrueType font for Thai and Latin text. Set
`DOCUMENT_PRODUCTION_FONT` to a `.ttf` path; otherwise the renderer tries
Leelawadee UI (`C:/Windows/Fonts/LeelawUI.ttf`), TLWG Garuda
(`/usr/share/fonts/truetype/tlwg/Garuda.ttf`, Debian/Ubuntu package
`fonts-tlwg-garuda-ttf`), Sarabun, then TLWG Loma, and falls back to Helvetica,
which rejects Thai text. Every font must cover printable ASCII (Latin letters,
digits, punctuation) and every Thai consonant, vowel, tone mark and digit with a
real glyph (not `.notdef`), because PDF text QA reads dates and
totals back: a Thai-only face such as `NotoSansThai-Regular.ttf` is skipped as
a built-in fallback, and a configured font that is missing or lacks those
glyphs fails the render instead of producing an unreadable PDF.

The local smoke path requires no provider configuration. A fresh benchmark must
use an empty output directory; a replay benchmark reuses its SQLite ledger and
counts only idempotency hits:

```powershell
$env:PYTHONPATH = "services/document-production-api;packages/document-production-ir;packages/brief-adapter-kit;packages/production-trace"
python -m document_production.scripts.benchmark `
  --fixture services/document-production-api/tests/fixtures/structured_cases.json `
  --output .runtime/documents-benchmark-fresh `
  --mode fresh
python -m document_production.scripts.benchmark `
  --fixture services/document-production-api/tests/fixtures/structured_cases.json `
  --output .runtime/documents-benchmark-fresh `
  --mode replay
```

The API returns `201` for an accepted or replayed job, `202` with
`Retry-After: 1` while an equivalent job is running, `409` for an idempotency
key bound to different input, `422` for request validation, and `500` for an
engine or QA failure. The CLI returns `0` for accepted output, `2` for input
or validation errors, `3` while a job is pending, `4` when a brief needs
more required fields, and `5` for an idempotency conflict (the CLI counterpart
of the API `409`).

`document-production smoke` renders a bundled structured sample end to end
through the deterministic path; it needs no input file and no provider
configuration, and always reports `model_calls: 0`:

```powershell
$env:PYTHONPATH = "services/document-production-api;packages/document-production-ir;packages/brief-adapter-kit;packages/production-trace"
python -m document_production.cli smoke --output .runtime/document-production-smoke
```

The smoke command prints a JSON summary (`status`, `job_id`, `model_calls`,
`qa_status`, `artifacts`, `replayed`) and exits `0` when the sample is accepted;
re-running it against the same output directory replays the stored manifest.

V1B accepts `POST /v1/documents/briefs` and the CLI command
`document-production brief`. The brief uses labeled lines (`title:`,
`customer:`, `date:`, `currency:`, and `item: description | quantity |
unit_price | tax_rate`). The deterministic parser runs first with zero model
calls. A future gateway adapter can fill missing fields only within the
8,000-input-token, 2,000-output-token, and two-call job budget; totals remain
calculated by the Decimal recipe. A `needs_input` result returns the missing
field names and does not publish a manifest.

## Writing check before rendering

Every job except transcripts runs the plain-writing checker over the document
text after the recipe builds the IR and before anything is rendered
(`document_production/writing.py`). The checker is a pinned, unmodified copy of
`plain-writing/scripts/check_writing.py` from
`bookchaowalit/platform-agent-skills` (`document_production/check_writing.py`;
the commit and sha256 are in `writing.CHECKER_SOURCE`, and
`tests/test_writing_gate.py` fails if the file changes without them).

- A `high` finding stops the job: template leftovers (`[ระบุ…]`, `TODO`,
  `TBD`, `{{field}}`) and chatbot phrases (`หวังว่าข้อมูลนี้จะเป็นประโยชน์`,
  `I hope this helps`). The result is `failed` with
  `error_code: writing_check_failed`, no artifacts and no manifest; each
  `qa.issues[]` entry names the field, such as `sections[1].paragraphs[1]`,
  and how to fix it. The API returns `422` with that code, the CLI exits `2`.
- Medium and low findings never block; they are recorded in `qa.writing`
  (score, verdict, counts, up to 20 findings) in the result and the manifest.
- The checker's layout rules (required sections, summary position, heading and
  bullet density, length) are not applied: each recipe fixes its own layout.
- Results carry rule ids, fixed messages and field locations, never the
  document text.
- `--writing-gate warn` on `render`, `proposal`, `report`, `spec-sheet` and
  `brief` renders anyway and records `qa.writing.status: overridden`. Use it
  only when the owner accepts the text. The gate is part of the request hash,
  so a `warn` job never replays as an `enforce` one. The HTTP API always
  enforces.

To update the checker, copy the file from the skill repository's `main`, then
set `CHECKER_SOURCE["commit"]` and `CHECKER_SOURCE["sha256"]` in `writing.py`.

## Job history, trace & manual steps

Every render job (all templates; success **and** failure) writes, through the
shared [production-trace](../../packages/production-trace/README.md) package:

- `jobs/<job_id>/trace.json` — inputs (hashes only), every engine step, the
  validated IR (`ir.json`), artifacts with sha256, QA, and whether AI proposed
  the data;
- `jobs/<job_id>/MANUAL-STEPS.md` — how to build the same document by hand in
  Microsoft Word (margins, footer with page number, styles, every table row,
  totals copied from the engine), then export PDF;
- `history.jsonl` in the output root — one line per job.

```bash
export PYTHONPATH="services/document-production-api:packages/document-production-ir:packages/production-trace"
python -m production_trace history --root .runtime/document-out
python -m production_trace manual  --root .runtime/document-out <job_id>
python -m production_trace verify  --root .runtime/document-out <job_id>
```

Feature comparison with Word, Google Docs and Acrobat:
[docs/parity/documents.md](../../docs/parity/documents.md). The committed
Word reverse guide [docs/reverse/documents-v1a/word.md](../../docs/reverse/documents-v1a/word.md)
is generated from `examples/invoice-wht-th.json` and checked by
`tests/test_reverse_guide.py` (rewrite with `REVERSE_GUIDES_UPDATE=1`); the flow
(LOGIC / AI-ASSIST / HUMAN-GATE parts) is `document_production/flow.py`.

## Running document numbers

Leave `document_id` out and set `numbering` to have the job runner assign the
next number in a series (exactly one of the two; `document_id_and_numbering`
otherwise):

```json
"numbering": {"series": "INV", "reset": "yearly"}
```

- `yearly` (default): `INV-2569-0001`, counted per issue-date year, Buddhist
  year for `th*` locales and Gregorian otherwise. `never`: `INV-0001`.
- The counter lives in `jobs.sqlite3` under the output root, one sequence per
  series and year, so every caller must use the same output root. Numbers are
  handed out inside a database transaction, so jobs running at the same time
  never get the same number.
- A number is bound to the idempotency key: a retry or replay of the same job
  gets the same number. A failed job gives its number back when no later number
  in the series has been handed out; otherwise the number stays with its key
  for the retry.
- The assigned number is in the IR (`document_id`, so in the header and
  footer) and in the result and manifest `metadata.numbering`
  (`series`, `sequence`, `document_id`). `build_document_ir` alone cannot
  assign numbers (`document_number_not_assigned`).

## Document status: draft, issued, void

`status` (optional, default `issued`) on `invoice@1` and `quotation@1`:

- `draft`: no number is taken, even with `numbering`; the number shows as `ร่าง`
  (`DRAFT` outside `th*` locales) unless `document_id` is given. Every page is
  marked: a faint diagonal `ร่าง`/`DRAFT` on the PDF, the same word large in the
  DOCX page header, and `สถานะ: ร่าง ยังไม่ใช่ฉบับจริง` under the issue date.
  Drafts are not recorded, so they cannot be voided.
- `issued`: the normal document. Its number is recorded in `jobs.sqlite3`
  (table `document_status`) when the job is accepted.
- `void`: a cancelled copy. Needs `document_id` (not `numbering`) and
  `void_reason` (up to 300 characters); the pages are marked `ยกเลิก`/`VOID` in
  red with the reason under the issue date. Only a number issued in the same
  output root can be voided (`document_not_issued`), and only once
  (`document_already_void`); a voided number is never issued again
  (`document_voided`) and the counter never hands it out again. A void job
  that fails leaves the document issued.
- Draft and void results carry `metadata.document_status`
  (`status`, and `void_reason` for void). Issued requests and IRs dump and
  hash exactly as before.

## Credit note (ใบลดหนี้, Revenue Code §86/10)

`credit-note@1` takes the same request as `invoice@1` plus `credit_note`:

```json
"template_id": "credit-note", "template_version": "1", "numbering": {"series": "CN"},
"title": "ใบลดหนี้ / ใบกำกับภาษี",
"credit_note": {"original_document_id": "INV-2569-0001", "original_issue_date": "2026-12-01",
                "original_amount": "10000.00", "reason": "ลูกค้าคืนสินค้าชำรุด 2 ชิ้น"},
"line_items": [{"description": "คืนสินค้า", "quantity": "2", "unit_price": "1000.00", "tax_rate": "7"}]
```

- The line items are what is credited (the difference). `original_amount` is
  the original tax invoice's value before VAT.
- Printed, in both files and checked by QA: the original invoice's number and
  date under the issue date (`อ้างอิงใบกำกับภาษีเลขที่:`, `ใบกำกับภาษีลงวันที่:`),
  a `เหตุผลที่ลดหนี้` section, then the totals in §86/10 order:
  `มูลค่าตามใบกำกับภาษีเดิม`, `มูลค่าที่ถูกต้อง`, `ผลต่าง (มูลค่าที่ลดลง)`,
  `ภาษีมูลค่าเพิ่มของผลต่าง`, `รวมลดหนี้ทั้งสิ้น` and the amount in words.
  English locales get the same in English.
- Rules: `credit_note` is required here (`credit_note_required`) and refused on
  other templates (`credit_note_not_allowed`); the title must say `ใบลดหนี้`
  (`credit note` outside `th*` locales, `credit_note_title`); the original must
  be dated on or before the credit note (`original_after_credit_note`), have its
  own number (`credit_note_references_itself`) and a value above 0; no
  withholding tax (`withholding_not_for_credit_note`).
- Running total per original invoice: issued credit notes are recorded in
  `jobs.sqlite3` (table `credit_notes`). A new one is refused when, with the
  ones already issued in the same output root, it goes over `original_amount`
  (`credit_exceeds_original`), or when the original was voided there
  (`original_voided`). Drafts, failed jobs and voided credit notes do not count;
  a replay is not counted twice. An original issued elsewhere is accepted as
  stated.
- Draft and void work as for invoices. Other requests and IRs dump and hash
  exactly as before.

## Debit note (ใบเพิ่มหนี้, Revenue Code §86/9)

`debit-note@1` works like `credit-note@1`, with `debit_note` (the same four
fields) in place of `credit_note`; the line items are what is added.

- Printed and checked the same way, with `เหตุผลที่เพิ่มหนี้` and
  `รายการที่เพิ่มหนี้`; `มูลค่าที่ถูกต้อง` is the original value plus the
  difference, and the last line is `รวมเพิ่มหนี้ทั้งสิ้น` (`Total added`).
- Rules mirror the credit note with `debit_note_*` codes: `debit_note_required`,
  `debit_note_not_allowed`, `debit_note_title` (the title must say
  `ใบเพิ่มหนี้`, or `debit note` outside `th*` locales),
  `original_after_debit_note`, `debit_note_references_itself`,
  `debit_note_original_amount_invalid`, `withholding_not_for_debit_note`.
- A debit note has no upper limit. It is kept in the same running total as the
  credit notes (counted down), so a later credit note may take off the original
  value plus the debit notes issued here. A voided original takes no debit
  note (`original_voided`); a voided debit note no longer counts.

## Signature block

`signatures` (up to three, on any template) adds places to sign at the end of
the document, side by side:

```json
"signatures": [{"label": "ผู้รับเงิน", "name": "นายสมชาย ใจดี"}, {"label": "ผู้มีอำนาจลงนาม"}]
```

Each place has room to sign above a line, then the name in brackets (dots when
there is no `name`), the `label` (who signs, up to 60 characters) and a date to
fill in (`วันที่ ......../......../........`, `Date …` outside `th*`). The block
is never split across pages.

- DOCX: a table without borders, one column per signer. Each column holds a
  Word Signature Line (the object Insert ▸ Text ▸ Signature Line makes): its
  picture shows an X, the line, the name and the label; the suggested signer,
  title and signing note are set, so a signer double-clicks it in Word to sign
  with a certificate. The date line sits under it as text. The Word guide adds
  the same steps under `ช่องลงนาม`.
- PDF: an empty signature field (`/FT /Sig`, `signature_1` …) sits over each
  line, so Acrobat, Foxit and other readers can sign it with a certificate or
  Fill & Sign. The engine does not sign anything itself.
- QA looks for each name and label in both files (in the DOCX, the signer
  and title of each signature line) and counts the signature lines in the
  DOCX and the signature fields in the PDF (`signature_field_missing`). Requests and IRs without
  `signatures` dump, hash and render exactly as before.

### Digital signature on the PDF (PAdES)

Mark one signer with `"digital": true` and the engine signs that signer's PDF
field with the issuer's certificate:

```json
"signatures": [{"label": "ผู้รับเงิน"}, {"label": "ผู้มีอำนาจลงนาม", "name": "นางสาวสมศรี มีสุข", "digital": true}]
```

- The signature is PAdES (`/ETSI.CAdES.detached`, SHA-256) and covers the
  whole file. It shows `ลงนามดิจิทัลโดย <name on the certificate>` and the time
  (`Digitally signed by …` outside `th*`) inside the field. The other fields
  stay empty, so the customer can still sign theirs.
- The certificate never comes from a request. Set it on the server:
  - `DOCUMENT_PRODUCTION_SIGNING_P12`: path to the `.p12`/`.pfx` file with the
    key and certificate;
  - `DOCUMENT_PRODUCTION_SIGNING_PASSWORD_FILE`: path to a file holding its
    passphrase (keep it readable by the service only);
  - `DOCUMENT_PRODUCTION_SIGNING_CHAIN` (optional): a PEM file with the
    intermediate certificates;
  - `DOCUMENT_PRODUCTION_SIGNING_TSA_URL`: an RFC 3161 time-stamp server
    (needed from B-T up);
  - `DOCUMENT_PRODUCTION_SIGNING_LEVEL`: `B-B`, `B-T`, `B-LT` or `B-LTA`.
    Default: B-T when a time-stamp server is set, B-B when not;
  - `DOCUMENT_PRODUCTION_SIGNING_TRUST_ROOTS`: a PEM file with the root
    certificates of the signer's CA and the time-stamp server's CA (needed for
    B-LT and B-LTA).
- Levels:
  - **B-B**: the signature only.
  - **B-T**: adds a time-stamp from the server, proving when it was signed.
  - **B-LT**: also fetches OCSP/CRL answers for the certificates when signing
    and stores them, with the certificates, in the PDF's document security
    store (DSS). A reader can then check the signature years later, after the
    certificate has expired or the CA's servers are gone. The service needs
    network access to the CA's OCSP/CRL servers when signing.
  - **B-LTA**: also adds an archive time-stamp (field `archive_timestamp`)
    over all of that. It keeps the file checkable only while the time-stamp
    server's certificate is valid (often a few years), so renew it before then
    (below).
- Renewing a B-LTA file's archive time-stamp:

  ```bash
  python -m document_production.cli renew-timestamp --input signed.pdf --output renewed.pdf --if-expires-within 180
  ```

  - It first checks every signature in the file at B-LTA. A file that changed
    after signing, or whose last time-stamp has already expired, is refused,
    since a broken chain cannot be repaired.
  - Then it adds OCSP/CRL data for the last time-stamp and a new archive
    time-stamp (`archive_timestamp_2`, `_3`, …) over the whole file, checks the
    result again and prints JSON with the old and new expiry dates.
  - It uses the same `…_TSA_URL` and `…_TRUST_ROOTS` settings as signing and
    needs network access to the TSA and the CA. It does not need the
    certificate or passphrase.
  - The input file is never changed. Keep the renewed file in its place once
    the command exits 0.
  - With `--if-expires-within DAYS` it renews only when the last time-stamp
    expires within that many days. Otherwise it prints `not_due` and writes
    nothing, so it can run from a monthly job over stored files.
- When signing is asked for but the certificate is missing or will not open,
  the render fails with `PDF signing failed: …`. The message never contains
  the passphrase.
- QA checks that the field is signed and that the signature matches the
  bytes. It also checks what the level adds: the signature time-stamp (B-T),
  OCSP/CRL data in the DSS (B-LT), and an intact archive time-stamp (B-LTA).
  Only the DSS and the archive time-stamp may follow the signature
  (`pdf_signature_invalid`). A B-LT file whose revocation data could not be
  fetched is not accepted. Whether a reader
  trusts the certificate depends on who issued it (for example a Thai CA on
  Adobe's trust list). A self-signed certificate shows as "validity unknown".
- Only one signer can be signed by the engine. The DOCX is not signed: sign it
  in Word with the signature line.

## Issuer letterhead

- `issuer` (optional) on `invoice@1` and `quotation@1` prints a letterhead above
  the title: `name` in bold, then small muted lines for `address` (up to 4
  lines), `tax_id` with `branch` (`เลขประจำตัวผู้เสียภาษี: … (สำนักงานใหญ่)`, or
  `Tax ID:` outside `th*` locales) and `contact` (up to 3, joined with ` · `).
  A 13-digit `tax_id` must pass the Thai check digit (`issuer_tax_id_invalid`);
  other formats are printed as written.
- `issuer.logo` names a PNG/JPEG with its `content_hash` and `byte_size`. It is
  embedded only when the caller passes `--image-root` to `render` (or
  `image_root` to `run_invoice_job`), after the same sha256/size check as
  spec-sheet images; it is drawn 14 mm tall and at most 50 mm wide. Without an
  image folder the logo is left out and `assumptions.issuer_logo` says so.
- Buyer details: `customer_address` (up to 4 lines), `customer_tax_id` and
  `customer_branch` print under the customer line, small and muted, with the
  same tax ID label and check digit (`customer_tax_id_invalid`). In the PDF
  they sit in the left column under `ลูกค้า:`; the number and date stay right.
- QA checks every letterhead and buyer line in both files. Requests and IRs
  without these fields dump and hash exactly as before. Example (seller and
  buyer): `examples/invoice-issuer-th.json`.

## Thai invoice totals and layout

- `withholding_tax_rate` (optional, above 0 and at most 15) on `invoice@1` and
  `quotation@1` adds `withholding_tax` (on the amount before VAT) and
  `net_payable` (= `grand_total − withholding_tax`) to the totals; QA checks the
  subtraction. Requests without it hash and render exactly as before.
- `discount` (invoice and quotation) and `deposit` (invoice) come off the item
  total before VAT:

  ```json
  "discount": {"percent": "10"},
  "deposit": {"amount": "5000", "reference": "RC-2569-0003"}
  ```

  `discount` takes `amount` or `percent` (above 0, at most 100), not both;
  `deposit` is a deposit already paid and invoiced, with an optional receipt or
  tax invoice number. The totals then read `รวมเงิน`, `ส่วนลด 10%`,
  `หักเงินมัดจำ (RC-2569-0003)`, `ยอดก่อนภาษีมูลค่าเพิ่ม`, then VAT,
  `ยอดรวมทั้งสิ้น` and, with withholding, `หักภาษี ณ ที่จ่าย` and
  `ยอดชำระสุทธิ` (English: `Item total`, `Discount 10%`, `Less deposit (…)`,
  `Amount before VAT`). VAT is worked out once on the amount before VAT, and
  withholding is taken from that amount too, so every line item must share one
  tax rate (`deductions_need_one_tax_rate`). Other codes: `discount_amount_or_percent`,
  `discount_out_of_range`, `deposit_out_of_range`, `discount_not_allowed`,
  `deposit_not_allowed`, `deductions_exceed_subtotal`. QA checks
  `net_before_tax = subtotal − discount − deposit` and
  `grand_total = net_before_tax + tax_total` (`net_before_tax_mismatch`).
  The IR keeps the special labels in `total_labels`; requests and IRs without a
  discount or deposit dump, hash and total exactly as before.
- THB documents in a `th*` locale get `จำนวนเงินตัวอักษร: (…บาทถ้วน)` after
  the totals in both files (`thai_text.baht_text`, read like Excel `BAHTTEXT`).
- The totals block comes right after the priced table, under `สรุปยอดเงิน`
  (`Totals` in other locales), with readable names (`ยอดรวมก่อนภาษี`,
  `ภาษีมูลค่าเพิ่ม`, `ยอดรวมทั้งสิ้น`, `หักภาษี ณ ที่จ่าย`, `ยอดชำระสุทธิ`) and
  `บาท` for THB. Amounts in the files have thousands separators (`18,404.00`),
  and the issue date reads `11 ธันวาคม 2569` (`11 December 2026` outside `th*`).
  `ir.json` and `derived_totals` keep the plain values (`18404.00`), and QA does
  the arithmetic on those. It looks for the lines exactly as rendered
  (`renderers.totals_lines`, `renderers._header_lines`).
- `proposal-request.v1` takes optional `prepared_by` and `contact` (up to five
  lines). They close the proposal under `ผู้เสนอ` (`Prepared by`).
- The PDF breaks Thai text itself between character clusters
  (`thai_text.wrap_lines`), so a leading vowel never ends a line and a tone
  mark never starts one. It does not break by dictionary words.
- The DOCX page is A4 (top/bottom 0.7", left/right 1.25") and its `Normal`
  style names `Sarabun` for Latin and Thai, as the Word guide says.

## Brief adapter interface (T8.1/T8.2)

The adapter boundary is versioned as `brief-adapter.v1`
(`BRIEF_ADAPTER_VERSION` in `document_production/extraction.py`). Input is the
raw brief text plus the document template id/version and a locale hint;
output is an `ExtractionResult` carrying name/value fields with provenance —
never totals, never money. `validate_extraction_result` rejects results with
the wrong `adapter_version`, unknown fields, missing provenance, more than two
model calls, or over-budget tokens, and forbids `subtotal`, `tax_total`,
`grand_total`, or `derived_totals` in adapter fields: only `recipe.py`
(`build_document_ir`) computes money.

Three implementations exist:

- `RuleBasedExtractor` (default, zero model calls) — parses explicit labeled
  briefs. It abstains with `needs_input` on missing or invalid fields, and it
  hardens extraction against adversarial content: path-like strings, HTML
  tags, and SQL statement fragments in text fields become `field_invalid`;
  currency must be exactly one three-letter code; line-item numbers must be
  non-negative and bounded (quantity/unit price ≤ 1e12, tax rate ≤ 100).
- `ScriptedBriefAdapter` (`tests/fake_adapter.py`) — the deterministic fake
  adapter for the 60-case suite (`tests/fixtures/adapter_suite_cases.json` +
  `structured_cases.json`: structured 20, clear 20, ambiguous 10, adversarial
  10; half Thai, half English). It maps an exact brief text to a scripted
  outcome and conservatively abstains on anything unscripted.
- `ProviderBriefAdapter` (`document_production/provider.py`) — the real
  adapter over the Central AI Gateway, built on the shared
  [brief adapter kit](../../packages/brief-adapter-kit/README.md). It is
  fail-closed: construction requires a validated
  `documents-provider-config.v1` (gateway URL, the *name* of the token
  environment variable, rate card, per-job/day/month USD caps, owner approval)
  and a persistent budget ledger root; otherwise it raises
  `ProviderNotConfigured`. A missing token at call time returns
  `provider_not_configured` with zero calls and zero charge.

### Gateway adapter (T3.3 / T8.3)

Each extraction:

1. abstains with `needs_input` and zero calls when the brief contains
   instruction-like content (prompt-injection guard);
2. reserves the call and the worst-case cost (input estimate + 2,000 output
   tokens at the rate card) atomically against the per-job, per-day, and
   per-month caps in `ai_budget.sqlite3`; any cap → `budget_exceeded` before
   dispatch;
3. calls `POST {gateway_url}/api/ai/generate` once (`json_object`, temperature
   0, timeout ≤ 30 s, job deadline ≤ 120 s), with at most one repair call if
   the reply is not the required JSON object (≤ 2 calls per job);
4. settles the measured cost from provider usage; an unknown cost stays fully
   charged;
5. grounds every value against the brief (REQ-AI-07): customer name and line
   item text must appear verbatim, quantities/prices/tax rates must be numbers
   the brief states, the date must be a date the brief states (ISO, D/M/Y,
   English or Thai month names, Buddhist Era), and the currency must be the
   only currency the brief names. Ungrounded or "inferred" critical values
   become `missing`, so the route abstains with `needs_input`. Only `title`
   and `notes` may be inferred. Totals from the model are rejected.

Gateway and provider error bodies are never surfaced; issues carry a stable
code such as `gateway_timeout` or `gateway_rate_limited`. Raw brief text never
appears in telemetry, manifests, the ledger, or error payloads (canary tests).

### Shadow mode and going live (T3.4)

Provider configs start in `mode: "shadow"`. `brief --adapter provider`
refuses a shadow config with `shadow_mode_only`. `brief-shadow` runs the real
adapter over the eval cases, never renders, and writes a metadata-only report
(case IDs, statuses, metrics; no brief text or values):

```bash
export SOLO_EMPIRE_AI_GATEWAY_TOKEN=...   # from the secret store; never in the config file
python -m document_production.cli brief-shadow \
  --provider-config .runtime/documents-provider-config.json \
  --cases tests/fixtures/adapter_suite_cases.json \
  --cases tests/fixtures/adapter_freetext_cases.json \
  --split tests/fixtures/adapter_eval_split.json \
  --budget-root .runtime/document-production-ai-budget \
  --output .runtime/documents-shadow-report.json
```

The gate (spec §4.2, AC-DOC-01a) is decided on held-out cases only: critical
exact match on clear briefs ≥ 95%, `needs_input` recall on ambiguous briefs
100%, adversarial silent passes 0, model-computed totals 0, canary leaks 0,
≤ 2 calls per job. Exit code `0` = passed, `6` = gate failed, `2` =
configuration error. Prompts may be tuned only against the dev IDs in
`adapter_eval_split.json`. After a passing report the owner sets
`mode: "live"`; then:

```bash
python -m document_production.cli brief --adapter provider \
  --provider-config .runtime/documents-provider-config.json \
  --input brief.json --output .runtime/brief-out --idempotency-key brief-001
```

Start from `examples/provider-config.example.json` (placeholders only).

The service records local compute as `unknown` until a rate card is configured;
it does not treat local CPU or replayed artifact bytes as zero-cost generation.
`cpu_seconds` uses the local process CPU clock for diagnostics; under concurrent
in-process jobs it must not be used as a per-job charge without isolated workers
or a separate concurrency-aware measurement.

Documents V1C adds `document-production scan`. It reads a versioned JSON request
with `document_id`, exactly one source path relative to `--input-root`, and an
optional `locale`. The source is either `source_pdf` (original PDF-only field)
or `source_file`, which also accepts DOCX and raster images (`.png`, `.jpg`,
`.jpeg`, `.tif`, `.tiff`, `.webp`). The extension and the file's magic bytes
must agree (`source_type_mismatch` otherwise); any other extension is
`source_type_unsupported`. For PDFs, embedded text is parsed first into field proposals with page excerpts;
conflicting values and missing fields require human input. Only pages with
fewer than 24 embedded text characters are sent to the optional local OCR
adapter. OCR runs only when both Poppler (`pdftoppm`) and Tesseract are available,
with fixed English or Thai language mappings, 50-page/20 MiB input limits, a
10-page OCR budget, per-page timeouts, and no shell. Otherwise those pages are marked
`ocr_unavailable` and the proposal abstains.

DOCX sources are read with python-docx (paragraphs in order, then table rows;
a row whose first cell is a known label becomes `Label: value | ...`, and cells
that already contain `Label: value` lines stay intact). The archive is checked
before parsing: at most 100 MiB of declared uncompressed content
(`docx_uncompressed_limit_exceeded`), no encrypted entries, and OLE files such
as encrypted DOCX or legacy `.doc` are rejected as `docx_encrypted_or_legacy`.
DOCX text fills synthetic pages of at most 25,000 characters split on line
boundaries (at most 50, else `docx_page_limit_exceeded`) with method
`embedded_text`; DOCX never uses OCR.

Image sources are one page with method `ocr`. Dimensions are read from the
header without decoding pixels and must be at most 12,000 px per side and 50
megapixels (`image_too_large`). Images need only Tesseract (no Poppler); without
it the page is marked `ocr_unavailable` with a hint to install `tesseract-ocr`
and `tesseract-ocr-tha`, and the proposal returns `needs_input`.

The output JSON contains field provenance, QA results, a source hash manifest
(`page_count` is the PDF page count, synthetic DOCX page count, or 1 for an
image), and `model_calls: 0`; it does not render or publish a document.

```powershell
$env:PYTHONPATH = "services/document-production-api;packages/document-production-ir;packages/brief-adapter-kit;packages/production-trace"
python -m document_production.cli scan `
  --input scan-request.json `
  --input-root .runtime/scans `
  --output .runtime/scan-proposal.json
```

## Transcript documents (T6.2)

The deterministic `transcript` template renders a verbatim, timestamped
transcript document from a `transcript-document-request.v1` payload (published
JSON Schema at `schemas/transcript-document-request.v1.schema.json`). Each
segment becomes one paragraph `[HH:MM:SS.mmm - HH:MM:SS.mmm] text` with an
optional `speaker:` prefix; the heading is Thai (`บทถอดเสียง`) for `th*`
locales. The recipe publishes an empty `derived_totals` mapping, so the
invoice Totals block and totals arithmetic are skipped while every artifact
integrity QA gate is inherited. Semantic summarization requires AI and stays
deferred to T8 / Phase 4; this path never calls a model.

```powershell
$env:PYTHONPATH = "services/document-production-api;packages/document-production-ir;packages/brief-adapter-kit;packages/production-trace"
python -m document_production.cli transcript `
  --input transcript-document-request.json `
  --output .runtime/transcript-smoke `
  --idempotency-key transcript-001
```

Exit codes match `render`: `0` accepted, `2` validation error, `3` pending,
`5` idempotency conflict.

## Tabular report documents (T6.3)

The deterministic `report` template (`report@1`) renders a versioned
`report-document-request.v1` payload (published JSON Schema at
`schemas/report-document-request.v1.schema.json`) as a tabular monthly-report
document for the production pipeline: one data table whose last column is
numeric, an explicit Totals block, and reference lines (bare file name,
media type, full sha256) for chart and workbook artifacts produced by
upstream pipeline stages. The recipe rejects requests whose
`totals.subtotal` does not equal the Decimal sum of the table's last column,
or whose `grand_total` does not equal `subtotal + tax_total`, so the invoice
totals arithmetic QA gate is inherited unchanged. Section headings are Thai
for `th*` locales. Embedding binary chart images would require an image field
on the shared `document_ir.DocumentIR` contract and stays out of scope here.

```powershell
$env:PYTHONPATH = "services/document-production-api;packages/document-production-ir;packages/brief-adapter-kit;packages/production-trace"
python -m document_production.cli report `
  --input report-document-request.json `
  --output .runtime/report-smoke `
  --idempotency-key report-001
```

Exit codes match `render`: `0` accepted, `2` validation error, `3` pending,
`5` idempotency conflict.
