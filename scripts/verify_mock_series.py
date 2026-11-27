"""Exercise scored mock series against an isolated copy of the actual reviewed bank."""
import argparse
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(CTET_DEPLOYMENT='local', CTET_STORAGE='local', CTET_ENABLE_GENERATION='false',
                  CTET_ENABLE_LEARNING='false', CTET_AUTO_EMBED='false', AWS_LAMBDA_FUNCTION_NAME='',
                  CTET_ASSETS_BUCKET='', CTET_COGNITO_USER_POOL_ID='', CTET_COGNITO_CLIENT_ID='')

from fastapi.testclient import TestClient

from app import auth, config, main, storage
from app.mock_catalogue import read_pool
from app.mock_selection import TARGET_TESTS
from app.repository import get_blob, get_store
from scripts.mock_inventory import configurations

FULL_SECTIONS = {'paper1':{'math':30,'evs':30}, 'paper2_sst':{'sst':60},
                 'paper2_science':{'math':30,'science':30}}
HEADERS = {'X-CTET-Client':'abhyas'}
OWNER = 'mock-series-check'


def isolate(source, destination):
    config.DB = destination
    storage.initialize()
    with closing(sqlite3.connect(destination.as_uri(),uri=True)) as db, db:
        db.execute('ATTACH DATABASE ? AS actual', (source.as_uri() + '?mode=ro',))
        db.execute("INSERT INTO extracted_questions SELECT * FROM actual.extracted_questions WHERE status='approved'")
        for table in ('question_duplicate_decisions','question_vectors'):
            db.execute(f'INSERT INTO {table} SELECT * FROM actual.{table}')


def checked(response):
    assert response.status_code == 200, (response.request.url, response.text)
    return response.json()


def attempt(client, settings, number, bank, used, expected_sections, size, duration):
    payload = {**settings,'number':number}
    start = checked(client.post('/api/mocks/start',json=payload,headers=HEADERS))
    aid = start['attempt_id']
    path = '/api/attempts/' + aid
    data = checked(client.get(path))
    assert abs(data['deadline'] - data['started'] - duration) < .001
    assert len(data['questions']) == size and all('answer' not in q for q in data['questions'])
    assert len({q['id'] for q in data['questions']}) == size
    assert Counter(q['subject'] for q in data['questions']) == expected_sections
    record = get_store().get('USER#' + OWNER, 'ATTEMPT#' + aid)
    questions = get_blob(record['questions_key'])
    answers = []
    for index, question in enumerate(questions):
        source = bank[question['id']]
        assert source['exam_type'] == settings['exam_type']
        assert len(question['explanation'].split()) >= 14
        assert question['options'][question['answer']] == source['options'][source['correct_answer']]
        cluster = source['duplicate_cluster_id']
        assert cluster not in used and used.isdisjoint(source['possible_duplicates'])
        used.add(cluster)
        selected = question['answer'] if index else (question['answer'] + 1) % 4
        answers.append({'question_id':question['id'],'selected':selected,'flagged':index == 0})
    saved = checked(client.post(path+'/save',json={'answers':answers[:1]},headers=HEADERS))
    assert saved['questions'][0]['selected'] == answers[0]['selected'] and saved['questions'][0]['flagged']
    result = checked(client.post(path+'/submit',json={'answers':answers},headers=HEADERS))
    assert result['result']['score'] == size - 1 and result['result']['wrong'] == 1
    assert checked(client.post('/api/mocks/start',json=payload,headers=HEADERS))['attempt_id'] == aid
    review = checked(client.get(path))
    assert review['questions'][0]['outcome'] == 'wrong'
    assert all(q.get('explanation') and 'answer' in q for q in review['questions'])


def verify():
    pool, _, review, conflicts = read_pool()
    assert not conflicts, conflicts
    bank = {q['question_id']:q for q in pool}
    subject_questions = {'CTET':set(),'UPTET':set()}
    results = []
    main.app.dependency_overrides[auth.current_user] = lambda: {'id':OWNER,'email':''}
    with closing(TestClient(main.app)) as client:
        for request in configurations():
            exam, mode, subject = request.exam_type, request.mode, request.subject
            settings = {'exam_type':exam,'mode':mode,'subject':subject}
            info = checked(client.get('/api/mocks',params=settings))
            size, duration = (30,1500) if mode == 'subject' else (150,9000)
            sections = {subject:size} if mode == 'subject' else {'cdp':30,'hindi':30,'english':30,**FULL_SECTIONS[mode]}
            assert (info['target'],info['questions'],info['duration_seconds']) == (TARGET_TESTS,size,duration)
            count = len(info['items'])
            assert [q['number'] for q in info['items']] == list(range(1,count+1))
            assert (info['attempted'], info['unattempted'], info['next_number']) == (0, count, 1 if count else None)
            assert info['unavailable'] == list(range(count+1,TARGET_TESTS+1))
            used = set()
            for number in reversed(range(1,count+1)):
                attempt(client,settings,number,bank,used,sections,size,duration)
            final = checked(client.get('/api/mocks',params=settings))
            assert (final['attempted'], final['unattempted'], final['next_number']) == (count, 0, None)
            assert all(item['status'] == 'completed' and item['score'] == size - 1 for item in final['items'])
            if count < TARGET_TESTS:
                blocked = client.post('/api/mocks/start',json={**settings,'number':count+1},headers=HEADERS)
                assert blocked.status_code == 422 and blocked.json()['detail'] == final['shortage']
            issued = final['coverage']['issued']
            assert len(used) == count * size == issued['distinct_questions'] == issued['question_slots']
            assert issued['repeated_slots'] == 0 and issued['max_pairwise_overlap_pct'] == 0
            if mode == 'subject':
                subject_questions[exam].update(used)
            result = {'exam':exam,'series':subject if mode == 'subject' else mode,'available':count,
                      'unique_slots':len(used),'repeated_slots':0}
            if mode != 'subject':
                result['reused_subject_questions'] = len(used & subject_questions[exam])
            print(json.dumps(result),flush=True)
            results.append(result)
    print(json.dumps({'verified_mocks':sum(r['available'] for r in results),'pending_duplicate_pairs':len(review)}))
    return all(r['available'] == TARGET_TESTS for r in results)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-partial',action='store_true',help='Validate available mocks and report incomplete series.')
    args = parser.parse_args()
    source = config.DB
    artifacts = ROOT / 'test-results'
    artifacts.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='mock-series-',dir=artifacts) as work:
        isolate(source,Path(work) / 'ctet.sqlite3')
        complete = verify()
    if not complete and not args.allow_partial:
        raise SystemExit('One or more series have fewer than ten verified mocks.')


if __name__ == '__main__':
    run()
