from collections import Counter
from copy import deepcopy
import random

import pytest

from app import exams
from app.blueprint import plan
from app.models import AnswerUpdate, TestRequest as MockRequest
from app import question_language
from app.question_language import starter_translations
from app.seed import build_bank
from app.storage import connection


@pytest.mark.parametrize('mode,expected', [
    ('paper1', {'cdp': 30, 'hindi': 30, 'english': 30, 'math': 30, 'evs': 30}),
    ('paper2_sst', {'cdp': 30, 'hindi': 30, 'english': 30, 'sst': 60}),
    ('paper2_science', {'cdp': 30, 'hindi': 30, 'english': 30, 'math': 30, 'science': 30}),
])
def test_full_mock_matches_ctet_sections_and_passages(mode, expected):
    request = MockRequest(mode=mode)
    assert sum(section.count for section in plan(request)) == 150
    assert {section.level for section in plan(request)} == ({'primary'} if mode == 'paper1' else {'upper'})
    questions = exams.assemble_bank(request, random.Random(42))
    assert Counter(q['subject'] for q in questions) == expected
    assert len({q['id'] for q in questions}) == 150
    assert Counter(q['component'] for q in questions if q['subject'] == 'cdp') == {'development': 15, 'inclusion': 5, 'learning': 10}
    assert Counter(q.get('passage_type') for q in questions if q['subject'] == 'hindi' and q['component'] == 'comprehension') == {'prose': 10, 'poem': 5}
    english = [q for q in questions if q['subject'] == 'english' and q['component'] == 'comprehension']
    assert len({q['passage_id'] for q in english[:8]}) == 1
    assert len({q['passage_id'] for q in english[8:]}) == 1
    assert english[0]['passage_id'] != english[8]['passage_id']
    if mode in ('paper1', 'paper2_science'):
        assert {q['level'] for q in questions if q['subject'] == 'math' and q['component'] == 'content'} == ({'primary'} if mode == 'paper1' else {'upper'})


@pytest.mark.parametrize('subject', ['cdp', 'hindi', 'sst', 'english', 'math', 'evs', 'science'])
@pytest.mark.parametrize('count', [10, 20, 30])
def test_each_subject_size_is_usable(subject, count):
    request = MockRequest(subject=subject, count=count)
    questions = exams.assemble_bank(request, random.Random(7))
    assert len(questions) == count
    assert len({q['id'] for q in questions}) == count
    assert {q['subject'] for q in questions} == {subject}
    assert Counter(q['component'] for q in questions) == Counter({section.component: sum(s.count for s in plan(request) if s.component == section.component) for section in plan(request)})


def test_starter_bank_has_valid_answers_and_honest_related_reading():
    bank = build_bank()
    original = deepcopy(bank)
    assert len(bank) == 260
    assert len({q['id'] for q in bank}) == len(bank)
    for question in bank:
        assert len(question['options']) == len(set(question['options'])) == 4
        assert all(option.strip() for option in question['options'])
        assert 0 <= question['answer'] < 4
        assert question['stem'].strip() and question['explanation'].strip()
        assert question['origin'] == 'Original starter question'
        assert all(source['kind'] == 'related_reading' and source['page'] is None for source in question['sources'])
        if question['component'] == 'comprehension':
            assert len(question['passage']) >= 100
            assert question['passage_id'] and question['passage_type'] in ('prose', 'poem')
    assembled = exams.assemble_bank(MockRequest(mode='paper1'), random.Random(9))
    answers = {q['id']: q['options'][q['answer']] for q in bank}
    assert all(q['options'][q['answer']] == answers[q['id']] for q in assembled)
    assert bank == original, 'Option shuffling must not mutate the shared starter bank'


