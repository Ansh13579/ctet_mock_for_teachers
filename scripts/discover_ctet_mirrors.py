"""Discover clearly labelled CTET mirror candidates for official-archive gaps."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

from discover_ctet_pyq import CHECKED, ROOT, fetch, links

AGLASEM = 'https://career.aglasem.com/tet/ctet/previous-papers/2021'
PREPP = 'https://prepp.in/ctet-exam/question-paper-2016'
SEPT_KEYS = 'https://www.teachmatters.in/2016/09/ctet-sept-2016-answer-keys-for-paper-i-ii.html'


def item(url, title, source_page, cycle, date, paper, kind, **extra):
    return {'id': 'ctet-mirror-' + hashlib.sha256(url.encode()).hexdigest()[:16],
            'exam': 'CTET', 'title': title, 'cycle': cycle, 'exam_date': date,
            'paper': paper, 'set': '', 'language': 'Hindi/English', 'kind': kind,
            'format': 'pdf', 'source_page': source_page, 'url': url,
            'official': False, 'provenance': 'third_party_mirror',
            'verification': 'unverified_mirror', 'answer_key_status': 'unverified_mirror' if kind == 'answer_key' else None,
            'checked_on': CHECKED,
            'notes': 'Public mirror candidate. Verify PDF cover, examination date, paper, language, set and answer-key status before trusting or grading.', **extra}


def collect():
    output = []
    for view, title in links(fetch(AGLASEM), AGLASEM):
        if not re.match(r'https://docs\.aglasem\.com/view/[a-f0-9-]+$', view) or '(Dec)' not in title:
            continue
        uid = view.rsplit('/', 1)[1]
        date_match = re.search(r'(\d{2})\s+(Jan|Dec)\s+(\d{2})\b', title)
        if not date_match:
            raise ValueError('December 2021 mirror title has no unambiguous date: ' + title)
        date = datetime.strptime(' '.join(date_match.groups()), '%d %b %y').strftime('%Y-%m-%d')
        if not '2021-12-16' <= date <= '2022-01-21':
            raise ValueError('Mirror date is outside the December 2021 examination period: ' + title)
        paper = 'I' if re.search(r'Paper 1\b', title) else 'II'
        option = 'math_science' if title.endswith(' MS') else 'social_studies' if title.endswith(' SS') else ''
        output.append(item(f'https://cdn.aglasem.com/aglasem-doc/{uid}/{uid}.pdf', title,
                           AGLASEM, '2021-12', date, paper, 'question_paper',
                           source_url=view, subject_option=option,
                           notes='Official December 2021 paper portal is unavailable. This is an AglaSem mirror; its public Download link uses this CDN URL pattern. Verify original CBSE header and question IDs after downloading.'))

    html = fetch(PREPP)
    seen = {}
    for heading in re.finditer(r'<h2\b[^>]*>(.*?)</h2>', html, re.S):
        label = re.sub('<[^>]+>', '', heading[1])
        date_match = re.search(r'\((Feb|May|Sep)\s+(\d{2}),\s*(2016)\)', label)
        if not date_match:
            continue
        date = datetime.strptime(' '.join(date_match.groups()), '%b %d %Y').strftime('%Y-%m-%d')
        cycle = date[:7]
        table = re.search(r'<table\b.*?</table>', html[heading.end():], re.S)[0]
        for row in re.findall(r'<tr\b.*?</tr>', table, re.S):
            pdfs = [(u, t) for u, t in links(row, PREPP) if u.startswith('https://cdn-images.prepp.in/') and '.pdf' in u]
            if len(pdfs) != 2:
                continue
            question_url, title = pdfs[0]
            key_url = pdfs[1][0]
            paper = 'I' if re.search(r'Paper 1\b', title) else 'II'
            option = 'social_studies' if 'Social Studies' in title else 'math_science' if 'Maths' in title else ''
            for url, kind in ((question_url, 'question_paper'), (key_url, 'answer_key')):
                if url in seen:
                    record = seen[url]
                    if option and option not in record['listed_subject_options']:
                        record['listed_subject_options'].append(option)
                        record['subject_option'] = 'both'
                    continue
                title = f'CTET {date} Paper {paper} ' + ('question paper' if kind == 'question_paper' else 'answer key')
                record = item(url, title, PREPP, cycle, date, paper, kind,
                              subject_option=option, listed_subject_options=[option] if option else [],
                              nominal_cycle='2016-02' if date == '2016-05-08' else cycle,
                              notes='PREPP public mirror, not an official CBSE download. Some MS/SST rows reuse the same file; duplicate URLs are retained only once. ' +
                                    ('8 May 2016 was the rescheduled February CTET in Haryana, not HTET. ' if date == '2016-05-08' else '') +
                                    'Verify cover/date/set and distinguish provisional, final and coaching answer keys before scoring.')
                seen[url] = record
                output.append(record)

    for url, title in links(fetch(SEPT_KEYS), SEPT_KEYS):
        if 'drive.google.com' not in url or 'Official Answer Key Paper-' not in title:
            continue
        drive = re.search(r'(?:[?&]id=|/file/d/)([A-Za-z0-9_-]+)', url)
        if not drive:
            continue
        paper = 'II' if 'Paper-II' in title else 'I'
        output.append(item(f'https://drive.usercontent.google.com/download?id={drive[1]}&export=download&confirm=t',
                           title, SEPT_KEYS, '2016-09', '2016-09-18', paper, 'answer_key', source_url=url,
                           notes='TeachMatters labels this copy official, but its publisher provenance/finality has not been independently verified. Keep unverified_mirror until the PDF is inspected.'))

    assert len(output) == len({x['url'] for x in output}), 'Duplicate mirror URL'
    return {'checked_on': CHECKED, 'scope': 'CTET only; third-party mirrors for unavailable official archive assets',
            'sources': output, 'limitations': [
                'A catalogue label alone does not verify a paper or key. All records remain unverified_mirror until file/header checks.',
                'PREPP shares several Paper II URLs across Maths/Science and Social Studies; these are not separate independent sets.',
                '2016 key mirrors may be provisional or coaching transcriptions. Do not mark them final without publisher evidence.',
                'AglaSem December 2021 cycle runs in actual calendar dates December 2021 and January 2022; preserve both dates and cycle.',
            ]}


if __name__ == '__main__':
    result = collect()
    destination = ROOT / 'resources/09_pyq_dataset/research_ctet_mirrors.json'
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'sources': len(result['sources']),
                      'question_papers': sum(x['kind'] == 'question_paper' for x in result['sources']),
                      'answer_keys': sum(x['kind'] == 'answer_key' for x in result['sources']), 'output': str(destination)}))
