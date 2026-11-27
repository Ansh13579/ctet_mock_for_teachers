"""Collect only researched CTET/UPTET PYQs; validate every saved PDF/archive.

No AWS/model calls. Research inputs preserve provenance and exact exam labels.
Missing downloads remain visible. This does not turn PDF answer tables into
question-level scoring keys: those require booklet/language/ID alignment.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import re
import shutil
import sys
from threading import Lock
from urllib.parse import parse_qs, urlencode, urlparse, urlsplit, urlunsplit, parse_qsl
import zipfile

import httpx
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / 'resources/09_pyq_dataset'
AS_OF = '2026-11-22'
SKIP_TEXT_INSPECTION = False
WRITE_LOCK = Lock()
logging.getLogger('pypdf').setLevel(logging.ERROR)


def safe_id(value):
    return re.sub(r'[^A-Za-z0-9_-]', '-', str(value))[:150]


def save_file(path, body):
    # This multi-year collection can be large. Stop an individual transfer
    # cleanly instead of filling the user's drive with a partial file.
    with WRITE_LOCK:
        if path.exists() and path.stat().st_size == len(body) and hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(body).digest():
            return
        if shutil.disk_usage(path.parent).free < len(body) + 512 * 1024**2:
            raise ValueError('Not enough free disk space to save this file; 512 MB is reserved. Free space and resume.')
        temporary = path.with_suffix(path.suffix + '.part')
        try:
            temporary.write_bytes(body)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def canonical_url(url):
    parsed = urlparse(url)
    if 'drive.google.com' in parsed.netloc or 'drive.usercontent.google.com' in parsed.netloc:
        match = re.search(r'/d/([\w-]+)', parsed.path)
        identifier = match.group(1) if match else parse_qs(parsed.query).get('id', [''])[0]
        if identifier:
            return 'drive:' + identifier
    return url


def transfer_url(url):
    canonical = canonical_url(url)
    if canonical.startswith('drive:'):
        return 'https://drive.usercontent.google.com/download?' + urlencode({'id': canonical[6:], 'export': 'download', 'confirm': 't'})
    return url


def fetch_bytes(client, url, max_bytes):
    """Handle public download servers that return a byte range instead of a file."""
    parts, size, total, offset = [], 0, None, 0
    while True:
        request_url = url
        headers = {'Accept-Encoding': 'identity'}
        if offset:
            headers['Range'] = f'bytes={offset}-'
            split = urlsplit(url)
            # Avoid reusing a cached first-range response for a later range.
            query = parse_qsl(split.query, keep_blank_values=True) + [('ctet_range', str(offset))]
            request_url = urlunsplit((split.scheme, split.netloc, split.path, urlencode(query), split.fragment))
        with client.stream('GET', request_url, headers=headers) as response:
            response.raise_for_status()
            content_range = response.headers.get('content-range', '')
            match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', content_range)
            if match:
                start, end, total = map(int, match.groups())
                if start != offset or total > max_bytes:
                    raise ValueError('Download server returned an unexpected byte range')
            elif offset:
                raise ValueError('Download server did not honor the continuation range')
            for part in response.iter_bytes():
                size += len(part)
                if size > max_bytes:
                    raise ValueError('Download exceeds the configured file-size limit')
                parts.append(part)
        if total is None or size >= total:
            return b''.join(parts)
        if size <= offset:
            raise ValueError('Incomplete ranged download')
        offset = size


def validate_pdf(body):
    if b'%PDF-' not in body[:1024] or b'%%EOF' not in body[-4096:]:
        raise ValueError('Response is not a complete PDF')
    reader = PdfReader(BytesIO(body), strict=False)
    if not len(reader.pages):
        raise ValueError('PDF has no pages')
    return reader


def metadata(record, body):
    reader = validate_pdf(body)
    samples = []
    # Official CTET archive labels already identify booklets. Text extraction on
    # every language variant is expensive and can stall on legacy font tables;
    # keep these as validated PDF documents rather than attempting OCR here.
    inspect_text = not SKIP_TEXT_INSPECTION and not (record.get('exam') == 'CTET' and record.get('official') and record.get('kind') == 'question_paper')
    for page in list(reader.pages[:1]) if inspect_text else []:
        try:
            samples.append(page.extract_text() or '')
        except Exception:
            samples.append('')
    text = '\n'.join(samples)
    result = dict(record)
    result.update(size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), pages=len(reader.pages),
                  text_status=('not_extracted' if not inspect_text else 'readable' if len(text.strip()) >= 100 else 'needs_ocr'))
    # A cancelled/special exam must never become regular UPTET by renaming it.
    if result['exam'] == 'UPTET' and re.search(r'(?i)(?:special|super)\s*[- ]?(?:up\s*)?tet|विशेष\s*शिक्षक\s*पात्रता', text):
        raise ValueError('Excluded: special/super TET is outside this collection')
    if not result.get('set'):
        match = re.search(r'(?i)(?:set|booklet\s*(?:series|code)?|series)\s*[:=.-]?\s*([A-Z])\b', text[:2500])
        if match:
            result['set'] = match.group(1).upper()
    if not result.get('exam_date'):
        match = re.search(r'(?i)(?:exam(?:ination)?\s*date|date\s*of\s*exam)\s*[:=-]?\s*(\d{1,2})[/-](\d{1,2})[/-](20\d{2})', text)
        if match:
            day, month, year = map(int, match.groups())
            try:
                result['exam_date'] = date(year, month, day).isoformat()
            except ValueError:
                pass
    if result.get('exam_date') and result['exam_date'] > AS_OF:
        raise ValueError('Excluded: examination date is after the collection date')
    return result


def in_scope(record):
    if record.get('exam') not in ('CTET', 'UPTET'):
        return False
    if str(record.get('verification', '')).startswith('quarantined') or record.get('status') == 'quarantined':
        return False
    label = ' '.join(str(record.get(k, '')) for k in ('title', 'cycle'))
    if re.search(r'(?i)\b(?:super\s*tet|special\s*tet|up\s*special)\b', label):
        return False
    exam_date = record.get('exam_date')
    years = re.findall(r'20\d{2}', exam_date or str(record.get('cycle', '')))
    return bool(years and 2016 <= int(years[0]) <= 2026 and (not exam_date or exam_date <= AS_OF))


def load_candidates(paths):
    result = []
    for path in paths:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        rows = value if isinstance(value, list) else value.get('records', value.get('candidates', value.get('sources', [])))
        for row in rows:
            if not in_scope(row):
                continue
            item = {**row}
            item.setdefault('id', safe_id(item['exam'].lower() + '-' + hashlib.sha256(item['url'].encode()).hexdigest()[:16]))
            item['id'] = safe_id(item['id'])
            item.setdefault('paper', 'unknown')
            item.setdefault('set', '')
            item.setdefault('language', '')
            item.setdefault('exam_date', None)
            item.setdefault('notes', '')
            item.setdefault('official', False)
            item.setdefault('verification', 'official' if item['official'] else 'unverified_mirror')
            item.setdefault('matching_keys', [])
            item.setdefault('key_match_status', 'unmatched')
            result.append(item)
    unique = {}
    for row in result:
        key = (row['exam'], canonical_url(row['url']), row['kind'])
        # An official publisher link takes precedence over a mirror label.
        if key not in unique or row['official']:
            unique[key] = row
    return list(unique.values())


def existing_downloads():
    result = {}
    manifest = ROOT / 'resources/resource_manifest.json'
    for row in json.loads(manifest.read_text(encoding='utf-8')):
        path = (ROOT / 'resources' / row['path']).resolve()
        if path.is_file():
            result[canonical_url(row['url'])] = path
    saved = DATASET / 'pyq_manifest.json'
    if saved.exists():
        for row in json.loads(saved.read_text(encoding='utf-8')).get('records', []):
            # Extracted members inherit their archive's source URL; they must
            # never replace the intact ZIP as the cached response for that URL.
            if row.get('path') and not row.get('parent_id'):
                path = (DATASET / row['path']).resolve()
                if DATASET in path.parents and path.is_file():
                    result[canonical_url(row['url'])] = path
    # A process may have saved an intact archive before interruption in PDF
    # inspection. Recover it from its deterministic ID without redownloading.
    for research in DATASET.glob('research_*.json'):
        for row in load_candidates([research]):
            for extension in ('.zip', '.pdf'):
                path = DATASET / 'files' / row['exam'].lower() / safe_id(row['cycle']) / (row['id'] + extension)
                if path.is_file():
                    result[canonical_url(row['url'])] = path
                    break
    return result


def infer_child(record, name):
    item = {**record, 'id': record['id'] + '-' + hashlib.sha256(name.encode()).hexdigest()[:12],
            'kind': 'question_paper', 'parent_id': record['id'], 'archive_member': name,
            'matching_keys': [], 'key_match_status': 'unmatched'}
    item.pop('path', None)
    item.pop('error', None)
    label = name.replace('_', ' ')
    if re.search(r'(?i)(?:paper|p)[ -]*(?:ii|2)\b', label):
        item['paper'] = 'II'
    elif re.search(r'(?i)(?:paper|p)[ -]*(?:i|1)\b', label):
        item['paper'] = 'I'
    match = re.search(r'\b([A-Z])\1{3}\b', name)
    if not match:
        match = re.search(r'(?i)(?:main|set)[ -]+([A-Z])\b', name)
    if match:
        item['set'] = match.group(1).upper()
    languages = ('Hindi', 'English', 'Assamese', 'Bengali', 'Garo', 'Gujarati', 'Kannada', 'Khasi', 'Malayalam', 'Manipuri', 'Marathi', 'Mizo', 'Nepali', 'Odia', 'Oriya', 'Punjabi', 'Sanskrit', 'Tamil', 'Telugu', 'Tibetan', 'Urdu')
    detected = [language for language in languages if re.search(r'(?i)\b' + language + r'\b', label)]
    if re.search(r'(?i)eng[ _-]*hin|main', label) and not detected:
        detected = ['Hindi', 'English']
    if detected:
        item['language'] = ', '.join(detected)
    item['title'] = record.get('title', record['cycle']) + ' · ' + Path(name).name
    return item


def collect_one(record, existing, max_bytes):
    item = dict(record)
    try:
        url = item['url']
        local = existing.get(canonical_url(url))
        if local:
            body = local.read_bytes()
        else:
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(90, connect=20),
                              headers={'User-Agent': 'CTET-PYQ-Archive/1.0 (educational reference collection)'}) as client:
                body = fetch_bytes(client, transfer_url(url), max_bytes)
        folder = DATASET / 'files' / item['exam'].lower() / safe_id(item['cycle'])
        folder.mkdir(parents=True, exist_ok=True)
        # ZIP members may be stored uncompressed and expose a PDF header in the
        # first kilobyte of the archive. Check ZIP magic before treating it as PDF.
        if not body.startswith(b'PK') and b'%PDF-' in body[:1024]:
            item = metadata(item, body)
            path = folder / (item['id'] + '.pdf')
            if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
                save_file(path, body)
            item.update(path=path.relative_to(DATASET).as_posix(), status='existing' if local else 'downloaded')
            return [item]
        if not body.startswith(b'PK'):
            raise ValueError('The source returned HTML or another non-PDF/non-ZIP response')
        archive = zipfile.ZipFile(BytesIO(body))
        if len(archive.infolist()) > 5000 or sum(info.file_size for info in archive.infolist()) > 2 * 1024**3:
            raise ValueError('Archive exceeds the supported extraction limits')
        if archive.testzip():
            raise ValueError('ZIP CRC validation failed')
        item['kind'] = 'archive'
        item['archive_content'] = 'question_paper'
        path = folder / (item['id'] + '.zip')
        save_file(path, body)
        item.update(path=path.relative_to(DATASET).as_posix(), status='existing' if local else 'downloaded',
                    size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), pages=0)
        children = []
        for member in archive.infolist():
            if not member.filename.lower().endswith('.pdf') or member.filename.startswith('__MACOSX'):
                continue
            if member.file_size > max_bytes:
                continue
            child = infer_child(item, member.filename)
            try:
                content = archive.read(member)
                child = metadata(child, content)
                output = folder / (child['id'] + '.pdf')
                save_file(output, content)
                child.update(path=output.relative_to(DATASET).as_posix(), status=item['status'])
            except Exception as exc:
                child.update(status='failed', path=None, error=str(exc)[:200])
            children.append(child)
        if not children:
            raise ValueError('Archive contains no usable PDF candidates')
        return [item, *children]
    except Exception as exc:
        item.update(status='failed', path=None, error=str(exc)[:220])
        return [item]


def write_manifest(records):
    # Associate compatible documents for browsing only. No question-level answer
    # mapping is asserted by a session/date match, especially for CBT question IDs.
    keys = [row for row in records if row['kind'] == 'answer_key' and row.get('path')]
    for row in records:
        if row['kind'] != 'question_paper':
            continue
        row['matching_keys'] = [key['id'] for key in keys if key['exam'] == row['exam']
            and key['cycle'] == row['cycle'] and key['paper'] in (row['paper'], 'both')
            and (not key.get('exam_date') or not row.get('exam_date') or key['exam_date'] == row['exam_date'])
            and (not key.get('subject_option') or not row.get('subject_option') or key['subject_option'] == row['subject_option'])]
        row['key_match_status'] = 'candidate' if row['matching_keys'] else 'unmatched'
    saved = DATASET / 'pyq_manifest.json'
    previous = json.loads(saved.read_text(encoding='utf-8')) if saved.exists() else {}
    data = {'version': 1, 'as_of': AS_OF, 'records': records, 'coverage': previous.get('coverage', [])}
    temporary = saved.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(saved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, action='append')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--max-file-mb', type=int, default=512)
    parser.add_argument('--diagnose', action='store_true', help='Inspect two failed transfer headers without saving files.')
    parser.add_argument('--local-only', action='store_true', help='Reuse saved files and register missing links without network requests.')
    parser.add_argument('--preserve-existing', action='store_true', help='Merge with saved catalogue entries outside the requested inputs.')
    args = parser.parse_args()
    if args.local_only:
        # Saved reference files need structural checks, not costly text/OCR
        # extraction during recovery. Network resume may inspect cover text.
        global SKIP_TEXT_INSPECTION
        SKIP_TEXT_INSPECTION = True
    DATASET.mkdir(parents=True, exist_ok=True)
    paths = args.input or list(DATASET.glob('research_*.json'))
    records = load_candidates(paths)
    if not records:
        parser.error('No in-scope researched candidates were found')
    existing = existing_downloads()
    if args.diagnose:
        old = json.loads((DATASET / 'pyq_manifest.json').read_text(encoding='utf-8'))['records']
        for row in [r for r in old if r.get('status') == 'failed'][:2]:
            with httpx.Client(follow_redirects=True, timeout=45) as client:
                response = client.get(transfer_url(row['url']))
                body = response.content
                print(json.dumps({'id': row['id'], 'status': response.status_code,
                    'length': len(body), 'type': response.headers.get('content-type'),
                    'range': response.headers.get('content-range'),
                    'pdf_header': b'%PDF-' in body[:1024], 'eof': b'%%EOF' in body[-4096:]}), flush=True)
        return
    previous = json.loads((DATASET / 'pyq_manifest.json').read_text(encoding='utf-8')) if (DATASET / 'pyq_manifest.json').exists() else {}
    candidates = {r['id'] for r in records}
    results = [r for r in previous.get('records', []) if r['id'] not in candidates and r.get('parent_id') not in candidates] if args.preserve_existing else []
    print(f'Collecting {len(records)} researched candidates. No AWS/model calls.', flush=True)
    with ThreadPoolExecutor(max_workers=max(1, min(8, args.workers))) as pool:
        ready = [row for row in records if not args.local_only or canonical_url(row['url']) in existing]
        if args.local_only:
            results.extend({**row, 'status': 'link_only', 'path': None,
                'notes': row.get('notes', '') + ' Download pending; this link has not been validated as a local file.'}
                for row in records if canonical_url(row['url']) not in existing)
        futures = {pool.submit(collect_one, row, existing, args.max_file_mb * 1024 * 1024): row for row in ready}
        for number, future in enumerate(as_completed(futures), 1):
            found = future.result()
            results.extend(found)
            write_manifest(results)
            if number % 10 == 0 or number == len(records):
                print(f'{number}/{len(records)} candidates processed; {sum(bool(row.get("path")) for row in results)} files validated', flush=True)
    write_manifest(results)
    saved = [row for row in results if row.get('path')]
    print(json.dumps({'saved_records': len(saved), 'pdfs': sum(row['kind'] != 'archive' for row in saved),
                      'archives': sum(row['kind'] == 'archive' for row in saved),
                      'failed': sum(row['status'] == 'failed' for row in results)}, indent=2), flush=True)


if __name__ == '__main__':
    main()
