"""Instructional OCR knowledge base with bounded, traceable topic retrieval.

Question-bank tables never participate in learning retrieval. Extraction reuses
the existing layout-aware PDF/image pipeline; equations and tables remain source
text and are explicitly flagged when their layout cannot be verified.
"""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import time
import unicodedata

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

from . import config, embeddings
from .learning_models import LearningDocumentMetadata
from .paper_extraction import extract_pages
from .storage import connection

SCHEMA = '''
CREATE TABLE IF NOT EXISTS learning_documents (
 id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL,
 metadata TEXT NOT NULL, status TEXT NOT NULL, error TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS learning_pages (
 document_id TEXT NOT NULL REFERENCES learning_documents(id), page INTEGER NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(document_id,page));
CREATE TABLE IF NOT EXISTS learning_chunks (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES learning_documents(id),
 subject TEXT NOT NULL, chapter TEXT NOT NULL, topic TEXT NOT NULL, subtopic TEXT NOT NULL,
 content TEXT NOT NULL, pages TEXT NOT NULL, content_hash TEXT NOT NULL,
 eligible INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS learning_chunk_filter ON learning_chunks(subject,topic,eligible);
CREATE VIRTUAL TABLE IF NOT EXISTS learning_fts USING fts5(id UNINDEXED,text,tokenize='unicode61');
CREATE TABLE IF NOT EXISTS learning_vectors (
 chunk_id TEXT PRIMARY KEY REFERENCES learning_chunks(id), model TEXT NOT NULL,
 text_hash TEXT NOT NULL, vector BLOB NOT NULL);
'''

VERSION = 'learning-layout-v1'
SUFFIXES = {'.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.webp'}
STOPWORDS = set(('the a an and or of in on to for is are was were be been being with '
    'this that which what how why when where who whose following correct incorrect '
    'answer question option selected given identify choose not from as by it its '
    'का की के को में से पर है हैं था थे यह वह और या एक कौन क्या किस कैसे क्यों '
    'निम्नलिखित सही उत्तर प्रश्न विकल्प दिए गया').split())


