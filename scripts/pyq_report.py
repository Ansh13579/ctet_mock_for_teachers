"""Write the PYQ inventory, unresolved download list and honest year coverage."""
from collections import Counter
import csv
from io import StringIO
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / 'resources/09_pyq_dataset'


def report():
    path = DATASET / 'pyq_manifest.json'
    value = json.loads(path.read_text(encoding='utf-8'))
    rows = value['records']
    coverage = []
    for exam in ('CTET', 'UPTET'):
        for year in range(2016, 2027):
            found = [r for r in rows if r['exam'] == exam and str(r.get('exam_date') or r['cycle']).startswith(str(year))]
            saved = [r for r in found if r.get('path') and r['kind'] != 'archive']
            pending = [r for r in found if not r.get('path') and not r.get('parent_id')]
            coverage.append({'exam': exam, 'year': year,
                'status': 'partial_collection' if saved else 'downloads_pending' if pending else 'not_located',
                'papers_saved': sum(r['kind'] == 'question_paper' for r in saved),
                'keys_saved': sum(r['kind'] == 'answer_key' for r in saved),
                'pending_links': len(pending),
                'notes': 'Counts use the actual examination year when known, otherwise the named cycle. These counts do not establish complete session/set/shift coverage. A missing entry does not mean the examination was not held.'})
    official = DATASET / 'research_ctet.json'
    if official.exists():
        for row in json.loads(official.read_text(encoding='utf-8')).get('gaps', []):
            coverage.append({'exam': 'CTET', **row})
    coverage.extend([
        {'exam': 'UPTET', 'cycle': '2019', 'status': 'actual_date_differs_from_cycle',
         'notes': 'The 2019 cycle was held on 8 January 2020. Keep the cycle and examination date separate.'},
        {'exam': 'UPTET', 'cycle': '2021', 'status': 'use_rescheduled_examination',
         'notes': 'Use the 23 January 2022 examination and its final key. Do not pair it with the cancelled November 2021 paper.'},
        {'exam': 'UPTET', 'cycle': '2026', 'status': 'identity_check_pending',
         'notes': 'An uncertain 2026 master-key candidate is quarantined separately. UP Special TET, Super TET and other state TETs are excluded.'},
        {'exam': 'CTET', 'cycle': '2016-05', 'status': 'rescheduled_regional_exam',
         'notes': 'May 2016 links concern the regional rescheduled February CTET. Confirm the cover date rather than relabelling it as HTET.'},
    ])
    value['coverage'] = coverage
    rows.sort(key=lambda r: (r['exam'], r.get('exam_date') or r['cycle'], r['kind'], r['id']))
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    fields = ('id', 'exam', 'cycle', 'exam_date', 'paper', 'set', 'language', 'subject_option', 'kind',
              'official', 'verification', 'status', 'path', 'pages', 'size_bytes', 'sha256',
              'key_match_status', 'matching_keys', 'source_page', 'url', 'error', 'notes')
    for filename, selected in (
        ('PYQ_CATALOGUE.csv', rows),
        ('MISSING_DOWNLOADS.csv', [r for r in rows if not r.get('path')]),
    ):
        stream = StringIO(newline='')
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        for row in selected:
            writer.writerow({**row, 'matching_keys': ';'.join(row.get('matching_keys', []))})
        (DATASET / filename).write_text(stream.getvalue(), encoding='utf-8-sig')
    saved = [r for r in rows if r.get('path')]
    pdfs = [r for r in saved if r['kind'] != 'archive']
    summary = {'as_of': value['as_of'], 'saved_pdf_entries': len(pdfs),
               'unique_pdf_files': len({r['sha256'] for r in pdfs}),
               'question_papers': sum(r['kind'] == 'question_paper' for r in pdfs),
               'answer_keys': sum(r['kind'] == 'answer_key' for r in pdfs),
               'saved_archives': sum(r['kind'] == 'archive' for r in saved),
               'pending_downloads': sum(not r.get('path') for r in rows),
               'saved_exams': dict(Counter(r['exam'] for r in pdfs)),
               'pdf_bytes': sum(r.get('size_bytes', 0) for r in pdfs),
               'complete': False}
    (DATASET / 'collection_summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    return summary


if __name__ == '__main__':
    print(json.dumps(report(), indent=2))
