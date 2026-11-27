"""Inspect or stage December 2022 CBSE CBT questions for source review."""
import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pypdfium2 as pdfium
from app import cbt_extraction as cbt, question_dataset as ds
from app.dataset_models import PaperMetadata
from app.paper_extraction import english_pdf_lines, ocr_lines, parse_questions
from app.pyq import load_records, local_pdf_path
from app.storage import connection, initialize

KEY_ID = 'ctet-8cde77ff01b3d543'


def source_pages(doc, *, located=False):
    for index in range(len(doc)):
        page = doc[index]
        text = page.get_textpage()
        try:
            contents = [(line.text,line.bbox[3]) for line in english_pdf_lines(text,index+1)] if located else text.get_text_bounded()
            yield index+1, contents
        finally:
            text.close()
            page.close()


def inspect(record, doc, keys):
    (stream, languages), items = cbt.match_booklet(source_pages(doc, located=True))
    paper = 'I' if stream == 'I' else 'II'
    if record['paper'] != paper:
        raise ValueError('Printed paper disagrees with the archive record.')
    if languages != ('HINDI','ENGLISH'):
        raise ValueError('The booklet must be printed with Hindi I and English II.')
    session, entries = cbt.resolve_session(keys, record['exam_date'], stream)
    matched, unavailable = [], Counter()
    for item in items:
        classification = cbt.subject_for(item, stream, languages)
        if not classification:
            unavailable['unknown_section'] += 1
            continue
        key_subject, subject = classification
        if not cbt.verified_option_order(item) or item.start is None or item.start[0] < item.end[0]-1:
            unavailable['unverified_question_geometry_or_options'] += 1
            continue
        if item.start[0] == item.end[0] and item.start[1] <= item.end[1]:
            unavailable['unverified_question_geometry_or_options'] += 1
            continue
        answer = cbt.final_answer(entries, key_subject, item.number)
        if not answer:
            unavailable['ambiguous_or_missing_final_answer'] += 1
            continue
        matched.append((item, subject, answer))
    return stream, session, matched, unavailable


def candidate_text(doc, item):
    first, last = item.start[0], item.end[0]
    pages = []
    for page_no in range(first,last+1):
        page = doc[page_no-1]
        _, height = page.get_size()
        y_top = min(height, item.start[1]+2) if page_no == first else height
        y_bottom = item.end[1]+2 if page_no == last else 0
        try:
            bitmap = page.render(scale=3, crop=(26, y_bottom, 25, height-y_top))
            try:
                # OCR is provisional. The original page remains the review authority.
                lines = [asdict(line) for line in ocr_lines(bitmap.to_pil().copy(),page_no,'1',psm=6)]
                for line in lines:
                    x0, y0, x1, y1 = line['bbox']
                    line['bbox'] = [26+x0/3, y_bottom+y0/3, 26+x1/3, y_bottom+y1/3]
            finally:
                bitmap.close()
        finally:
            page.close()
        pages.append({'page':page_no,'lines':lines})
    lines = [line for page in pages for line in page['lines']]
    if not lines:
        return None
    lines[0]['text'] = f'{item.number}. ' + re.sub(r'^\s*\d{1,3}\)[ .]*', '', lines[0]['text'])
    # The standard parser flags duplicated bilingual choices for review.
    metadata = SimpleNamespace(option_style='numeric',first_question=item.number,last_question=item.number)
    parsed = parse_questions(pages,metadata)
    return parsed[0] if len(parsed) == 1 else None


def stage(record, path, key_record, key_path, stream, session, doc, matched, subjects, limit):
    paper = record['paper']
    exam_date, shift = session
    common = {'exam_type':'CTET','year':int(exam_date[:4]),'paper':paper,'paper_id':f'CTET-CBT-{record["id"]}',
              'session':f'{exam_date} {shift.title()}','booklet':stream,'language':'Hindi/English',
              'language_i':'Hindi','language_ii':'English','subject_option':{'I':'','SS':'sst','MS':'math_science'}[stream],
              'official':True,'option_style':'numeric'}
    source_meta = PaperMetadata(**common,source_url=record['source_page'])
    key_meta = PaperMetadata(**common,kind='answer_key',source_url=key_record['url'])
    did = ds.register_document(path.read_bytes(),path.name,source_meta)
    kid = ds.register_document(key_path.read_bytes(),key_path.name,key_meta)
    with connection() as db:
        existing = {row[0] for row in db.execute('SELECT id FROM extracted_questions WHERE document_id=?',(did,))}
    draft_rows, staged = [], 0
    for item, subject, (letter, evidence) in matched:
        if subjects and subject not in subjects:
            continue
        qid = hashlib.sha256(f'{did}:cbt:{item.source_id}'.encode()).hexdigest()[:32]
        if qid in existing:
            continue
        question = candidate_text(doc,item)
        if not question:
            continue
        matches = [{**entry,'document_id':kid,'answer':letter,'confidence':None} for entry in evidence]
        question.update(question_id=qid, document_id=did, question_number=item.number,subject=subject,
                        source_question_id=item.source_id,source_option_ids=[i[2] for i in item.option_ids],
                        component=None,topic=None,subtopic='',difficulty=None,difficulty_method='unrated',
                        exam_type='CTET',paper_year=source_meta.year,paper=paper,level='primary' if paper=='I' else 'upper',
                        source=path.name,source_url=source_meta.source_url,identity=source_meta.identity(),status='needs_review',
                        passage='',passage_id='',passage_type='',reviewed=False,correct_answer=letter,
                        answer_evidence={'kind':'separate_key','matches':matches})
        question['issues'].append('human_structure_and_metadata_review_required')
        draft_rows.append((question,matches))
        if len(draft_rows) >= 20:
            staged += save_candidates(did,kid,source_meta,draft_rows)
            draft_rows.clear()
            print(f'{record["id"]}: {staged} questions staged', file=sys.stderr, flush=True)
        if limit and staged + len(draft_rows) >= limit:
            break
    return staged + save_candidates(did,kid,source_meta,draft_rows)


