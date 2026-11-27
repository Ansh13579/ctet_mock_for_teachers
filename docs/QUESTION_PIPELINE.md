# Reviewed paper dataset and adaptive full mocks

The [verified mock inventory](MOCK_INVENTORY.md) describes the numbered catalogue, measured question-bank capacity, exposure tracking, and the reference booklet intake.

The **Question dataset** screen adds local PDF/image upload, OCR, a review queue,
filtered retrieval and source links. The student site reads an exported, reviewed
dataset. Extraction and embeddings run locally, without Bedrock charges. Existing
starter tests and PDF-grounded AI generation remain available.

For instructional notes and **Study This Topic** explanations after an incorrect
answer, use the separate [learning knowledge base](LEARNING.md). Its imports,
retrieval and private explanation caches do not update the adaptive policy.

## Install and start

From the project directory in PowerShell:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-ingest.txt -r requirements-semantic.txt
.\venv\Scripts\python.exe scripts/process_papers.py ocr-setup
.\venv\Scripts\python.exe scripts/process_papers.py model-download
.\venv\Scripts\python.exe run.py
```

Tesseract must be installed separately, including its executable. Windows installs
at `C:/Program Files/Tesseract-OCR/tesseract.exe` are detected. Override with
`CTET_TESSERACT_CMD`. `ocr-setup` copies English data and downloads missing Hindi
data from the official [Tesseract language repository](https://github.com/tesseract-ocr/tessdata_fast).
No model API key is needed. The embedding model download is explicit; student
search never downloads weights from Hugging Face.

Open **Question dataset**, expand **Import paper or answer key**, and select a PDF,
PNG, JPEG, TIFF or WebP. Maximum 25 MB and 300 pages per document. Multiple-frame
TIFFs are supported. Upload a matching key with exactly the same identity fields.
The processing status, errors and review queue persist across restarts. Reuploading
an unchanged file with unchanged metadata reuses its document and question IDs.
Use **Review extracted page text** to repair OCR or reading order and reparse a
page. Original OCR lines remain in the local audit record. Reparsing a question
paper requires withdrawing any existing approvals first, so approved questions
cannot silently change. Repaired candidates still require normal answer review.

The equivalent CLI accepts exact metadata based on
[paper-metadata.example.json](paper-metadata.example.json):

```powershell
.\venv\Scripts\python.exe scripts/process_papers.py file "path/to/paper.pdf" --metadata "paper-metadata.json"
.\venv\Scripts\python.exe scripts/process_papers.py export --output data/extracted_questions.jsonl
.\venv\Scripts\python.exe scripts/process_papers.py embed
```

For catalogue imports, create a JSON object mapping catalogue record IDs to
verified metadata objects, then run:

```powershell
.\venv\Scripts\python.exe scripts/process_papers.py manifest --metadata-map data/verified-paper-identities.json --limit 5
```

This deliberately skips catalogue entries whose booklet/session/language identity
has not been verified. A year and a candidate key association alone are insufficient
to score a paper. Downloading 1,300 PDFs does not mean their questions are extracted
or approved. Import incrementally, check output, then increase the batch size.

## Extraction and answer safety

PDFium reads native PDF text with bounding boxes. Unreadable pages fall back to
Tesseract Hindi+English OCR. Images use OCR. A gutter-based layout detector orders
columns inside each page band; manual one/two-column and forced-OCR controls handle
unusual documents. Each question retains page numbers, original text, extraction
method, bounding boxes and available OCR confidence. Native text confidence is
`null`, not a fabricated perfect score. Unicode NFC normalization preserves Hindi
combining marks, superscripts, fractions and math symbols.

The deterministic parser handles numbered questions, four A–D or parenthesized
1–4 options, explicitly labelled inline answers/explanations, and separate explicit
question-number/option pairs. It never uses an LLM to reconstruct an answer.
Identity matching includes exam, year, paper, paper ID, date/shift, booklet,
language, Language I/II selections and subject option. Recognized combined CTET
QNO/ANS keys are filtered by printed set, paper, examination date and language
role; keys for other booklets/languages are not pooled. Conflicting keys,
dropped/multiple answers and low OCR
confidence remain unresolved. New contradictory keys withdraw previously approved
items from future selection. Past attempt snapshots remain immutable.

**All extracted candidates require review before scoring.** Check source text,
option order, answer evidence, subject/component/topic, difficulty and passages.
The application does not infer missing answers or fabricate explanations. When an
explanation is absent it says so. Difficulty is initially a **human estimate**.
If an answer has no matched evidence or a reviewer overrides a key, the reviewer
must record the reliable answer source and page before approval.
Subjects may be suggested from CTET numbering, but language selections and topics
are not guessed. Comprehension requires an original passage, its shared ID and type.

Formula-heavy layouts, grids, CBT question IDs, drawings, bilingual parallel
columns and legacy fonts can defeat automatic parsing. The raw originals and page
evidence remain available. Correct these manually or keep them pending; do not
approve an item whose question depends on a missing image. This first version
does not reconstruct equations as LaTeX or embed extracted diagrams in test items.
It does not claim complete extraction from every existing PDF.

Questions, document/page evidence and key pairs are stored in the existing SQLite
database. JSONL export is UTF-8. Fingerprints compare normalized stems and unordered
options, so option reordering cannot introduce a duplicate into a test. Copies with
conflicting answer text are withdrawn for review. Different source occurrences
remain in the audit database, while retrieval and test selection deduplicate them.

## Retrieval and test assembly

Approval and local server startup automatically enqueue missing/changed vectors
when `CTET_AUTO_EMBED=true` (the default). Missing model files leave vector work
pending without undoing the review. The explicit CLI reports setup errors.
`scripts/process_papers.py embed` also incrementally embeds approved pairs using the
quantized ONNX export of
[`paraphrase-multilingual-MiniLM-L12-v2`](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2).
It runs on CPU; no inference API or GPU is used. The 384-dimensional normalized
vectors are stored as float32 blobs in SQLite, alongside the existing FTS5 index.
Cosine search is exact over filtered candidates, suitable for this pilot; consider
an ANN index if the curated dataset becomes large. Hybrid search uses reciprocal
rank fusion, and supports subject, exact topic, difficulty and CTET/UPTET filters.
Explicit semantic search reports unavailable models/vectors; hybrid search labels
its lexical fallback. There is no claim that lexical matching is semantic search.

`ExtractedQuestionRetriever` is a LangChain retriever returning source-linked real
question pairs. `engine="extracted"` assembles scored tests from approved pairs
using the existing CTET section blueprint, preserving linked passages. It does not
ask the foundation model to invent or rephrase questions. An incomplete section,
missing passage group or insufficient difficulty pool produces an explicit error;
there is no fallback to fabricated questions or answer keys. UPTET items are also
searchable and available for subject practice; this app's full blueprint is CTET.

Subject practice keeps its original default starter source and its existing
generation logic. The extracted source is an additional choice. A subject request
may explicitly filter difficulty; the adaptive agent never sets it. Public search
and live attempts omit answer/evidence fields; submitted attempts include original
document, page and question-number traceability.

## Full-mock learning policy

New full-mock setup defaults to **Reviewed source questions**. Only this calibrated
source supports adaptive selection. The older starter and AI full-test sources are
retained as unrated practice and do not train the policy: their item difficulty
has not been established. They must not be represented as adapted tests.

The algorithm is a small **tabular contextual bandit with UCB exploration**, a
simple form of reinforcement learning rather than a deep neural RL model. It is
personal to the signed-in student and separated by CTET paper mode. Its context
includes the previous 150-question result (marks, percentage, correct/incorrect,
unanswered and accuracy), previous difficulty, five recent full-mock percentages
and score trend. Context bins use score band, previous difficulty and trend.

With no observations, the documented heuristic selects **medium**. With history,
it suggests a one-level decrease below 45%, a one-level increase from 75%, or the
current level in between. Three heuristic pseudo-observations regularize each
context/action mean. UCB balances accumulated real rewards with exploration;
`CTET_RL_UCB_COEFFICIENT` defaults to `0.20`. Constraints prevent two-level jumps,
hard assignments below 65%, and harder assignments after a score below 45%.
Selection never updates the policy: only submission/expiry of a real adaptive full
mock produces an observation.

The clipped `[-1,1]` reward is:

```text
0.40 × adjusted score improvement
+ 0.30 × fit to a difficulty-specific target
+ 0.15 × appropriate progression
− 0.25 × excessive difficulty penalty
+ 0.10 × (answered fraction − 1)
```

Adjusted performance adds provisional offsets `0.00 / 0.12 / 0.24` for
easy/medium/hard before comparing successive marks. Target scores are
`80% / 68% / 56%`. All components are bounded. Repeated easy tests after strong
easy performance incur a progression penalty. Higher raw marks on an easier test
therefore do not automatically produce higher reward. Offsets and targets are
transparent starting assumptions, not psychometrically calibrated abilities or
evidence of improved learning. Environment weights are configurable in
`.env.example`. Validate them with real outcomes before making learning claims.

Policy updates use the existing SQLite/DynamoDB conditional document store. The
result event and policy update share one conditional write, making retries and
concurrent submissions idempotent. Recent result history is bounded; 2,500 event
IDs per student/paper retain replay protection before requiring policy archival.
No policy has been trained successfully unless actual completed adaptive mocks
are recorded; `/api/adaptive` reports the real observation count (initially zero).

**Isolation rule:** Subject attempts never call difficulty selection, enter the
state history, calculate a reward or update a policy. Saving answers, active
unsubmitted attempts and unrated full practice also do not update the policy.
Timed-out adaptive full mocks are graded and update once, like submitted mocks.
Subject marks
cannot change the next adapted mock difficulty.

## AWS deployment

Keep ingestion and human review local to avoid long OCR jobs in Lambda. The
offline packager exports only approved pairs/vectors and their source documents;
pending candidates, private attempt history, account data and absolute local paths
are not packaged. Original question/key documents stay in the private assets
bucket. Signed-in readers receive short-lived links. The editable review/upload
APIs are disabled on the cloud site.

To include CPU semantic search, prepare/deploy with:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/deploy_aws.ps1 -SemanticSearch -PrepareOnly
# Remove -PrepareOnly when you intend to deploy.
```

