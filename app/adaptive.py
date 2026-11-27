"""Constrained tabular contextual bandit for reviewed full mocks ONLY.

No simulated training. A transparent heuristic prior handles cold starts. The
policy uses per-student/per-paper reward means with bounded UCB exploration and
learns only from completed 150-question adaptive extracted-question attempts.
"""
from copy import deepcopy
import hashlib
import math
import os
import time

from .repository import get_store, ConflictError
from .models import TestRequest

ACTIONS = {0:'easy',1:'medium',2:'hard'}
DIFFICULTIES = tuple(ACTIONS.values())
FULL_MODES = {'paper1','paper2_sst','paper2_science'}
VERSION = 'contextual-ucb-v1'


def clamp(value, low=-1., high=1.):
    return min(high,max(low,value))


def build_state(records):
    # Recheck mode and total here even if the caller already filtered history.
    valid = [r for r in records if r.get('mode') in FULL_MODES and (r.get('result') or {}).get('total') == 150]
    recent = sorted(valid,key=lambda r:r.get('submitted',0))[-5:]
    if not recent:
        return {'cold_start':True,'score':None,'percentage':None,'difficulty':None,'correct':0,'incorrect':0,
                'unanswered':0,'accuracy':None,'recent_percentages':[],'trend':0.,'context':'cold'}
    last = recent[-1]
    result = last['result']
    pct = result['percentage']/100
    prior = recent[-2]['result']['percentage']/100 if len(recent)>1 else pct
    trend = clamp(pct-prior)
    band = 'low' if pct<.45 else 'target' if pct<.75 else 'high'
    direction = 'up' if trend>.05 else 'down' if trend<-.05 else 'stable'
    return {'cold_start':False,'score':result['score'],'percentage':result['percentage'],
            'difficulty':last['difficulty'],'correct':result['correct'],'incorrect':result['wrong'],
            'unanswered':result['unanswered'],'accuracy':result['accuracy'],
            'recent_percentages':[r['result']['percentage'] for r in recent], 'trend':trend,
            'context':':'.join((band,last['difficulty'],direction))}


def _policy_key(mode, exam_type):
    return 'BANDIT#'+VERSION+'#'+(exam_type+'#' if exam_type != 'CTET' else '')+mode


def _policy(owner,mode,exam_type='CTET'):
    return get_store().get('USER#'+owner,_policy_key(mode,exam_type)) or {
        'version':VERSION,'observations':0,'cells':{},'events':{},'records':[]}


def select_difficulty(owner,request,policy=None):
    if request.mode not in FULL_MODES or request.engine != 'extracted':
        raise ValueError('Adaptive difficulty is restricted to full-length extracted-question mocks.')
    policy = _policy(owner,request.mode,request.exam_type) if policy is None else policy
    state = build_state(policy['records'])
    pct = (state['percentage'] or 0)/100
    previous = DIFFICULTIES.index(state['difficulty']) if state['difficulty'] else 1
    preferred = 1 if state['cold_start'] else max(0,previous-1) if pct<.45 else min(2,previous+1) if pct>=.75 else previous
    allowed = [1] if state['cold_start'] else [a for a in ACTIONS if abs(a-previous)<=1 and (pct>=.45 or a<=previous) and (pct>=.65 or a<2)]
    if not allowed:
        allowed = [0]
    cell = policy['cells'].get(state['context'],{})
    coefficient = float(os.getenv('CTET_RL_UCB_COEFFICIENT','.20'))
    if not math.isfinite(coefficient) or not 0<=coefficient<=2:
        raise ValueError('CTET_RL_UCB_COEFFICIENT must be finite and between 0 and 2.')
    scores = {}
    for action in allowed:
        stats = cell.get(str(action),{'n':0,'sum':0.})
        # Three heuristic pseudo-observations regularize sparse real outcomes.
        prior = .25 if action==preferred else -.15
        mean = (stats['sum'] + 3*prior)/(stats['n']+3)
        exploration = coefficient * math.sqrt(math.log(2+sum(s['n'] for s in cell.values()))/(stats['n']+3))
        scores[action] = mean+exploration
    action = max(scores,key=lambda a:(scores[a],-abs(a-preferred)))
    return {'version':VERSION,'difficulty':ACTIONS[action], 'action':action,'state':state,
            'mode':request.mode,'exam_type':request.exam_type,
            'reason':'heuristic_cold_start' if state['cold_start'] else 'online_bandit_with_heuristic_prior',
            'observations':policy['observations'],'chosen_at':time.time(), 'allowed_actions':[ACTIONS[a] for a in allowed]}


