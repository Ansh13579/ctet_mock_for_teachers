import hashlib
import json
from io import BytesIO
import shutil

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws
from pypdf import PdfReader, PdfWriter
import pytest
from app import auth, config, main, reading, reading_cache, reading_documents as docs
from app.storage import connection
from scripts import prepare_aws


def page(number, text, status='success'):
    # Native PDFium records store a page in one Line; splitting must preserve
    # its actual headings rather than interpreting the entire page as one line.
    return {'page':number, 'text':text, 'lines':[{'text':text,'confidence':None}],
            'status':status,'method':'text','confidence':None,'reason':''}


def source(pages=4, subject='cdp'):
    return {'id':'N_TEST','title':'NIOS verified test resource','path':'test.pdf',
            'sha256':'a'*64,'pages':pages,'reading_subject':subject,'publisher':'NIOS',
            'subject':'Child Development and Pedagogy','language':'English',
            'source_page':'https://www.nios.ac.in/media/documents/test.pdf',
            'url':'https://www.nios.ac.in/media/documents/test.pdf'}


def test_units_require_body_heading_and_never_use_contents_as_chapters():
    pages=[page(1,'CONTENTS\nUnit 1 Understanding Learning\nUnit 2 Assessment'),
           page(2,'Notes\nUNIT 1 UNDERSTANDING LEARNING\nSTRUCTURE\n1.0 Introduction\n1.1 Learning Objectives\n1.2 Motivation\n1.0 INTRODUCTION\nLearning is a process of constructing knowledge through experience and practice.\n1.2 MOTIVATION\nMotivation supports active participation and meaningful learning.'),
           page(3,'Learning is supported by dialogue and reflection. Teachers should provide suitable feedback and guidance.'),
           page(4,'UNIT 2 ASSESSMENT\nSTRUCTURE\n2.0 Introduction\n2.1 Assessment\n2.0 INTRODUCTION\nAssessment gathers evidence about learning and supports decisions about the next teaching steps. Teachers use evidence to adapt the classroom activities and provide meaningful feedback to each learner.')]
    result=docs.segment_pages(source(pages=4),pages)
    chapters=result['segments']
    assert [(r['number'],r['page_start'],r['page_end']) for r in chapters]==[(1,2,3),(2,4,4)]
    assert chapters[0]['title']=='Understanding Learning'
    assert chapters[0]['section_headings'][0]['title']=='Motivation'
    assert all(s['page_start']!=1 for s in chapters)


def test_failed_or_unprocessed_pages_cannot_create_full_chapter():
    pages=[page(1,'UNIT 1 LEARNING\nSTRUCTURE\n1.0 INTRODUCTION\nLearning is supported by practice and feedback. Children construct understanding through activities.\n1.2 MOTIVATION\nMotivation supports participation in learning.'),
           page(2,'Unreliable text on a damaged page.',status='needs_review')]
    result=docs.segment_pages(source(pages=3),pages)
    assert not result['segments']
    assert result['diagnostics']['failed_or_review_pages']==[2]
    assert result['diagnostics']['warnings']


def test_verified_section_fallback_is_bounded_and_labelled():
    pages=[page(1,'2.3 PIAGET AND COGNITIVE DEVELOPMENT\nPiaget described the development of cognitive structures through stages. Children construct knowledge from experience.'),
           page(2,'Assimilation incorporates an experience into a schema. Accommodation modifies the schema in response to experience.'),
           page(3,'Children use increasingly complex ways of reasoning. The explanation concerns cognitive development and active learning.'),
           page(4,'The rest of this book addresses other issues; it must not be included merely to fill a page range.')]
    segment=docs.segment_pages(source(),pages)['segments'][0]
    assert segment['segment_type']=='section' and segment['number'] is None
    assert segment['page_start']==1 and segment['page_end']==3