def _hash(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def initialize_knowledge():
    if not config.is_cloud():
        with connection() as db:
            db.executescript(SCHEMA)


def has_knowledge(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='learning_chunks'").fetchone() is not None


def recover_interrupted():
    if config.is_cloud():
        return
    initialize_knowledge()
    with connection() as db:
        db.execute("UPDATE learning_documents SET status='failed',error='Import interrupted. Upload the same file and metadata to resume.',updated=? WHERE status IN ('queued','processing')", (time.time(),))


def register_document(content, filename, metadata):
    if config.is_cloud():
        raise ValueError('Learning documents must be imported in the local administrator workspace.')
    initialize_knowledge()
    if not isinstance(metadata, LearningDocumentMetadata):
        metadata = LearningDocumentMetadata.model_validate(metadata)
    filename = Path(str(filename).replace('\\', '/')).name
    suffix = Path(filename).suffix.lower()
    if suffix not in SUFFIXES:
        raise ValueError('Use a PDF, PNG, JPEG, TIFF or WebP learning resource.')
    if not content or len(content) > 25 * 1024 * 1024:
        raise ValueError('Learning documents must be between 1 byte and 25 MB.')
    if suffix == '.pdf' and b'%PDF-' not in content[:1024]:
        raise ValueError('The file is not a PDF.')
    digest = hashlib.sha256(content).hexdigest()
    raw_metadata = _json(metadata.model_dump())
    did = _hash(digest + raw_metadata + VERSION)[:32]
    root = (config.DB.parent / 'learning_uploads').resolve()
    root.mkdir(exist_ok=True, parents=True)
    path = root / (digest + suffix)
    try:
        with path.open('xb') as stream:
            stream.write(content)
    except FileExistsError:
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('The stored source failed its integrity check.') from None
    now = time.time()
    with connection() as db:
        db.execute('INSERT OR IGNORE INTO learning_documents VALUES(?,?,?,?,?,?,?,?,?)',
                   (did, digest, filename[:250], str(path), raw_metadata, 'queued', None, now, now))
    return did


def source_file_path(did):
    with connection() as db:
        row = db.execute('SELECT path,sha256 FROM learning_documents WHERE id=?', (did,)).fetchone()
    if not row:
        raise KeyError('Learning document not found')
    root = (config.DB.parent / 'learning_uploads').resolve()
    path = Path(row['path']).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('The original learning source is unavailable.')
    if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
        raise ValueError('The stored source failed its integrity check.')
    return path


def _clean(text):
    # Preserve tabs, line breaks, superscripts, math operators and Hindi marks.
    return unicodedata.normalize('NFC', str(text)).replace('\x00', '').strip()


def _heading(text):
    """Conservative headings; never turn a long sentence or equation into metadata."""
    line = text.strip()
    if not line or len(line) > 140 or '\n' in line:
        return None
    match = re.match(r'^(#{1,3})\s+(.+)$', line)
    if match:
        return len(match[1]), match[2].strip()
    match = re.match(r'^(?:chapter|unit|अध्याय|इकाई)\s*[\d०-९IVXivx.:-]*\s+(.+)$', line, re.I)
    if match:
        return 1, line
    match = re.match(r'^\d+(\.\d+){1,2}\s+([^=]+)$', line)
    if match and not re.search(r'[.!?।]$', line):
        return (3 if line.split()[0].count('.') > 1 else 2), match[2].strip()
    if re.search(r'[.!?।=:;]$', line) or any(c in line for c in '=×÷√∑∫'):
        return None
    words = line.split()
    if len(words) <= 9 and len(line) >= 4:
        letters = [c for c in line if c.isalpha()]
        if letters and (line.isupper() or all(w[:1].isupper() or w.casefold() in {'of', 'and', 'the', 'in', 'to', 'a', 'for'} for w in words)):
            return 2, line
    return None


def _blocks(pages):
    """Retain page/line evidence and paragraph boundaries without cutting at pages."""
    for page in pages:
        for line in page['lines']:
            text = _clean(line.get('text', ''))
            if not text:
                continue
            for paragraph in re.split(r'\n\s*\n', text):
                for part in paragraph.splitlines():
                    if part.strip():
                        yield {'text': part.strip(), 'page': page['page'],
                               'confidence': line.get('confidence'), 'method': page.get('method', 'text')}


def chunk_pages(pages, metadata, document_id, filename, max_chars=2000):
    """Group sections before bounded splitting; a chunk may cite several pages.

    Explicit topic/subtopic metadata takes precedence over heuristic headings.
    OCR is not a mathematical parser. Source text is retained and issues record
    the need to inspect equations, diagrams and table structure.
    """
    if not 300 <= max_chars <= 6000:
        raise ValueError('Learning chunk size must be between 300 and 6000 characters.')
    chapter, topic, subtopic = metadata.chapter, metadata.topic, metadata.subtopic
    sections, current = [], []

    def flush():
        nonlocal current
        if current:
            sections.append((chapter, topic, subtopic, current))
            current = []

    for block in _blocks(pages):
        heading = _heading(block['text'])
        if heading:
            # Consecutive headings introduce one body; avoid isolated titles.
            if any(_heading(item['text']) is None for item in current):
                flush()
            level, name = heading
            if level == 1:
                chapter = metadata.chapter or name
                topic, subtopic = metadata.topic, metadata.subtopic
            elif level == 2:
                topic, subtopic = metadata.topic or name, metadata.subtopic
            else:
                subtopic = metadata.subtopic or name
        current.append(block)
    flush()

    chunks = []
    for chapter, topic, subtopic, blocks in sections:
        groups, group, size = [], [], 0
        for block in blocks:
            # Split exceptionally long OCR paragraphs at sentences, not bytes.
            parts = re.split(r'(?<=[.!?।])\s+(?=\S)', block['text']) if len(block['text']) > max_chars else [block['text']]
            bounded = []
            for part in parts:
                while len(part) > max_chars:
                    cut = part.rfind(' ', 0, max_chars)
                    cut = cut if cut > max_chars // 2 else max_chars
                    bounded.append(part[:cut])
                    part = part[cut:].lstrip()
                if part:
                    bounded.append(part)
            for part in bounded:
                if group and size + len(part) + 1 > max_chars:
                    groups.append(group)
                    group, size = [], 0
                group.append({**block, 'text': part})
                size += len(part) + 1
        if group:
            groups.append(group)
        for group in groups:
            content = '\n'.join(b['text'] for b in group).strip()
            page_numbers = sorted({b['page'] for b in group})
            confidences = [b['confidence'] for b in group if b['confidence'] is not None]
            confidence = min(confidences) if confidences else None
            issues = []
            if any(b['method'] == 'ocr' for b in group):
                issues.append('ocr_text_requires_source_check')
            if confidence is not None and confidence < .70:
                issues.append('low_ocr_confidence')
            if re.search(r'[=²³√∑∫]|\\(?:frac|sqrt|begin)|\b(?:equation|formula|समीकरण|सूत्र)\b', content, re.I):
                issues.append('equations_require_source_check')
            if re.search(r'\t|\|.+\||\b(?:table|figure|diagram|तालिका|चित्र)\b', content, re.I):
                issues.append('table_or_diagram_layout_unverified')
            if content.count('\ufffd') or len(re.findall(r'[\ue000-\uf8ff]', content)) > 2:
                issues.append('unreadable_encoding')
            options = re.findall(r'(?:^|\s)\([A-D1-4]\)\s', content)
            if len(options) >= 3 and not re.search(r'\b(?:explanation|solution|reason|व्याख्या|समाधान|हल)\b', content, re.I):
                issues.append('question_only_content')
            eligible = len(content) >= 60 and not {'low_ocr_confidence', 'unreadable_encoding', 'question_only_content'} & set(issues)
            if len(content) < 60:
                issues.append('insufficient_instructional_text')
            chunk_id = _hash(document_id + _json([len(chunks), chapter, topic, subtopic, content, page_numbers]))[:32]
            chunks.append({'chunk_id': chunk_id, 'document_id': document_id,
                           'subject': metadata.subject, 'chapter': chapter, 'topic': topic,
                           'subtopic': subtopic, 'content': content, 'source_document': filename,
                           'title': metadata.title or filename, 'page_number': page_numbers[0],
                           'pages': page_numbers, 'language': metadata.language,
                           'source_verified': metadata.source_verified, 'ocr_confidence': confidence,
                           'issues': issues, 'eligible': bool(eligible),
                           'metadata_method': 'provided' if metadata.topic else 'heading_heuristic',
                           'content_hash': _hash(content)})
    return chunks


def _search_text(chunk):
    return '\n'.join(chunk.get(key, '') for key in ('chapter', 'topic', 'subtopic', 'content'))


def process_document(did):
    if config.is_cloud():
        raise ValueError('Process learning resources in the local administrator workspace.')
    initialize_knowledge()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        doc = db.execute('SELECT * FROM learning_documents WHERE id=?', (did,)).fetchone()
        if doc is None:
            raise KeyError('Learning document not found')
        if doc['status'] in ('complete', 'processing'):
            return document_status(did)
        db.execute("UPDATE learning_documents SET status='processing',error=NULL,updated=? WHERE id=?", (time.time(), did))
    try:
        meta = LearningDocumentMetadata.model_validate_json(doc['metadata'])
        pages = []
        path = source_file_path(did)
        for number, lines, method in extract_pages(path, meta):
            record = {'page': number, 'lines': lines, 'method': method}
            pages.append(record)
            with connection() as db:
                db.execute('INSERT OR REPLACE INTO learning_pages VALUES(?,?,?)', (did, number, _json(record)))
        chunks = chunk_pages(pages, meta, did, doc['filename'])
        with connection() as db:
            db.execute('DELETE FROM learning_fts WHERE id IN (SELECT id FROM learning_chunks WHERE document_id=?)', (did,))
            db.execute('DELETE FROM learning_vectors WHERE chunk_id IN (SELECT id FROM learning_chunks WHERE document_id=?)', (did,))
            db.execute('DELETE FROM learning_chunks WHERE document_id=?', (did,))
            for chunk in chunks:
                db.execute('INSERT INTO learning_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?)', (
                    chunk['chunk_id'], did, chunk['subject'], chunk['chapter'], chunk['topic'], chunk['subtopic'],
                    chunk['content'], _json(chunk['pages']), chunk['content_hash'], int(chunk['eligible']), _json(chunk)))
                if chunk['eligible']:
                    db.execute('INSERT INTO learning_fts VALUES(?,?)', (chunk['chunk_id'], _search_text(chunk)))
            db.execute("UPDATE learning_documents SET status='complete',error=NULL,updated=? WHERE id=?", (time.time(), did))
    except Exception:
        message = 'Learning extraction failed. Check the file, OCR installation, language packs and page limit.'
        with connection() as db:
            db.execute("UPDATE learning_documents SET status='failed',error=?,updated=? WHERE id=?", (message, time.time(), did))
        raise ValueError(message) from None
    return document_status(did)


def document_status(did):
    with connection() as db:
        row = db.execute('SELECT id,filename,metadata,status,error,created,updated FROM learning_documents WHERE id=?', (did,)).fetchone()
        if not row:
            raise KeyError('Learning document not found')
        pages = db.execute('SELECT COUNT(*) FROM learning_pages WHERE document_id=?', (did,)).fetchone()[0]
        counts = db.execute('SELECT COUNT(*),COALESCE(SUM(eligible),0) FROM learning_chunks WHERE document_id=?', (did,)).fetchone()
    return {**dict(row), 'metadata': json.loads(row['metadata']), 'pages': pages,
            'chunks': counts[0], 'eligible_chunks': counts[1],
            'warning': 'No reliable instructional chunks were found. Check the source and OCR output.' if row['status'] == 'complete' and not counts[1] else ''}


def overview():
    with connection() as db:
        if not has_knowledge(db):
            return {'documents': [], 'chunks': 0, 'eligible_chunks': 0, 'vectors': 0}
        ids = [r[0] for r in db.execute('SELECT id FROM learning_documents ORDER BY created DESC')]
        counts = db.execute('SELECT COUNT(*),COALESCE(SUM(eligible),0) FROM learning_chunks').fetchone()
        vectors = db.execute('SELECT COUNT(*) FROM learning_vectors WHERE model=?', (embeddings.VERSION,)).fetchone()[0]
    return {'documents': [document_status(did) for did in ids], 'chunks': counts[0], 'eligible_chunks': counts[1], 'vectors': vectors}


def page_text(did, page):
    with connection() as db:
        row = db.execute('SELECT payload FROM learning_pages WHERE document_id=? AND page=?', (did, page)).fetchone()
    if not row:
        raise KeyError('Learning page not found')
    result = json.loads(row['payload'])
    return {**result, 'text': '\n'.join(line['text'] for line in result['lines'])}


def revision():
    with connection() as db:
        if not has_knowledge(db):
            return _hash(VERSION + ':empty')
        rows = db.execute("SELECT c.id,c.content_hash,c.eligible,d.status,COALESCE(v.model,'') model FROM learning_chunks c JOIN learning_documents d ON d.id=c.document_id LEFT JOIN learning_vectors v ON v.chunk_id=c.id ORDER BY c.id").fetchall()
    return _hash(VERSION + _json([list(row) for row in rows]))


def embed_pending(batch_size=32):
    if config.is_cloud():
        raise ValueError('Build learning embeddings in the local administrator workspace.')
    initialize_knowledge()
    if not 1 <= batch_size <= 64:
        raise ValueError('Invalid embedding batch size.')
    with connection() as db:
        rows = db.execute("SELECT c.id,c.payload FROM learning_chunks c JOIN learning_documents d ON d.id=c.document_id LEFT JOIN learning_vectors v ON v.chunk_id=c.id WHERE c.eligible=1 AND d.status='complete'").fetchall()
        existing = {row['chunk_id']: (row['model'], row['text_hash']) for row in db.execute('SELECT chunk_id,model,text_hash FROM learning_vectors')}
    pending = []
    for row in rows:
        payload = json.loads(row['payload'])
        # The local encoder truncates at 128 tokens; headings are intentionally first.
        value = _search_text(payload)
        digest = _hash(value)
        if existing.get(row['id']) != (embeddings.VERSION, digest):
            pending.append((row['id'], value, digest))
    embedded = 0
    for start in range(0, len(pending), batch_size):
        batch = pending[start:start + batch_size]
        vectors = embeddings.encode([item[1] for item in batch])
        if len(vectors) != len(batch):
            raise embeddings.EmbeddingUnavailable('Embedding batch was incomplete.')
        with connection() as db:
            db.execute('BEGIN IMMEDIATE')
            for (cid, _, digest), vector in zip(batch, vectors):
                latest = db.execute("SELECT c.payload FROM learning_chunks c JOIN learning_documents d ON d.id=c.document_id WHERE c.id=? AND c.eligible=1 AND d.status='complete'", (cid,)).fetchone()
                if not latest or _hash(_search_text(json.loads(latest['payload']))) != digest:
                    continue
                db.execute('INSERT OR REPLACE INTO learning_vectors VALUES(?,?,?,?)', (cid, embeddings.VERSION, digest, embeddings.pack(vector)))
                embedded += 1
    return {'embedded': embedded, 'pending': len(pending) - embedded, 'model': embeddings.VERSION}


def _tokens(text):
    # \w omits Indic combining marks, so retain the entire Devanagari range.
    words = re.findall(r'[\w\u0900-\u097f]+', unicodedata.normalize('NFC', text).casefold())
    return {word for word in words if len(word) >= 2 and word not in STOPWORDS and not word.isdecimal()}


def retrieve(query, subject, topic='', subtopic='', limit=5, max_chars=9000):
    if subject not in {'cdp', 'hindi', 'sst', 'english', 'math', 'evs', 'science'}:
        raise ValueError('A valid learning subject is required.')
    if not isinstance(query, str) or len(query) > 12000 or not 1 <= limit <= 10 or not 300 <= max_chars <= 16000:
        raise ValueError('Invalid learning retrieval request.')
    query = query.strip()
    topic, subtopic = str(topic or '')[:200], str(subtopic or '')[:200]
    terms = _tokens(' '.join((query, topic, subtopic)))
    if not terms:
        return {'chunks': [], 'method': 'lexical', 'note': 'A focused topic query is required.'}
    with connection() as db:
        if not has_knowledge(db):
            return {'chunks': [], 'method': 'lexical', 'note': 'No instructional learning resources have been imported.'}
        # Exact topic match is used only when present. Missing/heuristic metadata
        # can still retrieve semantically relevant subject material.
        rows = db.execute("SELECT c.id,c.payload,v.vector,v.model FROM learning_chunks c JOIN learning_documents d ON d.id=c.document_id LEFT JOIN learning_vectors v ON v.chunk_id=c.id WHERE c.subject=? AND c.eligible=1 AND d.status='complete' ORDER BY c.id LIMIT 10000", (subject,)).fetchall()
        if topic:
            exact = [row for row in rows if json.loads(row['payload'])['topic'].casefold() == topic.casefold()]
            if exact:
                rows = exact
        if subtopic:
            exact = [row for row in rows if json.loads(row['payload'])['subtopic'].casefold() == subtopic.casefold()]
            if exact:
                rows = exact
        fts_terms = sorted(terms, key=lambda word: (-len(word), word))[:40]
        expression = ' OR '.join('"' + token.replace('"', '""') + '"' for token in fts_terms)
        lexical_rows = db.execute('SELECT id,bm25(learning_fts) rank FROM learning_fts WHERE learning_fts MATCH ? ORDER BY rank LIMIT 500', (expression,)).fetchall()
    lexical = {r['id']: rank for rank, r in enumerate(lexical_rows)}
    data = [(row, json.loads(row['payload'])) for row in rows]
    frequencies = Counter(token for _, chunk in data for token in _tokens(_search_text(chunk)))
    focal = _tokens(subtopic or topic)
    notes, vector = [], None
    if any(row['vector'] is not None and row['model'] == embeddings.VERSION for row, _ in data):
        try:
            vector = embeddings.encode([' '.join((topic, subtopic, query))])[0]
        except (embeddings.EmbeddingUnavailable, ImportError, OSError, RuntimeError):
            notes.append('Semantic model unavailable; using lexical retrieval.')
    else:
        notes.append('Learning embeddings are not indexed; using lexical retrieval.')
    ranked = []
    for row, chunk in data:
        words = _tokens(_search_text(chunk))
        overlap = terms & words
        # A single precise topic term is enough; generic query words are not.
        focal_match = bool(focal and focal & words)
        lexical_ok = row['id'] in lexical and (len(overlap) >= 2 or (len(overlap) == 1 and focal_match)) and (not focal or focal_match)
        cosine = 0.0
        if vector is not None and row['vector'] is not None and row['model'] == embeddings.VERSION:
            try:
                cosine = sum(a * b for a, b in zip(vector, embeddings.unpack(row['vector'])))
            except (ValueError, TypeError):
                continue
        # Semantic-only matches need a conservative threshold. Lexical matches
        # are additionally topic-gated when topic words are present in corpus.
        semantic_ok = cosine >= .62
        if not lexical_ok and not semantic_ok:
            continue
        if focal and any(frequencies.get(t, 0) for t in focal) and not focal_match and cosine < .72:
            continue
        idf = sum(math.log(1 + len(data) / max(1, frequencies[t])) for t in overlap)
        score = (idf / max(1, len(terms))) + cosine + (.25 if focal_match else 0)
        ranked.append((score, chunk, cosine, lexical_ok))
    ranked.sort(key=lambda item: (-item[0], item[1]['chunk_id']))
    selected, seen_hashes, selected_words, used = [], set(), [], 0
    for score, chunk, cosine, lexical_ok in ranked:
        words = _tokens(chunk['content'])
        if chunk['content_hash'] in seen_hashes or any(len(words & old) / max(1, len(words | old)) > .86 for old in selected_words):
            continue
        # Do not cut an equation/table in the middle simply to fill context.
        if used + len(chunk['content']) > max_chars:
            continue
        selected.append({**chunk, 'relevance_score': round(score, 4), 'similarity': round(cosine, 4),
                         'match_method': 'hybrid' if vector is not None and lexical_ok else 'semantic' if not lexical_ok else 'lexical'})
        used += len(chunk['content'])
        seen_hashes.add(chunk['content_hash'])
        selected_words.append(words)
        if len(selected) >= limit:
            break
    if not selected:
        notes.append('No sufficiently relevant instructional evidence was found for this question.')
    return {'chunks': selected, 'method': 'hybrid' if vector is not None else 'lexical', 'note': ' '.join(notes)}


class LearningRetriever(BaseRetriever):
    subject: str
    topic: str = ''
    subtopic: str = ''
    limit: int = 5

    def _get_relevant_documents(self, query, *, run_manager=None):
        result = retrieve(query, self.subject, self.topic, self.subtopic, self.limit)
        return [Document(page_content=chunk['content'], metadata={k: v for k, v in chunk.items() if k != 'content'}) for chunk in result['chunks']]
