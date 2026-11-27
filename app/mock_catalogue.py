"""Numbered, per-account catalogue backed by reviewed questions and attempts."""
from collections import Counter
from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
from itertools import product
import json
import random
import time
from typing import Literal

from pydantic import Field, model_validator

from . import adaptive, exams
from .blueprint import plan
from .mock_selection import (FOCUS, SUBJECT_MOCK_QUESTIONS, TARGET_TESTS, load_pool,
                             overlap_metrics, select_test, test_questions)
from .models import TestRequest
from .question_duplicates import content_id
from .repository import ConflictError, get_blob, get_store, put_blob
from .storage import connection


class CatalogueRequest(TestRequest):
    count: Literal[10, 20, 30] = SUBJECT_MOCK_QUESTIONS
    engine: str = 'extracted'

    @model_validator(mode='after')
    def validate_catalogue(self):
        if self.engine != 'extracted' or self.force_new:
            raise ValueError('The numbered catalogue uses verified source questions.')
        if self.mode == 'subject' and self.subject not in FOCUS:
            raise ValueError('Numbered subject mocks cover Hindi, CDP and Social Studies.')
        if self.mode == 'subject' and self.count != SUBJECT_MOCK_QUESTIONS:
            raise ValueError(f'Numbered subject mocks contain exactly {SUBJECT_MOCK_QUESTIONS} questions.')
        return self


class CatalogueStart(CatalogueRequest):
    # Allow previously issued numbers 11-15 to reopen their original attempt.
    number: int = Field(ge=1, le=15)


def scope(request):
    if request.mode == 'subject':
        return f'{request.exam_type}/subject/{request.subject}/{request.count}'
    return f'{request.exam_type}/{request.mode}'


def _identifier(owner, request, number):
    return sha256(json.dumps([owner, scope(request), number]).encode()).hexdigest()[:32]


def read_pool():
    with connection() as db:
        from .question_dataset import has_dataset
        if not has_dataset(db):
            return [], {}, [], set()
        revision = tuple(db.execute("SELECT COUNT(*), MAX(updated) FROM extracted_questions WHERE status='approved'").fetchone())
        vectors = db.execute('SELECT COUNT(*), MAX(rowid) FROM question_vectors').fetchone()
        decisions = ()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='question_duplicate_decisions'").fetchone():
            decisions = tuple(tuple(r) for r in db.execute('SELECT * FROM question_duplicate_decisions ORDER BY left_id,right_id'))
        return _cached_pool(db.execute('PRAGMA database_list').fetchone()[2], revision, tuple(vectors), decisions)


@lru_cache(maxsize=3)
def _cached_pool(database, revision, vectors, decisions):
    with connection() as db:
        return load_pool(db, semantic=True)


def _current_ids(keys, clusters):
    return {clusters.get(key, key) for key in keys}


def _legacy_exposure():
    with connection() as db:
        rows = db.execute("SELECT id,started,questions FROM attempts WHERE engine='extracted'").fetchall()
    return [{'id':row['id'], 'started':row['started'],
             'exposure':[content_id(q) for q in json.loads(row['questions'])]} for row in rows]


def record_exposure(store, aid, started, keys):
    # One event per issued attempt. Replaying the start cannot add another count.
    try:
        store.put('MOCK#EXPOSURE', 'ATTEMPT#' + aid, {'started':started, 'exposure':keys}, if_absent=True)
    except ConflictError:
        pass


def global_exposure(store, clusters):
    from . import config
    rows = store.query('MOCK#EXPOSURE', 'ATTEMPT#')
    if not config.is_cloud():
        rows.extend(_legacy_exposure())
    counts, latest = Counter(), {}
    for row in rows:
        keys = _current_ids(row['exposure'], clusters)
        counts.update(keys)
        for key in keys:
            latest[key] = max(latest.get(key, 0), row['started'])
    return {key:{'global_usage_count':counts[key],'last_used_at':latest[key]} for key in counts}