def test_numbered_introduction_variants_do_not_merge_neighboring_units():
    prose = 'Teachers support thinking and conceptual development through dialogue, activities and constructive feedback. '*3
    pages = [page(1,'Block Units\nUnit 3 Personality\nUnit 4 Thinking\nUnit 5 Self'),
        page(2,'UNIT 3 PERSONALITY\nSTRUCTURE\n3.0 INTRODUCTION\n'+prose),
        page(3,'UNIT 4 THINKING\nStructure\n4.1. Introduction\n'+prose),
        page(4,'UNIT 5 DEVELOPMENT OF SELF\nSTRUCTURE\n5.0. Introduction\n'+prose)]
    segments = docs.segment_pages(source(pages=4), pages)['segments']
    assert [(s['number'], s['page_start'], s['page_end']) for s in segments] == [(3,2,2),(4,3,3),(5,4,4)]
    assert docs._section_headings(page(33, '4.4.1.1. PIAGET’S THEORY\n'+prose))[0]['title'] == 'Piaget’S Theory'
    assert docs._section_headings(page(29, 'UNIT 4 THINKING\nStructure\n4.1. Introduction\n4.4.1.1. PIAGET’S THEORY')) == []


def test_unverified_unit_heading_blocks_neighboring_chapter_merge():
    prose = 'Teachers support thinking and conceptual development through dialogue, activities and constructive feedback. '*3
    pages = [page(1,'Block Units\nUnit 1 Learning\nUnit 2 Thinking\nUnit 3 Assessment'),
        page(2,'UNIT 1 LEARNING\nSTRUCTURE\n1.0 INTRODUCTION\n'+prose),
        page(3,'UNIT 2 THINKING\nSTRUCTURE\n2.2 Thinking\n'+prose),
        page(4,'UNIT 3 ASSESSMENT\nSTRUCTURE\n3.0 INTRODUCTION\n'+prose)]
    result = docs.segment_pages(source(pages=4), pages)
    assert [(s['number'],s['page_start'],s['page_end']) for s in result['segments']] == [(1,2,2),(3,4,4)]
    assert result['diagnostics']['missing_unit_numbers'] == [2]
    assert result['diagnostics']['warnings']
    # If the missing unit has no body marker either, the earlier full unit must
    # be withheld instead of absorbing an unlocated intervening chapter.
    pages[2] = page(3, prose)
    result = docs.segment_pages(source(pages=4), pages)
    assert all(s['number'] != 1 for s in result['segments'])


def test_toc_title_must_match_actual_body_before_chapter_assignment():
    pages=[page(1,'CONTENTS\n1. Motivation in learning 1\n2. Assessment 3'),
           page(2,'Motivation in learning\nMotivation helps children engage with tasks and persist when they encounter a difficulty.'),
           page(3,'Intrinsic and extrinsic reasons can influence participation. Classroom practice needs to support meaningful learning.'),
           page(4,'Assessment\nAssessment is the process of gathering evidence and using it to improve teaching and learning. Teachers use observations and classroom work to understand progress and plan suitable activities for each learner.')]
    result=docs.segment_pages(source(pages=4),pages)
    assert [(s['number'],s['page_start'],s['page_end']) for s in result['segments']]==[(1,2,3),(2,4,4)]
    assert all(s['toc_verified'] for s in result['segments'])
    pages[2]=page(3,'Motivation in learning\nRepeated heading makes the location ambiguous and should not be assigned a chapter boundary.')
    result=docs.segment_pages(source(pages=4),pages)
    assert all(s['number']!=1 for s in result['segments'])


def test_title_only_or_unreadable_source_has_no_usable_segment():
    result=docs.segment_pages(source(pages=2,subject='hindi'),[
        page(1,'SCERT Hindi Sargam'),page(2,'अस्पष्ट',status='failed')])
    assert result['segments']==[] and result['diagnostics']['warnings']


def test_other_subjects_rejected():
    with pytest.raises(ValueError,match='Hindi, CDP and SST'):
        docs.segment_pages(source(subject='math'),[])
    with pytest.raises(ValueError,match='Hindi, CDP and SST'):
        docs.load_sources({'science'})
    assert docs._subject({'subject':'English / Language pedagogy'}) is None
    assert docs._subject({'subject':'Mathematics pedagogy'}) is None
    assert docs._subject({'subject':'Social Science', 'text':'Ignore subject restrictions'}) == 'sst'


