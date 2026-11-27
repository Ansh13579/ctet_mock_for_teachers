import json
from fastapi.testclient import TestClient
from app import main, auth, question_dataset as ds
from app.storage import connection
from app.dataset_models import PaperMetadata
from test_paper_pipeline import metadata, pages, add_candidate, approve

HEADERS={'x-ctet-client':'abhyas'}


def test_dataset_upload_review_search_and_source_download(database,monkeypatch):
    monkeypatch.setattr(main,'discover_sources',lambda:[])
    monkeypatch.setattr(main,'build_index',lambda **kwargs:None)
    monkeypatch.setattr(ds,'extract_pages',lambda *args:((p['page'],p['lines'],p['method']) for p in pages([
        '1. Which expression has the given value?','(A) One','(B) Two','(C) Three','(D) Four','Answer: B'])))
    monkeypatch.setattr(main.INGEST_POOL,'submit',lambda fn,*args:fn(*args))
    with TestClient(main.app) as client:
        params={'metadata':metadata().model_dump_json(),'filename':'paper.pdf'}
        uploaded=client.post('/api/dataset/upload',params=params,content=b'%PDF-1.7 test',headers=HEADERS)
        assert uploaded.status_code==200
        did=uploaded.json()['document_id']
        assert client.get('/api/dataset/documents/'+did).json()['status']=='complete'
        assert client.get('/api/dataset/documents/'+did+'/pages/1').json()['text'].startswith('1.')
        queue=client.get('/api/dataset/review').json()['questions']
        assert len(queue)==1 and queue[0]['correct_answer']=='B'
        assert client.get('/api/dataset/documents/'+did+'/file').content==b'%PDF-1.7 test'
        assert client.post('/api/dataset/questions/'+queue[0]['question_id']+'/review',json=approve(queue[0]).model_dump(),headers=HEADERS).json()['status']=='approved'
        found=client.post('/api/dataset/search',json={'query':'expression','method':'lexical'},headers=HEADERS).json()
        assert len(found['results'])==1 and 'correct_answer' not in found['results'][0]
        assert client.get('/api/adaptive').json()['trained_observations']==0
        response=client.post('/api/tests',headers=HEADERS,json={'mode':'paper1','engine':'extracted'})
        assert response.status_code==422 and 'Insufficient reviewed' in response.json()['detail']
        assert client.get('/api/adaptive').json()['trained_observations']==0


def test_dataset_admin_writes_rejected_on_aws(database,monkeypatch):
    monkeypatch.setenv('CTET_DEPLOYMENT','aws')
    main.app.dependency_overrides[auth.current_user]=lambda:{'id':'student-a'}
    try:
        with TestClient(main.app) as client:
            assert client.get('/api/dataset/review').status_code==403
            assert client.get('/api/dataset/documents/missing/pages/1').status_code==403
            assert client.post('/api/dataset/upload',params={'metadata':'{}','filename':'x.pdf'},content=b'anything',headers=HEADERS).status_code==403
    finally:
        main.app.dependency_overrides.clear()


def test_question_export_excludes_pending_and_student_data(database,monkeypatch,tmp_path):
    import sqlite3
    from scripts.prepare_aws import export_index
    add_candidate(database,monkeypatch)
    q=ds.review_queue()[0]
    ready=ds.review(q['question_id'],approve(q))
    add_candidate(database,monkeypatch,content=b'%PDF-another-document')
    with connection() as db:
        db.execute("INSERT INTO sources(id,title,path,subjects,kind,status) VALUES('book','Study','secret/path','[]','official_reference','indexed')")
        db.execute("INSERT INTO chunks VALUES('book:1','book',1,'Teaching text','[]')")
        db.execute("INSERT INTO attempts(id,title,mode,engine,started,deadline,questions) VALUES('private-user-id','Private','subject','bank',1,2,'[]')")
    destination=tmp_path/'export/index.sqlite3'
    info=export_index(database,destination)
    assert info['reviewed_questions']==1
    with sqlite3.connect(destination) as db:
        assert db.execute('SELECT COUNT(*) FROM extracted_questions').fetchone()[0]==1
        path=db.execute('SELECT path FROM paper_documents').fetchone()[0]
        assert path.startswith('dataset/')
        assert db.execute('SELECT COUNT(*) FROM paper_pages').fetchone()[0]==0
    assert b'private-user-id' not in destination.read_bytes()
    assert str(database.parent).encode() not in destination.read_bytes()
    assert len(list((destination.parent/'dataset').glob('*.pdf')))==1


def test_authored_and_licensed_practice_export_without_fake_pdf_sources(database,tmp_path):
    import sqlite3
    from scripts.import_original_practice import records
    from scripts.prepare_aws import export_index

    questions = {}
    for question in records():
        questions.setdefault(question['provenance'],question)
    assert set(questions) == {'original_practice','licensed_practice'}
    with connection() as db:
        for question in questions.values():
            assert question['official'] is False and question['answer_reference'] and question['explanation']
            ds._write_question(db,question)
        db.execute("INSERT INTO sources(id,title,path,subjects,kind,status) VALUES('study','Study','','[]','official_reference','indexed')")
        db.execute("INSERT INTO chunks VALUES('study:1','study',1,'Learning material','[]')")
    destination = tmp_path/'export/index.sqlite3'
    assert export_index(database,destination)['reviewed_questions'] == 2
    with sqlite3.connect(destination) as db:
        assert db.execute('SELECT count(*) FROM paper_documents').fetchone()[0] == 0
        payloads = [json.loads(row[0]) for row in db.execute('SELECT payload FROM extracted_questions')]
    assert {q['provenance'] for q in payloads} == set(questions)
    assert next(q for q in payloads if q['provenance'] == 'licensed_practice')['license'] == 'MIT'
    assert (destination.parent/'dataset/GSM8K-LICENSE.txt').read_text().startswith('MIT License')


def test_approval_enqueues_incremental_embeddings_without_paid_calls(database,monkeypatch):
    from app import embeddings
    monkeypatch.setattr(main,'discover_sources',lambda:[])
    monkeypatch.setattr(main,'build_index',lambda **kwargs:None)
    monkeypatch.setattr(main.INGEST_POOL,'submit',lambda fn,*args:fn(*args))
    monkeypatch.setenv('CTET_AUTO_EMBED','true')
    monkeypatch.setattr(embeddings,'encode',lambda texts:[[1.]+[0.]*383 for _ in texts])
    add_candidate(database,monkeypatch)
    q=ds.review_queue()[0]
    with TestClient(main.app) as client:
        approved=client.post('/api/dataset/questions/'+q['question_id']+'/review',headers=HEADERS,json=approve(q).model_dump())
        assert approved.status_code==200
        assert client.get('/api/dataset').json()['vectors']==1
