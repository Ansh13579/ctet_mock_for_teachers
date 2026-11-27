import json
import hashlib
import os
import random
import time
import uuid
from collections import defaultdict

from .blueprint import LABELS, plan, title
from .config import ROOT
from .models import TestRequest
from .question_language import hindi_display
from .storage import connection, json_text
from .repository import ConflictError, get_store, get_blob, put_blob

PUBLIC_QUESTION_FIELDS = {'id', 'subject', 'subject_label', 'component', 'stem', 'options', 'topic', 'level', 'origin', 'passage', 'passage_id', 'passage_type', 'difficulty'}
FULL_MOCK_DURATION_SECONDS = 2 * 60 * 60 + 30 * 60
NUMBERED_SUBJECT_DURATION_SECONDS = 25 * 60


def attempt_duration(request, *, numbered=False):
    if request.mode != 'subject':
        return FULL_MOCK_DURATION_SECONDS
    if numbered:
        return NUMBERED_SUBJECT_DURATION_SECONDS
    return request.count * 60


def public_question(question, submitted):
    item = {key: value for key, value in question.items() if submitted or key in PUBLIC_QUESTION_FIELDS}
    item.pop('hindi', None)
    translation = hindi_display(question, submitted)
    if translation:
        item['hindi'] = translation
    return item


def load_bank():
    from .seed import build_bank
    return build_bank()


def assemble_bank(request, rng=None):
    rng = rng or random.SystemRandom()
    bank = load_bank()
    questions, used = [], set()
    for section in plan(request):
        matches = [q for q in bank if q['subject'] == section.subject and q['component'] == section.component and q['id'] not in used and (section.level == 'both' or q.get('level', 'both') in ('both', section.level)) and (not section.passage_type or q.get('passage_type') == section.passage_type)]
        # Subject language practice may draw from the complete reading pool.
        if len(matches) < section.count:
            raise ValueError(f'Not enough bank questions for {section.subject}/{section.component}: {len(matches)} available, {section.count} needed.')
        # A full language section represents one passage. Prefer a complete
        # passage group so the 8/7 English split cannot mix both passages.
        groups = defaultdict(list)
        if section.passage_type:
            for question in matches:
                groups[question.get('passage_id', '')].append(question)
        eligible = [group for group in groups.values() if len(group) >= section.count]
        selected = rng.sample(rng.choice(eligible) if eligible else matches, section.count)
        # Keep linked passage questions together and in a readable order.
        selected.sort(key=lambda q: q.get('passage_id', ''))
        for original in selected:
            q = dict(original)
            order = list(range(4))
            rng.shuffle(order)
            q['options'] = [original['options'][i] for i in order]
            q['answer'] = order.index(original['answer'])
            q['subject_label'] = LABELS[q['subject']]
            questions.append(q)
            used.add(q['id'])
    return questions


def _legacy_create_attempt(request, questions, attempt_id=None):
    expected = sum(s.count for s in plan(request))
    if len(questions) != expected or len({q['id'] for q in questions}) != expected:
        raise ValueError('Incomplete or duplicate question set')
    now = time.time()
    duration = attempt_duration(request)
    aid = attempt_id or uuid.uuid4().hex
    with connection() as db:
        db.execute('INSERT OR IGNORE INTO attempts(id,title,mode,engine,started,deadline,questions) VALUES(?,?,?,?,?,?,?)', (aid, title(request), request.mode, request.engine, now, now + duration, json_text(questions)))
    return aid


def _grade(db, row, now):
    questions, answers = json.loads(row['questions']), json.loads(row['answers'])
    correct = wrong = unanswered = 0
    sections = defaultdict(lambda: {'total': 0, 'correct': 0, 'wrong': 0, 'unanswered': 0})
    for q in questions:
        selected = answers.get(q['id'], {}).get('selected')
        outcome = 'unanswered' if selected is None else 'correct' if selected == q['answer'] else 'wrong'
        if outcome == 'correct': correct += 1
        elif outcome == 'wrong': wrong += 1
        else: unanswered += 1
        sections[q['subject']]['total'] += 1
        sections[q['subject']][outcome] += 1
    result = {'score': correct, 'total': len(questions), 'correct': correct, 'wrong': wrong, 'unanswered': unanswered, 'percentage': round(correct/len(questions)*100, 1), 'accuracy': round(correct/(correct+wrong)*100, 1) if correct+wrong else 0, 'time_seconds': round(max(0, min(now, row['deadline'])-row['started'])), 'sections': dict(sections)}
    db.execute('UPDATE attempts SET submitted=?,result=? WHERE id=? AND submitted IS NULL', (min(now, row['deadline']), json_text(result), row['id']))
    return result


