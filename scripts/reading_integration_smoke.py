"""Check actual Hindi/CDP/SST reading PDFs with isolated synthetic attempts."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
CASES=[
    dict(subject='hindi',component='content',topic='आ जा बादल भैया',
         stem='कविता में प्यासे खेतों को क्या चाहिए?',
         options=['बादल से वर्षा','पत्थर','धुआँ','शोर'],answer=0,
         expected_id='doc-A_H31-9fa5bcf7b9-p78'),
    dict(subject='cdp',component='development',topic='Piaget',
         stem='Who described the preoperational stage of cognitive development?',
         options=['Jean Piaget','Pavlov','Skinner','Thorndike'],answer=0),
    dict(subject='sst',component='content',topic='Himalayas',
         stem='Which mountain range forms the northern boundary of India?',
         options=['Himalayas','Andes','Alps','Rockies'],answer=0,expected_id='ncert-gees1-01')]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true',help='Also verify an actual official NCERT PDF.')
    args=parser.parse_args()
    from app import config,reading,learning,adaptive
    from app.storage import initialize
    from app.exams import create_attempt,attempt
    from app.models import TestRequest,AnswerUpdate
    from fastapi.testclient import TestClient
    from app.main import app
    import pypdfium2 as pdfium
    source=config.DB
    out=ROOT/'test-results';out.mkdir(exist_ok=True)
    results=[]
    with tempfile.TemporaryDirectory(prefix='chapter-integration-',dir=out) as directory:
        config.DB=Path(directory)/'reading.sqlite3'
        initialize()
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as incoming,closing(sqlite3.connect(config.DB)) as outgoing:
            with outgoing:
                for name in ['ncert_chapters','ncert_sections','ncert_vectors']:
                    rows=incoming.execute('SELECT * FROM '+name).fetchall()
                    if rows:
                        outgoing.executemany('INSERT INTO '+name+' VALUES('+','.join('?'*len(rows[0]))+')',rows)
        def forbidden(*a,**kw):raise AssertionError('Reading invoked grading/adaptation or paid AI')
        learning._generate=forbidden
        adaptive.complete=forbidden
        client=TestClient(app)
        for case in CASES:
            question={k:v for k,v in case.items() if not k.startswith('expected_')}
            questions=[{**question,'id':case['subject']+'-'+str(i),'explanation':'Synthetic integration question.'} for i in range(10)]
            aid=create_attempt(TestRequest(subject=case['subject'],engine='bank'),questions)
            attempt(aid,[AnswerUpdate(question_id=questions[0]['id'],selected=1)],submit=True)
            response=client.post('/api/reading/recommend',json={'attempt_id':aid,'question_id':questions[0]['id'],
                'language':'hi' if case['subject']=='hindi' else 'en'},headers={'x-ctet-client':'abhyas'})
            assert response.status_code==200,response.text
            data=response.json()
            assert data['matched'] and data['status']=='matched',data
            first=data['chapters'][0]
            assert all(ch['subject']==case['subject'] for ch in data['chapters'])
            assert first['excerpt'] and first['relevant_pages'] and first['ocr_status']=='success'
            if case.get('expected_id'):assert first['id']==case['expected_id'],first['id']
            assert 'saksham-resource' not in first['read_url']
            local=client.get(first['view_url'])
            assert local.status_code==200 and local.content.startswith(b'%PDF-')
            record=reading.chapter_record(first['id'])
            with pdfium.PdfDocument(local.content) as pdf:
                page_count=len(pdf)
                if first['kind']=='authoritative_reference':
                    assert page_count==record['page_end']-record['page_start']+1
                    with pdfium.PdfDocument(reading._file(record)) as original:
                        assert page_count<len(original)
            content=client.get(first['content_url'])
            assert content.status_code==200
            assert all(record.get('page_start',1)<=s['page']<=record.get('page_end',record.get('pages',1000))
                       for s in content.json()['sections'])
            result={k:first[k] for k in ('id','subject','chapter_title','book_name','read_url','page_start','page_end','relevant_pages','section_title')}
            result.update(api=response.status_code,pdf_status=local.status_code,pdf_pages=page_count,
                          content_status=content.status_code,live_official_check=False)
            if args.live and first['kind']!='authoritative_reference':
                from collect_ncert_chapters import client as remote_client,pdf_bytes
                with remote_client() as remote:body=pdf_bytes(remote,first['chapter_pdf_url'])
                assert hashlib.sha256(body).hexdigest()==record['sha256']
                result['live_official_check']=True
            results.append(result)
    report={'cases':results,'source_scope':['hindi','cdp','sst'],'paid_ai_calls':0}
    (out/'reading-integration.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=='__main__':main()