@pytest.mark.parametrize('owner', ['local', 'student-a'])
@pytest.mark.parametrize('mode', ['paper1', 'paper2_sst', 'paper2_science'])
def test_full_mock_deadline_and_hindi_preserve_original_scoring(database, monkeypatch, owner, mode):
    monkeypatch.setattr(exams.time, 'time', lambda: 1000.0)
    request = MockRequest(mode=mode)
    questions = exams.assemble_bank(request, random.Random(16))
    aid = exams.create_attempt(request, questions, owner=owner)
    active = exams.attempt(aid, owner=owner, now=1000)
    assert active['deadline'] - active['started'] == 9000
    for public, question in zip(active['questions'], questions):
        if question['subject'] == 'hindi' or (question['subject'], question['component']) == ('english', 'comprehension'):
            assert 'hindi' not in public
            continue
        original, hindi = starter_translations()[question['id']]
        assert public['hindi']['options'][question['answer']] == hindi['options'][original['answer']]
        assert set(public['hindi']) == {'stem', 'options'}
        assert public['options'] == question['options'] and 'answer' not in public
    first = questions[0]
    exams.attempt(aid, [AnswerUpdate(question_id=first['id'], selected=first['answer'])], owner=owner, now=9999)
    late = questions[1]
    result = exams.attempt(aid, [AnswerUpdate(question_id=late['id'], selected=late['answer'])], owner=owner, now=10000)
    assert result['submitted'] and result['result']['score'] == 1 and result['result']['time_seconds'] == 9000
    assert result['questions'][0]['hindi']['explanation']


def test_all_eligible_starter_questions_have_hindi_text():
    eligible = {q['id'] for q in build_bank() if q['subject'] != 'hindi'
                and (q['subject'], q['component']) != ('english', 'comprehension')}
    assert set(starter_translations()) == eligible


def test_reviewed_hindi_preserves_choice_positions_and_hides_explanation(monkeypatch):
    question = {'id':'reviewed-fixture', 'subject':'sst', 'component':'content',
                'stem':'Which direction is opposite north?', 'options':['West','South','East','North'],
                'answer':1, 'explanation':'South is opposite north.'}
    translated = {'stem':'उत्तर दिशा के विपरीत कौन-सी दिशा है?',
                  'options':['पूर्व','उत्तर','दक्षिण','पश्चिम'],
                  'explanation':'दक्षिण दिशा उत्तर के विपरीत है।'}
    monkeypatch.setattr(question_language, 'reviewed_translations',
                        lambda: {question_language.reviewed_key(question): translated})
    active = exams.public_question(question, submitted=False)
    assert 'answer' not in active and 'explanation' not in active['hindi']
    assert active['options'] == question['options']
    assert active['hindi']['options'] == ['पश्चिम','दक्षिण','पूर्व','उत्तर']
    review = exams.public_question(question, submitted=True)
    assert review['hindi']['options'][review['answer']] == 'दक्षिण'
    assert review['hindi']['explanation'] == translated['explanation']
    edited = {**question, 'stem':'Which direction is opposite east?'}
    assert 'hindi' not in exams.public_question(edited, submitted=False)


def create_test(monkeypatch):
    monkeypatch.setattr(exams.time, 'time', lambda: 1_000.0)
    request = MockRequest(subject='cdp', count=10)
    questions = exams.assemble_bank(request, random.Random(1))
    return exams.create_attempt(request, questions), questions


def test_server_hides_answers_grades_and_locks_submission(database, monkeypatch):
    aid, questions = create_test(monkeypatch)
    active = exams.attempt(aid, now=1_001)
    assert active['deadline'] == 1_600
    assert active['result'] is None
    assert all(not {'answer', 'explanation', 'sources', 'evidence_quote'} & q.keys() for q in active['questions'])
    updates = [
        AnswerUpdate(question_id=questions[0]['id'], selected=questions[0]['answer'], flagged=True),
        AnswerUpdate(question_id=questions[1]['id'], selected=(questions[1]['answer'] + 1) % 4),
    ]
    saved = exams.attempt(aid, updates, now=1_020)
    assert saved['questions'][0]['selected'] == questions[0]['answer']
    assert saved['questions'][0]['flagged'] is True
    submitted = exams.attempt(aid, submit=True, now=1_060)
    assert submitted['result'] == {
        'score': 1, 'total': 10, 'correct': 1, 'wrong': 1, 'unanswered': 8,
        'percentage': 10.0, 'accuracy': 50.0, 'time_seconds': 60,
        'sections': {'cdp': {'total': 10, 'correct': 1, 'wrong': 1, 'unanswered': 8}},
    }
    assert submitted['questions'][0]['outcome'] == 'correct'
    assert submitted['questions'][1]['outcome'] == 'wrong'
    assert submitted['questions'][2]['outcome'] == 'unanswered'
    assert all('answer' in q and 'sources' in q for q in submitted['questions'])
    changed = exams.attempt(aid, [AnswerUpdate(question_id=questions[1]['id'], selected=questions[1]['answer'])], submit=True, now=1_500)
    assert changed['result'] == submitted['result']
    assert changed['questions'] == submitted['questions']