def save_candidates(did, kid, source_meta, draft_rows):
    staged = 0
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        pages = {}
        for question, matches in draft_rows:
            if db.execute('SELECT 1 FROM extracted_questions WHERE id=?',(question['question_id'],)).fetchone():
                continue
            ds._write_question(db,question)
            staged += 1
            for line in question['evidence']:
                pages.setdefault((did,line['page']),[]).append(line)
            for index, evidence in enumerate(matches):
                db.execute('INSERT OR IGNORE INTO paper_keys VALUES(?,?,?,?,?)',
                           (kid, question['question_number']*1000+index, ds.identity_hash(source_meta),
                            question['question_number'], json.dumps(evidence,ensure_ascii=False)))
                pages.setdefault((kid,evidence['page']),[]).append({'page':evidence['page'], 'text':evidence['text'],
                                                                    'bbox':[], 'confidence':None, 'method':'text'})
        for (document_id, page), lines in pages.items():
            existing = db.execute('SELECT payload FROM paper_pages WHERE document_id=? AND page=?', (document_id,page)).fetchone()
            method = 'ocr' if document_id == did else 'text'
            payload = json.loads(existing[0]) if existing else {'page':page,'lines':[],'method':method}
            payload['lines'].extend(lines)
            db.execute('INSERT OR REPLACE INTO paper_pages VALUES(?,?,?)',
                       (document_id,page,json.dumps(payload,ensure_ascii=False)))
        db.executemany("UPDATE paper_documents SET status='complete', updated=? WHERE id=?",
                       [(time.time(),did),(time.time(),kid)])
    return staged


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--booklet', action='append', default=[], help='A local PYQ catalogue record ID. Repeat as needed.')
    cli.add_argument('--subject', action='append', choices=('cdp','hindi','sst','english','math','science','evs'))
    cli.add_argument('--stage', action='store_true')
    cli.add_argument('--limit', type=int, default=0, help='Maximum new candidates per booklet. Zero processes all.')
    args = cli.parse_args()
    if args.stage and not args.booklet:
        cli.error('--stage requires explicit --booklet record IDs')
    if args.limit < 0:
        cli.error('--limit must be nonnegative')
    records = {record['id']:record for record in load_records()}
    if any(book not in records for book in args.booklet):
        cli.error('Unknown booklet record ID')
    key = records[KEY_ID]
    key_path = local_pdf_path(key,verify_hash=True)
    if key_path is None:
        cli.error('The checksum-verified CBSE final key is required')
    with pdfium.PdfDocument(key_path) as doc:
        keys = cbt.parse_final_keys(source_pages(doc))
    if args.stage:
        initialize()
    for record in records.values():
        if record['cycle'] != '2022-12' or record['kind'] != 'question_paper' or not record.get('official'):
            continue
        if args.booklet and record['id'] not in args.booklet:
            continue
        path = local_pdf_path(record,verify_hash=True)
        if path is None:
            continue
        try:
            with pdfium.PdfDocument(path) as doc:
                stream, session, matched, unavailable = inspect(record,doc,keys)
                result = {'booklet':record['id'],'date':session[0],'shift':session[1],'stream':stream,
                          'matched':dict(Counter(subject for _,subject,_ in matched)), 'excluded':dict(unavailable)}
                if args.stage:
                    result['staged'] = stage(record,path,key,key_path,stream,session,doc,matched,args.subject,args.limit)
                print(json.dumps(result),flush=True)
        except ValueError as exc:
            if args.booklet:
                print(json.dumps({'booklet':record['id'],'error':str(exc)}),flush=True)
                if args.stage:
                    raise SystemExit(1) from exc


if __name__ == '__main__':
    main()
