# Topic learning after an incorrect answer

After submitting either a subject test or a full mock, select **Study This Topic**
on an incorrect answer. The application reads the question, selected option and
recorded answer from your submitted attempt. It retrieves instructional excerpts
and creates five sections: overview, concepts, explanation, application to your
answer, and revision points. English/Hindi follows the interface selection.

## Local setup

Run these commands from the project folder:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-ingest.txt -r requirements-semantic.txt
.\venv\Scripts\python.exe scripts/process_papers.py ocr-setup
.\venv\Scripts\python.exe scripts/process_papers.py model-download
```

Tesseract itself must also be installed. Set `CTET_TESSERACT_CMD` if it is not on
PATH or in the usual Windows installation directory. Model download installs a
small CPU embedding model; the explanation LLM runs remotely.

Add these settings to your existing `.env`; preserve your other settings:

```dotenv
CTET_ENABLE_LEARNING=true
CTET_LEARNING_PROVIDER=bedrock
AWS_PROFILE=ctet
CTET_BEDROCK_REGION=us-east-1
CTET_BEDROCK_MODEL_ID=us.amazon.nova-lite-v1:0
CTET_LEARNING_MAX_TOKENS=2400
CTET_LEARNING_TEMPERATURE=0.25
CTET_LEARNING_TIMEOUT_SECONDS=90
CTET_LEARNING_DAILY_CALL_LIMIT=40
CTET_LEARNING_USER_DAILY_CALL_LIMIT=24
CTET_LEARNING_CONTEXT_CHARS=9000
```

Bedrock is the default learning provider and follows `CTET_MODEL_PROVIDER` if
`CTET_LEARNING_PROVIDER` is absent. Lesson generation has its own enable flag;
it does not require enabling fresh exam generation. Nova Lite v1 and Nova Micro
v1 have approved cost estimates; evaluate teaching quality before choosing Micro.

Sign in and install browser-login support if needed:

```powershell
aws login --profile ctet
.\venv\Scripts\python.exe -m pip install -r requirements-aws-local.txt
```

The application uses the existing AWS profile/IAM credential chain and Bedrock
Converse transport. It never requires an AWS secret key in frontend code or
an HF token for Bedrock. A metadata check makes no inference request:

```powershell
.\venv\Scripts\python.exe scripts/ingest_learning.py check-model
.\venv\Scripts\python.exe run.py
```

New Bedrock lesson calls, including missing-topic classification, share the
existing `CTET_MONTHLY_AI_BUDGET_USD` ledger with exam generation. Before each
call, the app reserves a conservative input/output upper bound, then settles
successful responses using actual token counts. Failed/ambiguous calls retain
their reservation. Calls use one SDK attempt and the separate learning daily
limits; they do not consume the exam-job daily quota. All estimates remain
separate from AWS invoices and other hosting/service costs. Cached lessons
make no model request. AWS credits and model invocation permissions are required.

### Optional Hugging Face provider

Set `CTET_LEARNING_PROVIDER=huggingface` to explicitly use the previous HF path:

```dotenv
HF_TOKEN=your_token_with_inference_provider_permission
LLM_MODEL=meta-llama/Llama-3.1-8B-Instruct
HF_PROVIDER=novita
HF_ENDPOINT_URL=
LLM_TEMPERATURE=0.3
LLM_MAX_TOKENS=1800
HF_TIMEOUT_SECONDS=45
HF_MAX_RETRIES=1
```

HF provider/task support is checked at runtime. A dedicated endpoint is optional
and must support chat completions. HF settings and billing limits are ignored
when Bedrock is selected; there is no automatic paid-provider fallback.
Hugging Face may return HTTP403 for its monthly spending limit. The app reports
that separately from token-permission errors; replacing a token does not change
the account's spending limit. HF call counts are not a monetary spending cap.

## Import learning resources

Open **Study library → Manage learning materials**. Upload a textbook chapter,
notes, lecture, reference or worked explanations. Select its subject and, where
known, chapter, topic and subtopic. Choose one/two columns explicitly if automatic
reading order needs correction. Import is local-administrator-only, limited to
25 MB and 300 pages per document. Refresh the panel to see extraction status.

The terminal alternative uses [learning-metadata.example.json](learning-metadata.example.json):

```powershell
.\venv\Scripts\python.exe scripts/ingest_learning.py file "path/to/notes.pdf" --metadata docs/learning-metadata.example.json
.\venv\Scripts\python.exe scripts/ingest_learning.py embed
.\venv\Scripts\python.exe scripts/ingest_learning.py status
```

For an already registered instructional source, import its original file with
an explicit subject. Question papers, keys and excluded exams are rejected:

```powershell
.\venv\Scripts\python.exe scripts/ingest_learning.py library --source-id SOURCE_ID --subject cdp
```

Import does not call an LLM. It reuses layout-aware PDFium/Tesseract extraction,
retains original page lines and confidence, and groups headings and paragraphs
into bounded chunks that can cross page boundaries. Chapter/topic metadata is
explicit or labelled as a heading heuristic. Original files and pages remain
available through authenticated source links.

The local database was seeded on 23 November 2026 with the supplied CDP notes,
NIOS 503 Block 1 (language learning, indexed for Hindi pedagogy), and NIOS 509
Block 2 (social science). These provide 702 eligible chunks and 702 local vectors.
The supplied Hindi master notes were also processed, but their low OCR confidence
left zero eligible chunks; they remain visible with an extraction warning.
This is starting coverage, not a complete or editorially verified CTET syllabus.
The NIOS language reference is English; lessons can still be requested in Hindi.

`learning_*` tables form a separate knowledge base from `extracted_questions`.
Question papers do not automatically become lessons. Existing library chunks are
not silently treated as topic-labelled educational evidence. Import relevant
instructional documents before expecting grounded explanations.

## Retrieval and explanation safeguards

- Subject and available topic/subtopic filters narrow retrieval. SQLite FTS5 and
  the existing multilingual ONNX encoder combine lexical and cosine relevance.
  Without embeddings, lexical retrieval continues with a visible notice.
- Low-confidence OCR, unreadable encoding and question-only chunks are excluded.
  Redundant chunks are removed and context is bounded. A LangChain
  `LearningRetriever` exposes the same retrieval behavior.
- Missing topic metadata triggers a cached LLM classification step. Topic and
  retrieval caches contain public question data, never the student's selection.
- Personalized explanations are stored persistently under a hash of the owner,
  question/selected answer, model settings, UI language and corpus revision.
  Simultaneous duplicate requests share a lease; successful repeats need no
  inference. Changing source content invalidates the cache.
- If no relevant excerpts exist, no explanation request is made until the user
  explicitly asks for general AI knowledge. That mode has no document citations.
- Structured output must preserve the recorded answer and five lesson sections.
  Source IDs and exact supporting quotes are checked against retrieved chunks.
  Reported source/key conflicts suppress the proposed lesson and request review.
  Prompts treat OCR content as data rather than instructions.
- Markdown uses a restricted DOM renderer: raw HTML, model links and images are
  text. Local KaTeX renders formulas with trust disabled. Lists, tables and code
  are supported without executing generated content.
- Reading uses submitted snapshots directly; it does not submit or grade an
  attempt, change difficulty, or call the adaptive policy. Subject tests remain
  independent of full-mock adaptation.

## Validation and limits

```powershell
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe scripts/learning_browser_smoke.py
.\venv\Scripts\python.exe scripts/learning_pipeline_smoke.py
```

Tests mock paid inference. The pipeline smoke uses clearly synthetic native PDF
and scanned-image resources and the real installed local OCR/embedding model.

This feature is currently **local-only**. AWS topic-learning endpoints return
an explicit unavailable response; HF tokens and learning caches are not deployed.
The existing AWS exam flow remains supported.

OCR preserves recognized equations/table text but cannot reconstruct every
formula, diagram or table reliably. Heuristic topic labels and retrieval need
source review. Exact-quote checks validate attribution, not every generated claim;
the model can still misunderstand an excerpt or miss a key conflict. Starter
answers are authored practice answers; AI-generated test answers are labelled as
unverified. Optional AI practice-question generation is omitted to reduce cost.

API routes: `GET /api/learning/status`, `GET /api/learning/sources`,
`POST /api/learning/upload`, `GET /api/learning/documents/{id}`,
`GET /api/learning/documents/{id}/file`, and `POST /api/learning/explain`.
Explanation requests accept only attempt ID, question ID, language and an explicit
general-knowledge opt-in; client-supplied answers are rejected.

Implementation: `app/learning_knowledge.py` and `learning_models.py` manage OCR,
chunks and vectors; `app/learning_model.py` selects metered Bedrock lessons or optional HF;
`app/hf_learning.py` handles HF chat and provider checks;
`app/learning.py` handles ownership, prompts, validation and private caches;
`learning_routes.py` integrates FastAPI; `web/learning.js` provides the reading
and import panels. KaTeX's MIT license is in `web/vendor/katex/LICENSE`.

Provider references: [HF provider availability](https://huggingface.co/docs/inference-providers/en/hub-api),
[HF inference client](https://huggingface.co/docs/huggingface_hub/en/guides/inference),
and [Llama 3.1 8B model card](https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct).