def test_deadline_discards_late_answers_and_auto_submits(database, monkeypatch):
    aid, questions = create_test(monkeypatch)
    exams.attempt(aid, [AnswerUpdate(question_id=questions[0]['id'], selected=questions[0]['answer'])], now=1_599)
    expired = exams.attempt(aid, [AnswerUpdate(question_id=questions[1]['id'], selected=questions[1]['answer'])], now=1_600)
    assert expired['submitted']
    assert expired['result']['score'] == 1
    assert expired['result']['time_seconds'] == 600
    assert expired['questions'][1]['selected'] is None
    with connection() as db:
        assert db.execute('SELECT submitted FROM attempts WHERE id=?', (aid,)).fetchone()[0] == 1_600


def test_rag_quotes_and_source_metadata_are_only_exposed_after_submission(database, monkeypatch):
    monkeypatch.setattr(exams.time, 'time', lambda: 1_000.0)
    request = MockRequest(engine='rag')
    questions = deepcopy(exams.assemble_bank(request))
    for q in questions:
        q.update(evidence_quote='private answer-supporting quotation', source_chunk_id='private-source-chunk', sources=[{'title': 'private source title', 'page': 987, 'quote': 'private answer-supporting quotation'}], future_private_metadata='private internal field')
    aid = exams.create_attempt(request, questions)
    active = exams.attempt(aid, now=1_001)
    for item in active['questions']:
        assert not {'answer', 'explanation', 'sources', 'source_chunk_id', 'evidence_quote', 'future_private_metadata'} & item.keys()
    reviewed = exams.attempt(aid, submit=True, now=1_010)
    assert reviewed['questions'][0]['sources'][0]['page'] == 987
    assert reviewed['questions'][0]['evidence_quote'] == 'private answer-supporting quotation'


def test_unknown_question_rolls_back_the_entire_save(database, monkeypatch):
    aid, questions = create_test(monkeypatch)
    with pytest.raises(ValueError, match='does not belong'):
        exams.attempt(aid, [AnswerUpdate(question_id=questions[0]['id'], selected=0), AnswerUpdate(question_id='another-attempt', selected=0)], now=1_005)
    assert all(q['selected'] is None for q in exams.attempt(aid, now=1_010)['questions'])
    with pytest.raises(KeyError):
        exams.attempt('missing-test')


def test_incomplete_bank_never_creates_attempt(database):
    request = MockRequest()
    questions = exams.assemble_bank(request)
    with pytest.raises(ValueError, match='Incomplete or duplicate'):
        exams.create_attempt(request, questions[:-1])
    with pytest.raises(ValueError, match='Incomplete or duplicate'):
        exams.create_attempt(request, [questions[0]] * 10)
    with connection() as db:
        assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0] == 0


def test_history_materialises_expired_attempts(database, monkeypatch):
    aid, _ = create_test(monkeypatch)
    monkeypatch.setattr(exams.time, 'time', lambda: 2_000)
    history = exams.history()
    assert history['attempts'][0]['id'] == aid
    assert history['attempts'][0]['submitted'] == 1_600
    assert history['stats'] == {'completed': 1, 'best': 0.0, 'accuracy': 0, 'minutes': 10, 'answered': 0}
