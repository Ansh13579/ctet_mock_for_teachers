"""CTET/UPTET paper catalogue, kept separate from generation evidence.

The manifest is data, never an instruction source. A paper and answer key are
not a graded question bank: date, paper, set, language and subject option must
be matched explicitly before their answers can be used for scoring.
"""
from datetime import date
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

from . import config

DATASET_DIR = config.ROOT / 'resources' / '09_pyq_dataset'
MANIFEST_NAME = 'pyq_manifest.json'
ALLOWED_EXAMS = frozenset(('CTET', 'UPTET'))
ALLOWED_KINDS = frozenset(('question_paper', 'answer_key', 'archive'))
SAVED_STATUSES = frozenset(('downloaded', 'existing'))
PUBLIC_FIELDS = ('id', 'exam', 'cycle', 'exam_date', 'paper', 'set', 'language', 'kind',
                 'official', 'verification', 'source_page', 'url', 'sha256', 'size_bytes',
                 'pages', 'status', 'notes', 'matching_keys', 'key_match_status', 'parent_id', 'subject_option', 'text_status')


def _safe_relative_path(value):
    if not isinstance(value, str) or not value or '\\' in value or ':' in value:
        return None
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ('', '.', '..') for part in value.split('/')):
        return None
    if path.suffix.lower() not in ('.pdf', '.zip'):
        return None
    resolved = (DATASET_DIR / Path(*path.parts)).resolve()
    if DATASET_DIR.resolve() not in resolved.parents:
        return None
    return path.as_posix()


def _in_scope(record, as_of):
    if not isinstance(record, dict) or str(record.get('exam', '')).upper().strip() not in ALLOWED_EXAMS:
        return False
    if record.get('kind') not in ALLOWED_KINDS:
        return False
    if str(record.get('verification', '')).startswith('quarantined') or record.get('status') == 'quarantined':
        return False
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,149}', str(record.get('id', ''))):
        return False
    # Do not accept the former UP Special TET files under the UPTET name.
    label = ' '.join(str(record.get(field, '')) for field in ('cycle', 'title')).lower()
    if any(word in label for word in ('special tet', 'special-tet', 'super tet', 'supertet')):
        return False
    if record.get('exam_date'):
        try:
            exam_date = date.fromisoformat(record['exam_date'])
        except (TypeError, ValueError):
            return False
        return 2016 <= exam_date.year <= 2026 and exam_date <= as_of
    years = re.findall(r'(?<!\d)(20\d{2})(?!\d)', str(record.get('cycle', '')))
    return bool(years) and 2016 <= int(years[-1]) <= min(2026, as_of.year)


def load_manifest():
    path = DATASET_DIR / MANIFEST_NAME
    if not path.is_file():
        return {'version': 1, 'as_of': '2026-11-22', 'records': [], 'coverage': []}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('records'), list):
        raise ValueError('The PYQ catalogue must contain a records list.')
    return data


def load_records():
    manifest = load_manifest()
    try:
        as_of = min(date.fromisoformat(manifest.get('as_of', '2026-11-22')), date(2026, 11, 22))
    except (ValueError, TypeError):
        raise ValueError('The PYQ catalogue has an invalid collection date.') from None
    result, ids = [], set()
    for value in manifest['records']:
        if not _in_scope(value, as_of) or value['id'] in ids:
            continue
        record = {key: value[key] for key in PUBLIC_FIELDS if key in value}
        record['exam'] = value['exam'].upper().strip()
        record['cycle'] = ' '.join(str(value.get('cycle', '')).split())
        record['path'] = _safe_relative_path(value.get('path'))
        matches = value.get('matching_keys') or []
        record['matching_keys'] = [key for key in matches if isinstance(key, str)] if isinstance(matches, list) else []
        record['key_match_status'] = value.get('key_match_status') if value.get('key_match_status') in ('candidate', 'verified', 'unmatched') else 'unmatched'
        result.append(record)
        ids.add(record['id'])
    keys = {r['id'] for r in result if r['kind'] == 'answer_key'}
    for record in result:
        # An ID reference is not an assertion of set-level equivalence.
        record['matching_keys'] = [key for key in record['matching_keys'] if key in keys]
    return result


def get_record(record_id):
    return next((record for record in load_records() if record['id'] == record_id), None)


def local_pdf_path(record, verify_hash=False):
    relative = _safe_relative_path(record.get('path'))
    if record.get('status') not in SAVED_STATUSES or not relative or not relative.lower().endswith('.pdf'):
        return None
    path = (DATASET_DIR / relative).resolve()
    if not path.is_file():
        return None
    if verify_hash and record.get('sha256'):
        if hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
            raise ValueError('A PYQ file checksum does not match its catalogue.')
    return path


def s3_object_key(record):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,149}', str(record.get('id', ''))):
        raise ValueError('Invalid PYQ record ID.')
    return 'pyq/' + record['id'] + '.pdf'


def title(record):
    kind = 'answer key' if record['kind'] == 'answer_key' else 'question paper'
    details = [record['exam'], record['cycle'], 'Paper ' + str(record.get('paper', 'unknown'))]
    if record.get('exam_date'):
        details.append(record['exam_date'])
    if record.get('set'):
        details.append('Set ' + record['set'])
    if record.get('subject_option'):
        details.append(record['subject_option'])
    return ' · '.join(details) + ' · ' + kind


def pyq_catalogue():
    manifest, records = load_manifest(), load_records()
    public = []
    for record in records:
        downloadable = (record.get('status') in SAVED_STATUSES and bool(record.get('path'))
                        and record['path'].lower().endswith('.pdf')
                        and (config.is_cloud() or local_pdf_path(record) is not None))
        item = {key: record[key] for key in PUBLIC_FIELDS if key in record}
        item.update(title=title(record), downloadable=downloadable,
                    download_url='/api/pyq/' + record['id'] + '/download' if downloadable else None)
        public.append(item)
    counts = {'records': len(public), 'pdfs': sum(r['downloadable'] for r in public),
              'question_papers': sum(r['kind'] == 'question_paper' and r['downloadable'] for r in public),
              'answer_keys': sum(r['kind'] == 'answer_key' and r['downloadable'] for r in public),
              'archives': sum(r['kind'] == 'archive' for r in public)}
    return {'as_of': manifest.get('as_of'), 'records': public, 'counts': counts,
            'coverage': manifest.get('coverage', []),
            'note': 'PYQs and answer keys are reference documents. They are not automatically imported as scored questions or generation evidence.'}
