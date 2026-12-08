"""HTTP-level contract checks (no browser and no login required)."""
import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('ALGOBRIDGE_DATA_DIR', str(tmp_path))
    from backend.app import main
    importlib.reload(main)
    return TestClient(main.app), main


def make_correct(task, v, cases, engine):
    t = task['type']; expected = v['expected']
    if t == 'single_choice':return {'type':t,'option_id':expected}
    if t == 'multiple_choice':return {'type':t,'option_ids':expected}
    if t in ('matching','classification','formula_slots','algorithm_comparison','code_fill'):
        return {'type':t,'assignments':expected}
    if t == 'numeric':return {'type':t,'value':expected}
    if t == 'sequence_order':
        if isinstance(expected,list):return {'type':t,'block_ids':expected}
        case=cases[expected['case_ref']]
        idx=sorted(range(len(case['weights'])), key=lambda i:(-case['values'][i]/case['weights'][i],i))
        return {'type':t,'block_ids':[case['item_ids'][i] for i in idx]}
    if t == 'subset_selection':
        return {'type':t,'selected_item_ids':['B','C']}
    if t == 'path_pair':return {'type':t,'path_ids':['take_skip','skip_take']}
    if t == 'strategy_decision':return {'type':t,'strategy_id':'dp','reason_ids':['exact','reuse']}
    if t == 'state_prediction':
        case=cases[expected['case_ref']]
        return {'type':t,'value':engine.dp_table(case)[expected['row']][expected['capacity']]}
    raise AssertionError(t)


def session(client):
    res=client.post('/api/attempts',json={'exercise_key':'EX001'})
    assert res.status_code==201,res.text
    s=res.json()
    return s['attempt_id'], {'X-Attempt-Token':s['attempt_token']}


def test_public_does_not_leak_answers(env):
    c,m=env
    r=c.get('/api/exercises/EX001')
    assert r.status_code==200
    assert 'stages' not in r.json() and 'category' not in r.json()
    ident,h=session(c)
    state=c.get(f'/api/attempts/{ident}',headers=h).json()
    assert state['current_task']['type']=='single_choice'
    assert 'validation_config' not in json.dumps(state)
    assert 'expected' not in json.dumps(state)
    assert 'Dynamic Programming' not in json.dumps(state)
    assert c.get(f'/api/attempts/{ident}').status_code==403
    assert c.get(f'/api/attempts/{ident}/trace',headers=h).status_code==403


def test_incorrect_diagnosis_retry_and_idempotency(env):
    c,m=env
    ident,h=session(c);url=f'/api/attempts/{ident}/submissions'
    payload={'client_submission_id':'00000000-0000-4000-8000-000000000001','stage_key':'U01','task_key':'main','response':{'type':'single_choice','option_id':'fill'}}
    wrong=c.post(url,headers=h,json=payload)
    assert wrong.status_code==200
    assert wrong.json()['outcome']=='incorrect'
    assert 'EXACT_VS_UPPER_BOUND' in wrong.json()['misconception_codes']
    replay=c.post(url,headers=h,json=payload)
    assert replay.status_code==200 and replay.json()['replayed']
    assert replay.json()['submission_id']==wrong.json()['submission_id']
    altered=json.loads(json.dumps(payload));altered['response']['option_id']='value'
    assert c.post(url,headers=h,json=altered).status_code==409
    bad=json.loads(json.dumps(payload));bad['client_submission_id']='00000000-0000-4000-8000-000000000002';bad['response']['option_id']='bogus'
    assert c.post(url,headers=h,json=bad).status_code==422
    right={**payload,'client_submission_id':'00000000-0000-4000-8000-000000000003','response':{'type':'single_choice','option_id':'value'}}
    assert c.post(url,headers=h,json=right).json()['next_stage_key']=='U02'
    state=c.get(f'/api/attempts/{ident}',headers=h).json()
    assert state['progress']['wrong_submissions']==1
    assert state['stage']['stage_key']=='U02'