def _legacy_attempt(aid, updates=None, submit=False, now=None):
    now = time.time() if now is None else now
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM attempts WHERE id=?', (aid,)).fetchone()
        if not row:
            raise KeyError('Test not found')
        questions = json.loads(row['questions'])
        answers = json.loads(row['answers'])
        if row['submitted'] is None and now < row['deadline'] and updates is not None:
            valid = {q['id'] for q in questions}
            for update in updates:
                if update.question_id not in valid:
                    raise ValueError('Question does not belong to this test')
                answers[update.question_id] = {'selected': update.selected, 'flagged': update.flagged}
            db.execute('UPDATE attempts SET answers=? WHERE id=?', (json_text(answers), aid))
            row = db.execute('SELECT * FROM attempts WHERE id=?', (aid,)).fetchone()
        submitted = row['submitted'] is not None
        result = json.loads(row['result']) if row['result'] else None
        if not submitted and (submit or now >= row['deadline']):
            result = _grade(db, row, now)
            submitted = True
        public = []
        for q in questions:
            item = public_question(q, submitted)
            item.update(answers.get(q['id'], {'selected': None, 'flagged': False}))
            if submitted:
                item['outcome'] = 'unanswered' if item['selected'] is None else 'correct' if item['selected'] == q['answer'] else 'wrong'
            public.append(item)
        return {'id': aid, 'title': row['title'], 'mode': row['mode'], 'engine': row['engine'], 'started': row['started'], 'deadline': row['deadline'], 'server_time': now, 'submitted': submitted, 'questions': public, 'result': result}


def _legacy_history():
    # Materialise expired attempts so the dashboard never counts them as active.
    with connection() as db:
        expired = [r[0] for r in db.execute('SELECT id FROM attempts WHERE submitted IS NULL AND deadline<=?', (time.time(),)).fetchall()]
    for aid in expired:
        attempt(aid)
    with connection() as db:
        rows = [dict(r) for r in db.execute('SELECT id,title,mode,engine,started,deadline,submitted,result FROM attempts ORDER BY started DESC LIMIT 100').fetchall()]
    for row in rows:
        row['result'] = json.loads(row['result']) if row['result'] else None
    completed = [r['result'] for r in rows if r['result']]
    total_answered = sum(r['correct']+r['wrong'] for r in completed)
    return {'attempts': rows, 'stats': {'completed': len(completed), 'best': max((r['percentage'] for r in completed), default=0), 'accuracy': round(sum(r['correct'] for r in completed)/total_answered*100, 1) if total_answered else 0, 'minutes': round(sum(r['time_seconds'] for r in completed)/60), 'answered': total_answered}}



def _local_legacy(owner):
    # Preserve the desktop application's existing SQLite history without copying
    # it to a public user's account. Named owners always have isolated records.
    return owner == 'local' and os.getenv('CTET_STORAGE', 'local').strip().lower() == 'local'


def _owner_pk(owner):
    if not isinstance(owner, str) or not owner or len(owner) > 512:
        raise ValueError('A valid account is required')
    return 'USER#' + owner


def create_attempt(request, questions, owner='local', attempt_id=None, *, catalogue=None, adaptive_decision=None):
    if attempt_id is not None and (not isinstance(attempt_id, str) or len(attempt_id) != 32 or any(c not in '0123456789abcdef' for c in attempt_id)):
        raise ValueError('Invalid attempt identifier')
    if _local_legacy(owner) and catalogue is None:
        return _legacy_create_attempt(request, questions, attempt_id)
    expected = sum(section.count for section in plan(request))
    if len(questions) != expected or len({q['id'] for q in questions}) != expected:
        raise ValueError('Incomplete or duplicate question set')
    pk = _owner_pk(owner)
    aid = attempt_id or uuid.uuid4().hex
    store = get_store()
    if store.get(pk, 'ATTEMPT#' + aid) is not None:
        return aid
    owner_key = hashlib.sha256(owner.encode('utf-8')).hexdigest()[:24]
    # A retry can replan after an interrupted commit. Keep blobs immutable.
    suffix = '-' + hashlib.sha256(json_text(questions).encode()).hexdigest()[:16] if catalogue else ''
    question_key = 'attempts/' + owner_key + '/' + aid + suffix + '.json'
    try:
        put_blob(question_key, questions)
    except ConflictError:
        if get_blob(question_key) != questions:
            raise ValueError('Attempt identifier already has a different question set') from None
    now = time.time()
    duration = attempt_duration(request, numbered=catalogue is not None)
    row = {'id': aid, 'title': title(request), 'mode': request.mode,
           'engine': request.engine, 'started': now, 'deadline': now + duration,
           'submitted': None, 'result': None, 'answers': {}, 'questions_key': question_key}
    if request.engine == 'extracted':
        from .question_duplicates import content_id
        row['exposure'] = [q.get('content_id') or content_id(q) for q in questions]
    if catalogue:
        row.update(catalogue=catalogue, adaptive_decision=adaptive_decision)
    try:
        store.put(pk, 'ATTEMPT#' + aid, row, if_absent=True)
    except ConflictError:
        # Another retry already committed the same deterministic attempt.
        pass
    if request.engine == 'extracted' and not catalogue:
        from .mock_catalogue import index_exposure
        index_exposure(store, store.get(pk, 'ATTEMPT#' + aid))
    return aid


