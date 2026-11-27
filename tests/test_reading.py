from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest

from app import reading, ncert_catalogue as catalogue, auth, main, learning, embeddings, adaptive
from app.storage import connection
from test_learning import make_attempt
from scripts import collect_ncert_chapters as collector

HEADERS = {'x-ctet-client':'abhyas'}


def chapter(cid='chapter-7', grade=7, subject='sst', title='Constitution and Government', topic='Federalism', language='English'):
    return {'id':cid, 'class_level':grade, 'subject':subject, 'book_name':'Science fixture', 'book_code':'fixture'+str(grade),
            'chapter_number':1,'chapter_title':title,'topics':[topic],'description':'The Constitution divides powers between central and state governments under federalism.',
            'language':language,'edition':'Synthetic test edition', 'source_url':'https://ncert.nic.in/textbook.php?fixture=0-1',
            'chapter_pdf_url':'https://ncert.nic.in/textbook/pdf/'+cid+'.pdf','verification_status':'verified',
            'verified_at':datetime.now(timezone.utc).isoformat(),'sha256':'a'*64,
            'verification_evidence':{'chapter_title_checked':True,'contents_title_checked':True,'book_identity_checked':True,'publisher_renderer_checked':True}}


def question(**changes):
    return dict(stem='How does the Constitution divide powers between central and state governments?',options=['Federalism','Monarchy','Absolute rule','Dictatorship'],
                answer=0,subject='sst',topic='Federalism',component='content',level='both') | changes


@pytest.fixture
def indexed(database):
    records=[chapter(),chapter('chapter-11',11),chapter('hindi-7',7,language='Hindi'),
             chapter('geo-7',7,'hindi','Earth and latitude','Latitude')]
    records[-1]['description']='Latitude measures angular distance north or south of the equator.'
    reading.sync_catalogue({'chapters':records})
    with connection() as db:
        for record in records:
            text=record['description']
            db.execute('INSERT INTO ncert_sections VALUES(?,?,?,?,?)',(record['id']+'-section',record['id'],2,text,reading._hash(text)))
    return records


def seed_sections(records):
    with connection() as db:
        for record in records:
            text=record['description']
            db.execute('INSERT INTO ncert_sections VALUES(?,?,?,?,?)',(record['id']+'-section',record['id'],2,text,reading._hash(text)))


def test_metadata_without_readable_content_is_not_a_match(database):
    reading.sync_catalogue({'chapters':[chapter()]})
    assert reading.rank_chapters(question())==[]


def test_other_subjects_are_outside_reading_scope(database):
    for subject in ('science','math','english','evs'):
        assert reading.rank_chapters(question(subject=subject))==[]


def test_subject_topic_class_and_language_ranking(indexed):
    matches=reading.rank_chapters(question(),'paper2_sst','en')
    assert matches[0]['id']=='chapter-7' and not matches[0]['supplemental']
    assert 'geo-7' not in [m['id'] for m in matches]
    hindi=reading.rank_chapters(question(),'paper2_sst','hi')
    assert hindi[0]['id']=='hindi-7'
    for item in matches:
        assert item['read_url'].startswith('https://ncert.nic.in/textbook/pdf/')
        assert 'textbook.php' not in item['read_url']
        assert 'file' not in item and 'sha256' not in item


def test_chapter_pdf_page_and_section_embedding_cache(indexed, monkeypatch):
    sid='source-section'
    text='Federalism under the Constitution divides powers between central and state governments.'
    with connection() as db:
        db.execute('INSERT INTO ncert_sections VALUES(?,?,?,?,?)',(sid,'chapter-7',4,text,reading._hash(text)))
    calls=[]
    def encode(texts):
        calls.append(texts)
        return [[1.]+[0.]*383 for _ in texts]
    monkeypatch.setattr(embeddings,'encode',encode)
    assert reading.index_embeddings()['embedded']==9
    assert reading.index_embeddings()['embedded']==0
    first=reading.rank_chapters(question(),'paper2_sst')
    assert first and first[0]['match_method']=='hybrid'
    count=len(calls)
    assert reading.rank_chapters(question(),'paper2_sst')==first
    assert len(calls)==count


def test_precise_concept_excludes_broad_keyword_only_chapters(database):
    specific=chapter()
    broad=chapter('broad-6',6,title='Government in Society',topic='Government')
    broad['description']='Central and state governments administer society and implement public policies.'
    reading.sync_catalogue({'chapters':[specific,broad]})
    seed_sections([specific,broad])
    assert [r['id'] for r in reading.rank_chapters(question())]==['chapter-7']


def test_difficulty_prefers_an_appropriate_stage_within_the_exam_band(database):
    records=[chapter('intro-6',6),chapter('upper-8',8),chapter('advanced-12',12)]
    reading.sync_catalogue({'chapters':records})
    seed_sections(records)
    easy=reading.rank_chapters(question(difficulty='easy'),'paper2_sst')
    hard=reading.rank_chapters(question(difficulty='hard'),'paper2_sst')
    assert easy[0]['id']=='intro-6'
    assert hard[0]['id']=='upper-8'
    assert not easy[0]['supplemental'] and not hard[0]['supplemental']


