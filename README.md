# Abhyas · CTET practice

A mock-test application for Hindi, Child Development & Pedagogy (CDP), and Social Studies, with full CTET practice papers. FastAPI serves the website. Local practice uses SQLite; the AWS deployment uses Cognito, DynamoDB, S3 and Lambda. LangChain connects PDF retrieval to budgeted Amazon Bedrock question generation.

**Practise immediately with the included starter bank. Amazon Nova Lite on Bedrock replaces the dedicated Qwen endpoint. Generation is disabled by default locally; AWS deployment includes explicit daily, monthly and per-job allowances.**

For the AWS pilot and deployment commands, read [docs/AWS_DEPLOYMENT.md](docs/AWS_DEPLOYMENT.md). This code is prepared for deployment; it has not created billable AWS resources.

## Run on Windows

Install Python 3.11 or newer, then open PowerShell in this folder:

```powershell
.\start.ps1
```

The script creates `venv` if necessary, installs dependencies, creates `.env` from the example only if `.env` does not exist, and starts the app. Open **http://127.0.0.1:8000**. Press `Ctrl+C` in the terminal to stop it.

If PowerShell blocks the script, run these commands directly:

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
.\venv\Scripts\python.exe run.py
```

For a later launch, use `.\venv\Scripts\python.exe run.py`. To choose another port, add `--port 8001` and open that port in your browser. Keep the server running while using the website.

## Available tests

| Practice mode | Questions | Time |
| --- | ---: | ---: |
| Hindi, CDP, or SST subject test | 10, 20, or 30 | One minute per question |
| Paper I: CDP, Hindi, English, Mathematics, EVS | 150 | 150 minutes |
| Paper II: CDP, Hindi, English, Social Studies | 150 | 150 minutes |
| Paper II: CDP, Hindi, English, Mathematics & Science | 150 | 150 minutes |

Full mocks currently fix **Hindi as Language I and English as Language II**. Each language and CDP contribute 30 questions. Paper I has 30 Mathematics and 30 EVS questions; Paper II has 60 SST questions or 30 Mathematics plus 30 Science questions. Language comprehension uses linked passages alongside pedagogy. Subject tests are shorter practice sessions, so their proportions are rounded.

The **starter bank contains 260 original, fixed questions** across the required subjects. Test selection and option order are shuffled; repeated attempts can repeat questions. These questions are not generated from the PDFs. Their source links identify related reading rather than verified page-level evidence.

Answers, review flags, attempts, and results persist locally. The server checks the deadline and awards one mark for a correct answer, with no negative marking. It releases answer keys and explanations after submission. Scores are practice feedback, not an official qualification decision.

## Bedrock generation and cost controls

The default is **Amazon Nova Lite v1**, invoked with `us.amazon.nova-lite-v1:0` through the Bedrock Converse API. It is a low-cost model to evaluate for this task, not a claim of proven CTET accuracy. No model downloads, HF token, dedicated GPU endpoint or paid embedding service are needed.

For local live generation, configure an AWS CLI profile/temporary credentials with permission to invoke that model. Copy the relevant settings from `.env.example` to `.env`:

```dotenv
CTET_MODEL_PROVIDER=bedrock
CTET_BEDROCK_MODEL_ID=us.amazon.nova-lite-v1:0
CTET_BEDROCK_REGION=us-east-1
CTET_ENABLE_GENERATION=true
```

On Lambda, the functions use their own IAM roles. Never put access keys in the browser. Exam generation uses Bedrock. The separate local **Study This Topic** feature supports Bedrock and an optional HF provider; HF mode uses `HF_TOKEN`, `HF_ENDPOINT_URL` and `LLM_MODEL`; see [topic-learning setup](docs/LEARNING.md). The application does not provision a model server.

Each test setup offers a starter bank, saved generated questions, or PDF-grounded generation. Generation reuses a matching saved set unless the user explicitly requests a fresh set. New sets are cached after source, schema and automatic answer checks; they have not received human editorial approval. Check Hindi, scope and answer accuracy before a student launch.

Defaults are **8 new jobs per UTC day globally, 2 per student, $15/month reserved for AI, and $0.30 per job**. Generation/review requests reserve a conservative maximum before invocation, record Bedrock token usage, and release unused allowances after success. Failed jobs retain their reservation to avoid understating unknown costs. Model retries are limited to one. These limits cover this application's model use, not the total AWS bill; hosting, storage, authentication, logs and unrelated resources also consume credits. Confirm current model prices and monitor AWS Billing.

The AWS worker checkpoints small batches in S3 and resumes them through SQS. It publishes a complete test only after all batches pass. Student attempts and marks are scoped to a verified Cognito account. English is the default interface language. Hindi mode displays Hindi questions, choices and explanations from the bundled starter and reviewed banks or from the generated question set. The attempt's answers and deadline are preserved. English comprehension and English grammar expressions being tested remain in English. Full mocks run for 2 hours 30 minutes.

After approving new source questions, run `python scripts/build_question_hindi.py` to check for missing translations. Run it with `--translate --profile ctet` to fill those entries once through Bedrock and include `resources/reviewed_hindi.json` in the next deployment. Language switching uses the bundled text.

## PDF library and RAG

The separate **Previous papers** page browses CTET and regular UPTET papers and
answer keys for 2016–2026, with exam/year/language filters and provenance labels.
The current collection is partial: see [the PYQ inventory and completion command](resources/09_pyq_dataset/README.md).
These PDFs are reference documents; they are excluded from unrestricted RAG and
are not automatically converted into scored questions. Exact booklet, question
ID and final-key alignment is required first. UP Special TET and other TETs are
excluded from this collection.

Sources are catalogued in [resources/RESOURCE_INDEX.md](resources/RESOURCE_INDEX.md), with topic mappings in [resources/SYLLABUS_RESOURCE_MAP.csv](resources/SYLLABUS_RESOURCE_MAP.csv). See [resources/README.md](resources/README.md) for provenance, coverage gaps, and unavailable downloads. Textbooks and training modules can contain material outside CTET; the test blueprint and generation instructions restrict the requested scope, but editorial review remains necessary.

On first local launch, the app indexes readable reference PDFs in the background. AWS uses a prepared read-only index exported to private S3; it never extracts PDFs in an API request. You can search them in the library and rebuild the index after updating registered files. To index from the terminal:

```powershell
.\venv\Scripts\python.exe scripts\index_library.py
# Re-extract registered PDFs after changing them:
.\venv\Scripts\python.exe scripts\index_library.py --force
```

Indexing uses `pypdf` extraction and LangChain text splitting. SQLite FTS5 ranks chunks with **BM25 keyword retrieval**, filtered by subject through a LangChain retriever. No embedding service is required. Files must be registered through the resource manifest or the supported local-note list in `app/library.py`; dropping an arbitrary PDF into the folder does not register it automatically.

For a RAG test, the app retrieves source chunks, generates structured questions, validates exact source quotes and question structure, and asks the model to review the answer keys and scope. A failed batch is retried; an incomplete test is rejected. Results include source titles, one-based PDF page numbers, and supporting excerpts. Exact quote checks verify where an excerpt came from; they do not prove that the model interpreted it correctly. Automatic model review is not independent human verification.

The legacy study-library index may skip scanned pages, unreadable text and legacy Hindi encodings. The separate question and learning ingestion pipelines support layout-aware PDFium/Tesseract OCR. Source status and `data/extraction_report.json` report legacy extraction limitations; partially indexed books still have coverage gaps. Useful Hindi searches may need a related English teaching term when a reference is in English.

## Learn from incorrect answers

Submitted subject tests and full mocks show **Study This Topic** for incorrect
answers. It retrieves a focused lesson from a separate instructional knowledge
base and uses Amazon Bedrock by default, with Hugging Face as an explicit alternative. The English/Hindi
reading panel includes formulas, tables, source excerpts and page references.
Private persistent caching and daily request limits reduce repeat inference.
Reading a lesson does not update marks or the full-mock adaptive policy.

Import notes through **Study library → Manage learning materials**, configure
`AWS_PROFILE=ctet`, `CTET_LEARNING_PROVIDER=bedrock` and
`CTET_ENABLE_LEARNING=true` locally, and follow
[the setup and validation guide](docs/LEARNING.md). When relevant notes are
missing, general AI explanations require an explicit separate request. This
extension is local-only; AWS exam hosting keeps its existing behavior.

**Related Reading** uses readable sections from verified NCERT, SCERT and NIOS
chapters for Hindi, CDP and SST. It opens the official chapter PDF or the
verified chapter pages in the local reader. Matching runs without paid inference.
See [chapter collection, coverage and validation](docs/RELATED_READING.md).

The uploaded `1.pdf` and `2.pdf` were identified as **UP Special TET papers from 3 November 2026**, rather than CTET papers. They remain reference-only catalogue entries and are excluded from generation evidence. Their dropped questions and different exam scope must not become CTET answer keys.

## Storage and development

- `web/`: bilingual browser interface; `app/main.py`: authenticated FastAPI routes.
- `app/auth.py`: Cognito sessions; `app/repository.py`: conditional local/DynamoDB and immutable S3 storage.
- `app/bedrock.py`, `app/generation.py`, `app/jobs.py`, `app/worker.py`: metering, allowances, cached sets and resumable jobs.
- `infra/template.yaml`, `scripts/prepare_aws.py`, `scripts/deploy_aws.ps1`: AWS deployment and private index export.
- `app/blueprint.py`, `app/seed.py`, `app/exams.py`: section plans, starter questions, saved attempts, and server-side grading.
- `app/library.py`, `app/rag.py`: PDF retrieval and LangChain generation/review.
- `data/ctet.sqlite3`: local source index, generated questions, attempts, and results. This and `.env` are ignored by Git. Back up the database with the server stopped if you want to retain your history.

Run backend checks from the project folder:

```powershell
.\venv\Scripts\python.exe -m pytest
```

Browser checks run against an isolated test database and do not call the model:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m playwright install chromium
.\venv\Scripts\python.exe scripts\browser_smoke.py
.\venv\Scripts\python.exe scripts\aws_browser_smoke.py
```

The browser check covers answer saving/reload/resume, keyboard controls, submission, review filters, result export, a complete SST mock, Hindi passages, mobile layout, library search and model setup. Screenshots are written to ignored `test-results/`.

`run.py` binds to loopback for single-user local practice. The AWS deployment adds verified student accounts and persistent private history; a static-only host cannot run this backend. Downloaded and uploaded PDFs retain their owners' rights. Check permission before redistributing source files or publishing substantial excerpts. The app is not affiliated with CBSE or CTET.
# Paper extraction and adaptive mocks

The **Question dataset** page imports PDF/image papers and answer keys locally,
keeps uncertain extractions in a review queue, and retrieves approved question
pairs for tests. New reviewed full mocks adapt easy/medium/hard selection using a
contextual bandit. Subject tests never update that policy. See
[setup, review and deployment instructions](docs/QUESTION_PIPELINE.md).