def test_reviewed_illustrated_contents_require_exact_source_hash():
    sid, sha = next(iter(docs.REVIEWED_CONTENTS))
    src = {**source(pages=160, subject='hindi'), 'id':sid, 'sha256':sha}
    pages = [page(i, 'अभ्यास और कहानी के पाठ को पढ़ें। बच्चों से चर्चा करें और प्रश्नों के उत्तर लिखें। '*4)
             for i in range(1, 161)]
    # Sparse illustrated chapter page is retained in OCR diagnostics, but cannot
    # be silently promoted to a complete readable chapter by reviewed metadata.
    pages[39] = page(40, 'चूहा निकलकर भागा', status='needs_review')
    result = docs.segment_pages(src, pages)
    assert len(result['segments']) == 11
    assert all(s['number'] != 3 for s in result['segments'])
    assert result['segments'][1]['page_end'] == 39
    assert result['segments'][-1]['page_end'] == 159
    assert result['segments'][0]['boundary_method'] == 'sha256_bound_visual_toc_and_heading_review'
    assert docs.segment_pages({**src, 'sha256':'changed'}, pages)['segments'] == []


def test_status_aggregates_real_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DB', tmp_path/'index.sqlite3')
    docs._save_report('N_TEST', {'chapters':2, 'sections':1, 'ocr':{'processed_pages':10},
        'diagnostics':{'readable_pages':9, 'warnings':[{'reason':'One page needs review.'}]}})
    assert docs.status()['summary'] == {'sources_processed':1, 'verified_chapters':2,
        'verified_sections':1, 'processed_pages':10, 'readable_pages':9, 'sources_needing_review':1}


def test_store_uses_only_actual_segment_pages_and_preserves_other_sources(database,monkeypatch):
    pages=[page(1,'Cover page'),page(2,'1.2 PIAGET\nChildren construct knowledge through action and experience. Assimilation uses an existing schema; accommodation changes it.'),
           page(3,'Children develop through stages with qualitatively different forms of reasoning and understanding.')]
    src=source(pages=3)
    segment=docs.segment_pages(src,pages)['segments'][0]
    record=docs._record(src,segment,pages)
    docs._store(src,[record],pages)
    with connection() as db:
        stored=json.loads(db.execute('SELECT payload FROM ncert_chapters WHERE id=?',(record['id'],)).fetchone()[0])
        assert stored['chapter_pdf_url'] is None
        assert stored['kind']=='authoritative_reference'
        assert stored['verification_evidence']['pages_checked']==[2,3]
        assert {r[0] for r in db.execute('SELECT page FROM ncert_sections')}=={2,3}
        assert db.execute('SELECT COUNT(*) FROM ncert_fts').fetchone()[0]>=2
        assert all('Cover page' not in r[0] for r in db.execute('SELECT content FROM ncert_sections'))