def test_irrelevant_comprehension_and_pedagogy_not_forced_to_textbooks(indexed):
    assert reading.rank_chapters(question(topic='Volcano',stem='Why does magma erupt from a volcano?',options=['Magma pressure','Ocean tides','Sunlight','Plant food']))==[]
    assert reading.rank_chapters(question(subject='cdp',component='pedagogy'))==[]
    assert reading.rank_chapters(question(component='comprehension'))==[]


@pytest.mark.parametrize('url', ['https://example.com/file.pdf','https://ncert.nic.in/textbook.php?fixture',
    'http://ncert.nic.in/textbook/pdf/test.pdf','https://ncert.nic.in.evil.example/test.pdf',
    'https://user:password@ncert.nic.in/test.pdf','https://ncert.nic.in/../test.pdf'])
def test_generic_and_nonofficial_links_excluded(database,url):
    record=chapter()
    record['chapter_pdf_url']=url
    assert reading.sync_catalogue({'chapters':[record]})['chapters']==0


def test_http_success_without_content_evidence_is_not_verification(database):
    record=chapter()
    record['verification_evidence']={}
    assert not catalogue.validate_record(record)
    assert reading.sync_catalogue({'chapters':[record]})['chapters']==0
    record=chapter()
    record['verification_status']='unverified'
    assert reading.sync_catalogue({'chapters':[record]})['chapters']==0


def test_stale_source_uses_verified_local_copy_and_integrity_guard(database,tmp_path,monkeypatch):
    root=tmp_path/'ncert'
    root.mkdir()
    path=root/'chapter.pdf'
    content=b'%PDF-1.7 synthetic chapter'
    path.write_bytes(content)
    monkeypatch.setattr(reading,'CHAPTER_ROOT',root)
    record=chapter()
    record.update(file=str(path),sha256=hashlib.sha256(content).hexdigest(),verified_at=(datetime.now(timezone.utc)-timedelta(days=40)).isoformat())
    reading.sync_catalogue({'chapters':[record]})
    seed_sections([record])
    match=reading.rank_chapters(question())[0]
    assert match['read_url']=='/api/reading/chapters/chapter-7/open#page=2'
    assert match['view_url']=='/api/reading/chapters/chapter-7/file#page=2'
    assert reading.source_file('chapter-7')==path
    client=TestClient(main.app)
    assert client.get(match['read_url']).content==content
    path.write_bytes(b'changed')
    assert client.get(match['view_url']).status_code==409


def test_authoritative_fallback_is_relevant_and_not_labelled_a_chapter(database,tmp_path,monkeypatch):
    source=tmp_path/'resources/notes.pdf'
    source.parent.mkdir()
    source.write_bytes(b'%PDF-1.7 verified-authority')
    manifest=[{'id':'N502_1','path':'notes.pdf','sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
               'url':'https://www.nios.ac.in/media/documents/dled/Block1_502.pdf','kind':'reference',
               'status':'downloaded_and_validated','title':'Learning and Teaching','publisher':'NIOS'}]
    monkeypatch.setattr(reading,'load_manifest',lambda:manifest)
    monkeypatch.setattr(reading.config,'ROOT',tmp_path)
    with connection() as db:
        db.execute("INSERT INTO sources(id,title,path,subjects,kind,status) VALUES('N502_1','Learning','notes.pdf','[\"cdp\"]','official_reference','indexed')")
        text='Scaffolding offers temporary support for learners within the zone of proximal development.'
        db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)',('n:1','N502_1',8,text,'["cdp"]'))
        db.execute('INSERT INTO chunks_fts VALUES(?,?)',('n:1',text))
    q=question(subject='cdp',component='learning',topic='Scaffolding',stem='What is scaffolding?',options=['Temporary support','Punishment','Exclusion','None'])
    found=reading._alternatives(q)
    assert found[0]['read_url']=='/api/reading/resources/N502_1/file#page=8'
    assert found[0]['resource_type']=='authoritative_reference'
    assert reading.alternative_file('N502_1')==source


