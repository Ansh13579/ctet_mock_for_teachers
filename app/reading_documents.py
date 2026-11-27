"""Verified chapter/section boundaries in the existing authoritative local PDFs.

Only Hindi, CDP and SST resources participate. A source title is never enough to
create a reading match: segments require readable body text and actual headings.
"""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from . import config
from .storage import connection, json_text

VERSION = 'authoritative-boundaries-v2'
SUBJECTS = {'hindi', 'cdp', 'sst'}
SUBJECT_ALIASES = {
    'cdp': 'cdp', 'child development and pedagogy': 'cdp',
    'hindi': 'hindi', 'hindi / language i and ii pedagogy': 'hindi',
    'hindi / language pedagogy': 'hindi',
    'sst': 'sst', 'social science': 'sst', 'social studies': 'sst',
}
AUTHORITY_HOSTS = {'ncert.nic.in', 'www.ncert.nic.in', 'www.nios.ac.in', 'nios.ac.in',
                   'scertharyana.gov.in', 'www.scertharyana.gov.in'}

# Some illustrated books print headings in artwork which OCR omits. These
# boundaries were checked against both the contents image (physical page 11)
# and every numbered body heading on 2026-11-24. This is an explicit review
# record for this exact file, not a page-offset heuristic for other books.
# Printed page 147 ends on physical page 159; page 160 is a skill passbook.
REVIEWED_CONTENTS = {
    ('A_H31', '9fa5bcf7b9c3900db587bcdf9b1e188dbb0bb2490fde237d3065e9af750bc422'): {
        'toc_page': 11, 'reviewed_at': '2026-11-24',
        'entries': [
            (1, 'धम चिक-चिक धम', 1, 13, 13, 25),
            (2, 'आसमान गिरा', 14, 27, 26, 39),
            (3, 'चूहा निकलकर भागा', 28, 40, 40, 52),
            (4, 'जोहड़', 41, 53, 53, 65),
            (5, 'किन्नू का पेड़', 54, 65, 66, 77),
            (6, 'आ जा बादल भैया', 66, 77, 78, 89),
            (7, 'तेंदुए का घर', 78, 91, 90, 103),
            (8, 'गिलहरी की चिट्ठी', 92, 103, 104, 115),
            (9, 'हाथी और मेंढक', 104, 117, 116, 129),
            (10, 'दो दोस्त', 118, 131, 130, 143),
            (11, 'राज्य में कितने कौए', 132, 138, 144, 150),
            (12, 'चार मित्र', 139, 147, 151, 159),
        ],
    },
}


def _normalized(text):
    return ' '.join(unicodedata.normalize('NFC', str(text)).split())


