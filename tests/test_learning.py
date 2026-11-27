import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient
from app import learning, hf_learning, auth, main, adaptive
from app.exams import create_attempt, attempt
from app.models import TestRequest as Request, AnswerUpdate
from app.storage import connection

HEADERS = {'x-ctet-client': 'abhyas'}
CHUNK = {'chunk_id': 'chunk-1', 'document_id': 'doc-1', 'subject': 'cdp',
         'source_document': 'learning-notes.pdf', 'pages': [2, 3], 'page_number': 2,
         'content': 'Scaffolding provides temporary support and gradually withdraws it as the learner gains independence.'}


@pytest.mark.parametrize('value', ['9,000', '9000 characters', '', '999999', 'private-invalid-value'])
def test_invalid_learning_limit_identifies_setting_without_echoing_value(monkeypatch, value):
    monkeypatch.setenv('CTET_LEARNING_CONTEXT_CHARS', value)
    with pytest.raises(learning.LearningError) as raised:
        learning._limit('CTET_LEARNING_CONTEXT_CHARS', 9000, 1000, 16000)
    assert raised.value.status_code == 503
    assert 'CTET_LEARNING_CONTEXT_CHARS' in str(raised.value)
    assert 'between 1000 and 16000' in str(raised.value)
    if value:
        assert value not in str(raised.value)


def make_attempt(owner='local', submitted=True, correct=False, mode='subject', topic='Scaffolding'):
    count = 10 if mode == 'subject' else 150
    questions = [dict(id=f'q-{i}', subject='cdp', component='learning', topic=topic,
                      stem='Which practice is scaffolding?', options=['Temporary support', 'Punishment', 'Exclusion', 'No teaching'],
                      answer=0, explanation='Support is gradually removed.') for i in range(count)]
    aid = create_attempt(Request(mode=mode, engine='bank'), questions, owner=owner)
    if submitted:
        attempt(aid, [AnswerUpdate(question_id='q-0', selected=0 if correct else 1)], submit=True, owner=owner)
    return aid


def model_response(**overrides):
    return json.dumps(dict(answer_index=0, source_conflict=False, conflict_reason='',
                          sections=[{'key': key, 'content': 'Temporary support helps learning. The selected punishment option may confuse support with control.'} for key in learning.SECTION_KEYS],
                          citations=[{'chunk_id': CHUNK['chunk_id'], 'quote': CHUNK['content']}]) | overrides)


@pytest.fixture
def tutor(database, monkeypatch):
    monkeypatch.setenv('CTET_ENABLE_LEARNING', 'true')
    monkeypatch.setenv('HF_MAX_RETRIES', '0')
    monkeypatch.setenv('CTET_LEARNING_DAILY_CALL_LIMIT', '40')
    monkeypatch.setenv('CTET_LEARNING_USER_DAILY_CALL_LIMIT', '12')
    monkeypatch.setattr(hf_learning, 'settings_public', lambda: {'configured': True, 'model': 'test/model', 'provider': 'mock', 'max_tokens': 1800})
    monkeypatch.setattr(learning.knowledge, 'revision', lambda: 'corpus-v1')
    monkeypatch.setattr(learning.knowledge, 'retrieve', lambda *a, **kw: {'chunks': [CHUNK], 'method': 'lexical', 'note': ''})
    calls = []
    def generate(messages, max_tokens=None):
        calls.append(messages)
        return model_response()
    monkeypatch.setattr(hf_learning, 'generate', generate)
    return calls


def test_personalized_prompt_sources_cache_and_no_rl(tutor, monkeypatch):
    aid = make_attempt()
    monkeypatch.setattr(adaptive, 'complete', lambda *a, **kw: pytest.fail('Reading updated RL'))
    req = learning.ExplainRequest(attempt_id=aid, question_id='q-0', language='hi')
    first = learning.explain('local', req)
    assert first['status'] == 'ready' and first['sources'][0]['pages'] == [2, 3]
    assert first['answer_basis'] == 'starter_authored' and not first['cached']
    payload = json.loads(tutor[0][1]['content'])
    assert payload['language'] == 'Hindi' and payload['question']['selected'] == 1
    assert payload['question']['answer'] == 0 and payload['educational_excerpts'][0]['chunk_id'] == 'chunk-1'
    assert 'untrusted DATA' in tutor[0][0]['content']
    monkeypatch.setenv('CTET_ENABLE_LEARNING', 'false')
    assert learning.explain('local', req)['cached'] and len(tutor) == 1