def plan_inventory(request, pool, clusters, *, rows=(), global_counts=None, decision=None, reserved=None):
    """Dry-run real assembly for each available slot, stopping at the shortfall."""
    pool = [q for q in pool if (q.get('explanation') or '').strip()]
    same = {row['catalogue']['number']:row for row in rows if (row.get('catalogue') or {}).get('scope') == scope(request)}
    history = sorted(rows, key=lambda row: row['started'], reverse=True)
    previous = [_current_ids(row['exposure'], clusters) for row in same.values()]
    personal = Counter(key for row in history for key in _current_ids(row.get('exposure', []), clusters))
    other_format = set()
    for row in rows:
        other_scope = (row.get('catalogue') or {}).get('scope', '')
        if other_scope.startswith(request.exam_type + '/') and ('/subject/' in other_scope) != (request.mode == 'subject'):
            other_format.update(_current_ids(row.get('exposure', ()), clusters))
    fresh_pool = [q for q in pool if q['duplicate_cluster_id'] not in other_format
                  and other_format.isdisjoint(q.get('possible_duplicates', ()))]
    banks = (fresh_pool, pool) if len(fresh_pool) < len(pool) else (pool,)
    actual = list(previous)
    actual_seen = personal.copy()
    recent = set().union(*(_current_ids(row.get('exposure', []), clusters) for row in history[:5]))
    primary = decision['difficulty'] if decision else request.difficulty
    levels = [primary]
    if decision and primary != 'easy':
        # A complete reviewed easier set may be offered if the assigned level
        # is exhausted. Record the actual level and leave the bandit unchanged.
        levels.extend(reversed(adaptive.DIFFICULTIES[:adaptive.DIFFICULTIES.index(primary)]))
    if decision:
        levels.append('mixed')
    proposals = {}
    shortage = None
    for number in range(1, TARGET_TESTS + 1):
        if number in same:
            continue
        if reserved is not None:
            planned = reserved['slots'].get(number)
            if planned is None:
                shortage = reserved['shortage']
                break
            chosen, level = planned
        else:
            for bank, level, variant in product(banks, levels, range(3 if pool else 1)):
                try:
                    chosen = select_test(request, bank, difficulty=None if level == 'mixed' else level, previous=previous,
                                         personal=personal, recent=recent, global_counts=global_counts,
                                         rng=random.Random(f'{scope(request)}:{number}:{variant}'))
                    break
                except ValueError as exc:
                    shortage = str(exc)
            else:
                break
        shortage = None
        keys = {q['duplicate_cluster_id'] for q in chosen}
        proposals[number] = {'questions':chosen,'difficulty':level,
                             'overlap':max((len(keys & old) for old in previous), default=0),
                             'repeated':len(keys & set().union(*previous)),
                             'previously_seen':len(keys & personal.keys()),
                             'actual':{'overlap':max((len(keys & old) for old in actual), default=0),
                                       'repeated':len(keys & set().union(*actual)),
                                       'previously_seen':len(keys & actual_seen.keys())}}
        previous.append(keys)
        personal.update(keys)
        recent = keys
    return same, proposals, shortage, {'issued':overlap_metrics(actual), 'projected':overlap_metrics(previous)}


def _bank_revision(pool, request):
    # A changed approval, blueprint classification or duplicate decision must
    # invalidate unstarted sets. Issued attempts retain their original snapshot.
    entries = sorted((q['question_id'], q['content_id'], q['duplicate_cluster_id'], q['subject'], q['component'],
                      q['level'], q['difficulty'], q['topic'], q.get('passage_id'), q.get('passage_type'),
                      bool((q.get('explanation') or '').strip()), sorted(q.get('possible_duplicates', ())))
                     for q in pool if q['exam_type'] == request.exam_type)
    return sha256(json.dumps(entries, ensure_ascii=False).encode()).hexdigest()


def _reserved_plan(record, settings, pool, rows, request, clusters):
    if not record or record['settings'] != settings:
        return None
    plan = get_blob(record['blob_key'])
    attempts = {row['catalogue']['number']:row for row in rows
                if (row.get('catalogue') or {}).get('scope') == scope(request)}
    used = set().union(*(_current_ids(row['exposure'], clusters) for row in attempts.values()))
    by_id = {q['question_id']:q for q in pool}
    slots = {}
    for value, slot in plan['slots'].items():
        number = int(value)
        if number in attempts:
            continue
        questions = []
        for qid in slot['ids']:
            q = by_id.get(qid)
            if not q or q['duplicate_cluster_id'] in used or not used.isdisjoint(q.get('possible_duplicates', ())):
                return None
            used.add(q['duplicate_cluster_id'])
            questions.append(q)
        slots[number] = (questions, slot['difficulty'])
    return {'slots':slots, 'shortage':plan['shortage']}


