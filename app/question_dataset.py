"""Persistent reviewed question pairs and hybrid retrieval in the existing SQLite index."""
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import random
import re
import sqlite3
import time

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from . import config
from .storage import connection
from .dataset_models import PaperMetadata, QuestionReview, DatasetSearch
from .paper_extraction import normalize, extract_pages, parse_questions, parse_key
from . import embeddings

SCHEMA = '''
CREATE TABLE IF NOT EXISTS paper_documents (
 id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL,
 metadata TEXT NOT NULL, identity TEXT NOT NULL, status TEXT NOT NULL,
 error TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS paper_pages (
 document_id TEXT NOT NULL, page INTEGER NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(document_id,page));
CREATE TABLE IF NOT EXISTS paper_keys (
 document_id TEXT NOT NULL, ordinal INTEGER NOT NULL, identity TEXT NOT NULL,
 question_number INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(document_id,ordinal));
CREATE TABLE IF NOT EXISTS extracted_questions (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
 subject TEXT, component TEXT, topic TEXT, difficulty TEXT, exam_type TEXT NOT NULL,
 status TEXT NOT NULL, payload TEXT NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS extracted_filter ON extracted_questions(status,subject,component,difficulty,exam_type);
CREATE INDEX IF NOT EXISTS extracted_fingerprint ON extracted_questions(fingerprint);
CREATE VIRTUAL TABLE IF NOT EXISTS extracted_fts USING fts5(id UNINDEXED,text,tokenize='unicode61');
CREATE TABLE IF NOT EXISTS question_vectors (
 question_id TEXT PRIMARY KEY, model TEXT NOT NULL, text_hash TEXT NOT NULL, vector BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS question_duplicate_decisions (
 left_id TEXT NOT NULL, right_id TEXT NOT NULL, decision TEXT NOT NULL,
 PRIMARY KEY(left_id,right_id));
'''

PUBLIC_FIELDS = {'question_id','document_id','question_number','question','options','subject','component',
                 'topic','subtopic','difficulty','difficulty_method','exam_type','paper_year','paper','level','source',
                 'pages','passage','passage_id','passage_type','reviewed','status','fingerprint','provenance'}


def initialize_dataset():
    if not config.is_cloud():
        with connection() as db:
            db.executescript(SCHEMA)