def _fingerprint(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _subject(source):
    # Only the administrator's explicit manifest subject is consulted. Source
    # prose, filenames and generic mentions of pedagogy cannot broaden scope.
    return SUBJECT_ALIASES.get(_normalized(source.get('subject', '')).casefold())


def load_sources(subjects=SUBJECTS):
    from urllib.parse import urlsplit
    allowed = set(subjects)
    if not allowed <= SUBJECTS:
        raise ValueError('Related Reading imports support Hindi, CDP and SST only.')
    manifest = json.loads((config.ROOT / 'resources/resource_manifest.json').read_text(encoding='utf-8'))
    sources = []
    for item in manifest:
        subject = _subject(item)
        if subject not in allowed or item.get('status') != 'downloaded_and_validated' or item.get('format') != 'pdf':
            continue
        if item.get('kind') not in {'reference', 'textbook'}:
            continue
        publisher = item.get('publisher', '')
        if not any(p in publisher for p in ('NIOS', 'NCERT', 'SCERT')):
            continue
        provenance = item.get('source_page') or item.get('url', '')
        parsed = urlsplit(provenance)
        if parsed.scheme != 'https' or parsed.hostname not in AUTHORITY_HOSTS:
            continue
        path = (config.ROOT / 'resources' / item['path']).resolve()
        if not path.is_relative_to((config.ROOT / 'resources').resolve()) or not path.is_file():
            continue
        if not item.get('sha256') or hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            continue
        sources.append({**item, 'reading_subject': subject})
    return sources


def _lines(page):
    if page.get('lines'):
        return [part.strip() for line in page['lines'] for part in str(line.get('text', '')).splitlines() if part.strip()]
    return [line.strip() for line in str(page.get('text', '')).splitlines() if line.strip()]


def _usable(page):
    text = page.get('text') or '\n'.join(_lines(page))
    status = page.get('status', 'success')
    return status == 'success' and len(re.findall(r'[A-Za-z\u0900-\u097f]', text)) >= 60


def _unit_heading(page):
    """NIOS body starts must contain the unit title and its introduction.

    Course maps and contents list units too; requiring this body's numbered
    introduction prevents those preliminary pages becoming invented chapters.
    """
    lines = _lines(page)
    text = '\n'.join(lines)
    for index, line in enumerate(lines):
        match = re.match(r'^UNIT\s*[-–:]?\s*(\d{1,2})\s*[-–:]?\s*(.*)$', line, re.I)
        if not match:
            continue
        number, rest = int(match[1]), match[2].strip()
        # NIOS also uses 4.1. Introduction and 5.0. Introduction. A
        # zero-only pattern would silently miss real units and merge chapters.
        if not re.search(r'\b' + str(number) + r'\.\d{1,2}\.?\s+INTRODUCTION\b', text, re.I):
            continue
        pieces = [rest] if rest else []
        for following in lines[index + 1:index + 6]:
            if re.match(r'^(?:STRUCTURE|\d+\.\d+|NOTES|BLOCK|DIPLOMA|LEARNING OBJECTIVES)', following, re.I):
                break
            if len(following) > 100 or re.search(r'[.!?।]$', following):
                break
            pieces.append(following)
        title = _normalized(' '.join(pieces))
        if len(title) >= 4 and len(title) <= 220:
            return {'number': number, 'title': title.title() if title.isupper() else title,
                    'page': page['page'], 'evidence': line}
    return None


def _unit_boundary_marker(page):
    """A plausible body unit is a barrier even if its introduction is missing."""
    lines = _lines(page)
    if not any(re.match(r'^STRUCTURE\s*:?$', line, re.I) for line in lines):
        return None
    for line in lines[:15]:
        match = re.match(r'^UNIT\s*[-–:]?\s*(\d{1,2})\s*[-–:]?\s+(.{4,220})$', line)
        if match and re.search('[A-Z]', match[2]) and not re.search('[a-z]', match[2]):
            return {'number': int(match[1]), 'page': page['page'], 'evidence': line}
    return None


def _expected_unit_numbers(pages):
    # The NIOS Block Units list describes this PDF. Its course concept map
    # describes other blocks too and must never be used as this book's TOC.
    for page in pages[:10]:
        lines = _lines(page)
        if not any(re.match(r'^(?:BLOCK\s+UNITS|CONTENTS)\s*:?$', line, re.I) for line in lines):
            continue
        numbers = {int(m[1]) for line in lines
                   if (m := re.match(r'^UNIT\s*[-–:]?\s*(\d{1,2})\b', line, re.I))}
        if numbers:
            return sorted(numbers)
    return []


def _section_headings(page):
    lines = _lines(page)
    # Drop the contents-like Structure list. A heading after the actual
    # numbered introduction is body evidence; a list before it is not.
    structure = next((i for i, line in enumerate(lines) if re.match(r'^STRUCTURE\s*:?$', line, re.I)), None)
    if structure is not None:
        # Actual introduction headings are capitals; mixed-case entries in the
        # Structure list are contents and cannot establish section evidence.
        introductions = [i for i, line in enumerate(lines) if re.match(r'^\d+\.\d+\.?\s+INTRODUCTION\b', line)]
        if introductions:
            lines = lines[introductions[-1]:]
        else:
            return []
    headings = []
    for index, line in enumerate(lines):
        match = re.match(r'^(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s+([A-Z][A-Z ,’\'():/&–-]{3,130}|[\u0900-\u097f][\u0900-\u097f\s,()–-]{3,130})$', line)
        if not match:
            continue
        title = match[2].strip()
        if title.casefold() in {'introduction', 'learning objectives', 'structure'}:
            continue
        # Continue all-cap headings broken across lines, but never prose.
        for following in lines[index + 1:index + 3]:
            if (following.isupper() and 2 <= len(following) <= 80
                    and not re.match(r'^(?:\d|NOTES|ACTIVITY|UNIT|BLOCK|CHECK)', following)):
                title += ' ' + following
            else:
                break
        headings.append({'title': _normalized(title.title() if title.isupper() else title),
                         'number': match[1], 'page': page['page'], 'evidence': line})
    return headings


def _toc_entries(pages):
    entries = []
    for page in pages[:min(15, len(pages))]:
        lines = _lines(page)
        if not any(re.search(r'^(?:CONTENTS|CONTENT|विषय\s*सूची|अनुक्रमणिका|अनुक्रम|विषय-सूची)\s*:?$', line, re.I) for line in lines):
            continue
        for line in lines:
            match = re.match(r'^([0-9०-९]{1,2})[.)\s-]+(.{3,100}?)\s+[.\s]*([0-9०-९]{1,3})\s*$', line)
            if match:
                try:
                    number, printed_page = int(match[1]), int(match[3])
                except ValueError:
                    continue
                entries.append({'number': number, 'title': _normalized(match[2]), 'printed_page': printed_page,
                                'toc_page': page['page']})
    return entries


def _reviewed_contents(source, pages):
    review = REVIEWED_CONTENTS.get((source.get('id'), source.get('sha256')))
    if not review:
        return []
    observed = {p['page'] for p in pages}
    if review['toc_page'] not in observed:
        return []
    return [{'number': n, 'title': title, 'printed_page': ps,
             'printed_page_end': pe, 'page': start, 'page_end': end,
             'evidence': f'Visually checked numbered body heading: {n}. {title}',
             'toc_verified': True, 'toc_page': review['toc_page'],
             'boundary_method': 'sha256_bound_visual_toc_and_heading_review',
             'reviewed_at': review['reviewed_at']}
            for n, title, ps, pe, start, end in review['entries'] if start in observed]


def _toc_starts(pages):
    """A contents entry becomes a boundary only when its title is seen in body."""
    result = []
    for entry in _toc_entries(pages):
        title = _normalized(entry['title']).casefold()
        matches = []
        for page in pages:
            if page['page'] <= entry['toc_page'] or not _usable(page):
                continue
            lines = _lines(page)[:10]
            for line in lines:
                candidate = re.sub(r'^[0-9०-९]+[.)\s-]+', '', _normalized(line)).casefold()
                if candidate == title:
                    matches.append(page['page'])
                    break
        if len(matches) == 1:
            result.append({**entry, 'page': matches[0], 'evidence': entry['title'], 'toc_verified': True})
    return result


def segment_pages(source, page_records):
    """Return verified units or explicitly bounded sections, never guessed units."""
    subject = source.get('reading_subject') or _subject(source)
    if subject not in SUBJECTS:
        raise ValueError('Related Reading imports support Hindi, CDP and SST only.')
    pages = sorted(page_records, key=lambda p: p['page'])
    by_page = {p['page']: p for p in pages}
    usable = {p['page'] for p in pages if _usable(p)}
    total = source.get('pages') or max(by_page, default=0)
    starts = []
    for page in pages:
        if page['page'] in usable:
            heading = _unit_heading(page)
            if heading:
                starts.append({**heading, 'toc_verified': False})
    if not starts:
        starts = _reviewed_contents(source, pages)
    if not starts:
        starts = _toc_starts(pages)
    starts.sort(key=lambda item: item['page'])
    # Repeated unit labels on different pages are ambiguous, not extra chapters.
    number_counts = Counter(s['number'] for s in starts)
    starts = [s for s in starts if number_counts[s['number']] == 1]
    markers = [m for p in pages if (m := _unit_boundary_marker(p))]
    expected_units = _expected_unit_numbers(pages)
    observed_units = {s['number'] for s in starts}
    all_headings = [heading for p in pages if p['page'] in usable for heading in _section_headings(p)]
    segments, claimed, warnings = [], set(), []
    for index, start in enumerate(starts):
        end = start.get('page_end', starts[index + 1]['page'] - 1 if index + 1 < len(starts) else total)
        barriers = [m for m in markers if start['page'] < m['page'] <= end]
        if barriers:
            end = min(m['page'] for m in barriers) - 1
        if start['number'] in expected_units:
            following = [n for n in expected_units if n > start['number']]
            if following:
                next_number = following[0]
                if next_number not in observed_units and not any(
                        m['number'] == next_number and m['page'] == end + 1 for m in markers):
                    warnings.append({'page': start['page'], 'reason':
                        'The block contents list an intervening unit whose boundary was not verified; full chapter withheld.'})
                    continue
        expected_pages = set(range(start['page'], end + 1))
        if end < start['page'] or end - start['page'] > 100 or not expected_pages <= usable:
            warnings.append({'page': start['page'], 'reason': 'Chapter boundary exists but its complete page range is not readable or not processed.'})
            continue
        text = '\n'.join(by_page[p].get('text') or '\n'.join(_lines(by_page[p])) for p in sorted(expected_pages))
        if len(text) < 200:
            continue
        segments.append({'title': start['title'], 'number': start['number'], 'page_start': start['page'],
                         'page_end': end, 'segment_type': 'chapter', 'heading_evidence': start['evidence'],
                         'toc_verified': start['toc_verified'],
                         'boundary_method': start.get('boundary_method', 'body_heading'),
                         'toc_page': start.get('toc_page'), 'reviewed_at': start.get('reviewed_at'),
                         'printed_page_start': start.get('printed_page'),
                         'printed_page_end': start.get('printed_page_end'),
                         'section_headings': [h for h in all_headings if start['page'] <= h['page'] <= end]})
        claimed.update(expected_pages)
    # A short section is useful when a full unit cannot be verified. It must be
    # introduced by an actual body heading and all displayed pages must be read.
    for heading in all_headings:
        if heading['page'] in claimed:
            continue
        next_heading = next((h['page'] for h in all_headings if h['page'] > heading['page']), total + 1)
        end = min(heading['page'] + 2, next_heading - 1, total)
        expected_pages = set(range(heading['page'], end + 1))
        if not expected_pages <= usable or not expected_pages:
            continue
        if any(s['page_start'] == heading['page'] and s['segment_type'] == 'section' for s in segments):
            continue
        segments.append({'title': heading['title'], 'number': None, 'page_start': heading['page'],
                         'page_end': end, 'segment_type': 'section', 'heading_evidence': heading['evidence'],
                         'toc_verified': False, 'section_headings': [heading]})
    if not segments:
        warnings.append({'reason': 'No chapter boundary or numbered body section heading was verified. Source remains pending review.'})
    for marker in markers:
        if marker['number'] not in observed_units:
            warnings.append({'page': marker['page'], 'reason':
                'Possible body unit heading lacks sufficient introduction evidence; kept as a boundary barrier only.'})
    return {'segments': segments, 'diagnostics': {'total_pages': total, 'processed_pages': len(pages),
             'readable_pages': len(usable), 'failed_or_review_pages': sorted(set(by_page) - usable),
             'chapter_boundaries': len(starts), 'expected_unit_numbers': expected_units,
             'missing_unit_numbers': sorted(set(expected_units) - observed_units),
             'unverified_unit_markers': [m for m in markers if m['number'] not in observed_units],
             'verified_segments': len(segments), 'warnings': warnings}}


def _record(source, segment, pages):
    stamp = datetime.now(timezone.utc).isoformat()
    identifier = 'doc-' + source['id'] + '-' + source['sha256'][:10] + '-p' + str(segment['page_start'])
    match = re.search(r'\bClass\s+(\d{1,2})\b', source['title'], re.I)
    selected = [p for p in pages if segment['page_start'] <= p['page'] <= segment['page_end']]
    return {'id': identifier, 'kind': 'authoritative_reference', 'source_document_id': source['id'],
            'source_manifest_id': source['id'], 'file': 'resources/' + source['path'],
            'sha256': source['sha256'], 'subject': source['reading_subject'], 'publisher': source['publisher'],
            'book_name': source['title'], 'class_level': int(match[1]) if match else None,
            'chapter_number': segment['number'], 'chapter_title': segment['title'],
            'section_title': segment['title'] if segment['segment_type'] == 'section' else '',
            'segment_type': segment['segment_type'], 'page_start': segment['page_start'], 'page_end': segment['page_end'],
            'source_url': source.get('source_page') or source.get('url', ''), 'chapter_pdf_url': None,
            'language': source.get('language', 'English'), 'edition': 'Source edition not established',
            'verification_status': 'verified', 'verified_at': stamp,
            'verification_evidence': {'source_manifest_checked': True, 'headings_checked': True,
                'boundary_verified': True, 'toc_verified': segment['toc_verified'],
                'heading_text': segment['heading_evidence'], 'pages_checked': [p['page'] for p in selected],
                'boundary_method': segment.get('boundary_method', 'numbered_body_section'),
                'toc_page': segment.get('toc_page'), 'reviewed_at': segment.get('reviewed_at'),
                'printed_page_start': segment.get('printed_page_start'),
                'printed_page_end': segment.get('printed_page_end')},
            'section_headings': segment['section_headings'],
            'description': 'Verified ' + segment['segment_type'] + ' from an authoritative local educational resource.',
            'topics': [h['title'] for h in segment['section_headings']],
            'ocr_summary': {'methods': sorted({p.get('method', 'text') for p in selected}),
                            'all_pages_readable': all(_usable(p) for p in selected)}}


def _store(source, records, pages):
    from . import reading
    by_page = {p['page']: p for p in pages}
    with connection() as db:
        db.executescript(reading.SCHEMA)
        current = db.execute('SELECT id,payload FROM ncert_chapters').fetchall()
        for row in current:
            old = json.loads(row['payload'])
            if old.get('kind') == 'authoritative_reference' and old.get('source_document_id') == source['id']:
                reading._remove_sections(db, row['id'])
                db.execute('DELETE FROM ncert_chapters WHERE id=?', (row['id'],))
        for record in records:
            db.execute('INSERT OR REPLACE INTO ncert_chapters VALUES(?,?,?)',
                       (record['id'], json_text(record), reading._hash(record)))
            for number in range(record['page_start'], record['page_end'] + 1):
                page = by_page[number]
                content = page.get('text') or '\n'.join(_lines(page))
                # Reuse the existing splitter; these are only pieces inside one
                # verified unit/section, never a merge of unrelated chapters.
                for part_index, part in enumerate(_split_text(content)):
                    sid = record['id'] + ':p' + str(number) + ':s' + str(part_index)
                    db.execute('INSERT INTO ncert_sections VALUES(?,?,?,?,?)',
                               (sid, record['id'], number, part, _fingerprint(part)))
                    db.execute('INSERT INTO ncert_fts VALUES(?,?,?)',
                               (sid, record['id'], part))
        db.execute('DELETE FROM ncert_matches')


def _split_text(content):
    from .library import SPLITTER
    return [part for part in SPLITTER.split_text(content) if len(part.strip()) >= 60]


def _report_path():
    return config.DB.parent / 'reading_documents.json'


def _save_report(source_id, report):
    path = _report_path()
    existing = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'schema_version': 1, 'sources': {}}
    existing['sources'][source_id] = report
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def status():
    path = _report_path()
    result = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'schema_version': 1, 'sources': {}}
    reports = list(result.get('sources', {}).values())
    result['summary'] = {'sources_processed': len(reports),
        'verified_chapters': sum(r.get('chapters', 0) for r in reports),
        'verified_sections': sum(r.get('sections', 0) for r in reports),
        'processed_pages': sum(r.get('ocr', {}).get('processed_pages', 0) for r in reports),
        'readable_pages': sum(r.get('diagnostics', {}).get('readable_pages', 0) for r in reports),
        'sources_needing_review': sum(bool(r.get('diagnostics', {}).get('warnings')) for r in reports)}
    return result


