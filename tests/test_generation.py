from concurrent.futures import ThreadPoolExecutor
import random

from langchain_core.prompts import ChatPromptTemplate
import pytest

from app import bedrock, exams, generation, jobs, rag, worker
from app.models import TestRequest as MockRequest
from app.repository import get_store, put_blob


@pytest.fixture(autouse=True)
def isolated_generation_environment(monkeypatch):
    values = {
        'CTET_STORAGE': 'local', 'CTET_MODEL_PROVIDER': 'bedrock',
        'CTET_ENABLE_GENERATION': 'true', 'CTET_BEDROCK_REGION': 'us-east-1',
        'CTET_BEDROCK_MODEL_ID': 'us.amazon.nova-lite-v1:0',
        'CTET_DAILY_GENERATION_LIMIT': '8', 'CTET_USER_DAILY_GENERATION_LIMIT': '2',
        'CTET_MONTHLY_AI_BUDGET_USD': '15', 'CTET_MAX_JOB_AI_USD': '0.30',
        'CTET_INPUT_USD_PER_MILLION': '0.10', 'CTET_OUTPUT_USD_PER_MILLION': '0.40',
        'CTET_MAX_OUTPUT_TOKENS': '1024', 'CTET_MAX_PROMPT_BYTES': '4000',
        'CTET_LIBRARY_SHA256': 'isolated-test-index',
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('CTET_ASSETS_BUCKET', raising=False)
    monkeypatch.delenv('AWS_LAMBDA_FUNCTION_NAME', raising=False)
    monkeypatch.delenv('CTET_DEPLOYMENT', raising=False)


def running_job(owner='student-a'):
    jid = generation.create_job(owner, MockRequest(engine='rag'))
    generation.update_job(owner, jid, {'status': 'running', 'lease': 'current-lease'})
    return jid


def test_daily_user_and_global_allowances_and_idempotent_reservations(database, monkeypatch):
    monkeypatch.setenv('CTET_DAILY_GENERATION_LIMIT', '3')
    monkeypatch.setenv('CTET_USER_DAILY_GENERATION_LIMIT', '1')
    first = generation.reserve_job('a', 'first')
    assert generation.reserve_job('a', 'first') == first
    with pytest.raises(generation.GenerationLimitError, match='daily'):
        generation.reserve_job('a', 'second')
    generation.reserve_job('b', 'third')
    generation.reserve_job('c', 'fourth')
    with pytest.raises(generation.GenerationLimitError, match='daily'):
        generation.reserve_job('d', 'fifth')
    assert generation.status('a')['usage'] == {'daily_jobs': 3, 'user_daily_jobs': 1, 'monthly_reserved_usd': 0.9}


def test_monthly_allowance_and_disabled_generation_fail_before_job_creation(database, monkeypatch):
    monkeypatch.setenv('CTET_MONTHLY_AI_BUDGET_USD', '0.50')
    generation.reserve_job('a', 'first')
    with pytest.raises(generation.GenerationLimitError, match='monthly'):
        generation.reserve_job('b', 'second')
    monkeypatch.setenv('CTET_ENABLE_GENERATION', 'false')
    with pytest.raises(generation.GenerationLimitError, match='disabled'):
        generation.create_job('c', MockRequest(engine='rag'))
    assert get_store().query('USER#c', 'JOB#') == []


def test_concurrent_reservations_cannot_exceed_global_daily_cap(database, monkeypatch):
    monkeypatch.setenv('CTET_DAILY_GENERATION_LIMIT', '5')
    def reserve(number):
        try:
            generation.reserve_job(f'user-{number}', f'job-{number}')
            return True
        except generation.GenerationLimitError:
            return False
    with ThreadPoolExecutor(max_workers=12) as pool:
        accepted = list(pool.map(reserve, range(12)))
    assert sum(accepted) == 5
    assert generation.status('none')['usage']['daily_jobs'] == 5
    assert generation.status('none')['usage']['monthly_reserved_usd'] == 1.5


def test_settlement_releases_only_unused_reservation_once(database):
    reservation = generation.reserve_job('a', 'first')
    generation.settle_job('first', reservation['budget_key'], 0.05)
    assert generation.status('a')['usage']['monthly_reserved_usd'] == 0.05
    generation.settle_job('first', reservation['budget_key'], 0)
    assert generation.status('a')['usage']['monthly_reserved_usd'] == 0.05


def test_per_call_budget_and_worker_lease_checked_before_charge(database):
    jid = running_job()
    with pytest.raises(generation.GenerationLimitError, match='no longer owns'):
        generation.charge_call('student-a', jid, 'old-lease', 0.01)
    with pytest.raises(generation.GenerationLimitError, match='allowance'):
        generation.charge_call('student-a', jid, 'current-lease', 0.31)
    assert generation.job_record('student-a', jid)['calls'] == 0
    generation.charge_call('student-a', jid, 'current-lease', 0.10)
    generation.record_usage('student-a', jid, 0.10, 0.02, 20, 10)
    row = generation.job_record('student-a', jid)
    assert row['charged_usd'] == 0.02 and row['calls'] == 1
    assert row['input_tokens'] == 20 and row['output_tokens'] == 10
    with pytest.raises(KeyError):
        generation.job_record('another-student', jid)


@pytest.mark.parametrize('configured,mode,expected,charge', [
    ('us.amazon.nova-lite-v1:0', 'subject', 'us.amazon.nova-lite-v1:0', 0.000009),
    ('amazon.nova-pro-v1:0', 'subject', 'amazon.nova-pro-v1:0', 0.00009),
    ('amazon.nova-pro-v1:0', 'paper1', 'amazon.nova-lite-v1:0', 0.000009),
])
def test_bedrock_reserves_before_request_and_records_actual_usage(database, monkeypatch, configured, mode, expected, charge):
    monkeypatch.setenv('CTET_BEDROCK_MODEL_ID', configured)
    monkeypatch.setenv('CTET_INPUT_USD_PER_MILLION', '0.10')
    monkeypatch.setenv('CTET_OUTPUT_USD_PER_MILLION', '0.40')
    jid = running_job()
    class Runtime:
        calls = 0
        def converse(self, **kwargs):
            self.calls += 1
            row = generation.job_record('student-a', jid)
            assert row['calls'] == 1 and row['charged_usd'] > 0
            assert kwargs['modelId'] == expected
            assert kwargs['inferenceConfig']['maxTokens'] == 1024
            return {'usage': {'inputTokens': 50, 'outputTokens': 10}, 'stopReason': 'end_turn', 'output': {'message': {'content': [{'text': '{"ok":true}'}]}}}
    runtime = Runtime()
    model = bedrock.get_bedrock_model('student-a', jid, 'current-lease', client=runtime, mode=mode)
    prompt = ChatPromptTemplate.from_messages([('system', 'Return JSON.'), ('human', 'Hello')]).invoke({})
    assert model.invoke(prompt).content == '{"ok":true}'
    assert runtime.calls == 1
    assert generation.job_record('student-a', jid)['charged_usd'] == charge


def test_missing_budget_context_or_oversized_prompt_never_calls_bedrock(database):
    class Runtime:
        def converse(self, **kwargs):
            pytest.fail('An unbudgeted request reached the model')
    prompt = ChatPromptTemplate.from_messages([('human', 'Hello')]).invoke({})
    with pytest.raises(generation.GenerationLimitError, match='budgeted'):
        bedrock.get_bedrock_model(client=Runtime()).invoke(prompt)
    jid = running_job()
    large = ChatPromptTemplate.from_messages([('human', 'x' * 5000)]).invoke({})
    with pytest.raises(generation.GenerationLimitError, match='too large'):
        bedrock.get_bedrock_model('student-a', jid, 'current-lease', client=Runtime()).invoke(large)
    assert generation.job_record('student-a', jid)['calls'] == 0


def test_unknown_or_failed_paid_response_retains_conservative_charge(database):
    jid = running_job()
    class BrokenRuntime:
        def converse(self, **kwargs):
            raise RuntimeError('upstream transport failed')
    model = bedrock.get_bedrock_model('student-a', jid, 'current-lease', client=BrokenRuntime())
    with pytest.raises(RuntimeError):
        model.invoke(ChatPromptTemplate.from_messages([('human', 'Hello')]).invoke({}))
    row = generation.job_record('student-a', jid)
    assert row['calls'] == 1 and row['charged_usd'] > 0
    assert generation.status('student-a')['usage']['monthly_reserved_usd'] == 0.3


def test_resumes_immutable_batch_without_repeating_generation_and_duplicate_stages(database, monkeypatch):
    request = MockRequest(engine='rag')
    jid = generation.create_job('learner', request)
    bank = exams.assemble_bank(request, random.Random(7))
    first_section, _ = jobs.batches(request)[0]
    recovered = [q for q in bank if q['component'] == first_section.component][:first_section.count]
    put_blob(f'jobs/{jid}/part-0.json', recovered)
    calls = []
    def generate(payload, progress, **kwargs):
        section = kwargs['sections'][0]
        used = {q['id'] for q in kwargs['previous_questions']}
        calls.append(section.component)
        return [q for q in bank if q['component'] == section.component and q['id'] not in used][:section.count]
    monkeypatch.setattr(rag, 'get_model', lambda *args: object())
    monkeypatch.setattr(rag, 'generate_questions', generate)
    first = jobs.process_stage('learner', jid, 0)
    assert calls == [] and first['stage'] == 1 and first['status'] == 'queued'
    jobs.process_stage('learner', jid, 0)
    assert calls == []
    jobs.run_local('learner', jid)
    finished = generation.job_record('learner', jid)
    assert finished['status'] == 'completed' and finished['attempt_id'] == jid
    assert len(exams.history(owner='learner')['attempts']) == 1
    call_count = len(calls)
    jobs.process_stage('learner', jid, finished['stage'])
    assert len(calls) == call_count
    monkeypatch.setenv('CTET_ENABLE_GENERATION', 'false')
    assert len(generation.cached_questions(request)) == 10
    monkeypatch.setenv('CTET_LIBRARY_SHA256', 'updated-index')
    assert generation.cached_questions(request) is None


def test_worker_retries_failed_enqueue_and_requeues_current_stage(monkeypatch):
    monkeypatch.setattr(worker, 'prepare_library', lambda: None)
    monkeypatch.setattr(worker, 'process_stage', lambda *args: {'status': 'queued', 'stage': 1})
    event = {'Records': [{'messageId': 'record-a', 'body': '{"owner":"a","job_id":"job","stage":0}'}]}
    def broken(*args):
        raise RuntimeError('queue unavailable')
    monkeypatch.setattr(worker, 'enqueue', broken)
    assert worker.handler(event, None) == {'batchItemFailures': [{'itemIdentifier': 'record-a'}]}
    queued = []
    monkeypatch.setattr(worker, 'enqueue', lambda *args: queued.append(args))
    assert worker.handler(event, None) == {'batchItemFailures': []}
    assert queued == [('a', 'job', 1)]
