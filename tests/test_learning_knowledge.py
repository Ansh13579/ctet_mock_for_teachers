import json
import pytest
from app import learning_knowledge as kb, embeddings
from app.learning_models import LearningDocumentMetadata
from app.storage import connection


def page(texts, number=1, method='text', confidence=None):
    return {'page': number, 'method': method, 'lines': [{'text': text, 'page': number, 'confidence': confidence} for text in texts]}


def ingest(monkeypatch, text, subject='math', topic='Discriminant', content=b'%PDF-fixture'):
    pages = [page(['# Algebra', '## Discriminant', text])]
    monkeypatch.setattr(kb, 'extract_pages', lambda *a: ((p['page'], p['lines'], p['method']) for p in pages))
    did = kb.register_document(content, 'notes.pdf', LearningDocumentMetadata(subject=subject, topic=topic))
    kb.process_document(did)
    return did


def test_section_chunks_cross_page_preserve_math_and_refs():
    meta = LearningDocumentMetadata(subject='math')
    chunks = kb.chunk_pages([page(['# Algebra', '## Quadratic Equations', 'The discriminant is D = b² − 4ac, used to determine the nature of roots.']),
                             page(['When the discriminant is positive, two distinct real roots exist.'], 2),
                             page(['## Linear Equations', 'A linear equation contains a variable raised to the first power.'], 3)], meta, 'doc', 'Algebra.pdf')
    assert len(chunks) == 2
    assert chunks[0]['pages'] == [1, 2] and chunks[0]['topic'] == 'Quadratic Equations'
    assert 'b² − 4ac' in chunks[0]['content'] and 'equations_require_source_check' in chunks[0]['issues']
    assert chunks[1]['topic'] == 'Linear Equations'


def test_low_confidence_and_question_only_excluded():
    meta = LearningDocumentMetadata(subject='cdp')
    low = kb.chunk_pages([page(['An educational definition with sufficient text to discuss inclusive education and student support.'], method='ocr', confidence=.4)], meta, 'doc', 'scan.pdf')
    assert not low[0]['eligible'] and 'low_ocr_confidence' in low[0]['issues']
    question = kb.chunk_pages([page(['1. Which is correct? (A) First option (B) Second option (C) Third option (D) Fourth option'])], meta, 'doc', 'paper.pdf')
    assert not question[0]['eligible'] and 'question_only_content' in question[0]['issues']


def test_ingestion_idempotence_traceability_and_integrity(database, monkeypatch):
    did = ingest(monkeypatch, 'The discriminant formula is D = b² − 4ac. Its sign determines how many real roots the quadratic equation has.')
    status = kb.document_status(did)
    assert status['status'] == 'complete' and status['pages'] == 1 and status['eligible_chunks'] == 1
    assert 'path' not in status and 'sha256' not in status
    rev = kb.revision()
    assert kb.process_document(did)['chunks'] == 1 and kb.revision() == rev
    assert kb.page_text(did, 1)['text'].startswith('# Algebra')
    path = kb.source_file_path(did)
    path.write_bytes(b'changed')
    with pytest.raises(ValueError, match='integrity'):
        kb.source_file_path(did)


def test_retrieval_subject_relevance_and_context_bounds(database, monkeypatch):
    ingest(monkeypatch, 'The discriminant formula D = b² − 4ac determines whether the quadratic equation has real roots.')
    ingest(monkeypatch, 'Inclusive education supports participation in classroom learning for children of all abilities.', subject='cdp', topic='Inclusion', content=b'%PDF-second')
    result = kb.retrieve('quadratic discriminant real roots', 'math', topic='Discriminant')
    assert len(result['chunks']) == 1 and result['chunks'][0]['pages'] == [1]
    assert not kb.retrieve('inclusive classroom children', 'math', topic='Inclusion')['chunks']
    assert not kb.retrieve('volcano magma eruption', 'math', topic='Volcano')['chunks']
    assert not kb.retrieve('quadratic discriminant', 'sst', topic='Discriminant')['chunks']
    assert sum(len(c['content']) for c in result['chunks']) <= 9000
    docs = kb.LearningRetriever(subject='math', topic='Discriminant').invoke('quadratic discriminant')
    assert docs[0].metadata['source_document'] == 'notes.pdf'


def test_embeddings_and_missing_encoder_fallback(database, monkeypatch):
    ingest(monkeypatch, 'The discriminant formula D = b² − 4ac determines whether the quadratic equation has real roots.')
    monkeypatch.setattr(embeddings, 'encode', lambda values: [[1.] + [0.] * 383 for _ in values])
    assert kb.embed_pending()['embedded'] == 1
    assert kb.embed_pending()['embedded'] == 0
    assert kb.retrieve('discriminant roots', 'math', topic='Discriminant')['method'] == 'hybrid'
    def missing(*a):
        raise embeddings.EmbeddingUnavailable('not installed')
    monkeypatch.setattr(embeddings, 'encode', missing)
    result = kb.retrieve('discriminant roots', 'math', topic='Discriminant')
    assert result['chunks'] and 'unavailable' in result['note']


def test_failed_import_is_durable_and_resumable(database, monkeypatch):
    meta = LearningDocumentMetadata(subject='hindi')
    did = kb.register_document(b'%PDF-broken', 'scan.pdf', meta)
    def fail(*a):
        raise RuntimeError('sensitive private path')
    monkeypatch.setattr(kb, 'extract_pages', fail)
    with pytest.raises(ValueError, match='extraction failed'):
        kb.process_document(did)
    assert kb.document_status(did)['status'] == 'failed'
    assert 'sensitive' not in kb.document_status(did)['error']
    monkeypatch.setattr(kb, 'extract_pages', lambda *a: iter([(1, page(['भाषा शिक्षण में बच्चों को संवाद और कहानी सुनने के अवसर देने से उनका भाषायी विकास होता है।'])['lines'], 'ocr')]))
    assert kb.process_document(did)['status'] == 'complete'
    assert kb.retrieve('भाषा शिक्षण संवाद कहानी', 'hindi')['chunks']
