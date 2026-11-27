# Verified mock inventory

The **Verified mocks** catalogue has ten numbered slots per exam and subject or full-paper series. The supported subjects are Hindi, Child Development & Pedagogy, and Social Studies. Each subject mock contains 30 questions and runs for 25 minutes. The counts below use **All difficulties**. A narrower difficulty filter can have fewer complete sets.

Both exams offer Paper I and two Paper II streams, Social Studies and Mathematics & Science. Each paper has 150 questions, 150 minutes, one mark per correct answer and zero negative marks. This app uses Hindi I and English II. Core section counts follow each bulletin. UPTET language sections cover passage comprehension, grammar and usage, and language teaching. CTET Hindi comprehension includes prose and poetry, while CTET English uses two prose passages. [CBSE information bulletin](https://ctet.nic.in/document/ctet-sept-2026-information-bulletin/) · [UPESSC UPTET information booklet](https://imgeng.jagran.com/images/2026/03/20/template/image/UP-TET-2026-Notification-OUT-1774017085418.pdf)

**Choose a mock test** opens the numbered catalogue. **Start next mock** selects the lowest unattempted number that has a complete set. Each row shows whether the mock is unattempted, in progress, completed, or unavailable. **Custom practice** opens the existing practice setup.

Starting a number saves the user's series plan so the remaining question sets stay available in any order. When the bank or difficulty changes, the app replans unstarted numbers around the questions already served. Starting a number again opens the original attempt and timer. Earlier 10-question subject mocks and attempts numbered 11–15 remain accessible from history. The 30-question subject mocks have their own progress and overlap statistics.

## Measured local inventory

| Series | CTET complete | UPTET complete |
| --- | ---: | ---: |
| Hindi | 2 | 5 |
| Child Development & Pedagogy | 3 | 3 |
| Social Studies | 4 | 4 |
| Paper I | 2 | 2 |
| Paper II · Social Studies | 2 | 2 |
| Paper II · Mathematics & Science | 2 | 2 |

The expansion added **926 distinct questions**. That total includes 651 authored practice items and 275 math problems adapted from the MIT-licensed GSM8K dataset. The math intake checks annotated arithmetic with exact rational operations, requires the last step to match the answer and screens normalized stems for repeated templates. The bank now has **1,056 distinct approved questions**, including the earlier approved paper extracts. The added items have four choices, a keyed answer, an explanation, a topic, a difficulty estimate and a study reference. The result screen displays original and licensed provenance. [Authored corpus](../resources/original_practice/) · [NIOS and NCERT study references](../resources/RESOURCE_INDEX.md) · [GSM8K source](https://github.com/openai/grade-school-math) · [Included MIT license](../resources/licensed_practice/GSM8K-LICENSE.txt)

Ten subject mocks require 300 distinct eligible questions per exam and subject. The current bank falls short by at least 148–192 questions per subject series before accounting for section quotas. CTET Hindi also requires eligible prose and poetry groups. Each full-paper series assembles two mocks with 300 distinct questions per series. Ten full mocks require 1,500 distinct eligible questions per series in the required sections, levels and linked reading sets. The distinct eligible question deficits range from 785 to 1,074 per full-paper series before accounting for section and passage constraints. Question sets for different papers can draw from the same relevant sections. [Per-section counts and shortfalls](mock-inventory.json)

| Full-paper series | CTET minimum question shortfall | UPTET minimum question shortfall |
| --- | ---: | ---: |
| Paper I | 885 | 855 |
| Paper II · Social Studies | 1,074 | 1,044 |
| Paper II · Mathematics & Science | 815 | 785 |

The CTET bank has 10 eligible Hindi poetry questions and each paper needs at least five. The UPTET bank has 20 eligible Hindi content questions and each paper needs ten. Each exam also has 30 eligible English pedagogy questions for a section that needs 15 per paper. These limits cap each full-paper series at two complete sets with the current bank.

The local API validation started all **33** available mocks in reverse numerical order, saved responses and review flags, submitted answers and reopened the scored attempts. It checked section counts, timers, answer keys and zero duplicate slots within every series. In the workflow that completed all subject mocks first, the two full mocks in each series reused between 80 and 227 subject questions out of 300 full-paper slots. The largest overlap was the UPTET Social Studies stream.

## Selection and review

The sampler keeps each section blueprint, linked reading passages and any selected difficulty. It excludes questions and flagged near-duplicates already issued in the same numbered series. It first tries to assemble a complete set using questions unseen in the other mock format for the same exam. If that cannot fill every section, it prioritizes unused topics and questions in the available bank. Cross-format reuse is still necessary in the measured inventory, especially for Paper II Social Studies. Scores, answer keys and explanations become visible after submission.

The contextual bandit assigns full-mock difficulty separately for CTET and UPTET and by paper. When the assigned level lacks a complete set, the catalogue can offer an easier or mixed-difficulty set and labels the fallback. Completing a fallback leaves the adaptive policy untouched. Completing a full mock at the assigned level updates the existing reward and policy. Subject mocks bypass the bandit.

Deduplication checks question IDs, Unicode-normalized text, passage and unordered options, with Devanagari marks preserved. The multilingual encoder compares indexed question vectors even when stems share few words. Automatic merges require highly similar wording, the same options and the same answer. Conflicting answer texts exclude affected items. Review decisions can merge flagged pairs or keep them distinct. The optional environment variables `CTET_DUPLICATE_REVIEW_THRESHOLD`, `CTET_DUPLICATE_MERGE_THRESHOLD` and `CTET_DUPLICATE_SEMANTIC_THRESHOLD` default to `0.82`, `0.96` and `0.93`. The inventory scan found zero unresolved duplicate pairs at those thresholds.

Import the practice packs, generate the inventory and exercise the student flow in an isolated copy of the local bank.

```powershell
.\venv\Scripts\python.exe scripts/import_original_practice.py --embed
.\venv\Scripts\python.exe scripts/mock_inventory.py --output docs/mock-inventory.json
.\venv\Scripts\python.exe scripts/verify_mock_series.py --allow-partial
```

The workflow check compares the number of available mocks with the ten-test target. With `--allow-partial`, it also tests currently available series while reporting their actual counts. It leaves student attempts and the main database intact.

Reproduce the booklet intake and audit locally.

```powershell
.\venv\Scripts\python.exe scripts/ingest_reference_booklets.py
```

Use the **Question dataset** review queue to confirm original text, four options, key evidence, passage where needed, topic, subtopic and difficulty. The booklet intake stages candidates. It keeps uncertain OCR text and incomplete or dropped answers in review. Use `--booklet H` to target an individual reference booklet. The intake option `--refresh-unreviewed` only replaces untouched question extractions. For an uncertain duplicate, inspect the `left_id` and `right_id` entries in the audit and record a decision.

```powershell
.\venv\Scripts\python.exe scripts/mock_inventory.py --decide LEFT_QUESTION_ID RIGHT_QUESTION_ID distinct --output docs/mock-inventory.json
```

## December 2022 computer-based papers

The CBT importer reads native question and option IDs, resolves the shift by the exam date and paper stream, then matches the position to the final-key row for the correct subject and language. It excludes missing, ambiguous, and multiple-answer rows. OCR of question images enters the review queue with the question ID, option IDs, and original source and key page references. Seven transcribed SST questions from the first CBT batch were verified against their original pages and added to the approved bank. [CBSE CBT archive](https://ctet.nic.in/question-paper-december-2022/) · [CBSE December 2022 final key](https://ctet.nic.in/document/ctet_dec22_ans_key/)

The audit found **3,272 single-answer matches across 22 local booklets**. Eight booklets had 150 matching positions. The first imports staged **330 questions** from three booklets. These counts include potentially repeated items and require a text, passage, syllabus, and difficulty review before they contribute to the catalogue.

```powershell
.\venv\Scripts\python.exe scripts/ingest_ctet_cbt.py
.\venv\Scripts\python.exe scripts/ingest_ctet_cbt.py --stage --booklet ctet-d6ab01785caace2c-e5fc56333060
```

[Full measured audit](mock-inventory.json) · [OCR and answer-review workflow](QUESTION_PIPELINE.md)