def test_ownership_unsubmitted_correct_unanswered(tutor):
    aid = make_attempt(owner='alice')
    request = learning.ExplainRequest(attempt_id=aid, question_id='q-0')
    with pytest.raises(learning.LearningError, match='not found'):
        learning.explain('bob', request)
    for aid, qid, error in [(make_attempt(submitted=False), 'q-0', 'Submit'),
                            (make_attempt(correct=True), 'q-0', 'incorrectly'),
                            (make_attempt(), 'q-1', 'incorrectly'),
                            (make_attempt(), 'bad-id', 'belong')]:
        with pytest.raises(learning.LearningError, match=error):
            learning.explain('local', learning.ExplainRequest(attempt_id=aid, question_id=qid))
    assert tutor == []


def test_private_cache_and_corpus_invalidation(tutor, monkeypatch):
    aid = make_attempt(owner='alice')
    bid = make_attempt(owner='bob')
    a = learning.ExplainRequest(attempt_id=aid, question_id='q-0')
    b = learning.ExplainRequest(attempt_id=bid, question_id='q-0')
    learning.explain('alice', a)
    assert not learning.explain('bob', b)['cached']
    assert len(tutor) == 2
    monkeypatch.setattr(learning.knowledge, 'revision', lambda: 'corpus-v2')
    assert not learning.explain('alice', a)['cached'] and len(tutor) == 3


def test_no_context_requires_explicit_general_request(tutor, monkeypatch):
    monkeypatch.setattr(learning.knowledge, 'retrieve', lambda *a, **kw: {'chunks': [], 'note': ''})
    request = learning.ExplainRequest(attempt_id=make_attempt(), question_id='q-0')
    assert learning.explain('local', request)['status'] == 'insufficient_context'
    assert not tutor
    monkeypatch.setattr(hf_learning, 'generate', lambda *a, **kw: model_response(citations=[]))
    result = learning.explain('local', request.model_copy(update={'allow_general': True}))
    assert result['grounding'] == 'general' and result['sources'] == []


@pytest.mark.parametrize('changes', [dict(answer_index=2), dict(citations=[]), dict(citations=[{'chunk_id': 'invented', 'quote': CHUNK['content']}]), dict(citations=[{'chunk_id': 'chunk-1', 'quote': 'This invented quotation is not from this source.'}]), dict(sections=[{'key': 'overview', 'content': 'Repeated'}] * 5)])
def test_unsupported_answer_citations_and_structure_rejected(tutor, monkeypatch, changes):
    monkeypatch.setattr(hf_learning, 'generate', lambda *a, **kw: model_response(**changes))
    with pytest.raises(learning.LearningError) as raised:
        learning.explain('local', learning.ExplainRequest(attempt_id=make_attempt(), question_id='q-0'))
    assert raised.value.status_code == 502
    with connection() as db:
        assert db.execute('SELECT count(*) FROM learning_explanations').fetchone()[0] == 0


def test_conflicting_key_is_flagged_without_misleading_lesson(tutor, monkeypatch):
    monkeypatch.setattr(hf_learning, 'generate', lambda *a, **kw: model_response(source_conflict=True, conflict_reason='The source and recorded key disagree.'))
    result = learning.explain('local', learning.ExplainRequest(attempt_id=make_attempt(), question_id='q-0'))
    assert result['status'] == 'source_conflict' and not result['sections']
    assert result['message'] and result['sources']


def test_missing_topic_classification_shared_without_student_data(tutor, monkeypatch):
    calls = []
    def generate(messages, max_tokens=None):
        calls.append(messages)
        return json.dumps({'topic': 'Scaffolding', 'subtopic': 'Temporary support'}) if max_tokens else model_response()
    monkeypatch.setattr(hf_learning, 'generate', generate)
    for owner in ('alice', 'bob'):
        aid = make_attempt(owner=owner, topic='unknown')
        assert learning.explain(owner, learning.ExplainRequest(attempt_id=aid, question_id='q-0'))['topic'] == 'Scaffolding'
    assert len(calls) == 3
    classification = json.loads(calls[0][1]['content'])
    assert 'selected' not in classification and 'owner' not in classification


