from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
import random

import pytest

from app import exams
from app.models import AnswerUpdate, TestRequest as MockRequest
from app.repository import get_store


@pytest.fixture(autouse=True)
def isolated_local_environment(monkeypatch):
    monkeypatch.setenv('CTET_STORAGE', 'local')
    monkeypatch.delenv('CTET_ASSETS_BUCKET', raising=False)


def make_attempt(monkeypatch, owner='student-a', mode='subject'):
    monkeypatch.setattr(exams.time, 'time', lambda: 1000.)
    request = MockRequest(mode=mode)
    questions = exams.assemble_bank(request, random.Random(4))
    return exams.create_attempt(request, questions, owner=owner), questions


def test_named_accounts_cannot_read_change_or_list_other_students_attempts(database, monkeypatch):
    aid, questions = make_attempt(monkeypatch)
    for options in ({}, {'submit': True}, {'updates': [AnswerUpdate(question_id=questions[0]['id'], selected=0)]}):
        with pytest.raises(KeyError):
            exams.attempt(aid, owner='student-b', now=1001, **options)
    assert exams.history(owner='student-b')['attempts'] == []
    assert exams.history(owner='student-a')['attempts'][0]['id'] == aid
    assert exams.history()['attempts'] == []


def test_answers_hidden_until_submission_and_result_locked(database, monkeypatch):
    aid, questions = make_attempt(monkeypatch)
    before = exams.attempt(aid, owner='student-a', now=1001)
    assert all(not {'answer', 'explanation', 'sources', 'evidence_quote'} & q.keys() for q in before['questions'])
    first = questions[0]
    saved = exams.attempt(aid, [AnswerUpdate(question_id=first['id'], selected=first['answer'], flagged=True)], owner='student-a', now=1010)
    assert saved['questions'][0]['flagged']
    submitted = exams.attempt(aid, owner='student-a', submit=True, now=1020)
    assert submitted['result']['score'] == 1
    assert all('answer' in q for q in submitted['questions'])
    late = exams.attempt(aid, [AnswerUpdate(question_id=first['id'], selected=None)], owner='student-a', submit=True, now=1030)
    assert late['result'] == submitted['result']
    assert late['questions'] == submitted['questions']


def test_invalid_mixed_save_rolls_back_and_deadline_ignores_late_answer(database, monkeypatch):
    aid, questions = make_attempt(monkeypatch)
    with pytest.raises(ValueError):
        exams.attempt(aid, [AnswerUpdate(question_id=questions[0]['id'], selected=0), AnswerUpdate(question_id='foreign', selected=1)], owner='student-a', now=1001)
    assert all(q['selected'] is None for q in exams.attempt(aid, owner='student-a', now=1002)['questions'])
    expired = exams.attempt(aid, [AnswerUpdate(question_id=questions[0]['id'], selected=questions[0]['answer'])], owner='student-a', now=1600)
    assert expired['result']['score'] == 0
    assert expired['submitted']
    assert expired['result']['time_seconds'] == 600


def test_history_materialises_expiry_and_full_mock_stored_outside_document(database, monkeypatch):
    aid, questions = make_attempt(monkeypatch, mode='paper1')
    metadata = get_store().get('USER#student-a', 'ATTEMPT#' + aid)
    assert len(questions) == 150
    assert 'questions' not in metadata
    assert metadata['questions_key'].endswith('.json')
    monkeypatch.setattr(exams.time, 'time', lambda: 10001.)
    rows = exams.history(owner='student-a')
    assert rows['attempts'][0]['submitted'] == 10000.
    assert rows['stats']['completed'] == 1


def test_concurrent_saves_merge_updates_after_conditional_conflict(database, monkeypatch):
    aid, questions = make_attempt(monkeypatch)
    store = get_store()
    original_put = store.put
    barrier = Barrier(2)
    lock = Lock()
    calls = 0
    def conflicting_put(*args, **kwargs):
        nonlocal calls
        with lock:
            calls += 1
            wait = calls <= 2
        if wait:
            barrier.wait(timeout=5)
        return original_put(*args, **kwargs)
    monkeypatch.setattr(store, 'put', conflicting_put)
    monkeypatch.setattr(exams, 'get_store', lambda: store)
    def save(index):
        return exams.attempt(aid, [AnswerUpdate(question_id=questions[index]['id'], selected=index)], owner='student-a', now=1005)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(save, [0, 1]))
    current = exams.attempt(aid, owner='student-a', now=1006)
    assert current['questions'][0]['selected'] == 0
    assert current['questions'][1]['selected'] == 1



def test_deterministic_attempt_creation_is_idempotent_for_local_and_named_owners(database, monkeypatch):
    monkeypatch.setattr(exams.time, 'time', lambda: 1000.)
    request = MockRequest()
    questions = exams.assemble_bank(request, random.Random(2))
    for owner, aid in [('local', 'a' * 32), ('student-a', 'b' * 32)]:
        first = exams.create_attempt(request, questions, owner=owner, attempt_id=aid)
        monkeypatch.setattr(exams.time, 'time', lambda: 1010.)
        second = exams.create_attempt(request, questions, owner=owner, attempt_id=aid)
        assert first == second == aid
        assert len(exams.history(owner=owner)['attempts']) == 1
    with pytest.raises(ValueError):
        exams.create_attempt(request, questions, owner='student-a', attempt_id='../unsafe')