def test_all_15_tasks_can_complete_through_backend(env):
    c,m=env
    ident,h=session(c)
    count=0
    for st in m.STAGES:
        for task in st['public_config']['tasks']:
            state=c.get(f'/api/attempts/{ident}',headers=h).json()
            assert state['stage']['stage_key']==st['stage_key'],(count,st['stage_key'],state['stage'])
            assert state['current_task']['task_key']==task['task_key']
            rule=st['validation_config']['tasks'][task['task_key']]
            answer=make_correct(task,rule,m.EXERCISE['cases'],importlib.import_module('backend.app.engine'))
            payload={'client_submission_id':f'00000000-0000-4000-8000-{count+1:012d}',
                     'stage_key':st['stage_key'],'task_key':task['task_key'],'response':answer}
            response=c.post(f'/api/attempts/{ident}/submissions',headers=h,json=payload)
            assert response.status_code==200,response.text
            assert response.json()['accepted'],(count,st['stage_key'],response.json())
            count+=1
            if st['stage_key']=='K04' and task['task_key']=='probe_2_5':
                trace=c.get(f'/api/attempts/{ident}/trace',headers=h).json()
                assert trace['table'][2][5]==7
                assert trace['table'][3][7] is None
    assert count==15
    finished=c.get(f'/api/attempts/{ident}',headers=h).json()
    assert finished['status']=='completed'
    assert finished['progress']['completed_tasks']==15
    assert finished['progress']['first_try_correct']==15
    assert finished['progress']['first_try_attempted']==15
    trace=c.get(f'/api/attempts/{ident}/trace',headers=h).json()
    assert trace['table'][3][7]==9


def test_valid_alternative_is_accepted_and_support_is_not_correct(env):
    c,m=env
    ident,h=session(c)
    # first task: request hints, then advance with worked support
    for _ in range(2):
        r=c.post(f'/api/attempts/{ident}/hints',headers=h,json={'stage_key':'U01'})
        assert r.status_code==200
    assert r.json()['can_complete_with_support']
    support=c.post(f'/api/attempts/{ident}/support',headers=h,json={
        'client_submission_id':'f3d16189-4870-494a-8ffd-0d43a53b68c5', 'stage_key':'U01','task_key':'main'})
    assert support.status_code==200,support.text
    assert support.json()['accepted'] and support.json()['is_correct'] is False
    assert support.json()['outcome']=='completed_with_support'
    assert c.get(f'/api/attempts/{ident}',headers=h).json()['progress']['completed_with_support']==1
    # Unit test strategy alternative directly (without bypassing API progression).
    s=next(s for s in m.STAGES if s['stage_key']=='S01')
    from backend.app.engine import validate_task
    task=s['public_config']['tasks'][0]
    rule=s['validation_config']['tasks']['decision']
    val=validate_task(task,rule,{'type':'strategy_decision','strategy_id':'brute','reason_ids':['exact','exponential']},m.EXERCISE['cases'])
    assert val.outcome=='valid_alternative' and val.accepted and val.is_correct is True


def test_hints_and_task_access_are_gated(env):
    c,m=env
    ident,h=session(c)
    url=f'/api/attempts/{ident}/submissions'
    future=c.post(url,headers=h,json={'client_submission_id':'cfec2e37-f988-4886-a2d6-ab5d791959b1',
                    'stage_key':'K04','task_key':'probe_3_7','response':{'type':'state_prediction','value':9}})
    assert future.status_code==409
    assert c.post(f'/api/attempts/{ident}/hints',headers=h,json={'stage_key':'K04'}).status_code==409
    assert c.post(f'/api/attempts/{ident}/support',headers=h,json={
        'client_submission_id':'97bbeb30-7ecc-4bf3-9d30-a06219246956','stage_key':'U01','task_key':'main'}).status_code==409


def test_bundled_content_matches_previous_ex001_json_schema(env):
    from jsonschema import Draft202012Validator
    c,m=env
    schema=json.loads((m.CONTENT_PATH.parent/'exercise-stage.schema.json').read_text(encoding='utf-8'))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(m.EXERCISE)
    assert len(m.STAGES)==13
    assert m.TOTAL_TASKS==15


