
import pytest
from fastapi.testclient import TestClient

from app import main
from app.storage import connection


HEADERS = {'x-ctet-client': 'abhyas'}


@pytest.fixture
def client(database):
    # The DB is already initialized; avoid the production lifespan's PDF worker.
    client = TestClient(main.app)
    yield client
    client.close()


def test_api_starter_test_saves_submits_and_reloads(client):
    created = client.post('/api/tests', headers=HEADERS, json={'mode': 'subject', 'subject': 'hindi', 'count': 10, 'engine': 'bank'})
    assert created.status_code == 200
    aid = created.json()['attempt_id']
    active = client.get('/api/attempts/' + aid)
    assert active.status_code == 200
    assert active.headers['cache-control'] == 'no-store'
    assert len(active.json()['questions']) == 10
    assert all('answer' not in q and 'explanation' not in q for q in active.json()['questions'])
    question_id = active.json()['questions'][0]['id']
    payload = {'answers': [{'question_id': question_id, 'selected': 2, 'flagged': True}]}
    saved = client.post(f'/api/attempts/{aid}/save', headers=HEADERS, json=payload)
    assert saved.json()['questions'][0]['selected'] == 2
    submitted = client.post(f'/api/attempts/{aid}/submit', headers=HEADERS, json=payload)
    assert submitted.status_code == 200
    result = submitted.json()['result']
    assert result['total'] == 10 and result['correct'] + result['wrong'] == 1 and result['unanswered'] == 9
    assert all('answer' in q and 'explanation' in q for q in submitted.json()['questions'])
    assert client.get(f'/api/attempts/{aid}').json()['result'] == result
    dashboard = client.get('/api/dashboard').json()
    assert dashboard['stats']['completed'] == 1
    assert dashboard['bank_count'] == 260


def test_local_write_protection_and_payload_validation(client):
    assert client.post('/api/tests', json={}).status_code == 403
    assert client.post('/api/tests', headers={**HEADERS, 'origin': 'https://other.test'}, json={}).status_code == 403
    assert client.post('/api/tests', headers=HEADERS, json={'subject': 'unrelated'}).status_code == 422
    assert client.post('/api/tests', headers=HEADERS, json={'count': 150}).status_code == 422
    assert client.get('/api/attempts/missing').status_code == 404
    assert client.get('/api/jobs/missing').status_code == 404
    assert client.get('/api/sources/missing').status_code == 404


def test_cloud_requires_sign_in_for_all_student_records_and_generation(client, monkeypatch):
    monkeypatch.setenv('CTET_DEPLOYMENT', 'aws')
    assert client.get('/api/session').json() == {'authenticated': False, 'auth_required': True, 'user': None}
    assert client.get('/api/health').status_code == 200
    for path in ('/api/dashboard', '/api/library', '/api/sources/missing', '/api/jobs/missing',
                 '/api/attempts/missing', '/api/generation/status', '/api/generation/history',
                 '/api/pyq', '/api/pyq/missing/download','/api/dataset','/api/dataset/review',
                 '/api/dataset/documents/missing/pages/1','/api/adaptive'):
        assert client.get(path).status_code == 401, path
    for path, payload in (('/api/tests', {}), ('/api/attempts/missing/save', {}),
                          ('/api/attempts/missing/submit', {}), ('/api/library/search', {'query': 'inclusive'}),
                          ('/api/dataset/search',{'query':'inclusive'})):
        assert client.post(path, headers=HEADERS, json=payload).status_code == 401, path


def test_rag_api_requires_explicit_bedrock_opt_in(client, hf_environment):
    hf_environment.setenv('HF_TOKEN', 'hf_test_only')
    response = client.post('/api/tests', headers=HEADERS, json={'engine': 'rag'})
    assert response.status_code == 409
    assert 'CTET_ENABLE_GENERATION' in response.json()['detail']
    assert 'hf_test_only' not in response.text
    with connection() as db:
        assert db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0


def test_failed_job_queue_records_sanitized_failure(client, monkeypatch):
    from app.repository import get_store
    monkeypatch.setenv('CTET_ENABLE_GENERATION', 'true')
    monkeypatch.setattr(main, 'library_status', lambda: {'chunks': 10})
    def cannot_schedule(*args):
        raise RuntimeError('private provider diagnostic')
    monkeypatch.setattr(main.POOL, 'submit', cannot_schedule)
    response = client.post('/api/tests', headers=HEADERS, json={'engine': 'rag'})
    assert response.status_code == 503
    assert 'private provider' not in response.text
    row = get_store().query('USER#local', 'JOB#')[0]
    assert row['status'] == 'failed'
    assert row['error'] == 'Generation could not be started. Please try again.'
