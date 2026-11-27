from concurrent.futures import ThreadPoolExecutor
import io
import json

import pytest

from app import repository


@pytest.fixture(autouse=True)
def local_storage(monkeypatch):
    monkeypatch.setenv('CTET_STORAGE', 'local')
    monkeypatch.delenv('CTET_ASSETS_BUCKET', raising=False)


def test_local_store_conditions_scopes_and_query(database):
    store = repository.get_store()
    assert store.get('u1', 'attempt:a') is None
    first = store.put('u1', 'attempt:a', {'count': 1, 'score': 1.5}, if_absent=True)
    assert first['_version'] == 1
    assert first['score'] == 1.5
    with pytest.raises(repository.ConflictError):
        store.put('u1', 'attempt:a', {'count': 99}, if_absent=True)
    updated = store.put('u1', 'attempt:a', {'count': 2}, expected_version=1)
    assert updated['_version'] == 2
    with pytest.raises(repository.ConflictError):
        store.put('u1', 'attempt:a', {'count': 3}, expected_version=1)
    store.put('u1', 'job:a', {'status': 'queued'})
    store.put('u2', 'attempt:a', {'count': 9})
    assert len(store.query('u1')) == 2
    assert [row['count'] for row in store.query('u1', 'attempt:')] == [2]
    assert store.get('u2', 'attempt:a')['count'] == 9
    store.delete('u1', 'attempt:a')
    assert store.get('u1', 'attempt:a') is None


def test_concurrent_conditional_updates_have_single_winner(database):
    store = repository.get_store()
    store.put('budget', 'month', {'reserved': 0}, if_absent=True)
    def reserve():
        try:
            store.put('budget', 'month', {'reserved': 1}, expected_version=1)
            return True
        except repository.ConflictError:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: reserve(), range(8)))
    assert sum(outcomes) == 1
    assert store.get('budget', 'month')['_version'] == 2


def test_large_documents_rejected_before_write(database):
    with pytest.raises(ValueError, match='too large'):
        repository.get_store().put('u', 'attempt', {'body': 'क' * 150000})


def test_local_blobs_are_immutable_and_do_not_escape_data_directory(database):
    key = repository.put_blob('attempts/test.json', [{'question': 'हिन्दी', 'answer': 2}])
    assert repository.get_blob(key)[0]['question'] == 'हिन्दी'
    assert (database.parent / 'objects' / 'attempts' / 'test.json').exists()
    with pytest.raises(repository.ConflictError):
        repository.put_blob(key, ['replacement'])
    for bad in ('../private.json', '/absolute.json', 'a/../private.json', 'a\\private.json', 'a//b.json', 'bad.txt'):
        with pytest.raises(ValueError):
            repository.put_blob(bad, {})
        with pytest.raises(ValueError):
            repository.get_blob(bad)


class ConditionalFailure(Exception):
    response = {'Error': {'Code': 'ConditionalCheckFailedException'}}


class FakeTable:
    def __init__(self):
        self.items = {}
        self.calls = []

    def get_item(self, **args):
        self.calls.append(('get', args))
        return {'Item': self.items[tuple(args['Key'].values())]} if tuple(args['Key'].values()) in self.items else {}

    def update_item(self, **args):
        self.calls.append(('update', args))
        key = tuple(args['Key'].values())
        old = self.items.get(key)
        values = args['ExpressionAttributeValues']
        condition = args.get('ConditionExpression', '')
        if 'attribute_not_exists' in condition and old or ':expected' in values and (not old or old['version'] != values[':expected']):
            raise ConditionalFailure()
        item = {**args['Key'], 'payload': values[':payload'], 'version': old['version'] + 1 if old else 1}
        self.items[key] = item
        return {'Attributes': item}

    def delete_item(self, **args):
        self.items.pop(tuple(args['Key'].values()), None)


def test_dynamo_adapter_conditions_and_json_float_roundtrip():
    table = FakeTable()
    store = repository.DynamoStore(table)
    assert store.get('u', 'a') is None
    first = store.put('u', 'a', {'score': 3.5}, if_absent=True)
    assert first['_version'] == 1
    assert store.get('u', 'a')['score'] == 3.5
    assert table.calls[-1][1]['ConsistentRead'] is True
    with pytest.raises(repository.ConflictError):
        store.put('u', 'a', {}, if_absent=True)
    updated = store.put('u', 'a', {'score': 4.5, '_version': 999}, expected_version=1)
    assert updated['_version'] == 2
    assert '_version' not in json.loads(table.items[('u', 'a')]['payload'])
    with pytest.raises(repository.ConflictError):
        store.put('u', 'a', {}, expected_version=1)