def test_pseudocode_fill_is_choice_only_and_private(env):
    """Structured code blanks must not accept arbitrary submitted source code."""
    c,m=env
    from backend.app.engine import InvalidResponse, validate_task
    stage=next(s for s in m.STAGES if s['stage_key']=='K03')
    task=stage['public_config']['tasks'][0]
    private=stage['validation_config']['tasks']['pseudocode']
    assert task['type']=='code_fill'
    assert 'lines' in task['config'] and len(task['config']['slots'])==3
    answer={'type':'code_fill','assignments':private['expected']}
    assert validate_task(task,private,answer,m.EXERCISE['cases']).accepted
    wrong={'type':'code_fill','assignments':{**private['expected'],'take':'reuse'}}
    grade=validate_task(task,private,wrong,m.EXERCISE['cases'])
    assert grade.outcome=='incorrect'
    assert 'DP_ITEM_REUSE_ERROR' in grade.misconceptions
    assert 'item' in grade.feedback.lower()
    with pytest.raises(InvalidResponse):
        validate_task(task,private,{'type':'code_fill','assignments':{**private['expected'],'take':'import os'}},m.EXERCISE['cases'])


def test_reduced_curriculum_has_all_seven_phases_and_unique_tasks(env):
    c,m=env
    phases=[s['phase'] for s in m.STAGES]
    assert list(dict.fromkeys(phases))==['understand','constraints','pattern','compare','strategy','skeleton','reflect']
    assert len({s['stage_key'] for s in m.STAGES})==len(m.STAGES)
    assert sum(len(s['public_config']['tasks']) for s in m.STAGES)==15
    assert m.STAGES[-1]['stage_key']=='R01'
    assert any(t['type']=='code_fill' for st in m.STAGES for t in st['public_config']['tasks'])


def test_public_trace_is_gated_by_stage_metadata(env):
    c,m=env
    aid,h=session(c)
    assert c.get(f'/api/attempts/{aid}/trace',headers=h).status_code==403
    state=c.get(f'/api/attempts/{aid}',headers=h).json()
    assert state['trace_available'] is False
    assert state['phase_ranges'][0]['key']=='understand'
    assert state['phase_ranges'][-1]['end']==len(m.STAGES)
    assert 'validation_config' not in json.dumps(state)


def test_hint_unlocks_are_per_task_not_shared_across_blanks(env):
    """A hint for C03's objective must not spill into C03's capacity task."""
    c, m = env
    aid, h = session(c)
    # Complete U01, U02 and C01 using the public API.
    for stage in m.STAGES[:3]:
        for task in stage['public_config']['tasks']:
            rule = stage['validation_config']['tasks'][task['task_key']]
            answer = make_correct(task, rule, m.EXERCISE['cases'], importlib.import_module('backend.app.engine'))
            response = c.post(f'/api/attempts/{aid}/submissions', headers=h, json={
                'client_submission_id': '00000000-0000-4000-8000-' + f'{stage["position"]:012d}',
                'stage_key': stage['stage_key'], 'task_key': task['task_key'], 'response': answer})
            assert response.status_code == 200 and response.json()['accepted']
    stage = m.STAGES[3]
    assert stage['stage_key'] == 'C03'
    c.post(f'/api/attempts/{aid}/hints',headers=h,json={'stage_key':'C03'})
    before = c.get(f'/api/attempts/{aid}',headers=h).json()
    assert len(before['stage']['hints']) == 1
    task = stage['public_config']['tasks'][0]
    rule = stage['validation_config']['tasks'][task['task_key']]
    answer = make_correct(task, rule, m.EXERCISE['cases'], importlib.import_module('backend.app.engine'))
    response = c.post(f'/api/attempts/{aid}/submissions',headers=h,json={
        'client_submission_id':'00000000-0000-4000-8000-000000000099',
        'stage_key':'C03','task_key':'objective','response':answer})
    assert response.json()['accepted']
    after = c.get(f'/api/attempts/{aid}',headers=h).json()
    assert after['current_task']['task_key']=='capacity_constraint'
    assert after['stage']['hints']==[]
    assert after['stage']['can_complete_with_support'] is False
