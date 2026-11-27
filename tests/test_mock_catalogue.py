from collections import Counter
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import adaptive, exams, main, mock_catalogue
from app.blueprint import plan
from app.mock_catalogue import CatalogueRequest, CatalogueStart
from app.mock_selection import TARGET_TESTS, select_test, overlap_metrics, verified
from app.models import AnswerUpdate
from app.question_duplicates import cluster_questions, comparison_text, content_id
from app.repository import get_store


def fixture_pool(request, tests, difficulty='medium'):
    rows = []
    for sequence in range(tests):
        for index, section in enumerate(plan(request)):
            passage_id = f'passage-{sequence}-{index}' if section.passage_type else ''
            for i in range(section.count):
                key = f'{sequence}-{index}-{i}'
                q = {'question_id':key,'question':f'Fixture question {key}',
                     'document_id':'fixture','question_number':i+1,'source':'fixture.pdf','pages':[2],
                     'options':{label:f'Choice {label} {key}' for label in 'ABCD'}, 'correct_answer':'B',
                     'explanation':'Fixture explanation used to exercise the result and review workflow.',
                     'reviewed':True,'status':'approved','source_verified':True,'answer_verified':True,
                     'answer_evidence':{'kind':'separate_key','page':1},'exam_type':request.exam_type,
                     'subject':section.subject,'component':section.component,'level':section.level,
                     'topic':f'Topic {i % 3}','difficulty':difficulty,'passage_id':passage_id,
                     'passage':f'Fixture text for {passage_id}' if passage_id else '',
                     'passage_type':section.passage_type}
                q['content_id'] = q['duplicate_cluster_id'] = content_id(q)
                rows.append(q)
    return rows, {q['content_id']:q['duplicate_cluster_id'] for q in rows}, [], set()


@pytest.mark.parametrize('mode,subject,size', [
    ('subject','hindi',30), ('subject','cdp',30), ('subject','sst',30),
    ('paper1','cdp',150), ('paper2_sst','cdp',150), ('paper2_science','cdp',150),
])
@pytest.mark.parametrize('exam_type', ['CTET','UPTET'])
def test_ten_complete_nonrepeating_mocks_with_verified_capacity(mode,subject,size,exam_type):
    request = CatalogueRequest(mode=mode,subject=subject,exam_type=exam_type)
    pool, clusters, _, _ = fixture_pool(request,TARGET_TESTS + 1)
    if exam_type == 'UPTET' and mode == 'subject' and subject == 'hindi':
        # Some verified UPTET Hindi questions are grammar and vocabulary items.
        for q in pool:
            if q['component'] == 'pedagogy':
                q['component'] = 'content'
    _, sets, shortage, coverage = mock_catalogue.plan_inventory(request,pool,clusters)
    assert shortage is None and tuple(sets) == tuple(range(1, 11))
    assert coverage['projected']['distinct_questions'] == 10 * size
    assert coverage['projected']['max_pairwise_overlap_pct'] == 0
    assert coverage['issued']['question_slots'] == 0
    counts = Counter()
    for section in plan(request):
        counts[section.subject,section.component] += section.count
    for proposal in sets.values():
        questions = proposal['questions']
        assert len(questions) == len({q['duplicate_cluster_id'] for q in questions}) == size
        if mode != 'subject' or exam_type == 'CTET':
            assert Counter((q['subject'],q['component']) for q in questions) == counts
        if mode != 'subject':
            core = {'paper1':{'math':30,'evs':30}, 'paper2_sst':{'sst':60},
                    'paper2_science':{'math':30,'science':30}}[mode]
            assert Counter(q['subject'] for q in questions) == {'cdp':30,'hindi':30,'english':30,**core}
        assert all(verified(q) for q in questions)


def test_shortfall_excludes_duplicates_and_repetition_between_mocks():
    request = CatalogueRequest(mode='subject',subject='cdp')
    pool, clusters, _, _ = fixture_pool(request,2)
    pool = [q for q in pool if q['question_id'] != '1-0-0']
    pool.append({**pool[0], 'question_id':'duplicate-from-another-document', 'document_id':'different'})
    _, sets, shortage, coverage = mock_catalogue.plan_inventory(request,pool,clusters)
    assert len(sets) == 1 and shortage
    assert coverage['projected'] == {'question_slots':30,'distinct_questions':30,'repeated_slots':0,
                                      'max_pairwise_overlap':0,'max_pairwise_overlap_pct':0.0}
    assert sets[1]['repeated'] == 0
    assert overlap_metrics([{1,2},{2,3},{2,4}])['distinct_questions'] == 4


