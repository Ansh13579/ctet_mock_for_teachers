import pytest

from app import cbt_extraction as cbt
from app import question_dataset
from app.storage import connection
from scripts import ingest_ctet_cbt


def test_cbt_key_is_scoped_by_date_shift_stream_and_subject():
    def key(date, shift, rows):
        return '\n'.join([f'Exam date : {date} Exam Shift : {shift}',
                          'CENTRAL BOARD OF SECONDARY EDUCATION', 'CTET December 2022',
                          'Final Answer Key on which the result compiled', 'Qno key Question Description', *rows])

    keys = cbt.parse_final_keys([
        (1,key('28.12.2022','Morning',['031 MATHS 2','061 EVS 1','091 HINDI 3'])),
        (2,key('28.12.2022','Evening',['031 SSC 1','032 SSC 2,3','033 SSC 9','091 HINDI 4','091 ENGLISH 2'])),
        (3,key('29.12.2022','Evening',['031 SSC 3','091 HINDI 2'])),
    ])
    session, rows = cbt.resolve_session(keys, '2022-12-28', 'SS')
    assert session == ('2022-12-28','evening')
    assert cbt.final_answer(rows,'SSC',31)[0] == 'A'
    assert cbt.final_answer(rows,'SSC',32) is None and cbt.final_answer(rows,'SSC',33) is None
    assert cbt.final_answer(rows,'HINDI',91)[0] == 'D'
    assert cbt.final_answer(rows,'ENGLISH',91)[0] == 'B'
    assert cbt.final_answer(rows,'MATHS',31) is None
    with pytest.raises(ValueError,match='one matching'):
        cbt.resolve_session(keys,'2022-12-28','MS')


def test_cbt_geometry_native_option_order_and_complete_booklet():
    pages = [(0,[('CTET SS L1 HINDI L2 ENGLISH P2',799)])]
    for number in range(1,151):
        pages.append((number, [
            (f'[Question ID = {number}][Question Description = Social Science_Q{number:03d}]',300),
            *[(f'{i}. {i} [Option ID = {number*4+i}]',300-i*10) for i in range(1,5)],
            ('1)',758),
        ]))
    (stream, languages), items = cbt.match_booklet(pages)
    assert (stream, languages) == ('SS',('HINDI','ENGLISH'))
    assert items[0].start == (1,758) and items[0].end == (1,300)
    assert cbt.subject_for(items[30], stream, languages) == ('SSC','sst')
    assert cbt.subject_for(items[0], stream, languages) is None
    assert cbt.verified_option_order(items[0])
    items[0].option_ids[1] = (2,3,7)
    assert not cbt.verified_option_order(items[0])
    with pytest.raises(ValueError,match='150 distinct'):
        cbt.match_booklet(pages[:-1])


def test_cbt_stage_retains_page_and_key_evidence_and_can_resume(database, monkeypatch):
    booklet, key = database.parent/'booklet.pdf', database.parent/'key.pdf'
    booklet.write_bytes(b'%PDF-fixture-booklet')
    key.write_bytes(b'%PDF-fixture-key')
    monkeypatch.setattr(ingest_ctet_cbt,'candidate_text',lambda doc,item: {
        'pages':[17],'question':'Which is the correct option?','options':dict(zip('ABCD',['One','Two','Three','Four'])),
        'issues':[],'ocr_confidence':.99,'evidence':[{'page':17,'text':'Which is the correct option?',
                                                   'confidence':.99,'bbox':[33,100,220,124],'method':'ocr'}],
    })
    record = {'paper':'II','id':'fixture','source_page':'https://ctet.nic.in/question-paper-december-2022/'}
    key_record = {'url':'https://ctet.nic.in/document/ctet_dec22_ans_key/'}
    item = cbt.Item(77,'Social Science',31,(17,200),(17,400),[(i,i,100+i) for i in range(1,5)])
    matches = [(item,'sst',('B',[{'raw_answer':'2','text':'031 SSC 2','page':3}]))]
    args = (record,booklet,key_record,key,'SS',('2022-12-28','evening'),None,matches,['sst'],0)
    assert ingest_ctet_cbt.stage(*args) == 1
    assert ingest_ctet_cbt.stage(*args) == 0
    q, = question_dataset.review_queue()
    assert q['status'] == 'needs_review' and q['correct_answer'] == 'B'
    assert q['source_question_id'] == 77 and q['source_option_ids'] == [101,102,103,104]
    evidence, = q['answer_evidence']['matches']
    assert evidence['page'] == 3 and q['pages'] == [17]
    assert question_dataset.page_text(q['document_id'],17)['lines'][0]['method'] == 'ocr'
    assert question_dataset.page_text(evidence['document_id'],3)['text'] == '031 SSC 2'
    with connection() as db:
        assert db.execute('SELECT COUNT(*) FROM paper_keys').fetchone()[0] == 1
    with pytest.raises(ValueError, match='review each CBT question'):
        question_dataset.transcribe_page(q['document_id'],17,'1. New text')
