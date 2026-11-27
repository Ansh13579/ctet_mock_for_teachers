import json
import random
from copy import deepcopy

import pytest

from app import question_dataset as ds, embeddings
from app.dataset_models import PaperMetadata, QuestionReview, DatasetSearch
from app.paper_extraction import Line, ordered_lines, parse_questions, parse_key, normalize
from app.models import TestRequest as MockRequest
from app.storage import connection


def metadata(**updates):
    return PaperMetadata(exam_type='CTET',year=2024,paper='I',paper_id='july-paper-I',session='2024-07-07 AM',booklet='D',language='Hindi/English',**updates)


def pages(lines, page=1, confidence=None):
    return [{'page':page,'method':'ocr' if confidence is not None else 'text','lines':[
        {'text':line,'page':page,'bbox':[0,100-i*5,100,105-i*5],'confidence':confidence,'method':'text'} for i,line in enumerate(lines)]}]


def add_candidate(database,monkeypatch,lines=None,meta=None,filename='paper.pdf',content=b'%PDF-1.7\nfixture'):
    did = ds.register_document(content,filename,meta or metadata())
    monkeypatch.setattr(ds,'extract_pages',lambda *args: ((p['page'],p['lines'],p['method']) for p in pages(lines or [
        '1. Which expression has the given value?', '(A) x² + 1', '(B) x² − 1', '(C) x² × 2','(D) x² ÷ 2'])))
    ds.process_document(did)
    return did


def approve(q,**updates):
    return QuestionReview(question=q['question'],options=q['options'],correct_answer=updates.pop('correct_answer','B'),
                          subject='math',component='content',topic='Algebra',difficulty='medium',
                          source_verified=True,answer_verified=True,answer_reference='Synthetic fixture key, page 1',approve=True,**updates)


def test_layout_column_order_and_spanning_heading():
    lines = [Line('Heading',1,[0,190,200,200])]
    for n in range(4):
        lines.extend([Line('L'+str(n),1,[0,150-n*20,90,160-n*20]),Line('R'+str(n),1,[110,150-n*20,200,160-n*20])])
    result=ordered_lines(list(reversed(lines)),200)
    assert [l.text for l in result]==['Heading','L0','L1','L2','L3','R0','R1','R2','R3']


def test_multilingual_math_cross_page_and_inline_answer():
    parsed=parse_questions(pages(['12. √x + x² का मान क्या है?', '(1) ½', '(2) ¼'])+pages(['(3) ¾','(4) ±2','उत्तर: (2)','व्याख्या: मूल पाठ में दिया गया कारण।'],page=2))
    q=parsed[0]
    assert q['pages']==[1,2] and q['correct_answer']=='B'
    assert q['options']['A']=='½' and q['options']['D']=='±2'
    assert 'x²' in q['question'] and q['ocr_confidence'] is None
    assert 'मूल पाठ' in q['explanation']
    assert normalize('½ x² × √x')=='½ x² × √x'
    assertion=parse_questions(pages(['1. Assertion (A): Children learn actively.','Reason (R): They construct knowledge.',
                                     '(1) Both are true.','(2) Both are false.','(3) Only A is true.','(4) Only R is true.']))[0]
    assert 'Children learn actively.' in assertion['question'] and 'Reason (R)' in assertion['question']


def test_unclear_ocr_and_incomplete_items_never_silently_publish():
    q=parse_questions(pages(['2. What does the diagram show?', '(A) One','(B) Two'],confidence=.55))[0]
    assert q['correct_answer'] is None
    assert {'incomplete_or_duplicate_options','low_ocr_confidence'} <= set(q['issues'])
    entries=parse_key(pages(['1 B 2 C', '3 9', '4 DROPPED','5 1']))
    assert [(e['question_number'],e['answer']) for e in entries]==[(1,'B'),(2,'C'),(3,None),(4,None),(5,'A')]
    assert parse_key(pages(['1 A B']))[0]['answer'] is None
    assert all(e['answer'] is None for e in parse_key(pages(['1 2 3 4'])))
    conflicts=parse_questions(pages(['1. Which option is correct?','(A) A (B) B (C) C (D) D','Answer: A','Answer: B']))
    assert conflicts[0]['correct_answer'] is None


def test_incremental_import_key_identity_and_conflicts(database,monkeypatch):
    did=add_candidate(database,monkeypatch)
    assert ds.document_status(did)['counts']=={'needs_review':1}
    assert ds.register_document(b'%PDF-1.7\nfixture','paper.pdf',metadata())==did
    q=ds.review_queue()[0]
    add_candidate(database,monkeypatch,['1 B'],metadata(kind='answer_key',subject_option='different'),filename='wrong-key.pdf',content=b'%PDF-key-wrong')
    assert ds.question(q['question_id'])['correct_answer'] is None
    add_candidate(database,monkeypatch,['1 B'],metadata(kind='answer_key'),filename='key.pdf',content=b'%PDF-key')
    matched=ds.question(q['question_id'])
    assert matched['correct_answer']=='B' and matched['answer_evidence']['kind']=='separate_key'
    add_candidate(database,monkeypatch,['1 C'],metadata(kind='answer_key'),filename='conflict.pdf',content=b'%PDF-key-conflict')
    assert ds.question(q['question_id'])['correct_answer'] is None
    assert ds.overview()['approved']==0


