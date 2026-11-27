"""SQS Lambda entry point. Duplicate deliveries never repeat completed stages."""
import json

from .jobs import enqueue, process_stage
from .library_cloud import prepare_library


def handler(event, context):
    failures = []
    for record in event.get('Records', []):
        try:
            message = json.loads(record['body'])
            prepare_library()
            row = process_stage(message['owner'], message['job_id'], int(message['stage']))
            if row['status'] == 'queued':
                enqueue(message['owner'], message['job_id'], row['stage'])
        except Exception:
            failures.append({'itemIdentifier': record['messageId']})
    return {'batchItemFailures': failures}
