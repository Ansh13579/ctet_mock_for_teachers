"""Exercise cloud adapters together without credentials, networking or paid inference."""
import json
import re

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws
import pytest

from app import auth, bedrock, config, generation, lambda_handler, library_cloud, main, mock_catalogue, repository, worker
from app.storage import connection
from scripts.prepare_aws import export_index
from test_mock_catalogue import fixture_pool

HEADERS = {'x-ctet-client': 'abhyas'}
QUOTE = 'Children construct understanding through active participation and discussion.'


@pytest.fixture
def cloud_app(database, tmp_path, monkeypatch):
    with connection() as db:
        db.execute("INSERT INTO sources(id,title,path,subjects,kind,status,pages,indexed_pages,chunks) VALUES('book','Teaching reference','','[\"cdp\"]','official_reference','indexed',1,1,1)")
        text = QUOTE * 4 + ' Piaget child development learning motivation inclusive education disability inheritance assessment.'
        db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)', ('book:p1:c0', 'book', 1, text, '["cdp"]'))
        db.execute('INSERT INTO chunks_fts VALUES(?,?)', ('book:p1:c0', text))
    exported = tmp_path / 'export.sqlite3'
    info = export_index(database, exported)
    monkeypatch.setattr(config, 'DB', tmp_path / 'lambda' / 'ctet.sqlite3')
    config.DB.parent.mkdir()
    settings = {'CTET_DEPLOYMENT': 'aws', 'CTET_STORAGE': 'dynamodb',
                'CTET_TABLE_NAME': 'ctet-test-state', 'CTET_ASSETS_BUCKET': 'ctet-test-assets',
                'CTET_LIBRARY_SHA256': info['sha256'], 'AWS_DEFAULT_REGION': 'us-east-1',
                'CTET_ENABLE_GENERATION': 'true'}
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    repository._dynamo_store.cache_clear()
    repository._s3_client.cache_clear()
    with mock_aws():
        boto3.client('dynamodb').create_table(TableName='ctet-test-state',
            KeySchema=[{'AttributeName': 'pk', 'KeyType': 'HASH'}, {'AttributeName': 'sk', 'KeyType': 'RANGE'}],
            AttributeDefinitions=[{'AttributeName': key, 'AttributeType': 'S'} for key in ('pk', 'sk')],
            ProvisionedThroughput={'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5})
        s3 = boto3.client('s3')
        s3.create_bucket(Bucket='ctet-test-assets')
        s3.put_object(Bucket='ctet-test-assets', Key='library/index.sqlite3', Body=exported.read_bytes())
        queue = boto3.client('sqs').create_queue(QueueName='ctet-test-jobs')['QueueUrl']
        monkeypatch.setenv('CTET_GENERATION_QUEUE_URL', queue)
        library_cloud.prepare_library()
        # Ensure the downloaded file is verified and contains only retrieval.
        with connection() as db:
            assert db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0] == 1
            with pytest.raises(Exception, match='readonly'):
                db.execute('DELETE FROM chunks')
        user = {'id': 'student-a', 'email': 'student-a@example.com'}
        main.app.dependency_overrides[auth.current_user] = lambda: user
        with TestClient(main.app) as client:
            yield client, user, queue
        main.app.dependency_overrides.clear()
    repository._dynamo_store.cache_clear()
    repository._s3_client.cache_clear()


def test_cloud_bank_attempts_are_private_and_saved_after_reloading(cloud_app):
    client, user, _ = cloud_app
    aid = client.post('/api/tests', headers=HEADERS, json={'subject': 'hindi'}).json()['attempt_id']
    questions = client.get('/api/attempts/' + aid).json()['questions']
    assert len(questions) == 10 and all('answer' not in q for q in questions)
    payload = {'answers': [{'question_id': questions[0]['id'], 'selected': 1, 'flagged': True}]}
    assert client.post(f'/api/attempts/{aid}/save', headers=HEADERS, json=payload).status_code == 200
    assert client.get('/api/dashboard').json()['attempts'][0]['id'] == aid
    user['id'] = 'student-b'
    assert client.get('/api/attempts/' + aid).status_code == 404
    assert client.post(f'/api/attempts/{aid}/submit', headers=HEADERS, json=payload).status_code == 404
    assert client.get('/api/dashboard').json()['attempts'] == []
    user['id'] = 'student-a'
    result = client.post(f'/api/attempts/{aid}/submit', headers=HEADERS, json=payload).json()
    assert result['result']['unanswered'] == 9
    assert client.get('/api/attempts/' + aid).json()['result'] == result['result']
    assert client.post('/api/library/index', headers=HEADERS).status_code == 403


def test_numbered_mocks_load_the_cloud_index_and_persist_progress(cloud_app, monkeypatch):
    client, user, _ = cloud_app
    request = mock_catalogue.CatalogueRequest()
    fixture = fixture_pool(request, 2)
    monkeypatch.setattr(mock_catalogue, 'read_pool', lambda: fixture)
    config.DB.unlink()
    config.DB.with_suffix('.ready').unlink()
    path = '/api/mocks'
    result = lambda_handler.handler({'version':'2.0', 'rawPath':path, 'rawQueryString':'subject=cdp',
        'headers':{'host':'testserver'}, 'requestContext':{'http':{'method':'GET','path':path,'sourceIp':'127.0.0.1'}},
        'isBase64Encoded':False}, None)
    assert result['statusCode'] == 200
    assert config.DB.is_file()
    assert json.loads(result['body'])['unavailable'] == list(range(3, 11))

    ids = []
    for number in (2, 1):
        response = client.post('/api/mocks/start', headers=HEADERS, json={'number':number})
        assert response.status_code == 200
        data = client.get('/api/attempts/' + response.json()['attempt_id']).json()
        ids.append({q['id'] for q in data['questions']})
    assert len(ids[0]) == len(ids[1]) == 30 and ids[0].isdisjoint(ids[1])
    owner = 'USER#' + user['id']
    saved = repository.get_store().get(owner, 'MOCK#PLAN#' + mock_catalogue.scope(request))
    assert set(repository.get_blob(saved['blob_key'])['slots']) == {'1', '2'}
    assert client.get('/api/mocks').json()['attempted'] == 2
    user['id'] = 'student-b'
    assert client.get('/api/mocks').json()['attempted'] == 0


def test_cloud_queue_generates_metered_complete_set_and_reuses_it(cloud_app, monkeypatch):
    client, user, queue = cloud_app
    monkeypatch.setenv('CTET_BEDROCK_MODEL_ID', 'amazon.nova-pro-v1:0')
    monkeypatch.setenv('CTET_INPUT_USD_PER_MILLION', '1')
    monkeypatch.setenv('CTET_OUTPUT_USD_PER_MILLION', '4')
    calls = []
    class Runtime:
        def converse(self, **kwargs):
            assert kwargs['modelId'] == 'amazon.nova-pro-v1:0'
            calls.append(kwargs)
            spec = kwargs['messages'][-1]['content'][0]['text']
            count = int(re.search(r'number: (\d+)', spec).group(1))
            if kwargs['system'][0]['text'].startswith('Strictly review'):
                content = {'verdicts': [{'approved': True, 'reason': 'checked'} for _ in range(count)]}
            else:
                component = re.search(r'component: ([a-z]+)', spec).group(1)
                content = {'passage': '', 'questions': [{
                    'stem': f'How does {component} teaching support learner {i + 1}?',
                    'options': ['Active participation', 'Copying silently', 'Only memorisation', 'Avoiding questions'],
                    'answer': 0, 'explanation': 'Discussion and participation help children construct their own understanding.',
                    'topic': 'Learning', 'source_chunk_id': 'book:p1:c0', 'evidence_quote': QUOTE,
                    'hindi': {'stem': 'यह शिक्षण विधि सीखने में कैसे मदद करती है?',
                              'options': ['सक्रिय भागीदारी', 'चुपचाप नकल करना', 'केवल रटना', 'प्रश्नों से बचना']},
                } for i in range(count)]}
            return {'usage': {'inputTokens': 800, 'outputTokens': 600}, 'stopReason': 'end_turn',
                    'output': {'message': {'content': [{'text': json.dumps(content)}]}}}
    original = bedrock.get_bedrock_model
    monkeypatch.setattr(bedrock, 'get_bedrock_model', lambda *args, **kwargs: original(*args, client=Runtime(), **kwargs))
    payload = {'subject': 'cdp', 'count': 10, 'engine': 'rag'}
    result = client.post('/api/tests', headers=HEADERS, json=payload)
    assert result.status_code == 200
    jid = result.json()['job_id']
    sqs = boto3.client('sqs')
    for _ in range(10):
        response = sqs.receive_message(QueueUrl=queue, MaxNumberOfMessages=1)
        if not response.get('Messages'):
            break
        message = response['Messages'][0]
        event = {'Records': [{'messageId': message['MessageId'], 'body': message['Body']}]}
        assert worker.handler(event, None) == {'batchItemFailures': []}
        sqs.delete_message(QueueUrl=queue, ReceiptHandle=message['ReceiptHandle'])
    job = client.get('/api/jobs/' + jid).json()
    assert job['status'] == 'completed', job.get('error', job)
    assert len(calls) == 6  # Three source/review batches, not 150 per-student calls.
    assert client.get('/api/attempts/' + jid).json()['submitted'] is False
    assert 'charged_usd' not in job and 'request' not in job
    internal = generation.job_record(user['id'], jid)
    assert internal['input_tokens'] == 4800 and internal['output_tokens'] == 3600
    assert internal['charged_usd'] == pytest.approx(0.0192)
    assert generation.status(user['id'])['usage']['daily_jobs'] == 1
    monkeypatch.setenv('CTET_ENABLE_GENERATION', 'false')
    reuse = client.post('/api/tests', headers=HEADERS, json=payload)
    assert reuse.status_code == 200 and reuse.json()['cached'] is True
    assert reuse.json()['attempt_id'] != jid and len(calls) == 6
    user['id'] = 'student-b'
    assert client.get('/api/jobs/' + jid).status_code == 404
    saved = client.post('/api/tests', headers=HEADERS, json={**payload, 'engine': 'saved'})
    assert saved.status_code == 200 and len(calls) == 6
