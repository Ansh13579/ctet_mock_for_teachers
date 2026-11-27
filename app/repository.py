"""Small, conditional document store for local development and AWS deployment.

Mutable metadata lives in SQLite or DynamoDB. Large immutable JSON payloads live
in local files or S3, keeping full 150-question attempts below DynamoDB's item
limit. Credentials are obtained by boto3's normal provider chain, never stored.
"""
from functools import lru_cache
import json
import os
from pathlib import PurePosixPath
import re

from . import config
from .storage import connection


class ConflictError(RuntimeError):
    """A conditional write lost to another writer."""


def _payload(data):
    return {k: v for k, v in data.items() if k not in ('_version', '_sk', '_pk')}


def _validate(pk, sk, data=None):
    if not isinstance(pk, str) or not pk or len(pk.encode('utf-8')) > 2048:
        raise ValueError('Invalid document partition key')
    if not isinstance(sk, str) or not sk or len(sk.encode('utf-8')) > 1024:
        raise ValueError('Invalid document sort key')
    if data is not None:
        body = json.dumps(_payload(data), ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        if len(body.encode('utf-8')) + len(pk.encode('utf-8')) + len(sk.encode('utf-8')) > 390_000:
            raise ValueError('Document is too large; store question sets in blob storage')
        return body


def _document(pk, sk, payload, version):
    return {**json.loads(payload), '_version': int(version), '_pk': pk, '_sk': sk}


class LocalStore:
    def __init__(self):
        with connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS state_documents (pk TEXT NOT NULL, sk TEXT NOT NULL, payload TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY(pk,sk))')

    def get(self, pk, sk):
        _validate(pk, sk)
        with connection() as db:
            row = db.execute('SELECT payload,version FROM state_documents WHERE pk=? AND sk=?', (pk, sk)).fetchone()
        return _document(pk, sk, row['payload'], row['version']) if row else None

    def put(self, pk, sk, data, *, expected_version=None, if_absent=False):
        body = _validate(pk, sk, data)
        with connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT version FROM state_documents WHERE pk=? AND sk=?', (pk, sk)).fetchone()
            if if_absent and row is not None:
                raise ConflictError('Document already exists')
            if expected_version is not None and (row is None or row['version'] != expected_version):
                raise ConflictError('Document changed; retry with the current version')
            version = row['version'] + 1 if row else 1
            db.execute('INSERT INTO state_documents(pk,sk,payload,version) VALUES(?,?,?,?) ON CONFLICT(pk,sk) DO UPDATE SET payload=excluded.payload,version=excluded.version', (pk, sk, body, version))
        return _document(pk, sk, body, version)

    def query(self, pk, prefix=''):
        _validate(pk, prefix or '_')
        with connection() as db:
            rows = db.execute('SELECT sk,payload,version FROM state_documents WHERE pk=? AND substr(sk,1,?)=? ORDER BY sk', (pk, len(prefix), prefix)).fetchall()
        return [_document(pk, r['sk'], r['payload'], r['version']) for r in rows]

    def delete(self, pk, sk):
        _validate(pk, sk)
        with connection() as db:
            db.execute('DELETE FROM state_documents WHERE pk=? AND sk=?', (pk, sk))


class DynamoStore:
    def __init__(self, table):
        self.table = table

    def get(self, pk, sk):
        _validate(pk, sk)
        item = self.table.get_item(Key={'pk': pk, 'sk': sk}, ConsistentRead=True).get('Item')
        return _document(pk, sk, item['payload'], item['version']) if item else None

    def put(self, pk, sk, data, *, expected_version=None, if_absent=False):
        body = _validate(pk, sk, data)
        args = {'Key': {'pk': pk, 'sk': sk}, 'UpdateExpression': 'SET #p = :payload ADD #v :one', 'ExpressionAttributeNames': {'#p': 'payload', '#v': 'version'}, 'ExpressionAttributeValues': {':payload': body, ':one': 1}, 'ReturnValues': 'ALL_NEW'}
        if if_absent:
            args['ConditionExpression'] = 'attribute_not_exists(pk)'
        if expected_version is not None:
            args['ConditionExpression'] = (args.get('ConditionExpression', '') + ' AND ' if args.get('ConditionExpression') else '') + '#v = :expected'
            args['ExpressionAttributeValues'][':expected'] = expected_version
        try:
            item = self.table.update_item(**args)['Attributes']
        except Exception as exc:
            if getattr(exc, 'response', {}).get('Error', {}).get('Code') == 'ConditionalCheckFailedException':
                raise ConflictError('Document changed; retry with the current version') from None
            raise
        return _document(pk, sk, item['payload'], item['version'])

    def query(self, pk, prefix=''):
        from boto3.dynamodb.conditions import Key
        _validate(pk, prefix or '_')
        condition = Key('pk').eq(pk)
        if prefix:
            condition &= Key('sk').begins_with(prefix)
        args = {'KeyConditionExpression': condition, 'ConsistentRead': True}
        rows = []
        while True:
            response = self.table.query(**args)
            rows.extend(_document(pk, item['sk'], item['payload'], item['version']) for item in response.get('Items', []))
            if not response.get('LastEvaluatedKey'):
                return rows
            args['ExclusiveStartKey'] = response['LastEvaluatedKey']

    def delete(self, pk, sk):
        _validate(pk, sk)
        self.table.delete_item(Key={'pk': pk, 'sk': sk})


@lru_cache(maxsize=4)
def _dynamo_store(region, name):
    import boto3
    return DynamoStore(boto3.resource('dynamodb', region_name=region).Table(name))


def get_store():
    backend = os.getenv('CTET_STORAGE', 'local').strip().lower()
    if backend == 'local':
        return LocalStore()
    if backend != 'dynamodb':
        raise ValueError('CTET_STORAGE must be local or dynamodb')
    table = os.getenv('CTET_TABLE_NAME', '').strip()
    if not table:
        raise ValueError('CTET_TABLE_NAME is required for DynamoDB storage')
    return _dynamo_store(os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'us-east-1', table)


def _blob_key(key):
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_./-]{1,512}', key):
        raise ValueError('Invalid blob key')
    path = PurePosixPath(key)
    if path.is_absolute() or any(p in ('', '.', '..') for p in key.split('/')) or not key.endswith('.json'):
        raise ValueError('Invalid blob key')
    return 'objects/' + str(path)


