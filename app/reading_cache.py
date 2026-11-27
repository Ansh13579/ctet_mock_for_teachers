"""Aurora cache for public chapter matches, with no student data or credentials."""
from contextlib import closing
import json
import logging
import os
import ssl
from time import monotonic

log = logging.getLogger(__name__)
DB_USER = 'abhyas_reading'
_retry_after = 0


def connect(rds, hostname, user, timeout=2):
    import certifi
    from pg8000.dbapi import connect as pg_connect

    password = rds.generate_db_auth_token(DBHostname=hostname, Port=5432, DBUsername=user)
    return pg_connect(user=user, host=hostname, database='postgres', password=password,
                      ssl_context=ssl.create_default_context(cafile=certifi.where()), timeout=timeout)


def _execute(sql, args):
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError
    from pg8000.dbapi import Error

    global _retry_after
    try:
        with closing(boto3.client('rds')) as rds:
            db = connect(rds, os.environ['CTET_READING_DB_HOST'], DB_USER)
        with closing(db), closing(db.cursor()) as cursor:
            cursor.execute(sql, args)
            row = cursor.fetchone() if cursor.description is not None else None
            db.commit()
        return True, row
    except (BotoCoreError, ClientError, Error, OSError) as exc:
        _retry_after = monotonic() + 30
        log.warning('Aurora reading cache unavailable (%s)', type(exc).__name__)
        return False, None


def lookup(key):
    if not os.getenv('CTET_READING_DB_HOST') or monotonic() < _retry_after:
        return False, None
    ready, row = _execute('SELECT payload FROM public.chapter_matches WHERE slot = %s AND cache_key = %s '
                          "AND created > now() - interval '1 hour'", (int(key[:3], 16), key))
    if row:
        try:
            items = json.loads(row[0])
            if isinstance(items, list):
                return ready, items
        except (TypeError, ValueError):
            pass
    return ready, None


def store(key, payload):
    # A hash-derived slot bounds the cache to 4096 rows, even on busy deployments.
    encoded = json.dumps(payload, ensure_ascii=False)
    if len(encoded.encode('utf-8')) <= 65536:
        _execute('INSERT INTO public.chapter_matches (slot, cache_key, payload) VALUES (%s, %s, %s) '
                 'ON CONFLICT (slot) DO UPDATE SET cache_key = excluded.cache_key, '
                 'payload = excluded.payload, created = now()', (int(key[:3], 16), key, encoded))
