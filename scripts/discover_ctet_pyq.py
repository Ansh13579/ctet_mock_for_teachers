"""Catalogue official CTET paper/key links; does not download PDFs or call a model.

Only links published by ctet.nic.in are accepted. Nominal cycle and actual exam
date are separate because CBT cycles span calendar years and February 2026
includes a March examination. All offered language booklets are catalogued.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlparse

import httpx

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = 'https://ctet.nic.in/archive/'
KEYS = 'https://ctet.nic.in/previous-year-final-answer-key/'
CHECKED = '2026-11-22'
MONTHS = {'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
          'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12}
LANGUAGES = ('Assamese', 'Bengali', 'Garo', 'Gujarati', 'Kannada', 'Khasi',
             'Malayalam', 'Manipuri', 'Marathi', 'Mizo', 'Nepali', 'Odia',
             'Punjabi', 'Sanskrit', 'Tamil', 'Telugu', 'Tibetan', 'Urdu')


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items, self.href, self.label = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.href = dict(attrs).get('href')
            self.label = []

    def handle_data(self, text):
        if self.href:
            self.label.append(text)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href:
            self.items.append((self.href, ' '.join(' '.join(self.label).split())))
            self.href = None


def links(text, base):
    parser = Links()
    parser.feed(text)
    seen, output = set(), []
    for href, title in parser.items:
        url = urljoin(base, href)
        if url not in seen:
            output.append((url, title))
            seen.add(url)
    return output


def fetch(url):
    with httpx.Client(follow_redirects=True, timeout=45,
                      headers={'User-Agent': 'Mozilla/5.0 (CTET educational source catalogue)'}) as client:
        result = client.get(url)
        result.raise_for_status()
        return result.text


def cycle_from(title):
    normalized = re.sub(r'(?i)\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(\d{2})\b',
                        lambda m: f'{m[1]} 20{m[2]}', title)
    year = re.search(r'\b(20\d\d)\b', normalized)
    month = next((value for key, value in MONTHS.items() if re.search(r'(?i)\b' + key, normalized)), None)
    return f'{year[1]}-{month:02}' if year and month else ''


def actual_date(title, cycle):
    date = re.search(r'(?i)(\d{1,2})\s*(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s*(20\d\d)?', title)
    if date:
        year = int(date[3] or cycle[:4])
        return datetime(year, MONTHS[date[2][:3].lower()], int(date[1])).strftime('%Y-%m-%d')
    fixed = {'2018-12': '2018-12-09', '2019-07': '2019-07-07',
             '2019-12': '2019-12-08', '2021-01': '2021-01-31',
             '2023-08': '2023-08-20', '2024-01': '2024-01-21', '2024-07': '2024-07-07'}
    return fixed.get(cycle)


def metadata(url, title, source_page, cycle, kind):
    paper = re.search(r'(?i)(?:^|[^a-z])(?:paper|p)[\s_-]*([12])(?=$|[^a-z0-9])', title)
    set_match = re.search(r'(?i)(?:^|[^a-z])set[\s_-]*([A-Z])(?=$|[^a-z])', title)
    language = next((value for value in LANGUAGES if value.lower() in title.lower()), '')
    if 'hindi' in title.lower():
        language = 'Hindi'
    elif 'english' in title.lower():
        language = 'English'
    elif 'main' in title.lower():
        language = 'Hindi/English'
    drive = re.search(r'/file/d/([A-Za-z0-9_-]+)', url)
    download = f'https://drive.usercontent.google.com/download?id={drive[1]}&export=download&confirm=t' if drive else url
    fmt = 'zip' if drive and 'zip' in title.lower() else 'pdf' if urlparse(url).path.lower().endswith('.pdf') else 'unknown'
    notes = 'Official archive link. Match actual date, paper, booklet set, language and subject option before grading.'
    if kind == 'question_paper' and drive:
        fmt = 'zip'
        notes += ' Official-linked Google Drive archive; individual booklet metadata must be verified after extraction.'
    if 'testservices.nic.in' in url:
        fmt = 'portal'
        notes += ' Legacy NIC portal redirects to an error page as checked on 2026-11-22; no paper file available here.'
    return {'id': 'ctet-' + hashlib.sha256(url.encode()).hexdigest()[:16],
            'exam': 'CTET', 'title': title, 'cycle': cycle,
            'exam_date': actual_date(title, cycle), 'paper': {'1': 'I', '2': 'II'}.get(paper[1], 'both') if paper else 'both',
            'set': set_match[1].upper() if set_match else '', 'language': language,
            'kind': kind, 'format': fmt, 'source_page': source_page, 'url': download,
            'source_url': url, 'official': True, 'provenance': 'official_publisher',
            'checked_on': CHECKED, 'notes': notes}


def discover():
    archive = fetch(ARCHIVE)
    pages = [(url, title) for url, title in links(archive, ARCHIVE)
             if urlparse(url).hostname == 'ctet.nic.in' and re.search(r'(?i)question.paper', title)
             and re.search(r'20(?:1[6-9]|2[0-6])', title)]
    pages.append((KEYS, 'Final answer keys'))
    assets, errors = [], []
    def collect(page):
        url, title = page
        return url, title, fetch(url)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(collect, pages):
            page, title, html = result
            kind = 'answer_key' if page == KEYS else 'question_paper'
            for url, label in links(html, page):
                host = urlparse(url).hostname or ''
                if not (host == 'drive.google.com' and '/file/d/' in url or
                        host == 'cdnbbsr.s3waas.gov.in' and urlparse(url).path.lower().endswith('.pdf') or
                        host == 'testservices.nic.in' and 'DisplayQuestionPaper' in url):
                    continue
                cycle = cycle_from(label if kind == 'answer_key' else title)
                if not cycle or not 2016 <= int(cycle[:4]) <= 2026:
                    continue
                assets.append(metadata(url, label, page, cycle, kind))
    return {'checked_on': CHECKED, 'scope': 'CTET only, official publicly linked papers/keys for 2016–2026',
            'archive_page': ARCHIVE, 'keys_page': KEYS,
            'official_cycle_pages': [{'cycle': cycle_from(title), 'title': title, 'url': url} for url, title in pages if url != KEYS],
            'sources': assets, 'gaps': [
                {'cycle': '2016-02', 'status': 'not_in_current_official_archive', 'notes': 'February 2016 papers and keys need a verified archived publisher copy or a clearly labelled mirror.'},
                {'cycle': '2016-05', 'status': 'not_in_current_official_archive', 'notes': 'Some February 2016 regional rescheduled papers are circulated as May 2016; verify cover date and edition before adding.'},
                {'cycle': '2016-09', 'status': 'not_in_current_official_archive', 'notes': 'September 2016 examination confirmed by official CBSE result notice, but papers/keys absent this archive.'},
                {'cycle': '2021-12', 'status': 'legacy_paper_portal_unavailable', 'notes': 'Official paper link redirects to NIC error page; four final key PDFs remain publicly available.'},
                {'cycle': '2025', 'status': 'no_cycle_listed', 'notes': 'No 2025 paper cycle is listed in the checked official archive; do not invent one or relabel December 2024.'},
                {'cycle': '2026-after-February', 'status': 'no_later_papers_listed', 'notes': 'No later 2026 paper/key cycle is linked in the checked archive. Scheduled notices are not past papers.'},
            ], 'errors': errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'resources/09_pyq_dataset/research_ctet.json')
    args = parser.parse_args()
    result = discover()
    destination = args.output.resolve()
    if ROOT not in destination.parents:
        raise ValueError('Output must stay within the workspace')
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    counts = {kind: sum(s['kind'] == kind for s in result['sources']) for kind in ('question_paper', 'answer_key')}
    print(json.dumps({'sources': len(result['sources']), 'counts': counts, 'output': str(destination)}))


if __name__ == '__main__':
    main()