def test_owned_submitted_wrong_only_and_no_rl(indexed,monkeypatch):
    aid=make_attempt(owner='alice')
    main.app.dependency_overrides[auth.current_user]=lambda:{'id':'alice'}
    monkeypatch.setattr(adaptive,'complete',lambda *a,**kw:pytest.fail('Reading changed RL'))
    monkeypatch.setattr(learning,'_generate',lambda *a,**kw:pytest.fail('Default reading used paid AI'))
    try:
        client=TestClient(main.app)
        payload={'attempt_id':aid,'question_id':'q-0','language':'hi'}
        response=client.post('/api/reading/recommend',json=payload,headers=HEADERS)
        assert response.status_code==200 and response.json()['status']=='unmatched'
        assert client.post('/api/reading/recommend',json={**payload,'answer':2},headers=HEADERS).status_code==422
        assert client.post('/api/reading/recommend',json=payload).status_code==403
        main.app.dependency_overrides[auth.current_user]=lambda:{'id':'bob'}
        assert client.post('/api/reading/recommend',json=payload,headers=HEADERS).status_code==404
        main.app.dependency_overrides[auth.current_user]=lambda:{'id':'local'}
        aid2=make_attempt(submitted=False)
        assert client.post('/api/reading/recommend',json={**payload,'attempt_id':aid2},headers=HEADERS).status_code==409
        aid3=make_attempt(correct=True)
        assert client.post('/api/reading/recommend',json={**payload,'attempt_id':aid3},headers=HEADERS).status_code==422
    finally:
        main.app.dependency_overrides.clear()


def test_llm_cannot_supply_urls_or_nonindexed_identifiers(indexed):
    candidates=reading.rank_chapters(question())
    assert reading.validate_ai_selection({'chapter_ids':[candidates[0]['id']]},candidates)[0]['id']==candidates[0]['id']
    for value in ({'chapter_ids':['invented']},{'chapter_ids':[candidates[0]['id']],'url':'https://evil.example'},
                  {'chapter_ids':[]},{'chapter_ids':[candidates[0]['id']]*2}):
        with pytest.raises(ValueError,match='unknown chapter'):
            reading.validate_ai_selection(value,candidates)


def test_invalid_llm_choice_keeps_verified_retrieval_results(indexed,monkeypatch):
    q=question()
    q['answer_basis']='starter_authored'
    monkeypatch.setattr(reading,'_attempt_context',lambda *a:(q,'paper2_sst'))
    monkeypatch.setattr(learning,'_generate',lambda *a,**kw:'{"chapter_ids":["invented"],"url":"https://evil.example/file.pdf"}')
    response=reading.recommend('local',reading.ReadingRequest(attempt_id='attempt',question_id='q1',use_ai=True))
    assert response['status']=='matched' and response['chapters'][0]['id']=='chapter-7'
    assert response['warnings'] and all('evil.example' not in r['read_url'] for r in response['chapters'])


def test_hindi_title_is_checked_against_both_documents():
    assert collector.chapter_title('गोल\nमेजर ध्यानचंद\n',2,'2. गोल (संस्मरण) मेजर ध्यानचंद 13')=='गोल'


def test_parser_ignores_commented_book_entries():
    html='''
    if((document.test.tclass.value==7) && (document.test.tsubject.options[sind].text=="Science")) {
    // document.test.tbook.options[1].text="Old Book";
    document.test.tbook.options[1].text="Current Book";
    document.test.tbook.options[1].value="textbook.php?current=0-12";
    }
    '''
    result=collector.discover(html)
    assert result[0]['class_level']==7 and result[0]['book_name']=='Current Book'


def test_publisher_renderer_and_contents_title_validation():
    html='if(ss==1){omyFrame.src="../textbook/pdf/" + name + "01.pdf";}'
    book={'code':'fixture','chapters':2,'source_url':'https://ncert.nic.in/textbook.php'}
    assert collector.renderer_url(html,book,1)=='https://ncert.nic.in/textbook/pdf/fixture01.pdf'
    with pytest.raises(ValueError):
        collector.renderer_url('',book,1)
    assert collector.chapter_title('Life Processes\nChapter 5\nPlants grow.\n',5,'Chapter 5 Life Processes 79')=='Life Processes'
    assert collector.chapter_title('Relations and Functions\n1\n',1,'1. Relations and Functions 1')=='Relations and Functions'
    with pytest.raises(ValueError,match='not confirmed'):
        collector.chapter_title('Unrelated download portal listing PDFs',1,'1. Plant Nutrition 1')


def test_download_rejects_html_and_incomplete_range():
    class Session:
        def get(self,url,headers=None):
            request=httpx.Request('GET',url)
            return httpx.Response(200,content=b'<html>PDF links</html>',request=request)
    with pytest.raises(ValueError,match='truncated'):
        collector.pdf_bytes(Session(),'https://ncert.nic.in/textbook/pdf/test.pdf')
    class RangeSession:
        def get(self,url,headers=None):
            return httpx.Response(206,headers={'content-range':'bytes 100-103/104'},content=b'test',request=httpx.Request('GET',url))
    with pytest.raises(ValueError,match='incomplete'):
        collector.pdf_bytes(RangeSession(),'https://ncert.nic.in/textbook/pdf/test.pdf')


def test_official_redirect_guard():
    class Session:
        def get(self,url,headers=None):
            return httpx.Response(302,headers={'location':'https://evil.example/file.pdf'},request=httpx.Request('GET',url))
    with pytest.raises(ValueError,match='left the official'):
        collector.request(Session(),'https://ncert.nic.in/textbook/pdf/test.pdf')