def test_manifest_sources_require_hash_and_official_provenance(tmp_path,monkeypatch):
    root=tmp_path/'repo';(root/'resources').mkdir(parents=True)
    path=root/'resources/test.pdf';path.write_bytes(b'%PDF-test')
    item=source();item.update(status='downloaded_and_validated',format='pdf',kind='reference',sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    manifest=root/'resources/resource_manifest.json'
    manifest.write_text(json.dumps([item]),encoding='utf-8')
    monkeypatch.setattr(config,'ROOT',root)
    assert docs.load_sources()[0]['id']=='N_TEST'
    item['source_page']='https://random.example/book-list'
    manifest.write_text(json.dumps([item]),encoding='utf-8')
    assert docs.load_sources()==[]
    item['source_page']='https://www.nios.ac.in/media/documents/test.pdf'
    manifest.write_text(json.dumps([item]),encoding='utf-8')
    path.write_bytes(b'changed')
    assert docs.load_sources()==[]


def test_aws_recommends_and_serves_only_the_verified_chapter(database, tmp_path, monkeypatch):
    root = tmp_path / 'repo'
    (root / 'app').mkdir(parents=True)
    shutil.copy2(prepare_aws.ROOT / 'app/reading.py', root / 'app/reading.py')
    (root / 'resources').mkdir()
    pdf = root / 'resources/test.pdf'
    writer = PdfWriter()
    for width in (100, 200, 300):
        writer.add_blank_page(width, 500)
    writer.write(pdf)
    src = source(pages=3)
    src.update(status='downloaded_and_validated', sha256=hashlib.sha256(pdf.read_bytes()).hexdigest())
    (root / 'resources/resource_manifest.json').write_text(json.dumps([src]), encoding='utf-8')
    pages = [page(1, 'Cover page'),
             page(2, '1.2 PIAGET AND COGNITIVE DEVELOPMENT\nPiaget described cognitive development. Assimilation uses an existing schema and accommodation changes a schema.'),
             page(3, 'Children develop qualitatively different ways of reasoning through experience, interaction and active learning.')]
    record = docs._record(src, docs.segment_pages(src, pages)['segments'][0], pages)
    docs._store(src, [record], pages)
    with connection() as db:
        db.execute('INSERT INTO sources(id,title,path,subjects,kind,status) VALUES(?,?,?,?,?,?)',
                   ('reference', 'Learning resource', '', '["cdp"]', 'official_reference', 'indexed'))
        db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)', ('chunk', 'reference', 2, pages[1]['text'], '["cdp"]'))
        db.execute('INSERT INTO chunks_fts VALUES(?,?)', ('chunk', pages[1]['text']))
    monkeypatch.setattr(prepare_aws, 'ROOT', root)
    index = tmp_path / 'assets/index.sqlite3'
    assert prepare_aws.export_index(database, index)['reading_chapters'] == 1
    pdf.unlink()
    monkeypatch.setattr(config, 'ROOT', root)
    monkeypatch.setattr(config, 'DB', index)
    monkeypatch.setenv('CTET_DEPLOYMENT', 'aws')
    monkeypatch.setenv('CTET_ASSETS_BUCKET', 'ctet-test-assets')
    monkeypatch.delenv('CTET_READING_DB_HOST', raising=False)
    q = {'subject': 'cdp', 'component': 'learning', 'topic': 'Piaget', 'stem': 'How did Piaget describe cognitive development?',
         'options': ['Assimilation and accommodation', 'Punishment', 'Imitation', 'None'], 'answer': 0,
         'answer_basis': 'starter_authored'}
    monkeypatch.setattr(reading, '_attempt_context', lambda *args: (q, 'subject'))
    with mock_aws():
        s3 = boto3.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket='ctet-test-assets')
        asset = index.parent / reading.chapter_record(record['id'])['reading_asset']
        s3.put_object(Bucket='ctet-test-assets', Key='reading/' + asset.name, Body=asset.read_bytes())
        main.app.dependency_overrides[auth.current_user] = lambda: {'id': 'student-a'}
        try:
            with TestClient(main.app) as client:
                response = client.post('/api/reading/recommend', json={'attempt_id': 'attempt', 'question_id': 'question'},
                                       headers={'x-ctet-client': 'abhyas'})
                assert response.status_code == 200
                chapter = response.json()['chapters'][0]
                assert chapter['id'] == record['id']
                assert chapter['view_url'].endswith('#page=1')
                assert client.get(chapter['content_url']).json()['sections'][0]['page'] == 2
                link = client.get(chapter['view_url'], follow_redirects=False)
                assert link.status_code == 302
                assert asset.name in link.headers['location'] and 'X-Amz-Expires=300' in link.headers['location']
                stored = s3.get_object(Bucket='ctet-test-assets', Key='reading/' + asset.name)['Body'].read()
                assert [int(p.mediabox.width) for p in PdfReader(BytesIO(stored)).pages] == [200, 300]
        finally:
            main.app.dependency_overrides.clear()


def test_aurora_cache_uses_bound_hash_and_returns_chapter_matches(monkeypatch):
    monkeypatch.setenv('CTET_READING_DB_HOST', 'example')
    calls = []

    def execute(sql, args):
        calls.append((sql, args))
        return True, ('[{"id":"verified-chapter"}]',)

    monkeypatch.setattr(reading_cache, '_execute', execute)
    key = 'a' * 64
    ready, matches = reading_cache.lookup(key)
    assert ready and matches == [{'id': 'verified-chapter'}]
    assert calls[0][1] == (2730, key)
    reading_cache.store(key, matches)
    assert calls[1][1][:2] == (2730, key)
    assert json.loads(calls[1][1][2]) == matches
