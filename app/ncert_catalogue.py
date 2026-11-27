"""Verified NCERT chapter metadata; no model-generated URLs or runtime crawling."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'resources/10_ncert_chapters'
CATALOGUE = DIRECTORY / 'catalogue.json'
OFFICIAL_HOSTS = {'ncert.nic.in', 'www.ncert.nic.in', 'epathshala.nic.in', 'www.epathshala.nic.in'}


def official_url(url, direct_pdf=False):
    if not isinstance(url, str) or len(url) > 1500 or re.search(r'[\s\\]', url):
        return False
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname not in OFFICIAL_HOSTS
                or parsed.port not in (None, 443) or parsed.username or parsed.password):
            return False
        if '..' in parsed.path.split('/'):
            return False
        return not direct_pdf or parsed.path.lower().endswith('.pdf')
    except ValueError:
        return False


def validate_record(record):
    """A verified claim needs identity and recorded PDF-content evidence."""
    if not isinstance(record, dict):
        return False
    if (not re.fullmatch(r'[a-zA-Z0-9_-]{3,100}', str(record.get('id', '')))
            or type(record.get('class_level')) is not int or not 1 <= record['class_level'] <= 12
            or record.get('subject') not in {'math','science','evs','sst','hindi','english','cdp'}
            or type(record.get('chapter_number')) is not int or not 1 <= record['chapter_number'] <= 100
            or not str(record.get('book_name','')).strip() or not str(record.get('chapter_title','')).strip()
            or not official_url(record.get('source_url'))
            or not official_url(record.get('chapter_pdf_url'), direct_pdf=True)):
        return False
    if record.get('verification_status') == 'verified':
        evidence = record.get('verification_evidence') or {}
        return bool(re.fullmatch(r'[a-f0-9]{64}', str(record.get('sha256','')))
                    and record.get('verified_at') and evidence.get('chapter_title_checked')
                    and evidence.get('contents_title_checked')
                    and evidence.get('book_identity_checked') and evidence.get('publisher_renderer_checked'))
    return record.get('verification_status') in {'unverified', 'unavailable'}


def load_catalogue(path=None):
    path = Path(path) if path is not None else CATALOGUE
    if not path.is_file():
        return {'schema_version': 1, 'chapters': [], 'coverage': {'complete': False, 'notes': ['No verified NCERT chapters have been collected.']}}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema_version') != 1 or not isinstance(data.get('chapters'), list):
        raise ValueError('Unsupported NCERT catalogue format.')
    return {**data, 'chapters': [row for row in data['chapters'] if validate_record(row)]}


def managed_file(record):
    """Only previously downloaded, unchanged chapter PDFs may be served locally."""
    if not validate_record(record) or record.get('verification_status') != 'verified':
        raise ValueError('This chapter has not been verified.')
    value = record.get('file')
    if not isinstance(value, str) or not value:
        raise ValueError('A cached chapter is unavailable.')
    path = (ROOT / value).resolve()
    if not path.is_relative_to((DIRECTORY / 'files').resolve()) or not path.is_file() or path.suffix.lower() != '.pdf':
        raise ValueError('A cached chapter is unavailable.')
    if hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
        raise ValueError('The cached chapter failed its integrity check.')
    return path


def verification_expired(record, maximum_days=90, now=None):
    try:
        stamp = datetime.fromisoformat(record['verified_at'].replace('Z', '+00:00'))
        return ((now or datetime.now(timezone.utc)) - stamp).total_seconds() > maximum_days * 86400
    except (KeyError, ValueError, TypeError):
        return True