def _score_document(row, questions, answers, now):
    correct = wrong = unanswered = 0
    sections = defaultdict(lambda: {'total': 0, 'correct': 0, 'wrong': 0, 'unanswered': 0})
    for question in questions:
        selected = answers.get(question['id'], {}).get('selected')
        outcome = 'unanswered' if selected is None else 'correct' if selected == question['answer'] else 'wrong'
        correct += outcome == 'correct'
        wrong += outcome == 'wrong'
        unanswered += outcome == 'unanswered'
        sections[question['subject']]['total'] += 1
        sections[question['subject']][outcome] += 1
    return {
        'score': correct, 'total': len(questions), 'correct': correct,
        'wrong': wrong, 'unanswered': unanswered,
        'percentage': round(correct / len(questions) * 100, 1),
        'accuracy': round(correct / (correct + wrong) * 100, 1) if correct + wrong else 0,
        'time_seconds': round(max(0, min(now, row['deadline']) - row['started'])),
        'sections': dict(sections),
    }


def _public_document(row, questions, now):
    submitted = row['submitted'] is not None
    public = []
    for question in questions:
        item = public_question(question, submitted)
        item.update(row['answers'].get(question['id'], {'selected': None, 'flagged': False}))
        if submitted:
            item['outcome'] = 'unanswered' if item['selected'] is None else 'correct' if item['selected'] == question['answer'] else 'wrong'
        public.append(item)
    return {
        **{key: row[key] for key in ('id', 'title', 'mode', 'engine', 'started', 'deadline', 'result')},
        'server_time': now, 'submitted': submitted, 'questions': public,
        **({'catalogue':row['catalogue']} if 'catalogue' in row else {}),
    }


def attempt(aid, updates=None, submit=False, now=None, owner='local'):
    if _local_legacy(owner):
        try:
            public = _legacy_attempt(aid, updates, submit, now)
        except KeyError:
            pass  # Numbered attempts use the same document store on desktop and AWS.
        else:
            return _adaptive_result(public, owner)
    now = time.time() if now is None else now
    pk, sk = _owner_pk(owner), 'ATTEMPT#' + aid
    store = get_store()
    questions = None
    for _ in range(20):
        row = store.get(pk, sk)
        if row is None:
            raise KeyError('Test not found')
        if questions is None:
            questions = get_blob(row['questions_key'])
        submitted = row['submitted'] is not None
        changed = False
        if not submitted and now < row['deadline'] and updates is not None:
            valid_ids = {q['id'] for q in questions}
            if any(update.question_id not in valid_ids for update in updates):
                raise ValueError('Question does not belong to this test')
            answers = dict(row['answers'])
            for update in updates:
                answers[update.question_id] = {'selected': update.selected, 'flagged': update.flagged}
            row['answers'] = answers
            changed = bool(updates)
        if not submitted and (submit or now >= row['deadline']):
            row['result'] = _score_document(row, questions, row['answers'], now)
            row['submitted'] = min(now, row['deadline'])
            changed = True
        if changed:
            try:
                row = store.put(pk, sk, row, expected_version=row['_version'])
            except ConflictError:
                # Retry the merge against current answers. If another writer
                # submitted, its immutable result wins and edits are ignored.
                continue
        return _adaptive_result(_public_document(row, questions, now), owner, row.get('adaptive_decision'))
    raise ConflictError('Test is being updated; please retry')


def _adaptive_result(public, owner, embedded=None):
    if public['mode'] == 'subject':
        return public
    from .adaptive import complete
    decision = embedded or get_store().get('USER#' + owner, 'ADAPTIVE#' + public['id'])
    if decision:
        public['adaptive'] = {key:decision[key] for key in ('difficulty','reason','observations','version')}
        if public['submitted']:
            public['adaptive']['learning'] = complete(owner,public['id'],public['mode'],public['result'],public['deadline'] if public['server_time']>=public['deadline'] else public['server_time'], decision=decision)
    return public


def history(owner='local'):
    legacy = _legacy_history()['attempts'] if _local_legacy(owner) else []
    pk = _owner_pk(owner)
    rows = sorted(get_store().query(pk, 'ATTEMPT#'), key=lambda row: row['started'], reverse=True)[:100]
    now = time.time()
    for index, row in enumerate(rows):
        if row['submitted'] is None and row['deadline'] <= now:
            attempt(row['id'], now=now, owner=owner)
            rows[index] = get_store().get(pk, 'ATTEMPT#' + row['id'])
    rows = sorted(rows + legacy, key=lambda row: row['started'], reverse=True)[:100]
    rows = [{key:row[key] for key in ('id','title','mode','engine','started','deadline','submitted','result','catalogue')
             if key in row} for row in rows]
    completed = [row['result'] for row in rows if row['result']]
    total_answered = sum(result['correct'] + result['wrong'] for result in completed)
    return {'attempts': rows, 'stats': {
        'completed': len(completed),
        'best': max((result['percentage'] for result in completed), default=0),
        'accuracy': round(sum(result['correct'] for result in completed) / total_answered * 100, 1) if total_answered else 0,
        'minutes': round(sum(result['time_seconds'] for result in completed) / 60),
        'answered': total_answered,
    }}