def test_dynamo_requires_table_and_durable_blob_bucket(monkeypatch):
    monkeypatch.setenv('CTET_STORAGE', 'dynamodb')
    monkeypatch.delenv('CTET_TABLE_NAME', raising=False)
    with pytest.raises(ValueError, match='CTET_TABLE_NAME'):
        repository.get_store()
    with pytest.raises(ValueError, match='CTET_ASSETS_BUCKET'):
        repository.put_blob('a.json', {})
    with pytest.raises(ValueError, match='CTET_ASSETS_BUCKET'):
        repository.get_blob('a.json')


def test_dynamo_queries_all_pages_with_consistent_reads():
    class PagedTable:
        def __init__(self):
            self.calls = []
        def query(self, **kwargs):
            self.calls.append(kwargs)
            assert kwargs['ConsistentRead'] is True
            if 'ExclusiveStartKey' not in kwargs:
                return {'Items': [{'sk': 'ATTEMPT#a', 'payload': '{"score":1}', 'version': 1}], 'LastEvaluatedKey': {'pk': 'u', 'sk': 'ATTEMPT#a'}}
            assert kwargs['ExclusiveStartKey'] == {'pk': 'u', 'sk': 'ATTEMPT#a'}
            return {'Items': [{'sk': 'ATTEMPT#b', 'payload': '{"score":2}', 'version': 2}]}
    table = PagedTable()
    rows = repository.DynamoStore(table).query('u', 'ATTEMPT#')
    assert [row['score'] for row in rows] == [1, 2]
    assert len(table.calls) == 2


def test_s3_blob_io_uses_private_json_objects(monkeypatch):
    class FakeS3:
        def __init__(self):
            self.objects = {}
        def put_object(self, **kwargs):
            assert kwargs['Bucket'] == 'private-assets'
            assert kwargs['IfNoneMatch'] == '*'
            assert kwargs['ContentType'] == 'application/json'
            self.objects[kwargs['Key']] = kwargs['Body']
        def get_object(self, **kwargs):
            return {'Body': io.BytesIO(self.objects[kwargs['Key']])}
    client = FakeS3()
    monkeypatch.setenv('CTET_ASSETS_BUCKET', 'private-assets')
    monkeypatch.setattr(repository, '_s3_client', lambda _: client)
    assert repository.put_blob('attempts/a.json', [{'answer': 1}]) == 'attempts/a.json'
    assert repository.get_blob('attempts/a.json') == [{'answer': 1}]
    assert 'objects/attempts/a.json' in client.objects


def test_moto_dynamodb_and_s3_roundtrip_conditions_and_real_pagination(monkeypatch):
    import boto3
    from moto import mock_aws
    repository._dynamo_store.cache_clear()
    repository._s3_client.cache_clear()
    with mock_aws():
        resource = boto3.resource('dynamodb', region_name='us-east-1')
        resource.create_table(TableName='ctet-test', KeySchema=[{'AttributeName': 'pk', 'KeyType': 'HASH'}, {'AttributeName': 'sk', 'KeyType': 'RANGE'}], AttributeDefinitions=[{'AttributeName': 'pk', 'AttributeType': 'S'}, {'AttributeName': 'sk', 'AttributeType': 'S'}], BillingMode='PAY_PER_REQUEST')
        s3 = boto3.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket='ctet-private-test')
        monkeypatch.setenv('CTET_STORAGE', 'dynamodb')
        monkeypatch.setenv('CTET_TABLE_NAME', 'ctet-test')
        monkeypatch.setenv('CTET_ASSETS_BUCKET', 'ctet-private-test')
        monkeypatch.setenv('AWS_REGION', 'us-east-1')
        store = repository.get_store()
        store.put('u', 'a', {'score': 1.5}, if_absent=True)
        with pytest.raises(repository.ConflictError):
            store.put('u', 'a', {'score': 5}, if_absent=True)
        store.put('u', 'a', {'score': 2.5}, expected_version=1)
        with pytest.raises(repository.ConflictError):
            store.put('u', 'a', {'score': 9}, expected_version=1)
        assert store.get('u', 'a')['score'] == 2.5
        # More than one megabyte forces DynamoDB's real paginated query path.
        for number in range(4):
            store.put('u', f'large#{number}', {'body': 'a' * 350000})
        assert len(store.query('u', 'large#')) == 4
        repository.put_blob('attempts/large.json', [{'stem': 'हिन्दी', 'answer': 3}])
        assert repository.get_blob('attempts/large.json')[0]['answer'] == 3
        with pytest.raises(repository.ConflictError):
            repository.put_blob('attempts/large.json', ['replacement'])
    repository._dynamo_store.cache_clear()
    repository._s3_client.cache_clear()