def _inventory(request, owner, store, *, reserve_number=None):
    pool, clusters, _, _ = read_pool()
    pk = 'USER#' + owner
    rows = store.query(pk, 'ATTEMPT#')
    if exams._local_legacy(owner):
        rows.extend(_legacy_exposure())
    for row in rows:
        if row.get('exposure') and row.get('_pk') and not row.get('exposure_indexed'):
            index_exposure(store, row)
        if (request.mode != 'subject' and row.get('adaptive_decision') and row['mode'] == request.mode and
                row.get('submitted') is None and row['deadline'] <= time.time()):
            exams.attempt(row['id'], owner=owner)
    decision = adaptive.select_difficulty(owner, request) if request.mode != 'subject' else None
    settings = {'bank':_bank_revision(pool, request), 'difficulty':decision['difficulty'] if decision else request.difficulty}
    plan_key = 'MOCK#PLAN#' + scope(request)
    saved = store.get(pk, plan_key)
    reserved = _reserved_plan(saved, settings, pool, rows, request, clusters)
    same, proposals, shortage, metrics = plan_inventory(request, pool, clusters, rows=rows,
                                                       decision=decision, reserved=reserved)
    if reserve_number in proposals and reserved is None:
        slots = {str(number):{'ids':[q['question_id'] for q in item['questions']], 'difficulty':item['difficulty']}
                 for number, item in proposals.items()}
        plan = {'slots':slots, 'shortage':shortage}
        digest = sha256(json.dumps(plan).encode()).hexdigest()
        owner_key = sha256(owner.encode()).hexdigest()[:24]
        blob_key = f'mock-plans/{owner_key}/{digest}.json'
        try:
            put_blob(blob_key, plan)
        except ConflictError:
            pass  # This immutable plan was already staged by a retry.
        store.put(pk, plan_key, {'settings':settings,'blob_key':blob_key},
                  if_absent=saved is None, expected_version=saved['_version'] if saved else None)
    return same, proposals, shortage, metrics, decision


def catalogue(request, owner):
    same, proposals, shortage, metrics, decision = _inventory(request, owner, get_store())
    items = []
    for number, row in same.items():
        if number > TARGET_TESTS:
            continue
        ended = row.get('submitted') is not None or row['deadline'] <= time.time()
        result = exams.attempt(row['id'], owner=owner)['result'] if ended and not row.get('result') else row.get('result')
        items.append({'number':number,'attempt_id':row['id'],'status':'completed' if ended else 'in_progress',
                      'difficulty':row['catalogue']['difficulty'],'score':result['score'] if result else None,
                      **{k:row['catalogue'][k] for k in ('overlap','repeated','previously_seen','fallback')}})
    for number, proposal in proposals.items():
        items.append({'number':number,'status':'available','difficulty':proposal['difficulty'],
                      **{k:proposal[k] for k in ('overlap','repeated','previously_seen')},
                      'fallback':bool(decision and proposal['difficulty'] != decision['difficulty'])})
    unavailable = sorted(set(range(1, TARGET_TESTS + 1)) - {item['number'] for item in items})
    return {'items':sorted(items, key=lambda item: item['number']), 'target':TARGET_TESTS,
            'questions':sum(s.count for s in plan(request)), 'duration_seconds':exams.attempt_duration(request, numbered=True),
            'attempted':len(items) - len(proposals), 'unattempted':len(proposals),
            'next_number':min(proposals, default=None), 'unavailable':unavailable,
            'shortage':shortage,'coverage':metrics,'assigned_difficulty':decision['difficulty'] if decision else None}


@contextmanager
def _starting(store, owner):
    pk, sk = 'USER#' + owner, 'MOCK#START'
    current = store.get(pk, sk)
    if current and current['until'] > time.time():
        raise ConflictError('Another numbered test is starting. Try again shortly.')
    claim = store.put(pk, sk, {'until':time.time() + 120}, if_absent=current is None,
                      expected_version=current['_version'] if current else None)
    try:
        yield
    finally:
        try:
            store.put(pk, sk, {'until':0}, expected_version=claim['_version'])
        except ConflictError:
            pass


def index_exposure(store, row):
    if not row.get('exposure') or row.get('exposure_indexed'):
        return
    record_exposure(store, row['id'], row['started'], row['exposure'])
    try:
        store.put(row['_pk'], row['_sk'], {**row, 'exposure_indexed':True}, expected_version=row['_version'])
    except ConflictError:
        pass


def start(request, owner):
    store = get_store()
    aid = _identifier(owner, request, request.number)
    pk, sk = 'USER#' + owner, 'ATTEMPT#' + aid
    with _starting(store, owner):
        existing = store.get(pk, sk)
        if existing:
            if not existing.get('exposure_indexed'):
                index_exposure(store, existing)
            return aid
        if request.number > TARGET_TESTS:
            raise ValueError(f'Choose a mock number from 1 to {TARGET_TESTS}.')
        _, proposals, shortage, _, decision = _inventory(request, owner, store, reserve_number=request.number)
        chosen = proposals.get(request.number)
        if chosen is None:
            raise ValueError(shortage or 'This numbered test has no complete reviewed question set.')
        fallback = bool(decision and chosen['difficulty'] != decision['difficulty'])
        info = {'number':request.number,'scope':scope(request),'difficulty':chosen['difficulty'],
                'fallback':fallback, **chosen['actual']}
        exams.create_attempt(request, test_questions(chosen['questions']), owner=owner, attempt_id=aid,
                             catalogue=info, adaptive_decision=None if fallback else decision)
        index_exposure(store, store.get(pk, sk))
        return aid