def test_review_gate_dedup_conflict_and_no_answer_leak(database,monkeypatch):
    add_candidate(database,monkeypatch)
    q=ds.review_queue()[0]
    payload=approve(q).model_copy(update={'answer_verified':False})
    with pytest.raises(ValueError,match='Verify both'):
        ds.review(q['question_id'],payload)
    ready=ds.review(q['question_id'],approve(q))
    result=ds.retrieve(DatasetSearch(query='expression',subject='math',topic='Algebra',difficulty='medium',exam_type='CTET',method='lexical'))
    assert len(result['results'])==1
    assert not {'correct_answer','answer_evidence','explanation'} & result['results'][0].keys()
    assert not {'inline_answer_candidates','answer_reference','key_candidates'} & result['results'][0].keys()
    copy=deepcopy(ready)
    copy['question_id']='duplicate'
    copy['correct_answer']='A'
    copy['options']={'A':ready['options']['B'],'B':ready['options']['A'],'C':ready['options']['C'],'D':ready['options']['D']}
    with connection() as db:
        ds._write_question(db,copy)
    assert len(ds.retrieve(DatasetSearch(method='lexical'))['results'])==1
    copy['correct_answer']='B'
    ds.review(copy['question_id'],approve(copy,correct_answer='B'))
    assert ds.overview()['approved']==0  # Conflicting duplicates are both quarantined.


def test_option_reordering_requires_new_answer_reference(database,monkeypatch):
    add_candidate(database,monkeypatch,lines=['1. Which expression is equivalent?', '(A) One','(B) Two','(C) Three','(D) Four','Answer: B'])
    q=ds.review_queue()[0]
    options={**q['options'],'A':q['options']['B'],'B':q['options']['A']}
    payload=approve(q).model_copy(update={'options':options,'answer_reference':''})
    with pytest.raises(ValueError,match='reliable answer source'):
        ds.review(q['question_id'],payload)


def test_semantic_vectors_incremental_filtering_and_langchain(database,monkeypatch):
    add_candidate(database,monkeypatch)
    q=ds.review_queue()[0]
    ds.review(q['question_id'],approve(q))
    monkeypatch.setattr(embeddings,'encode',lambda texts:[[1.]+[0.]*383 for _ in texts])
    assert ds.index_embeddings()['embedded']==1
    assert ds.index_embeddings()['embedded']==0
    found=ds.retrieve(DatasetSearch(query='अभिव्यक्ति',method='semantic',subject='math'))
    assert len(found['results'])==1 and found['method']=='semantic'
    assert ds.retrieve(DatasetSearch(query='अभिव्यक्ति',method='semantic',subject='sst'))['results']==[]
    documents=ds.ExtractedQuestionRetriever(subject='math').invoke('अभिव्यक्ति')
    assert documents[0].metadata['source_document']==q['document_id']
    assert json.loads(documents[0].page_content)['correct_answer']=='B'


def test_insufficient_reviewed_questions_no_fabrication(database,monkeypatch):
    add_candidate(database,monkeypatch)
    with pytest.raises(ValueError,match='Insufficient reviewed'):
        ds.assemble_extracted(MockRequest(engine='extracted',mode='paper1'),difficulty='medium')


def test_full_dataset_assembly_keeps_passages_and_no_duplicates(database):
    from app import exams
    request=MockRequest(mode='paper1',engine='extracted')
    originals=exams.assemble_bank(request,random.Random(1))
    with connection() as db:
        for original in originals:
            q={**original,'question_id':original['id'],'document_id':'synthetic-test-document',
               'question':original['stem'],'options':dict(zip('ABCD',original['options'])),
               'correct_answer':'ABCD'[original['answer']],'status':'approved','exam_type':'CTET',
               'difficulty':'medium','source':'SYNTHETIC-TEST.pdf','pages':[1],'question_number':1,
               'issues':[],'reviewed':True}
            ds._write_question(db,q)
    selected=ds.assemble_extracted(request,difficulty='medium',rng=random.Random(1))
    assert len(selected)==len({q['fingerprint'] for q in selected})==150
    assert all(q['difficulty']=='medium' and q['source_document']=='synthetic-test-document' for q in selected)
    hindi=[q for q in selected if q['subject']=='hindi' and q['component']=='comprehension']
    assert len({q['passage_id'] for q in hindi})==2
    assert all(q['passage'] for q in hindi)
    with pytest.raises(ValueError,match='Insufficient reviewed'):
        ds.assemble_extracted(request,difficulty='hard')


