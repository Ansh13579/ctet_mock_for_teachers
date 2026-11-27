from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import pytest
from app import adaptive, exams
from app.models import TestRequest as MockRequest, AnswerUpdate
from app.repository import get_store


def result(percentage,total=150):
    correct=round(total*percentage/100)
    return {'percentage':percentage,'score':correct,'total':total,'correct':correct,'wrong':total-correct,
            'unanswered':0,'accuracy':percentage,'time_seconds':600,'sections':{}}


def test_cold_start_and_subject_exclusion(database):
    request=MockRequest(mode='paper1',engine='extracted')
    choice=adaptive.select_difficulty('a',request)
    assert choice['difficulty']=='medium' and choice['observations']==0 and choice['state']['cold_start']
    with pytest.raises(ValueError,match='full-length'):
        adaptive.select_difficulty('a',MockRequest(engine='extracted'))
    assert adaptive.complete('a','subject-attempt','subject',result(100,30),123) is None
    assert adaptive.build_state([{'mode':'subject','difficulty':'hard','result':result(100),'submitted':123}])['cold_start']
    assert not get_store().query('USER#a','BANDIT#')


def test_reward_difficulty_normalization_and_progression(database):
    state=adaptive.build_state([{'mode':'paper1','difficulty':'easy','result':result(90),'submitted':100}])
    decision={'state':state,'action':0}
    easy_reward,_=adaptive.reward_for(decision,result(95))
    harder_reward,_=adaptive.reward_for({**decision,'action':1},result(78))
    assert harder_reward>easy_reward
    poor=deepcopy(decision);poor['state']['percentage']=30
    penalty,components=adaptive.reward_for({**poor,'action':2},result(20))
    assert components['excessive']==1 and penalty<0
    assert -1<=penalty<=1


def test_completion_idempotent_concurrent_and_guardrails(database):
    request=MockRequest(mode='paper1',engine='extracted')
    choice=adaptive.select_difficulty('a',request)
    adaptive.save_decision('a','attempt-a',choice)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _:adaptive.complete('a','attempt-a','paper1',result(30),100),range(4)))
    status=adaptive.status('a')
    assert status['trained_observations']==1
    assert 'hard' not in status['next']['paper1']['allowed_actions']
    assert status['next']['paper2_sst']['observations']==0
    assert adaptive.status('b')['trained_observations']==0


def test_dynamodb_policy_survives_new_store_and_submission_replay(monkeypatch):
    import boto3
    from moto import mock_aws
    from app import repository
    with mock_aws():
        monkeypatch.setenv('CTET_STORAGE','dynamodb')
        monkeypatch.setenv('CTET_TABLE_NAME','adaptive-test')
        monkeypatch.setenv('AWS_DEFAULT_REGION','us-east-1')
        boto3.client('dynamodb').create_table(TableName='adaptive-test',
            KeySchema=[{'AttributeName':'pk','KeyType':'HASH'},{'AttributeName':'sk','KeyType':'RANGE'}],
            AttributeDefinitions=[{'AttributeName':k,'AttributeType':'S'} for k in ('pk','sk')],
            ProvisionedThroughput={'ReadCapacityUnits':5,'WriteCapacityUnits':5})
        repository._dynamo_store.cache_clear()
        try:
            request=MockRequest(mode='paper1',engine='extracted')
            decision=adaptive.select_difficulty('student-a',request)
            adaptive.save_decision('student-a','attempt-1',decision)
            first=adaptive.complete('student-a','attempt-1','paper1',result(80),100)
            repository._dynamo_store.cache_clear()
            assert adaptive.complete('student-a','attempt-1','paper1',result(80),100)==first
            assert adaptive.status('student-a')['trained_observations']==1
            assert adaptive.status('student-b')['trained_observations']==0
        finally:
            repository._dynamo_store.cache_clear()


@pytest.mark.parametrize('owner',['local','student-a'])
def test_exam_submit_updates_full_only_and_never_on_save(database,owner):
    request=MockRequest(mode='paper1',engine='extracted')
    questions=exams.assemble_bank(request)
    aid=exams.create_attempt(request,questions,owner=owner)
    adaptive.save_decision(owner,aid,adaptive.select_difficulty(owner,request))
    current=exams.attempt(aid,owner=owner)
    assert 'adaptive' in current and adaptive.status(owner)['trained_observations']==0
    exams.attempt(aid,owner=owner,updates=[AnswerUpdate(question_id=questions[0]['id'],selected=questions[0]['answer'])])
    assert adaptive.status(owner)['trained_observations']==0
    graded=exams.attempt(aid,owner=owner,submit=True)
    assert graded['adaptive']['learning']['reward'] is not None
    exams.attempt(aid,owner=owner,submit=True)
    assert adaptive.status(owner)['trained_observations']==1
    subject=MockRequest(engine='extracted')
    sid=exams.create_attempt(subject,exams.assemble_bank(subject),owner=owner)
    exams.attempt(sid,owner=owner,submit=True)
    assert adaptive.status(owner)['trained_observations']==1