@pytest.mark.parametrize('mode', ['paper1','paper2_sst'])
def test_reviewed_hindi_can_use_the_official_booklet_nine_six_passage_split(mode):
    request = CatalogueRequest(mode=mode)
    pool, _, _, _ = fixture_pool(request,1)
    prose = [q for q in pool if q['subject']=='hindi' and q['passage_type']=='prose']
    poem = [q for q in pool if q['subject']=='hindi' and q['passage_type']=='poem']
    pool.remove(prose[-1])
    extra = {**poem[-1], 'question_id':'extra-poem', 'question':'Extra poem question'}
    extra['content_id'] = extra['duplicate_cluster_id'] = content_id(extra)
    chosen = select_test(request,[*pool,extra])
    assert Counter(q['passage_type'] for q in chosen if q['subject']=='hindi') == {'prose':9,'poem':6,'':15}


def test_devanagari_duplicate_normalization_review_and_conflicting_answers():
    q = {'question_id':'a','subject':'hindi','question':'बच्चों के सीखने में भाषा का उपयोग कैसे किया जाता है?',
         'options':dict(zip('ABCD',['बातचीत','पुस्तक','लेखन','चित्र'])),'correct_answer':'A'}
    shifted = {**q,'question_id':'b','question':'बच्चों  के सीखने में भाषा का उपयोग कैसे किया जाता है ।',
               'options':dict(zip('ABCD',['चित्र','बातचीत','लेखन','पुस्तक'])),'correct_answer':'B'}
    typo = {**q,'question_id':'c','question':q['question'].replace('उपयोग','उपयाग')}
    assert content_id(q) == content_id(shifted)
    assert comparison_text('कि १२') == 'कि 12'
    clusters, _, conflicts = cluster_questions([q,shifted,typo])
    assert len(set(clusters.values())) == 1 and not conflicts
    variant = {**q,'question_id':'d','question':q['question'].replace('कैसे','क्यों'),
               'options':{**q['options'],'C':'पढ़ना'}}
    pair = tuple(sorted((content_id(q), content_id(variant))))
    clusters, review, _ = cluster_questions([q,variant])
    assert len(set(clusters.values())) == 2 and review
    clusters, review, _ = cluster_questions([q,variant], {pair:'duplicate'})
    assert len(set(clusters.values())) == 1 and not review
    _, _, conflicts = cluster_questions([q,{**shifted,'correct_answer':'A'}])
    assert conflicts == {content_id(q)}


def test_semantic_detection_can_find_pairs_without_shared_words():
    request = CatalogueRequest(subject='cdp')
    pool, _, _, _ = fixture_pool(request, 2)
    a, b = [q for q in pool if q['component'] == 'development'][:2]
    a['question'] = 'How might children benefit from linguistic scaffolding?'
    b['question'] = 'Can temporary language support promote independent learners?'
    vectors = {a['question_id']:(1.,0.), b['question_id']:(.999,.001)}
    clusters, pairs, conflicts = cluster_questions([a,b], vectors=vectors)
    assert not conflicts and len(set(clusters.values())) == 2
    assert len(pairs) == 1 and pairs[0]['semantic'] > .99
    a.update(content_id=content_id(a), duplicate_cluster_id=content_id(a), possible_duplicates={content_id(b)})
    b.update(content_id=content_id(b), duplicate_cluster_id=content_id(b), possible_duplicates={content_id(a)})
    _, proposals, shortage, metrics = mock_catalogue.plan_inventory(request,pool,clusters)
    assert len(proposals) == 1 and shortage and metrics['projected']['repeated_slots'] == 0
    _, _, conflicts = cluster_questions([a, {**b,'question_id':a['question_id']}])
    assert conflicts == {content_id(a), content_id(b)}


def test_full_catalogue_prefers_unseen_subject_content_across_difficulties():
    request = CatalogueRequest(mode='paper1',exam_type='UPTET')
    medium, _, _, _ = fixture_pool(request,1)
    easy, _, _, _ = fixture_pool(request,2,difficulty='easy')
    easy = [q for q in easy if q['question_id'].startswith('1-')]
    pool = medium + easy
    seen = [q['content_id'] for q in medium if q['subject'] == 'cdp']
    rows = [{'catalogue':{'scope':'UPTET/subject/cdp/10','number':1}, 'started':0, 'exposure':seen}]
    _, proposals, _, _ = mock_catalogue.plan_inventory(request,pool,{},rows=rows,decision={'difficulty':'medium'})
    assert proposals[1]['difficulty'] == 'easy'
    assert proposals[1]['actual']['previously_seen'] == 0