def has_dataset(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='extracted_questions'").fetchone() is not None


def identity_hash(metadata):
    return hashlib.sha256(json.dumps(metadata.identity(), sort_keys=True).encode()).hexdigest()


def fingerprint(question, options, passage=''):
    # Option reordering must not allow a duplicate into the same test.
    value = [normalize(question).casefold(), sorted(normalize(v).casefold() for v in options.values()),normalize(passage).casefold()]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def _inferred_subject(meta, number):
    if meta.subject:
        return meta.subject
    if meta.exam_type != 'CTET':
        return None
    if number <= 30:
        return 'cdp'
    # Numbering outside CDP varies by paper/cycle. In particular, CTET primary
    # booklets commonly place maths/EVS before the languages. Do not infer those
    # subjects from this app's mock section order.
    return None


def register_document(content, filename, metadata):
    if config.is_cloud():
        raise ValueError('Process papers offline, review them, then deploy the prepared dataset.')
    initialize_dataset()
    suffix = Path(filename).suffix.lower()
    if suffix not in ('.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.webp'):
        raise ValueError('Use a PDF, PNG, JPEG, TIFF or WebP document.')
    if not content or len(content) > 25 * 1024 * 1024:
        raise ValueError('Documents must be between 1 byte and 25 MB.')
    if suffix == '.pdf' and b'%PDF-' not in content[:1024]:
        raise ValueError('The file is not a PDF.')
    sha = hashlib.sha256(content).hexdigest()
    values = metadata.model_dump()
    for key in ('text_language','first_page','last_page','first_question','last_question','option_style'):
        if values[key] == PaperMetadata.model_fields[key].default:
            del values[key]
    signature = json.dumps(values, sort_keys=True)
    did = hashlib.sha256((sha + signature + ':parser-v1').encode()).hexdigest()[:32]
    root = config.DB.parent / 'dataset_uploads'
    root.mkdir(exist_ok=True, parents=True)
    path = root / (sha + suffix)
    if not path.is_file():
        path.write_bytes(content)
    now = time.time()
    with connection() as db:
        row = db.execute('SELECT status FROM paper_documents WHERE id=?', (did,)).fetchone()
        if not row:
            db.execute('INSERT INTO paper_documents VALUES(?,?,?,?,?,?,?,?,?,?)', (
                did, sha, Path(filename).name, str(path), signature, identity_hash(metadata), 'queued', None, now, now))
    return did


def _write_question(db, question):
    q = question
    q['fingerprint'] = fingerprint(q['question'], q['options'],q.get('passage',''))
    db.execute('INSERT INTO extracted_questions VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET fingerprint=excluded.fingerprint,subject=excluded.subject,component=excluded.component,topic=excluded.topic,difficulty=excluded.difficulty,status=excluded.status,payload=excluded.payload,updated=excluded.updated', (
        q['question_id'], q['document_id'], q['fingerprint'], q.get('subject'), q.get('component'), q.get('topic'),
        q.get('difficulty'), q['exam_type'], q['status'], json.dumps(q, ensure_ascii=False), time.time()))
    db.execute('DELETE FROM extracted_fts WHERE id=?', (q['question_id'],))
    if q['status'] == 'approved':
        db.execute('INSERT INTO extracted_fts(id,text) VALUES(?,?)', (q['question_id'], search_text(q)))
    db.execute('DELETE FROM question_vectors WHERE question_id=?', (q['question_id'],))


def _refreshable(db, did):
    return not db.execute("SELECT 1 FROM extracted_questions WHERE document_id=? AND (status='approved' OR json_extract(payload,'$.reviewed_at') IS NOT NULL)", (did,)).fetchone() and not db.execute("SELECT 1 FROM paper_pages WHERE document_id=? AND json_extract(payload,'$.transcribed_at') IS NOT NULL", (did,)).fetchone()


def process_document(did, *, refresh=False):
    initialize_dataset()
    with connection() as db:
        doc = db.execute('SELECT * FROM paper_documents WHERE id=?', (did,)).fetchone()
        if not doc:
            raise KeyError('Document not found')
        if json.loads(doc['metadata'])['paper_id'].startswith('CTET-CBT-'):
            raise ValueError('Use the December 2022 CBT importer for this source format.')
        if doc['status'] == 'complete' and not refresh:
            return document_status(did)
        if refresh and not _refreshable(db,did):
            raise ValueError('This document has reviewer changes. Keep the reviewed extraction.')
        db.execute("UPDATE paper_documents SET status='processing',error=NULL,updated=? WHERE id=?", (time.time(),did))
    try:
        metadata = PaperMetadata.model_validate_json(doc['metadata'])
        pages = []
        # Commit each page so evidence survives a later OCR failure.
        for page, lines, method in extract_pages(doc['path'], metadata):
            record = {'page':page, 'lines':lines, 'method':method}
            pages.append(record)
            with connection() as db:
                db.execute('INSERT OR REPLACE INTO paper_pages VALUES(?,?,?)', (did,page,json.dumps(record,ensure_ascii=False)))
        with connection() as db:
            if metadata.kind == 'answer_key':
                entries = parse_key(pages,metadata)
                db.execute('DELETE FROM paper_keys WHERE document_id=?', (did,))
                db.executemany('INSERT INTO paper_keys VALUES(?,?,?,?,?)', [
                    (did,i,doc['identity'],entry['question_number'],json.dumps(entry,ensure_ascii=False)) for i,entry in enumerate(entries)])
            else:
                if refresh:
                    if not _refreshable(db,did):
                        raise ValueError('Reviewer changes prevent replacing this extraction.')
                    db.execute("DELETE FROM extracted_questions WHERE document_id=? AND status='needs_review'", (did,))
                for ordinal, q in enumerate(parse_questions(pages, metadata)):
                    qid = hashlib.sha256(f'{did}:{ordinal}:{q["question_number"]}'.encode()).hexdigest()[:32]
                    existing = db.execute('SELECT status FROM extracted_questions WHERE id=?', (qid,)).fetchone()
                    if existing and existing['status'] == 'approved':
                        continue
                    q.update(question_id=qid, document_id=did, subject=_inferred_subject(metadata,q['question_number']),
                             component=metadata.component, topic=None, subtopic='', difficulty=None, difficulty_method='unrated',
                             exam_type=metadata.exam_type, paper_year=metadata.year, paper=metadata.paper,
                             level='primary' if metadata.paper=='I' else 'upper', source=doc['filename'],
                             source_url=metadata.source_url, identity=metadata.identity(), status='needs_review',
                             passage='',passage_id='',passage_type='', reviewed=False)
                    q['issues'].append('human_structure_and_metadata_review_required')
                    _write_question(db,q)
            db.execute("UPDATE paper_documents SET status='complete',updated=? WHERE id=?", (time.time(),did))
        match_answers(doc['identity'])
    except Exception as exc:
        # Raw provider/file diagnostics may contain local paths; expose a bounded
        # operational message, retaining all original documents on disk.
        message = 'Extraction failed. Check OCR installation/language packs, file validity and page limits.'
        if isinstance(exc, ValueError):
            message = str(exc)[:300]
        with connection() as db:
            db.execute("UPDATE paper_documents SET status='failed',error=?,updated=? WHERE id=?", (message,time.time(),did))
        raise ValueError(message) from None
    return document_status(did)


def match_answers(identity):
    with connection() as db:
        keys = defaultdict(list)
        for row in db.execute('SELECT * FROM paper_keys WHERE identity=?', (identity,)):
            keys[row['question_number']].append({**json.loads(row['payload']), 'document_id':row['document_id']})
        rows = db.execute('SELECT q.* FROM extracted_questions q JOIN paper_documents d ON q.document_id=d.id WHERE d.identity=?', (identity,)).fetchall()
        for row in rows:
            q = json.loads(row['payload'])
            matches = keys.get(q['question_number'], [])
            if not matches:
                if (q.get('answer_evidence') or {}).get('kind')=='separate_key':
                    q.update(correct_answer=None,answer_evidence=None,reviewed=False,status='needs_review')
                    q['issues'].append('answer_key_entry_removed')
                    _write_question(db,q)
                continue
            answers = {entry['answer'] for entry in matches}
            uncertain = any(e['answer'] is None or (e.get('confidence') is not None and e['confidence'] < .95) for e in matches)
            if len(answers) != 1 or uncertain or (q.get('correct_answer') and q['correct_answer'] not in answers):
                q['correct_answer'] = None
                q['answer_evidence'] = None
                q.update(reviewed=False,status='needs_review')
                q['issues'].append('ambiguous_conflicting_or_dropped_key')
                q['key_candidates'] = matches
            else:
                if q.get('reviewed'):
                    continue
                q['correct_answer'] = next(iter(answers))
                q['answer_evidence'] = {'kind':'separate_key', 'matches':matches}
            _write_question(db,q)


def document_status(did):
    with connection() as db:
        row = db.execute('SELECT id,filename,metadata,status,error,created,updated FROM paper_documents WHERE id=?',(did,)).fetchone()
        if not row:
            raise KeyError('Document not found')
        counts = {r['status']:r['n'] for r in db.execute('SELECT status,COUNT(*) n FROM extracted_questions WHERE document_id=? GROUP BY status',(did,))}
        pages = db.execute('SELECT COUNT(*) FROM paper_pages WHERE document_id=?',(did,)).fetchone()[0]
        keys = db.execute('SELECT COUNT(*) FROM paper_keys WHERE document_id=?',(did,)).fetchone()[0]
    metadata = json.loads(row['metadata'])
    warning = ''
    if row['status']=='complete' and ((metadata['kind']=='answer_key' and not keys) or (metadata['kind']!='answer_key' and not sum(counts.values()))):
        warning = 'No structured entries were found. Review the extracted page text, correct OCR/reading order, or re-import with forced OCR and explicit columns.'
    return {**dict(row), 'metadata':metadata, 'counts':counts,'pages':pages,'key_entries':keys,'warning':warning}


def page_text(did,page):
    with connection() as db:
        row = db.execute('SELECT payload FROM paper_pages WHERE document_id=? AND page=?',(did,page)).fetchone()
    if not row:
        raise KeyError('Extracted page not found')
    payload = json.loads(row['payload'])
    return {**payload,'text':'\n'.join(line['text'] for line in payload['lines'])}


def transcribe_page(did,page,text):
    """Human repair of OCR/reading order, retaining the original page evidence."""
    if config.is_cloud():
        raise ValueError('Transcription is only available in the local administrator workspace.')
    with connection() as db:
        doc = db.execute('SELECT * FROM paper_documents WHERE id=?',(did,)).fetchone()
        if not doc:
            raise KeyError('Document not found')
        if json.loads(doc['metadata'])['paper_id'].startswith('CTET-CBT-'):
            raise ValueError('Use the original PDF and review each CBT question directly.')
        if doc['status']!='complete':
            raise ValueError('Finish document extraction before editing page text.')
        if db.execute("SELECT 1 FROM extracted_questions WHERE document_id=? AND status='approved'",(did,)).fetchone():
            raise ValueError('This document contains approved questions. Withdraw their approvals before reparsing page text.')
        row = db.execute('SELECT payload FROM paper_pages WHERE document_id=? AND page=?',(did,page)).fetchone()
        if not row:
            raise KeyError('Extracted page not found')
        payload = json.loads(row['payload'])
        if text != '\n'.join(line['text'] for line in payload['lines']):
            payload.setdefault('original_lines',payload['lines'])
            payload['lines'] = [{'text':normalize(line),'page':page,'bbox':[],'confidence':None,'method':'human_transcription'} for line in text.splitlines() if line.strip()]
            payload['transcribed_at'] = time.time()
        db.execute('UPDATE paper_pages SET payload=? WHERE document_id=? AND page=?',(json.dumps(payload,ensure_ascii=False),did,page))
        pages = [json.loads(r['payload']) for r in db.execute('SELECT payload FROM paper_pages WHERE document_id=? ORDER BY page',(did,))]
        metadata = PaperMetadata.model_validate_json(doc['metadata'])
        if metadata.kind=='answer_key':
            db.execute('DELETE FROM paper_keys WHERE document_id=?',(did,))
            db.executemany('INSERT INTO paper_keys VALUES(?,?,?,?,?)',[
                (did,i,doc['identity'],e['question_number'],json.dumps(e,ensure_ascii=False)) for i,e in enumerate(parse_key(pages,metadata))])
        else:
            ids = [r['id'] for r in db.execute('SELECT id FROM extracted_questions WHERE document_id=?',(did,))]
            db.executemany('DELETE FROM extracted_fts WHERE id=?',[(qid,) for qid in ids])
            db.executemany('DELETE FROM question_vectors WHERE question_id=?',[(qid,) for qid in ids])
            db.execute('DELETE FROM extracted_questions WHERE document_id=?',(did,))
            for ordinal,q in enumerate(parse_questions(pages, metadata)):
                qid=hashlib.sha256(f'{did}:{ordinal}:{q["question_number"]}'.encode()).hexdigest()[:32]
                q.update(question_id=qid,document_id=did,subject=_inferred_subject(metadata,q['question_number']),
                         component=metadata.component,topic=None,subtopic='',difficulty=None,difficulty_method='unrated',
                         exam_type=metadata.exam_type,paper_year=metadata.year,paper=metadata.paper,
                         level='primary' if metadata.paper=='I' else 'upper',source=doc['filename'],source_url=metadata.source_url,
                         identity=metadata.identity(),status='needs_review',passage='',passage_id='',passage_type='',reviewed=False)
                q['issues'].append('human_structure_and_metadata_review_required')
                _write_question(db,q)
        db.execute('UPDATE paper_documents SET updated=? WHERE id=?',(time.time(),did))
    match_answers(doc['identity'])
    return document_status(did)


def overview():
    with connection() as db:
        if not has_dataset(db):
            return {'approved':0,'needs_review':0,'unique_approved':0,'vectors':0,'documents':[], 'read_only':config.is_cloud()}
        counts = {r['status']:r['n'] for r in db.execute('SELECT status,COUNT(*) n FROM extracted_questions GROUP BY status')}
        documents = [r['id'] for r in db.execute('SELECT id FROM paper_documents ORDER BY created DESC LIMIT 30')]
        unique = db.execute("SELECT COUNT(DISTINCT fingerprint) FROM extracted_questions WHERE status='approved'").fetchone()[0]
        vectors = db.execute('SELECT COUNT(*) FROM question_vectors WHERE model=?',(embeddings.VERSION,)).fetchone()[0]
    return {'approved':counts.get('approved',0),'needs_review':counts.get('needs_review',0),'unique_approved':unique,
            'vectors':vectors,'documents':[document_status(d) for d in documents], 'read_only':config.is_cloud()}


def question(qid):
    with connection() as db:
        row = db.execute('SELECT payload FROM extracted_questions WHERE id=?',(qid,)).fetchone()
    if not row:
        raise KeyError('Question not found')
    return json.loads(row['payload'])


def review(qid, payload: QuestionReview):
    if config.is_cloud():
        raise ValueError('Question review is only available in the local administrator workspace.')
    if len(normalize(payload.question))<3 or len(normalize(payload.topic))<2:
        raise ValueError('Nonempty question text and a relevant topic are required.')
    if set(payload.options) != set('ABCD') or any(not normalize(v) for v in payload.options.values()) or len({normalize(v).casefold() for v in payload.options.values()}) != 4:
        raise ValueError('Four distinct nonempty A–D options are required.')
    if payload.approve and not (payload.source_verified and payload.answer_verified):
        raise ValueError('Verify both the source text and correct answer before approval.')
    if payload.component == 'comprehension' and (not payload.passage.strip() or not payload.passage_id.strip() or not payload.passage_type):
        raise ValueError('Comprehension requires the original passage, a passage ID and its type.')
    q = question(qid)
    original_options = {k:normalize(v).casefold() for k,v in q['options'].items()}
    reviewed_options = {k:normalize(v).casefold() for k,v in payload.options.items()}
    reordered = sorted(original_options.values())==sorted(reviewed_options.values()) and original_options!=reviewed_options
    if payload.approve and (not q.get('answer_evidence') or payload.correct_answer!=q.get('correct_answer') or reordered) and len(payload.answer_reference.strip())<5:
        raise ValueError('Record a reliable answer source and page when the answer has no matching evidence or overrides a key.')
    q.update(payload.model_dump(exclude={'approve'}))
    q.update(question=normalize(q['question']), options={k:normalize(v) for k,v in q['options'].items()},topic=normalize(q['topic']),
             status='approved' if payload.approve else 'needs_review', reviewed=payload.approve,
             difficulty_method='human_estimate', reviewed_at=time.time())
    with connection() as db:
        _write_question(db,q)
        # Matching stems/options with incompatible answer texts are never both
        # scored, including copies with reordered option labels.
        rows = db.execute("SELECT payload FROM extracted_questions WHERE fingerprint=? AND status='approved'", (q['fingerprint'],)).fetchall()
        duplicates = [json.loads(r['payload']) for r in rows]
        if len({normalize(d['options'][d['correct_answer']]).casefold() for d in duplicates}) > 1:
            for duplicate in duplicates:
                duplicate.update(status='needs_review',reviewed=False)
                duplicate['issues'].append('duplicate_answer_conflict')
                _write_question(db,duplicate)
            q = next(d for d in duplicates if d['question_id']==qid)
    return q


def review_queue(limit=25, offset=0):
    with connection() as db:
        if not has_dataset(db):
            return []
        return [json.loads(r['payload']) for r in db.execute("SELECT payload FROM extracted_questions WHERE status='needs_review' ORDER BY document_id,id LIMIT ? OFFSET ?", (limit,offset))]


def search_text(q):
    return ' '.join(str(q.get(k) or '') for k in ('question','subject','topic','explanation'))


def index_embeddings(batch_size=24):
    initialize_dataset()
    with connection() as db:
        rows = db.execute("SELECT q.id,q.payload,v.model,v.text_hash FROM extracted_questions q LEFT JOIN question_vectors v ON v.question_id=q.id WHERE q.status='approved'").fetchall()
    pending = []
    for row in rows:
        text = search_text(json.loads(row['payload']))
        digest = hashlib.sha256(text.encode()).hexdigest()
        if row['model'] != embeddings.VERSION or row['text_hash'] != digest:
            pending.append((row['id'],text,digest))
    written = 0
    for start in range(0,len(pending),batch_size):
        batch = pending[start:start+batch_size]
        vectors = embeddings.encode([r[1] for r in batch])
        with connection() as db:
            db.execute('BEGIN IMMEDIATE')
            for row,vector in zip(batch,vectors):
                current = db.execute("SELECT payload FROM extracted_questions WHERE id=? AND status='approved'",(row[0],)).fetchone()
                if current and hashlib.sha256(search_text(json.loads(current['payload'])).encode()).hexdigest()==row[2]:
                    db.execute('INSERT OR REPLACE INTO question_vectors VALUES(?,?,?,?)',(row[0],embeddings.VERSION,row[2],embeddings.pack(vector)))
                    written += 1
    return {'embedded':written, 'model':embeddings.VERSION}


def retrieve(payload: DatasetSearch, include_answers=False):
    filters, values = ["q.status='approved'"], []
    for key in ('subject','difficulty','exam_type'):
        if getattr(payload,key):
            filters.append('q.' + key + '=?')
            values.append(getattr(payload,key))
    if payload.topic:
        filters.append('lower(q.topic)=lower(?)')
        values.append(payload.topic)
    with connection() as db:
        if not has_dataset(db):
            return {'results':[], 'method':'none', 'note':'No reviewed extracted questions are available.'}
        candidates = db.execute('SELECT q.*,v.vector FROM extracted_questions q LEFT JOIN question_vectors v ON v.question_id=q.id AND v.model=? WHERE ' + ' AND '.join(filters), [embeddings.VERSION,*values]).fetchall()
        if not candidates:
            return {'results':[],'method':'none','note':'No reviewed questions match these filters.'}
        lexical = {}
        tokens = re.findall(r'[^\W_]+',payload.query, re.UNICODE)
        if tokens:
            expression = ' OR '.join('"'+token+'"' for token in tokens[:24])
            lexical = {r['id']:i for i,r in enumerate(db.execute('SELECT id FROM extracted_fts WHERE extracted_fts MATCH ? ORDER BY bm25(extracted_fts) LIMIT 1000', (expression,)))}
    semantic, note = {}, ''
    if payload.query and payload.method != 'lexical':
        try:
            vector = embeddings.encode([payload.query])[0]
            semantic = {r['id']:sum(a*b for a,b in zip(vector,embeddings.unpack(r['vector']))) for r in candidates if r['vector'] is not None}
            if not semantic:
                note = 'No embeddings have been indexed for these filters.'
        except (embeddings.EmbeddingUnavailable, ImportError) as exc:
            if payload.method == 'semantic':
                raise embeddings.EmbeddingUnavailable(str(exc)) from None
            note = 'Semantic model unavailable; showing lexical results.'
    if payload.method == 'semantic' and payload.query and not semantic:
        raise embeddings.EmbeddingUnavailable(note)
    semantic_order = {qid:i for i,(qid,_) in enumerate(sorted(semantic.items(),key=lambda item:-item[1]))}
    ranked = []
    for row in candidates:
        qid = row['id']
        if payload.query and qid not in lexical and qid not in semantic:
            continue
        score = (1/(60+lexical[qid]) if qid in lexical else 0) + (1/(60+semantic_order[qid]) if qid in semantic_order else 0)
        q = json.loads(row['payload'])
        ranked.append((score,q))
    results, used = [], set()
    for score,q in sorted(ranked, key=lambda item:(-item[0],item[1]['question_id'])):
        if q['fingerprint'] in used:
            continue
        used.add(q['fingerprint'])
        if not include_answers:
            q = {k:v for k,v in q.items() if k in PUBLIC_FIELDS}
        results.append({**q,'retrieval_score':score})
        if len(results) >= payload.limit:
            break
    return {'results':results,'method':'hybrid' if semantic and lexical else 'semantic' if semantic else 'lexical','note':note}


class ExtractedQuestionRetriever(BaseRetriever):
    """LangChain adapter for real question pairs; no answer-key generation."""
    subject: str | None = None
    topic: str | None = None
    difficulty: str | None = None
    exam_type: str | None = None
    k: int = 12

    def _get_relevant_documents(self, query, *, run_manager):
        result = retrieve(DatasetSearch(query=query,subject=self.subject,topic=self.topic,difficulty=self.difficulty,exam_type=self.exam_type,limit=self.k),include_answers=True)
        return [Document(page_content=json.dumps(q,ensure_ascii=False),metadata={'id':q['question_id'],'source_document':q['document_id'],'pages':q['pages']}) for q in result['results']]


def assemble_extracted(request, difficulty=None, rng=None):
    from .blueprint import plan, LABELS
    rng = rng or random.SystemRandom()
    with connection() as db:
        if not has_dataset(db):
            raise ValueError('No reviewed extracted question dataset is available. Import and review papers first.')
        rows = db.execute("SELECT payload FROM extracted_questions WHERE status='approved' AND exam_type=?", (request.exam_type,)).fetchall()
    pool = [json.loads(r['payload']) for r in rows]
    selected, used, used_passages = [], set(), set()
    for section in plan(request):
        matches = [q for q in pool if q['subject']==section.subject and q['component']==section.component
                   and q['fingerprint'] not in used and (not difficulty or q['difficulty']==difficulty)
                   and (section.level=='both' or q['level'] in ('both',section.level))
                   and (not section.passage_type or q.get('passage_type')==section.passage_type)]
        unique = {q['fingerprint']:q for q in matches}
        matches = list(unique.values())
        if section.passage_type:
            groups = defaultdict(list)
            for q in matches:
                if q.get('passage') and q.get('passage_id') and (q['subject'],q['passage_id']) not in used_passages:
                    groups[q['passage_id']].append(q)
            eligible = [g for g in groups.values() if len(g)>=section.count and len({q['passage'] for q in g})==1]
            matches = rng.choice(eligible) if eligible else []
        if len(matches) < section.count:
            raise ValueError(f'Insufficient reviewed {difficulty or "any difficulty"} questions for {section.subject}/{section.component}: {len(matches)} available, {section.count} needed. No questions or answers were invented.')
        for q in rng.sample(matches,section.count):
            used.add(q['fingerprint'])
            if section.passage_type:
                used_passages.add((q['subject'],q['passage_id']))
            selected.append({'id':q['question_id'],'stem':q['question'],'options':[q['options'][k] for k in 'ABCD'],
                             'hindi':q.get('hindi'),
                             'answer':'ABCD'.index(q['correct_answer']),'explanation':q.get('explanation') or 'No explanation is provided in the source.',
                             'subject':q['subject'],'subject_label':LABELS[q['subject']],'component':q['component'],
                             'topic':q['topic'],'difficulty':q['difficulty'],'level':q['level'],'origin':'extracted',
                             'passage':q.get('passage',''),'passage_id':q.get('passage_id',''),'passage_type':q.get('passage_type',''),
                             'source_document':q['document_id'],'source_filename':q['source'],'source_pages':q['pages'],
                             'provenance':q.get('provenance'),'answer_reference':q.get('answer_reference'),
                             'source_question_number':q['question_number'],'fingerprint':q['fingerprint'],
                             'answer_evidence':q.get('answer_evidence'), 'reviewed':True})
    return selected