def ingest_source(source_id, page_limit=None, retry=False, force=False):
    if config.is_cloud():
        raise ValueError('Import reading documents in the local administrator workspace.')
    source = next((item for item in load_sources() if item['id'] == source_id), None)
    if source is None:
        raise ValueError('The source is unavailable, changed, outside the three subjects, or lacks official provenance.')
    from .reading_ocr import extract_document, summary as ocr_summary
    extracted = extract_document(source, retry=retry, page_limit=page_limit, force=force)
    from .library import discover_sources, index_readable_pages
    with connection() as db:
        registered = db.execute('SELECT id FROM sources WHERE id=?', (source_id,)).fetchone()
    if registered is None:
        discover_sources()
    library_report = index_readable_pages(source, extracted)
    pages = extracted.get('pages', [])
    result = segment_pages(source, pages)
    records = [_record(source, segment, pages) for segment in result['segments']]
    _store(source, records, pages)
    report = {'source_id': source_id, 'subject': source['reading_subject'], 'title': source['title'],
              'source_sha256': source['sha256'], 'version': VERSION,
              'chapters': sum(r['segment_type'] == 'chapter' for r in records),
              'sections': sum(r['segment_type'] == 'section' for r in records),
              'segment_ids': [r['id'] for r in records], 'diagnostics': result['diagnostics'],
              'ocr': ocr_summary(extracted),
              'library': library_report,
              'updated_at': datetime.now(timezone.utc).isoformat()}
    _save_report(source_id, report)
    return report


def ingest_manifest(subjects=SUBJECTS, source_ids=None, page_limit=None, retry=False, force=False):
    sources = load_sources(subjects)
    if source_ids is not None:
        wanted = set(source_ids)
        sources = [s for s in sources if s['id'] in wanted]
        if wanted - {s['id'] for s in sources}:
            raise ValueError('One or more requested sources are not approved reading resources.')
    return {'sources': [ingest_source(s['id'], page_limit, retry, force) for s in sources]}