@lru_cache(maxsize=4)
def _s3_client(region):
    import boto3
    return boto3.client('s3', region_name=region)


def put_blob(key, value):
    object_key = _blob_key(key)
    body = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    bucket = os.getenv('CTET_ASSETS_BUCKET', '').strip()
    if bucket:
        client = _s3_client(os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'us-east-1')
        try:
            client.put_object(Bucket=bucket, Key=object_key, Body=body, ContentType='application/json', IfNoneMatch='*')
        except Exception as exc:
            if getattr(exc, 'response', {}).get('Error', {}).get('Code') in ('PreconditionFailed', 'ConditionalRequestConflict', '412'):
                raise ConflictError('Blob already exists') from None
            raise
    else:
        if os.getenv('CTET_STORAGE', 'local').strip().lower() == 'dynamodb':
            raise ValueError('CTET_ASSETS_BUCKET is required for durable question storage')
        path = config.DB.parent / object_key
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open('xb') as stream:
                stream.write(body)
        except FileExistsError:
            raise ConflictError('Blob already exists') from None
    return key


def get_blob(key):
    object_key = _blob_key(key)
    bucket = os.getenv('CTET_ASSETS_BUCKET', '').strip()
    if bucket:
        client = _s3_client(os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'us-east-1')
        body = client.get_object(Bucket=bucket, Key=object_key)['Body'].read()
    else:
        if os.getenv('CTET_STORAGE', 'local').strip().lower() == 'dynamodb':
            raise ValueError('CTET_ASSETS_BUCKET is required for durable question storage')
        body = (config.DB.parent / object_key).read_bytes()
    return json.loads(body)
