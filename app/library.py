"""Persistent local PDF library and a LangChain BM25 retriever.

FTS5 implements BM25 ranking. No model, embedding API or upload is required to
index/search. The LangChain retriever returns subject-filtered source excerpts.
"""
import hashlib
import json
import logging
import math
import os
import re
from pathlib import Path
from threading import Lock
from typing import Any

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import ConfigDict
from pypdf import PdfReader

from .config import ROOT, DATA
from .storage import connection, json_text
from .pyq import load_records, local_pdf_path, title as pyq_title

logging.getLogger('pypdf').setLevel(logging.ERROR)
INDEX_LOCK = Lock()
INDEX_STATE = {'running': False, 'done': 0, 'total': 0, 'message': 'Library has not been indexed yet.'}
SPLITTER = RecursiveCharacterTextSplitter(chunk_size=1200, chunk_overlap=180, separators=['\n\n', '\n', '।', '. ', ' ', ''])


def subject_tags(title, subject=''):
    text = (title + ' ' + subject).lower()
    if 'syllabus' in text or 'bulletin' in text:
        return ['cdp', 'hindi', 'english', 'math', 'evs', 'science', 'sst']
    if any(s in text for s in ['social', 'history', 'geography', 'civics']):
        return ['sst']
    if any(s in text for s in ['hindi', 'language', 'languages', 'english']):
        return ['hindi', 'english']
    if 'mathemat' in text or 'math ' in text or 'ganita' in text:
        return ['math']
    if 'environment' in text or 'evs' in text or 'looking around' in text or 'wondrous' in text:
        return ['evs']
    if 'science' in text or 'curiosity' in text:
        return ['science']
    if any(s in text for s in ['child', 'pedagogy', 'learning', 'inclusive', 'special needs', 'girl child']):
        return ['cdp']
    return ['cdp', 'hindi', 'english', 'math', 'evs', 'science', 'sst']


def discover_sources():
    manifest = json.loads((ROOT / 'resources/resource_manifest.json').read_text(encoding='utf-8'))
    sources = []
    for item in manifest:
        if item['kind'] in ('official_answer_key', 'official_question_paper', 'official_syllabus'):
            continue
        if item['format'] != 'pdf':
            continue
        sources.append({'id': item['id'], 'title': item['title'], 'path': 'resources/' + item['path'], 'subjects': subject_tags(item['title'], item['subject']), 'kind': 'official_reference', 'url': item.get('source_page', '')})
    for filename in ['CDP (Pedagogy) free notes by Himanshi Singh.pdf', 'CTET PAPER 1 BEST NOTES BY SACHIN SIR.pdf', 'CTET SOCIAL SCIENCE PAPER 2 BEST NOTE BY SACHIN SIR.pdf', 'CTET_Hindi_Pedagogy_Master_Notes.pdf']:
        path = ROOT / filename
        if path.exists():
            sources.append({'id': 'local-' + hashlib.sha256(filename.encode()).hexdigest()[:10], 'title': filename.removesuffix('.pdf'), 'path': filename, 'subjects': subject_tags(filename), 'kind': 'user_notes', 'url': ''})
    for record in load_records():
        path = local_pdf_path(record)
        if path is None or record['kind'] not in ('question_paper', 'answer_key'):
            continue
        subjects = ['cdp', 'hindi', 'english', 'math', 'evs'] if record.get('paper') == 'I' else ['cdp', 'hindi', 'english', 'math', 'science', 'sst']
        sources.append({'id': 'pyq-' + record['id'], 'title': pyq_title(record),
                        'path': path.relative_to(ROOT.resolve()).as_posix(), 'subjects': subjects,
                        'kind': 'pyq_' + record['kind'], 'url': record.get('source_page') or record.get('url', ''),
                        'pages': record.get('pages', 0), 'note': 'CTET/UPTET PYQ reference only. Match the exact exam, cycle, date, paper, set, language and subject option before using an answer key.'})
    with connection() as db:
        # Keep old metadata for existing result citations, while excluding other
        # TET exams from the current catalogue and all generation evidence.
        excluded = [r[0] for r in db.execute("SELECT id FROM sources WHERE id IN ('up-special-1','up-special-2') OR kind IN ('pyq_question_paper','pyq_answer_key') OR id LIKE 'pyq-%'")]
        for sid in excluded:
            db.execute('DELETE FROM chunks_fts WHERE id IN (SELECT id FROM chunks WHERE source_id=?)', (sid,))
            db.execute('DELETE FROM chunks WHERE source_id=?', (sid,))
            if sid.startswith('up-special-'):
                db.execute("UPDATE sources SET kind='excluded_exam',status='excluded',chunks=0,indexed_pages=0,note='Excluded: only regular CTET and UPTET are in the PYQ dataset.' WHERE id=?", (sid,))
        for source in sources:
            db.execute('INSERT INTO sources(id,title,path,subjects,kind,url) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,path=excluded.path,subjects=excluded.subjects,kind=excluded.kind,url=excluded.url', (source['id'], source['title'], source['path'], json_text(source['subjects']), source['kind'], source['url']))
            if source['kind'].startswith('pyq_'):
                db.execute("UPDATE sources SET status='reference_only',pages=?,chunks=0,indexed_pages=0,note=? WHERE id=?", (source.get('pages', 0), source['note'], source['id']))
    return sources


