"""Resumable generation: one bounded draft/review batch per queue invocation."""
from dataclasses import replace
import json
import os
import time
import uuid

from .blueprint import plan
from .exams import create_attempt
from .generation import (GenerationLimitError, job_record, save_cached_questions,
                         settle_job, update_job)
from .models import TestRequest
from .repository import ConflictError, get_store, get_blob, put_blob


class JobBusy(RuntimeError):
    pass


def batches(request):
    result = []
    for section in plan(request):
        left, offset = section.count, 0
        while left:
            count = left if section.passage_type else min(5, left)
            result.append((replace(section, count=count), offset))
            offset += 1
            left -= count
    return result


def enqueue(owner, jid, stage=0):
    import boto3
    url = os.getenv('CTET_GENERATION_QUEUE_URL')
    if not url:
        raise ValueError('The generation queue is not configured.')
    boto3.client('sqs').send_message(QueueUrl=url, MessageBody=json.dumps({'owner': owner, 'job_id': jid, 'stage': stage}))


def _claim(owner, jid, stage):
    store = get_store()
    for _ in range(20):
        row = job_record(owner, jid)
        if row['status'] in ('completed', 'failed') or row['stage'] != stage:
            return None
        if row['status'] == 'running' and row.get('lease_until', 0) > time.time():
            raise JobBusy('A worker already owns this batch')
        row.update(status='running', lease=uuid.uuid4().hex, lease_until=time.time() + 1050)
        try:
            return store.put('USER#' + owner, 'JOB#' + jid, row, expected_version=row['_version'])
        except ConflictError:
            continue
    raise JobBusy('Job changed while claiming')


def process_stage(owner, jid, stage):
    row = _claim(owner, jid, stage)
    if not row:
        return job_record(owner, jid)
    request = TestRequest.model_validate(row['request'])
    stages = batches(request)
    try:
        questions = [question for key in row['parts'] for question in get_blob(key)]
        if stage < len(stages):
            part_key = f'jobs/{jid}/part-{stage}.json'
            # Recover a completed immutable batch after a crash before metadata
            # commit, without repeating the paid model calls.
            try:
                part = get_blob(part_key)
            except FileNotFoundError:
                part = None
            except Exception as exc:
                if getattr(exc, 'response', {}).get('Error', {}).get('Code') in ('NoSuchKey', '404'):
                    part = None
                else:
                    raise
            if part is None:
                from .rag import generate_questions, get_model
                section, offset = stages[stage]
                part = generate_questions(request, lambda *args: None,
                        model=get_model(owner, jid, row['lease'], request.mode), sections=[section],
                        batch_offset=offset, previous_questions=questions)
                put_blob(part_key, part)
            questions.extend(part)
            row['parts'].append(part_key)
        next_stage = stage + 1
        if next_stage >= len(stages):
            aid = create_attempt(request, questions, owner=owner, attempt_id=jid)
            save_cached_questions(request, questions, jid)
            current = job_record(owner, jid)
            update_job(owner, jid, {'status': 'completed', 'progress': 100, 'message': 'Your test is ready.',
                                  'attempt_id': aid, 'parts': row['parts'], 'lease_until': 0})
            settle_job(jid, row['reservation']['budget_key'], current['charged_usd'])
        else:
            total = sum(section.count for section, _ in stages)
            update_job(owner, jid, {'status': 'queued', 'stage': next_stage, 'parts': row['parts'],
                       'progress': round(len(questions) / total * 95), 'lease_until': 0,
                       'message': f'{len(questions)} of {total} questions grounded and checked'})
    except Exception as exc:
        # Never persist raw SDK responses, headers, prompts or credentials.
        message = str(exc)[:350] if isinstance(exc, (ValueError, GenerationLimitError)) else 'Generation could not be completed. Check model access and your library. No incomplete test was published.'
        update_job(owner, jid, {'status': 'failed', 'error': message,
                               'message': 'Generation could not be completed.', 'lease_until': 0})
    return job_record(owner, jid)


def run_local(owner, jid):
    while True:
        row = job_record(owner, jid)
        if row['status'] not in ('queued', 'running'):
            return
        process_stage(owner, jid, row['stage'])