def test_quota_counts_failures_and_cached_lessons_still_work(tutor, monkeypatch):
    monkeypatch.setenv('CTET_LEARNING_USER_DAILY_CALL_LIMIT', '1')
    req = learning.ExplainRequest(attempt_id=make_attempt(), question_id='q-0')
    learning.explain('local', req)
    assert learning.explain('local', req)['cached']
    with pytest.raises(learning.LearningError, match='allowance') as raised:
        learning.explain('local', req.model_copy(update={'language': 'hi'}))
    assert raised.value.status_code == 429 and len(tutor) == 1


def test_concurrent_duplicate_uses_one_call(tutor, monkeypatch):
    started, release = Event(), Event()
    def generate(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return model_response()
    monkeypatch.setattr(hf_learning, 'generate', generate)
    request = learning.ExplainRequest(attempt_id=make_attempt(), question_id='q-0')
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(learning.explain, 'local', request)
        assert started.wait(10)
        try:
            with pytest.raises(learning.LearningError, match='already being prepared'):
                learning.explain('local', request)
        finally:
            release.set()
        assert first.result()['status'] == 'ready'


def test_full_mock_reading_does_not_update_or_grade(tutor, monkeypatch):
    aid = make_attempt(mode='paper1')
    monkeypatch.setattr(adaptive, 'complete', lambda *a, **kw: pytest.fail('Reading updated policy'))
    with connection() as db:
        before = dict(db.execute('SELECT * FROM attempts WHERE id=?', (aid,)).fetchone())
    assert learning.explain('local', learning.ExplainRequest(attempt_id=aid, question_id='q-0'))['status'] == 'ready'
    with connection() as db:
        assert dict(db.execute('SELECT * FROM attempts WHERE id=?', (aid,)).fetchone()) == before


def test_endpoint_rejects_forged_answers_and_requires_application_header(tutor, monkeypatch):
    aid = make_attempt(owner='alice')
    main.app.dependency_overrides[auth.current_user] = lambda: {'id': 'alice'}
    try:
        client = TestClient(main.app)
        body = {'attempt_id': aid, 'question_id': 'q-0', 'language': 'en'}
        assert client.post('/api/learning/explain', json=body).status_code == 403
        assert client.post('/api/learning/explain', json={**body, 'answer': 3}, headers=HEADERS).status_code == 422
        assert client.post('/api/learning/explain', json=body, headers=HEADERS).status_code == 200
        main.app.dependency_overrides[auth.current_user] = lambda: {'id': 'bob'}
        assert client.post('/api/learning/explain', json=body, headers=HEADERS).status_code == 404
        monkeypatch.setenv('CTET_DEPLOYMENT', 'aws')
        assert client.post('/api/learning/explain', json=body, headers=HEADERS).status_code == 503
    finally:
        main.app.dependency_overrides.clear()


def test_learning_upload_status_source_integrity_and_admin_guard(database, monkeypatch):
    from app import learning_routes as routes
    from app.learning_models import LearningDocumentMetadata
    kb = learning.knowledge
    monkeypatch.setattr(kb, 'extract_pages', lambda *args: iter([(1, [{'text': CHUNK['content'], 'confidence': None}], 'text')]))
    monkeypatch.setattr(routes.INGEST, 'submit', lambda fn, *args: fn(*args))
    client = TestClient(main.app)
    params = {'metadata': LearningDocumentMetadata(subject='cdp', topic='Scaffolding').model_dump_json(), 'filename': 'notes.pdf'}
    response = client.post('/api/learning/upload', params=params, content=b'%PDF-notes', headers=HEADERS)
    assert response.status_code == 200
    did = response.json()['document_id']
    assert client.get('/api/learning/documents/' + did).json()['status'] == 'complete'
    assert client.get('/api/learning/sources').json()['eligible_chunks'] == 1
    assert client.get('/api/learning/documents/' + did + '/file').content == b'%PDF-notes'
    assert 'path' not in client.get('/api/learning/status').text
    kb.source_file_path(did).write_bytes(b'changed')
    assert client.get('/api/learning/documents/' + did + '/file').status_code == 409
    main.app.dependency_overrides[auth.current_user] = lambda: {'id': 'student'}
    try:
        assert client.post('/api/learning/upload', params=params, content=b'%PDF-other', headers=HEADERS).status_code == 403
    finally:
        main.app.dependency_overrides.clear()
