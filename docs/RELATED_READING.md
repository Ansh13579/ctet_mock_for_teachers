# Related Reading for Hindi, CDP and SST

Open a completed test, find an incorrect answer, and select **Related Reading**.
The card shows the textbook or teacher-education unit, the section, a source
excerpt, and the original PDF page range. **Read Relevant Chapter** opens the
official NCERT chapter PDF when verified, or the relevant pages in the app.
The local reader preserves the original PDF layout, including tables and
illustrations, and shows readable extracted text below it.

The feature uses the recorded answer and original question from the submitted
attempt. It searches readable, same-subject sections with keyword matching an%LOCALAPPDATA%\Google\DriveFSd
the existing multilingual embeddings. A publisher page, unreadable PDF, table
of contents or similar book title alone cannot produce a chapter match.
Unseen-passage questions need the original passage. Missing or uncertain
matches show an explicit message.

## Current index

The local index contains 62 verified chapters and units, with 26 for Hindi,
25 for CDP and 11 for SST. It contains 2,987 searchable sections. Initial
coverage includes selected NCERT chapters in Classes 6–8, Class 3 Sargam
chapters and NIOS units. Additional textbooks and topics need verification
and ingestion. See [document validation](READING_VALIDATION.md) for counts,
page-level failures and examples.

The old library extractor tried only embedded text. Sargam Part 1 has no
usable embedded text layer. The replacement uses PDFium and Tesseract with
the existing English and Hindi packs. It stores page status, method,
confidence, extraction reason and retry attempts. Batch progress persists
with the source checksum. The source diagnostics report 158 successful OCR
pages out of 160. Pages 2 and 40 need review. The stricter chapter check
also excludes sparse page 38, so ten Sargam chapters are available.

NIOS units are bounded by actual numbered body headings and their
introductions. The importer checks the unit list and treats a possible
missed chapter header as a boundary. For illustrated Sargam Part 1, the
chapter ranges were checked against the contents and body images and
recorded against the exact local PDF checksum. The app extracts only the
verified range, with the page fragment adjusted to the new PDF.

## Refresh local reading material

Run these commands from the project directory.

```powershell
.\venv\Scripts\python.exe scripts/ingest_reading_documents.py --list
.\venv\Scripts\python.exe scripts/ingest_reading_documents.py --status
.\venv\Scripts\python.exe scripts/ingest_reading_documents.py --source-id A_H31 --retry --embed
.\venv\Scripts\python.exe scripts/index_ncert_chapters.py --embed
```

Use repeated `--source-id` values for selected sources, or `--subject` for
a subject import. Ingestion requires a downloaded, verified publisher source
in the resource manifest with a matching local SHA-256. The standalone
`scripts/ocr_reading_source.py A_H31` command diagnoses extraction without
replacing chapter records. Detailed results are available in
`data/reading_documents.json`, `data/reading_ocr/`, and the local
`/api/reading/status` route.

Use verified book codes in `resources/10_ncert_chapters/discovered_books.json`
to add NCERT chapters. The collector verifies the publisher's chapter
destination and compares the PDF title with the book contents before storing
the link. Use the selected book codes with
`scripts/collect_ncert_chapters.py --books CODE --chapters all`, then run the
indexing command. The existing CTET and UPTET
[syllabus mapping](../resources/10_ncert_chapters/syllabus_map.json) guides
the class preference. Source URLs in the manifest document provenance and
are never used as chapter destinations.

Ordinary reading needs no LLM or API credits. The optional `use_ai=true`
request uses the configured learning provider, including the existing
Hugging Face integration when configured. AI can identify the topic or
choose among retrieved chapter IDs. The app validates those IDs and
retains retrieval when the provider is unavailable.

## Verification

```powershell
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe scripts/reading_browser_smoke.py
.\venv\Scripts\python.exe scripts/reading_integration_smoke.py --live
```

The integration script uses isolated attempts and actual local PDFs.
`--live` additionally downloads the selected official NCERT chapter and
checks its checksum. Results are saved to `test-results/reading-integration.json`.
The feature runs in the local application. The reading index and
copyrighted PDF files have not been published to AWS.