def test_semantic_missing_model_is_explicit(database,monkeypatch):
    add_candidate(database,monkeypatch)
    q=ds.review_queue()[0]
    ds.review(q['question_id'],approve(q))
    def missing(*args):
        raise embeddings.EmbeddingUnavailable('Install model')
    monkeypatch.setattr(embeddings,'encode',missing)
    with pytest.raises(embeddings.EmbeddingUnavailable):
        ds.retrieve(DatasetSearch(query='query',method='semantic'))
    assert 'lexical' in ds.retrieve(DatasetSearch(query='query'))['note']


def test_transcription_repairs_ocr_retains_original_and_rechecks_approvals(database,monkeypatch):
    did=add_candidate(database,monkeypatch,['{. Which number is even?', '(A) One','(B) Two','(C) Three','(D) Five'])
    assert ds.document_status(did)['warning'] and ds.review_queue()==[]
    ds.transcribe_page(did,1,'1. Which number is even?\n(A) One\n(B) Two\n(C) Three\n(D) Five')
    q=ds.review_queue()[0]
    raw=ds.page_text(did,1)
    assert raw['original_lines'][0]['text'].startswith('{.')
    assert raw['lines'][0]['method']=='human_transcription' and q['correct_answer'] is None
    with pytest.raises(ValueError,match='reliable answer source'):
        ds.review(q['question_id'],approve(q).model_copy(update={'answer_reference':''}))
    ds.review(q['question_id'],approve(q))
    with pytest.raises(ValueError,match='approved questions'):
        ds.transcribe_page(did,1,raw['text'])


def test_removed_key_entry_withdraws_previously_approved_answer(database,monkeypatch):
    add_candidate(database,monkeypatch)
    q=ds.review_queue()[0]
    key=add_candidate(database,monkeypatch,['1 B'],metadata(kind='answer_key'),filename='key.pdf',content=b'%PDF-key')
    ds.review(q['question_id'],approve(ds.question(q['question_id'])))
    assert ds.overview()['approved']==1
    ds.transcribe_page(key,1,'2 C')
    changed=ds.question(q['question_id'])
    assert changed['status']=='needs_review' and changed['correct_answer'] is None


def test_combined_official_style_key_filters_set_date_and_language_roles():
    meta=metadata(kind='answer_key',language_i='Hindi',language_ii='English')
    source=[]
    for number,lines in enumerate([
        ['KEY EXAM-07/07/2024','Set :- C PAPER-I (MAIN)','| QNO ANS |','| 1 4 |'],
        ['KEY EXAM-07/07/2024','Set :- D PAPER-I (MAIN)','| QNO ANS | QNO ANS |','| 1 2 | 2 Z |'],
        ['KEY EXAM-07/07/2024','Set :- D PAPER-I 01-ENGLISH','| QNO ANS | QNO ANS |','| 91 1 | 121 4 |'],
        ['KEY EXAM-07/07/2024','Set :- D PAPER-I 02-HINDI','| QNO ANS | QNO ANS |','| 91 3 | 121 2 |'],
        ['KEY EXAM-08/07/2024','Set :- D PAPER-I (MAIN)','| QNO ANS |','| 1 1 |'],
    ],1):
        source+=pages(lines,page=number)
    entries=parse_key(source,meta)
    assert {(e['question_number'],e['answer']) for e in entries}=={(1,'B'),(2,None),(91,'C'),(121,'D')}
    assert len(entries)==4


def test_ctet_paper_two_numeric_key_checks_stream_and_hyphenated_date():
    meta=metadata(kind='answer_key',subject_option='sst').model_copy(
        update={'year':2026,'paper':'II','session':'2026-02-07'})
    table=['| QNO ANS | QNO ANS |','| 31 2 | 32 A |']
    source=pages(['KEY EXAM DATE-07-02-2026','Set :- D PAPER-II (MATH)',*table],page=1)
    source+=pages(['KEY EXAM DATE-08-02-2026','Set :- D PAPER-II (SOS)',*table],page=2)
    source+=pages(['KEY EXAM DATE-07-02-2026','Set :- D PAPER-II (SOS)',*table],page=3)
    assert [(e['page'],e['question_number'],e['answer']) for e in parse_key(source,meta)] == [(3,31,'B'),(3,32,None)]


def test_hindi_numeric_option_markers_and_numbered_section_range():
    meta=metadata(option_style='numeric',first_question=91,last_question=120)
    source=pages(['३०. Ignore the earlier section','९१. दिए गए कथन (A) पर विचार कीजिए।',
                  '(१) पहला', '(२) दूसरा', '(३) तीसरा', '(४) चौथा', 'उत्तर: २'],page=4)
    item,=parse_questions(source,meta)
    assert item['question_number']==91 and '(A)' in item['question']
    assert item['options']==dict(zip('ABCD',['पहला','दूसरा','तीसरा','चौथा']))
    assert item['correct_answer']=='B' and item['answer_evidence']['page']==4