def readable(text):
    if len(text.strip()) < 100:
        return False
    # Reject common legacy-font glyph streams instead of feeding them to an LLM.
    garbled = len(re.findall(r'[{}$]|\ufffd', text))
    if garbled / max(1, len(text)) > .025:
        return False
    return len(re.findall(r'[A-Za-z\u0900-\u097f]', text)) / max(1, len(text)) > .35


def index_readable_pages(source, payload):
    """Replace source evidence only with successful, diagnosed page extraction."""
    from .reading_ocr import quality_reason, summary
    sid=source['id']
    tags=subject_tags(source['title'],source.get('subject',''))
    chunks=[]
    successful=0
    for page in payload['pages']:
        if page['status']!='success' or quality_reason(page['text']):
            continue
        successful+=1
        for number,text in enumerate(SPLITTER.split_text(page['text'])):
            if readable(text):
                chunks.append((f'{sid}:p{page["page"]}:c{number}',sid,page['page'],text,json_text(tags)))
    diagnostic=summary(payload)
    status='indexed' if chunks else 'needs_ocr'
    note=(f'{successful}/{payload["total_pages"]} pages readable; '
          f'{diagnostic["needs_review_pages"]} need review; {diagnostic["failed_pages"]} failed; '
          f'{diagnostic["unprocessed_pages"]} unprocessed. Page-level OCR diagnostics are available.')
    with connection() as db:
        db.execute('DELETE FROM chunks_fts WHERE id IN (SELECT id FROM chunks WHERE source_id=?)',(sid,))
        db.execute('DELETE FROM chunks WHERE source_id=?',(sid,))
        db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)',chunks)
        db.executemany('INSERT INTO chunks_fts VALUES(?,?)',[(c[0],c[3]) for c in chunks])
        db.execute('UPDATE sources SET pages=?,indexed_pages=?,chunks=?,status=?,note=? WHERE id=?',
                   (payload['total_pages'],successful,len(chunks),status,note,sid))
    return {**diagnostic,'chunks':len(chunks),'status':status}


def build_index(force=False, source_ids=None):
    if not INDEX_LOCK.acquire(blocking=False):
        return dict(INDEX_STATE)
    INDEX_STATE.update(running=True, done=0, message='Reading local PDFs…')
    report = []
    try:
        sources = discover_sources()
        manifest={r['id']:r for r in json.loads((ROOT/'resources/resource_manifest.json').read_text(encoding='utf-8'))
                  if r.get('status')=='downloaded_and_validated' and r.get('format')=='pdf'}
        if source_ids:
            sources = [s for s in sources if s['id'] in source_ids]
        INDEX_STATE['total'] = len(sources)
        for source in sources:
            sid = source['id']
            with connection() as db:
                existing = db.execute('SELECT status FROM sources WHERE id=?', (sid,)).fetchone()
            if existing['status'] in ('indexed', 'needs_ocr', 'reference_only') and not force:
                INDEX_STATE['done'] += 1
                continue
            INDEX_STATE['message'] = 'Reading ' + source['title']
            if source['kind'].startswith('pyq_'):
                with connection() as db:
                    db.execute("UPDATE sources SET status='reference_only',chunks=0,indexed_pages=0 WHERE id=?", (sid,))
                INDEX_STATE['done'] += 1
                continue
            path = (ROOT / source['path']).resolve()
            if ROOT not in path.parents:
                raise ValueError('Source outside the project')
            try:
                record=manifest.get(sid)
                supported=record and any(t in str(record.get('subject','')).lower() for t in ('hindi','child development','social'))
                if supported:
                    from .reading_ocr import extract_document
                    payload=extract_document(record,retry=force,workers=2)
                    report.append(index_readable_pages(record,payload))
                    INDEX_STATE['done']+=1
                    continue
                reader = PdfReader(path)
                new_chunks = []
                indexed_pages = 0
                for page_number, page in enumerate(reader.pages, 1):
                    try:
                        text = page.extract_text() or ''
                    except Exception:
                        continue
                    if not readable(text):
                        continue
                    text = re.sub(r'[ \t]+', ' ', text)
                    indexed_pages += 1
                    for number, chunk in enumerate(SPLITTER.split_text(text)):
                        if len(chunk.strip()) < 100:
                            continue
                        cid = f'{sid}:p{page_number}:c{number}'
                        new_chunks.append((cid, sid, page_number, chunk, json_text(source['subjects'])))
                status = 'indexed' if new_chunks else 'needs_ocr'
                skipped = len(reader.pages) - indexed_pages
                note = f'{skipped} pages skipped: scanned, too little text, or legacy font encoding.' if skipped else ''
                with connection() as db:
                    db.execute('DELETE FROM chunks_fts WHERE id IN (SELECT id FROM chunks WHERE source_id=?)', (sid,))
                    db.execute('DELETE FROM chunks WHERE source_id=?', (sid,))
                    db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)', new_chunks)
                    db.executemany('INSERT INTO chunks_fts(id,text) VALUES(?,?)', [(c[0], c[3]) for c in new_chunks])
                    db.execute('UPDATE sources SET pages=?,indexed_pages=?,chunks=?,status=?,note=? WHERE id=?', (len(reader.pages), indexed_pages, len(new_chunks), status, note, sid))
                report.append({'source': sid, 'status': status, 'pages': len(reader.pages), 'indexed_pages': indexed_pages, 'chunks': len(new_chunks)})
            except Exception as exc:
                with connection() as db:
                    db.execute("UPDATE sources SET status='error',note=? WHERE id=?", (str(exc)[:300], sid))
                report.append({'source': sid, 'status': 'error', 'error': str(exc)[:300]})
            INDEX_STATE['done'] += 1
        (DATA / 'extraction_report.json').write_text(json_text(report), encoding='utf-8')
        INDEX_STATE['message'] = 'Library ready. Scanned or unreadable pages are reported separately.'
        # Invalidate cached generated sets only when the library is rebuilt;
        # saving an exam in the same local database must not invalidate them.
        with connection() as db:
            revision = db.execute('PRAGMA user_version').fetchone()[0]
            db.execute(f'PRAGMA user_version={revision + 1}')
    finally:
        INDEX_STATE['running'] = False
        INDEX_LOCK.release()
    return dict(INDEX_STATE)