def test_previous_catalogue_numbers_still_open_from_history(database, monkeypatch):
    request = CatalogueStart(subject='cdp',number=11)
    pool = fixture_pool(request,11)
    monkeypatch.setattr(mock_catalogue,'read_pool',lambda:pool)
    with pytest.raises(ValueError,match='1 to 10'):
        mock_catalogue.start(request,'student')
    aid = mock_catalogue._identifier('student',request,11)
    questions = mock_catalogue.test_questions(pool[0][:request.count])
    exams.create_attempt(request,questions,owner='student',attempt_id=aid,
                         catalogue={'number':11,'scope':mock_catalogue.scope(request),'difficulty':None,
                                    'overlap':0,'repeated':0,'previously_seen':0,'fallback':False})
    assert mock_catalogue.start(request,'student') == aid
    assert all(item['number'] <= 10 for item in mock_catalogue.catalogue(request,'student')['items'])
    assert exams.history('student')['attempts'][0]['id'] == aid


def test_subject_attempt_persistence_exposure_and_answer_hiding(database, monkeypatch):
    request = CatalogueRequest(subject='cdp',difficulty='medium')
    fixture = fixture_pool(request,3)
    monkeypatch.setattr(mock_catalogue,'read_pool',lambda:fixture)
    monkeypatch.setattr(adaptive,'select_difficulty',lambda *args:pytest.fail('Subject invoked RL'))
    input_ = CatalogueStart(**request.model_dump(),number=2)
    aid = mock_catalogue.start(input_, 'local')
    current = exams.attempt(aid)
    assert len(current['questions']) == 30
    assert current['deadline'] - current['started'] == 1500
    assert current['catalogue']['previously_seen'] == 0
    assert all('answer' not in q and 'answer_evidence' not in q for q in current['questions'])
    assert mock_catalogue.start(input_, 'local') == aid
    result = exams.attempt(aid, [AnswerUpdate(question_id=current['questions'][0]['id'],selected=0)], submit=True)
    assert all(q['answer'] == 1 and q['source_document'] == 'fixture' for q in result['questions'])
    with TestClient(main.app) as client:
        reading = client.post('/api/reading/recommend', headers={'X-CTET-Client':'abhyas'},
                              json={'attempt_id':aid,'question_id':current['questions'][0]['id']})
    assert reading.status_code == 200 and reading.json()['answer_basis'] == 'reviewed_source'
    assert exams.history()['attempts'][0]['catalogue']['number'] == 2
    table = mock_catalogue.catalogue(request,'local')
    completed = next(i for i in table['items'] if i['number'] == 2)
    assert completed['status'] == 'completed' and completed['score'] == 0
    assert table['coverage']['issued']['distinct_questions'] == 30
    assert mock_catalogue.catalogue(request,'other')['coverage']['issued']['distinct_questions'] == 0
    counters = mock_catalogue.global_exposure(get_store(),fixture[1])
    assert len(counters) == 30 and {v['global_usage_count'] for v in counters.values()} == {1}
    assert {v['last_used_at'] for v in counters.values()} == {current['started']}
    earlier = CatalogueStart(subject='cdp', number=1)
    mock_catalogue.start(earlier, 'local')
    issued = mock_catalogue.catalogue(request,'local')['coverage']['issued']
    assert issued['question_slots'] == issued['distinct_questions'] == 60
    assert issued['max_pairwise_overlap_pct'] == 0


def test_starting_out_of_order_preserves_the_remaining_sets_and_next_number(database, monkeypatch):
    request = CatalogueRequest(subject='cdp')
    fixture = fixture_pool(request, 3)
    monkeypatch.setattr(mock_catalogue, 'read_pool', lambda: fixture)
    _, expected, _, _ = mock_catalogue.plan_inventory(request, *fixture[:2])
    headers = {'X-CTET-Client':'abhyas'}
    with closing(TestClient(main.app)) as client:
        initial = client.get('/api/mocks').json()
        assert (initial['attempted'], initial['unattempted'], initial['next_number']) == (0, 3, 1)
        assert initial['unavailable'] == list(range(4, 11))
        for number, next_number in [(3, 1), (1, 2), (2, None)]:
            start = client.post('/api/mocks/start', json={'number':number}, headers=headers)
            assert start.status_code == 200
            aid = start.json()['attempt_id']
            current = client.get(f'/api/attempts/{aid}').json()
            assert [q['id'] for q in current['questions']] == [q['question_id'] for q in expected[number]['questions']]
            assert client.post('/api/mocks/start', json={'number':number}, headers=headers).json()['attempt_id'] == aid
            table = client.get('/api/mocks').json()
            assert table['next_number'] == next_number
            assert next(item for item in table['items'] if item['number'] == number)['status'] == 'in_progress'
        assert (table['attempted'], table['unattempted']) == (3, 0)
        assert table['coverage']['issued']['repeated_slots'] == 0
        unavailable = client.post('/api/mocks/start', json={'number':4}, headers=headers)
        assert unavailable.status_code == 422
        assert 'unused eligible questions' in unavailable.json()['detail']
    assert mock_catalogue.catalogue(request, 'another-student')['next_number'] == 1