def reward_for(decision,result):
    if result.get('total') != 150:
        raise ValueError('Only complete full-length results can update the policy.')
    state, action = decision['state'], decision['action']
    p = result['percentage']/100
    # Provisional difficulty offsets, NOT calibrated IRT ability estimates.
    offsets = [0.,.12,.24]
    previous = DIFFICULTIES.index(state['difficulty']) if state.get('difficulty') else action
    previous_p = state['percentage']/100 if state['percentage'] is not None else p
    ability_gain = 0. if state['cold_start'] else clamp((p+offsets[action])-(previous_p+offsets[previous]))
    targets = [.80,.68,.56]
    target_fit = clamp(1-abs(p-targets[action])/.35)
    # Repeated easy high scores incur a penalty instead of being a shortcut to
    # reward. Poor results followed by a harder assignment are also penalized.
    progression = .0
    if not state['cold_start']:
        progression = .5 if action>previous and previous_p>=.65 and p>=.45 else -.6 if action==0 and previous==0 and previous_p>=.8 else 0.
    excessive = 1. if not state['cold_start'] and action>previous and (previous_p<.45 or p<.35) else 0.
    completion = clamp((result['correct']+result['wrong'])/150,0,1)
    components = {'improvement':ability_gain,'target_fit':target_fit,'progression':progression,'excessive':excessive,'completion':completion-1}
    defaults = {'improvement':.40,'target_fit':.30,'progression':.15,'excessive':.25,'completion':.10}
    weights = {key:float(os.getenv('CTET_RL_WEIGHT_'+key.upper(),str(value))) for key,value in defaults.items()}
    if any(not math.isfinite(w) or not 0<=w<=5 for w in weights.values()):
        raise ValueError('RL reward weights must be finite values from 0 to 5.')
    reward = clamp(sum(weights[k]*v*(-1 if k=='excessive' else 1) for k,v in components.items()))
    return reward,components


def save_decision(owner,aid,decision):
    store = get_store()
    try:
        store.put('USER#'+owner,'ADAPTIVE#'+aid,decision,if_absent=True)
    except ConflictError:
        pass


def complete(owner,aid,mode,result,submitted,*,decision=None):
    if mode not in FULL_MODES or result.get('total')!=150:
        return None
    store = get_store()
    decision = decision or store.get('USER#'+owner,'ADAPTIVE#'+aid)
    if not decision or decision.get('version')!=VERSION or decision.get('mode')!=mode:
        return None
    reward,components = reward_for(decision,result)
    exam_type = decision.get('exam_type','CTET')
    pk,sk = 'USER#'+owner,_policy_key(mode,exam_type)
    for _ in range(20):
        policy = _policy(owner,mode,exam_type)
        if aid in policy['events']:
            return policy['events'][aid]
        # Bound document size without forgetting idempotency markers. This is a
        # per-student policy, so 2500 full mocks is years of daily practice.
        if len(policy['events']) >= 2500:
            return {'status':'policy_capacity_reached','reward':None}
        updated = deepcopy(policy)
        cell = updated['cells'].setdefault(decision['state']['context'],{})
        stats = cell.setdefault(str(decision['action']),{'n':0,'sum':0.})
        stats['n'] += 1
        stats['sum'] += reward
        updated['observations'] += 1
        event = {'reward':round(reward,6),'difficulty':decision['difficulty']}
        updated['events'][aid] = event
        updated['records'].append({'id':aid,'mode':mode,'difficulty':decision['difficulty'],'result':result,'submitted':submitted})
        updated['records'] = sorted(updated['records'],key=lambda r:r['submitted'])[-20:]
        try:
            store.put(pk,sk,updated,expected_version=policy.get('_version'),if_absent='_version' not in policy)
            return event
        except ConflictError:
            continue
    raise ConflictError('Adaptive policy is being updated; retry submission.')


def status(owner):
    policies = {mode:_policy(owner,mode) for mode in sorted(FULL_MODES)}
    return {'algorithm':VERSION,'trained_observations':sum(p['observations'] for p in policies.values()),
            'next':{mode:select_difficulty(owner,TestRequest(mode=mode,engine='extracted'),policies[mode]) for mode in sorted(FULL_MODES)},
            'scope':'Reviewed 150-question extracted full mocks only; subject tests never affect this policy.'}
