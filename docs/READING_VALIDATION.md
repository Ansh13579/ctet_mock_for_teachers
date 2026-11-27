# Related Reading: local document validation

Validated on 2026-11-24 without paid inference calls. This report covers the
authoritative-document pipeline in `app/reading_documents.py`; the separate NCERT
chapter catalogue has its own ingestion and validation results.

## Actual indexed coverage

| Subject | Local documents processed | Verified chapters / units | Pages processed |
| --- | ---: | ---: | ---: |
| CDP | 7 NIOS blocks | 25 | 640 |
| Hindi and language pedagogy | 3 NIOS blocks + Sargam Part 1 | 20 | 393 |
| SST and social-science pedagogy | 3 NIOS blocks | 9 | 251 |
| Total | 14 | 54 | 1,284 |

All 13 selected NIOS PDFs have readable extraction for every page. The combined
OCR report records 1,282 successful pages and two pages needing review. The
chapter importer applies an additional minimum-text check, leaving 1,281 usable
pages. These counts describe extraction and boundary validation, not a claim
that every OCR character has been manually proofread.

Sargam Part 1 was processed across all 160 physical PDF pages: 158 succeeded and
two need review (physical pages 2 and 40). Physical page 38 has successful OCR but
insufficient text for the stricter chapter gate. Chapters 2 and 3 are therefore
withheld; ten chapters are available. The blank preliminary page 2 is outside
the chapter ranges.

Sargam Part 2, NCERT focus-group documents F01/F06, and source A_H8 have not been
run through this document-segmentation command. A_H8 may be represented in the
separate NCERT chapter catalogue. This report does not establish complete
Hindi/CDP/SST syllabus coverage or complete Classes 1–12 coverage.

## Boundary evidence and examples

NIOS unit boundaries require a unit heading and its numbered introduction.
Introduction variants such as `4.1. Introduction` and `5.0. Introduction` are
supported. The explicit Block Units list is compared with detected unit numbers.
A possible body unit is a boundary barrier even when its introduction cannot be
verified; an unlocated intervening unit causes the preceding full chapter to be
withheld. Chapters are never joined across a known intervening unit.

| Source | Verified unit / chapter | Original PDF pages | Body evidence |
| --- | --- | --- | --- |
| N506_2 | Unit 4: Developing Thinking Skills | 29–58 | `4.4.1.1. PIAGET’S THEORY` on physical page 33 |
| N502_1 | Unit 1: Learning and Teaching during Early Schooling | 7–38 | Piaget stage table on page 31; Vygotsky discussion on page 33 |
| N502_1 | Unit 2: Approaches to Learning and Teaching | 39–65 | Social constructivism and Vygotsky on page 60 |
| A_H31 | Chapter 6: आ जा बादल भैया | 78–89 | Poem and associated reading activities; title verified on page 78 |
| N509_2 | Unit 5: Social and Political Life as an Integrated Subject | 51–79 | Actual social-science curriculum/pedagogy discussion, including class-wise curriculum on pages 55–56 |

The NIOS SST example is a teacher-education unit. A curriculum list mentioning
the Constitution is not evidence that it is a dedicated lesson explaining the
Constitution. Similarly, a Sargam exercise asking children to find noun words
does not establish a noun-definition lesson; the system must not label it one.

Sargam's illustrated contents page and all 12 numbered body headings were
visually checked against the local PDF. The reviewed boundary record is tied to
the exact source ID and full SHA-256; it is not an offset rule for another book
or edition. The contents image is physical page 11. The last lesson ends on
physical page 159; physical page 160 is a skill passbook and is excluded.

Each stored record preserves the original source file/hash, publisher, class
where known, actual chapter title, original page range, and verification
evidence. The authenticated reader extracts that range from the local PDF.
Official source-page URLs are provenance, not substitute chapter destinations.

## Reproduce and inspect

```powershell
.\venv\Scripts\python.exe scripts/ingest_reading_documents.py --status
.\venv\Scripts\python.exe scripts/ingest_reading_documents.py --list
.\venv\Scripts\python.exe -m pytest tests/test_reading_documents.py -q
```

The document-specific test file passes **12 tests**. It checks original page
ranges, introduction numbering variants, intervening-unit barriers, explicit
three-subject scope, SHA-bound illustrated contents, incomplete chapter
rejection, bounded section fallbacks, provenance, and actual section storage.

Machine-readable source reports are in `data/reading_documents.json`; per-page
text, method, confidence and failure reason are in `data/reading_ocr/`. The
importer also refreshes the existing library chunks from successful extraction,
so the legacy source diagnostics no longer report all Sargam pages as skipped.

Ingestion does not generate mock questions, alter marks, or update adaptive/RL
state. Embedding generation is a separate local step after content ingestion.