def test_withdrawing_an_approval_replans_unstarted_mocks_and_preserves_attempt(database, monkeypatch):
    request = CatalogueRequest(subject='cdp')
    candidates = fixture_pool(request, 2)
    pool, clusters = candidates[:2]
    monkeypatch.setattr(mock_catalogue, 'read_pool', lambda: candidates)
    _, proposed, _, _ = mock_catalogue.plan_inventory(request, pool, clusters)
    aid = mock_catalogue.start(CatalogueStart(number=1), 'student')
    refused = proposed[2]['questions'][0]
    pool.remove(refused)
    table = mock_catalogue.catalogue(request, 'student')
    assert table['next_number'] is None and 2 in table['unavailable']
    assert len(exams.attempt(aid, owner='student')['questions']) == 30
    pool.append(refused)
    assert mock_catalogue.catalogue(request, 'student')['next_number'] == 2


def test_selector_prefers_new_and_underused_without_shuffling_answers():
    request = CatalogueRequest(subject='cdp')
    pool, _, _, _ = fixture_pool(request,3)
    seen, used, untouched = (set(q['content_id'] for q in pool if q['question_id'].startswith(f'{n}-')) for n in range(3))
    chosen = select_test(request,pool,personal=Counter(seen),recent=seen,global_counts=Counter(used))
    assert {q['content_id'] for q in chosen} == untouched


def test_uptet_subject_catalogue_uses_its_own_verified_section():
    request = CatalogueRequest(subject='cdp',exam_type='UPTET')
    pool, _, _, _ = fixture_pool(request,2)
    pool = [q for q in pool if q['component'] != 'inclusion']
    ctet_only = {**pool[0],'exam_type':'CTET','question_id':'ctet-only'}
    rows = select_test(request,[*pool,ctet_only])
    assert len(rows) == 30
    assert {q['exam_type'] for q in rows} == {'UPTET'}
    assert {q['component'] for q in rows} == {'development','learning'}


@pytest.mark.parametrize('difficulty', ['medium','easy'])
@pytest.mark.parametrize('exam_type', ['CTET','UPTET'])
def test_full_numbered_adaptive_assignment_and_fallback(database, monkeypatch, difficulty, exam_type):
    request = CatalogueStart(mode='paper1',number=1,exam_type=exam_type)
    fixture = fixture_pool(request,1,difficulty)
    monkeypatch.setattr(mock_catalogue,'read_pool',lambda:fixture)
    aid = mock_catalogue.start(request, 'student')
    public = exams.attempt(aid,owner='student')
    assert public['deadline'] - public['started'] == 9000
    assert public['catalogue']['difficulty'] == difficulty
    assert public['catalogue']['fallback'] == (difficulty == 'easy')
    assert ('adaptive' in public) == (difficulty == 'medium')
    exams.attempt(aid,owner='student',submit=True)
    exams.attempt(aid,owner='student',submit=True)
    assert adaptive._policy('student','paper1',exam_type)['observations'] == (difficulty == 'medium')
    other = 'UPTET' if exam_type == 'CTET' else 'CTET'
    assert adaptive._policy('student','paper1',other)['observations'] == 0


def test_empty_catalogue_and_ineligible_requests(database):
    with TestClient(main.app) as client:
        response = client.get('/api/mocks',params={'subject':'hindi'})
        assert response.status_code == 200
        assert response.json()['items'] == [] and response.json()['shortage']
        assert response.json()['questions'] == 30 and response.json()['duration_seconds'] == 1500
        assert client.get('/api/mocks',params={'subject':'hindi','count':20}).status_code == 422
        assert client.get('/api/mocks',params={'subject':'math'}).status_code == 422
        full = client.get('/api/mocks',params={'mode':'paper1','exam_type':'UPTET'})
        assert full.status_code == 200 and full.json()['questions'] == 150 and full.json()['duration_seconds'] == 9000
        wrong_size = client.post('/api/mocks/start',json={'subject':'sst','number':1,'count':10},
                                 headers={'X-CTET-Client':'abhyas'})
        assert wrong_size.status_code == 422
        response = client.post('/api/mocks/start',json={'subject':'sst','number':1},headers={'X-CTET-Client':'abhyas'})
        assert response.status_code == 422
    request = CatalogueRequest(subject='cdp')
    pool, _, _, _ = fixture_pool(request,1)
    assert not verified({**pool[0],'correct_answer':None})
    assert not verified({**pool[0],'answer_verified':False})
    assert not verified({**pool[0],'answer_evidence':None})