STOP = set('the a an of to and in is for what which are how does with from by this that as at on it or be most'.split())
EXPANSIONS = {'समावेशी': 'inclusive education disability', 'पियाजे': 'Piaget development', 'विकास': 'development learning', 'भाषा': 'language acquisition teaching', 'आकलन': 'assessment evaluation', 'इतिहास': 'history', 'संविधान': 'constitution democracy', 'भूगोल': 'geography environment resources', 'हिन्दी': 'language Hindi multilingual'}


def search(query, subject=None, k=6):
    expanded = query + ' ' + ' '.join(v for word, v in EXPANSIONS.items() if word in query)
    words = list(dict.fromkeys(w.lower() for w in re.findall(r'[A-Za-z]{2,}|[\u0900-\u097f]{2,}', expanded) if w.lower() not in STOP))[:35]
    if not words:
        return []
    match = ' OR '.join('"' + w.replace('"', '') + '"' for w in words)
    with connection() as db:
        sql = '''SELECT c.*,s.title,s.url,bm25(chunks_fts) AS rank FROM chunks_fts
                 JOIN chunks c ON c.id=chunks_fts.id JOIN sources s ON s.id=c.source_id
                 WHERE chunks_fts MATCH ? AND s.kind NOT IN ('pyq_question_paper','pyq_answer_key','exam_reference','excluded_exam') AND s.status != 'excluded' AND s.id NOT IN ('up-special-1','up-special-2')'''
        params: list[Any] = [match]
        if subject:
            sql += ' AND c.subjects LIKE ?'
            params.append('%"' + subject + '"%')
        sql += ' ORDER BY rank LIMIT ?'
        params.append(k * 3)
        found = [dict(row) for row in db.execute(sql, params).fetchall()]
    # Limit repeated front matter or chunks from a single page.
    unique, pages = [], set()
    for row in found:
        key = (row['source_id'], row['page'])
        if key not in pages:
            unique.append(row)
            pages.add(key)
        if len(unique) == k:
            break
    return unique


class LibraryRetriever(BaseRetriever):
    subject: str
    k: int = 6

    def _get_relevant_documents(self, query: str, *, run_manager):
        return [Document(page_content=r['text'], metadata={key: r[key] for key in ['id', 'source_id', 'page', 'title', 'url']}) for r in search(query, self.subject, self.k)]


def library_status():
    with connection() as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM sources WHERE status!='excluded' AND kind!='excluded_exam' AND id NOT IN ('up-special-1','up-special-2') ORDER BY title").fetchall()]
        chunks = db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
    for row in rows:
        row['subjects'] = json.loads(row['subjects'])
        row.pop('path', None)
    return {'sources': rows, 'chunks': chunks, 'indexed_sources': sum(r['status'] == 'indexed' for r in rows), 'index_job': dict(INDEX_STATE)}
