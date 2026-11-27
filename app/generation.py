"""Durable, bounded generation jobs and a shared cache of validated question sets.

The ledger reserves a conservative allowance before enqueueing. All API instances
use conditional writes to the same monthly document, including per-user/day
counts. Failed jobs retain their allowance; successful jobs settle to measured
usage. This bounds this app's AI requests, not the rest of the AWS account bill.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import time
import uuid

from .config import generation_enabled, model_settings, setting_int
from .repository import ConflictError, get_store, get_blob, put_blob


class GenerationLimitError(ValueError):
    pass


def limits():
    return {'daily_jobs': setting_int('CTET_DAILY_GENERATION_LIMIT', 8, maximum=1000),
            'user_daily_jobs': setting_int('CTET_USER_DAILY_GENERATION_LIMIT', 2, maximum=100),
            'monthly_usd': float(os.getenv('CTET_MONTHLY_AI_BUDGET_USD', '15')),
            'job_usd': float(os.getenv('CTET_MAX_JOB_AI_USD', '0.30'))}


def _keys(now=None):
    date = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    return 'BUDGET#' + date.strftime('%Y-%m'), date.strftime('%Y-%m-%d')


def _owner_hash(owner):
    return hashlib.sha256(owner.encode()).hexdigest()[:32]


def cache_signature(request):
    # Source index hash is supplied by the offline packager. An updated index,
    # blueprint or selected model cannot silently reuse an old set.
    index_id = os.getenv('CTET_LIBRARY_SHA256')
    if not index_id:
        from .storage import connection
        with connection() as db:
            revision = db.execute('PRAGMA user_version').fetchone()[0]
            summary = tuple(db.execute('SELECT COUNT(*),MAX(id) FROM chunks').fetchone())
        index_id = f'local-{revision}-{summary}'
    value = {'mode': request.mode, 'subject': request.subject if request.mode == 'subject' else '',
             'count': request.count if request.mode == 'subject' else 150,
             'model': model_settings()['model'], 'index': index_id, 'schema': 2}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def cached_questions(request):
    rows = get_store().query('CACHE#' + cache_signature(request), 'SET#')
    if not rows:
        return None
    # Choose a set, then let the exam own a private immutable copy.
    import random
    row = random.SystemRandom().choice(rows)
    return get_blob(row['questions_key'])


def save_cached_questions(request, questions, jid):
    key = f'cache/{jid}.json'
    try:
        put_blob(key, questions)
    except ConflictError:
        pass
    get_store().put('CACHE#' + cache_signature(request), 'SET#' + jid,
                    {'questions_key': key, 'created': time.time()}, if_absent=False)
    # Small catalog for dashboard counts; no question content or answers.
    get_store().put('CACHE', 'SET#' + jid, {'signature': cache_signature(request), 'count': len(questions)})


def status(owner):
    key, day = _keys()
    row = get_store().get('SYSTEM', key) or {}
    today = row.get('days', {}).get(day, {})
    return {'enabled': generation_enabled(), 'limits': limits(), 'model': model_settings()['model'],
            'usage': {'daily_jobs': today.get('jobs', 0),
                      'user_daily_jobs': today.get('users', {}).get(_owner_hash(owner), 0),
                      'monthly_reserved_usd': row.get('reserved_usd', 0)},
            'cache_count': len(get_store().query('CACHE', 'SET#'))}


def reserve_job(owner, jid):
    if not generation_enabled():
        raise GenerationLimitError('Live generation is disabled. Choose a saved or starter test.')
    store, cap = get_store(), limits()
    if not 0 < cap['job_usd'] <= cap['monthly_usd'] <= 1000:
        raise GenerationLimitError('The AI budget is not configured safely. Generation is paused.')
    key, day = _keys()
    for _ in range(30):
        row = store.get('SYSTEM', key)
        data = row or {'reserved_usd': 0, 'days': {}, 'reservations': {}}
        if jid in data['reservations']:
            return data['reservations'][jid]
        today = data['days'].setdefault(day, {'jobs': 0, 'users': {}})
        user = _owner_hash(owner)
        if today['jobs'] >= cap['daily_jobs'] or today['users'].get(user, 0) >= cap['user_daily_jobs']:
            raise GenerationLimitError('The daily generation allowance has been reached. Saved and starter tests remain available. Allowances reset at 00:00 UTC.')
        amount = round(data['reserved_usd'] + cap['job_usd'], 6)
        if amount > cap['monthly_usd']:
            raise GenerationLimitError('The monthly AI allowance has been reached. Saved and starter tests remain available.')
        today['jobs'] += 1
        today['users'][user] = today['users'].get(user, 0) + 1
        data['reserved_usd'] = amount
        reservation = {'budget_key': key, 'usd': cap['job_usd'], 'settled': False}
        data['reservations'][jid] = reservation
        try:
            store.put('SYSTEM', key, data, expected_version=row['_version'] if row else None, if_absent=row is None)
            return reservation
        except ConflictError:
            continue
    raise GenerationLimitError('Generation is busy. Please try again shortly.')


def settle_job(jid, budget_key, charged):
    store = get_store()
    for _ in range(30):
        row = store.get('SYSTEM', budget_key)
        if not row or jid not in row.get('reservations', {}):
            return
        reservation = row['reservations'][jid]
        if reservation['settled']:
            return
        # Never release more than the reservation; an unknown failed response
        # remains charged at its pre-call upper bound.
        actual = min(reservation['usd'], max(0, charged))
        row['reserved_usd'] = round(row['reserved_usd'] - reservation['usd'] + actual, 6)
        reservation.update(settled=True, charged_usd=actual)
        try:
            store.put('SYSTEM', budget_key, row, expected_version=row['_version'])
            return
        except ConflictError:
            continue
    # Failure to release an allowance only reduces future generation capacity.


def reserve_learning_call(call_id, upper_usd):
    """Share the exam monthly ledger without using exam-job daily quotas."""
    cap = limits()
    if (not all(math.isfinite(v) for v in (upper_usd, cap['monthly_usd'], cap['job_usd']))
            or not 0 < upper_usd <= cap['job_usd'] <= cap['monthly_usd'] <= 1000):
        raise GenerationLimitError('The AI budget is not configured safely. Topic learning is paused.')
    upper_usd = math.ceil(upper_usd * 1_000_000) / 1_000_000
    key, _ = _keys()
    store = get_store()
    for _ in range(30):
        row = store.get('SYSTEM', key)
        data = row or {'reserved_usd': 0, 'days': {}, 'reservations': {}}
        if call_id in data['reservations']:
            # Request IDs are single-use; replaying an already reserved call
            # cannot invoke the model again without a new budget reservation.
            raise GenerationLimitError('This learning request has already been reserved.')
        total = round(data['reserved_usd'] + upper_usd, 6)
        if total > cap['monthly_usd']:
            raise GenerationLimitError('The monthly AI allowance has been reached. Cached lessons remain available.')
        data['reserved_usd'] = total
        reservation = {'budget_key': key, 'usd': upper_usd, 'settled': False, 'kind': 'learning'}
        data['reservations'][call_id] = reservation
        try:
            store.put('SYSTEM', key, data, expected_version=row['_version'] if row else None, if_absent=row is None)
            return reservation
        except ConflictError:
            continue
    raise GenerationLimitError('The AI budget is busy. Please try again shortly.')


def job_record(owner, jid):
    row = get_store().get('USER#' + owner, 'JOB#' + jid)
    if not row:
        raise KeyError('Generation job not found')
    return row


def job_history(owner):
    rows = get_store().query('USER#' + owner, 'JOB#')
    fields = ('id', 'status', 'progress', 'created', 'attempt_id', 'error',
              'input_tokens', 'output_tokens', 'charged_usd')
    return [{key: row[key] for key in fields if key in row}
            for row in sorted(rows, key=lambda r: r['created'], reverse=True)[:100]]


def update_job(owner, jid, changes):
    store = get_store()
    for _ in range(30):
        row = job_record(owner, jid)
        row.update(changes)
        try:
            return store.put('USER#' + owner, 'JOB#' + jid, row, expected_version=row['_version'])
        except ConflictError:
            continue
    raise GenerationLimitError('Generation is busy. Please try again shortly.')


def create_job(owner, request):
    jid = uuid.uuid4().hex
    reservation = reserve_job(owner, jid)
    get_store().put('USER#' + owner, 'JOB#' + jid,
                    {'id': jid, 'owner': owner, 'status': 'queued', 'progress': 0,
                     'message': 'Retrieving evidence from your PDFs…', 'created': time.time(),
                     'request': request.model_dump(), 'stage': 0, 'parts': [], 'charged_usd': 0,
                     'input_tokens': 0, 'output_tokens': 0, 'calls': 0, 'reservation': reservation}, if_absent=True)
    return jid


def charge_call(owner, jid, lease, amount):
    """Reserve the full possible cost BEFORE sending an inference request."""
    store = get_store()
    for _ in range(30):
        row = job_record(owner, jid)
        if row.get('lease') != lease or row['status'] != 'running':
            raise GenerationLimitError('This generation worker no longer owns the job.')
        if round(row['charged_usd'] + amount, 8) > row['reservation']['usd']:
            raise GenerationLimitError('This test reached its AI allowance. No incomplete test was published.')
        row['charged_usd'] = round(row['charged_usd'] + amount, 8)
        row['calls'] += 1
        try:
            store.put('USER#' + owner, 'JOB#' + jid, row, expected_version=row['_version'])
            return
        except ConflictError:
            continue
    raise GenerationLimitError('Generation is busy. Please try again shortly.')


def record_usage(owner, jid, upper, actual, input_tokens, output_tokens):
    store = get_store()
    for _ in range(30):
        row = job_record(owner, jid)
        row['charged_usd'] = round(row['charged_usd'] - upper + min(upper, actual), 8)
        row['input_tokens'] += input_tokens
        row['output_tokens'] += output_tokens
        try:
            store.put('USER#' + owner, 'JOB#' + jid, row, expected_version=row['_version'])
            return
        except ConflictError:
            continue
    # A retained upper bound is intentionally conservative.