This stages weights separately from the Lambda ZIP and includes Linux-compatible
ONNX dependencies in the SAM build. Cold environments fetch private weights into
`/tmp` once. Without `-SemanticSearch`, filtered/lexical retrieval and adaptive
test selection still work and hybrid search explains its fallback. CPU inference,
S3 transfers and Lambda runtime can consume credits even without model API calls;
load-test this optional configuration before enabling it for many students.

Deployment is not performed by the ingestion commands. Do not publish the upload
directory, database, raw pending-review exports or `.env` as static website files.

## References and validation

The implementation follows [Tesseract's TSV interface](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html),
the [Sentence Transformers multilingual model guidance](https://www.sbert.net/docs/sentence_transformer/pretrained_models.html),
and the [contextual-bandit setting described by Vowpal Wabbit](https://vowpalwabbit.org/tutorials/contextual_bandits.html).
These references describe the underlying methods; they do not establish this
application's extraction accuracy or learning effectiveness.

Run `python -m pytest -q` for backend checks and
`python scripts/dataset_browser_smoke.py` for the bilingual import/review UI.
Tests use isolated data and synthetic fixtures; they are not training evidence.

Each pytest run uses fresh temporary/cache folders under `test-results/pytest/`.
This avoids Windows access errors from an old `%TEMP%/pytest-of-HP` or
`.pytest_cache` created in a different execution context. Artifacts are retained
for diagnostics and excluded from Git. Explicit `--basetemp`,
`PYTEST_DEBUG_TEMPROOT` and `-o cache_dir=...` settings are still respected.
