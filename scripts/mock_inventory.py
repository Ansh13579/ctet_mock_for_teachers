"""Measure numbered mock capacity against the actual local reviewed index."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import config
from app.mock_catalogue import CatalogueRequest, plan_inventory
from app.mock_selection import FOCUS, TARGET_TESTS, eligible, load_pool, reviewed_plan
from app.question_dataset import has_dataset, initialize_dataset, question
from app.question_duplicates import content_id
from app.storage import connection


def grouped_counts(counter, names):
    return [dict(zip((*names,'count'), (*key,count))) for key, count in sorted(counter.items())]


def configurations():
    for exam in ('CTET','UPTET'):
        for subject in FOCUS:
            yield CatalogueRequest(exam_type=exam,subject=subject)
        for mode in ('paper1','paper2_sst','paper2_science'):
            yield CatalogueRequest(exam_type=exam,mode=mode)


def capacity(request, bank, clusters):
    bank = [q for q in bank if (q.get('explanation') or '').strip()]
    blueprint = reviewed_plan(request)
    size = sum(s.count for s in blueprint)
    assigned = 'medium' if request.mode != 'subject' else None
    _, proposals, shortage, metrics = plan_inventory(request,bank,clusters,
                                                    decision={'difficulty':assigned} if assigned else None)
    minimum = TARGET_TESTS * size
    scope_bank = {q['duplicate_cluster_id'] for q in bank if any(eligible(q,s,request.exam_type,None) for s in blueprint)}
    return {'exam':request.exam_type,'mode':request.mode,'subject':request.subject if request.mode=='subject' else None,
            'questions_per_test':size,'target_tests':TARGET_TESTS,'required_slots':TARGET_TESTS*size,
            'minimum_unique_for_overlap_rule':minimum,'eligible_distinct_questions':len(scope_bank),
            'minimum_unique_shortfall':max(0,minimum-len(scope_bank)),
            'assembled_test_count':len(proposals),'maximum_overlap_percent_allowed':0,
            'test_metrics':metrics['projected'],'shortage':shortage,
            'difficulty':assigned,'lower_difficulty_tests':sum(p['difficulty'] != assigned for p in proposals.values()),
            'sections':[{'subject':s.subject,'component':s.component,'level':s.level,'passage_type':s.passage_type,
                         'required_per_test':s.count,'eligible':len({q['duplicate_cluster_id'] for q in bank if eligible(q,s,request.exam_type,None)}),
                         'eligible_by_difficulty':{level:len({q['duplicate_cluster_id'] for q in bank if eligible(q,s,request.exam_type,level)})
                                                   for level in ('easy','medium','hard')}} for s in blueprint]}


def report(db):
    bank, clusters, duplicate_review, conflicts = load_pool(db,semantic=True)
    raw = [json.loads(r[0]) for r in db.execute('SELECT payload FROM extracted_questions')] if has_dataset(db) else []
    candidates = Counter((q.get('exam_type') or '', q.get('subject') or 'unclassified', q['status']) for q in raw)
    unique_counts = defaultdict(set)
    for q in bank:
        key = (q['exam_type'],q['subject'],q['topic'],q.get('subtopic') or '',q['difficulty'])
        unique_counts[key].add(q['duplicate_cluster_id'])
    return {'dataset_counts':grouped_counts(candidates,('exam','subject','review_status')),
            'extracted_candidates':len(raw),'answer_evidence_candidates':sum(bool(q.get('answer_evidence')) for q in raw),
            'approved_records':sum(q['status']=='approved' for q in raw),'eligible_reviewed_records':len(bank),
            'distinct_reviewed_questions':len({q['duplicate_cluster_id'] for q in bank}),
            'reviewed_by_topic_and_difficulty':grouped_counts({k:len(v) for k,v in unique_counts.items()},
                                                           ('exam','subject','topic','subtopic','difficulty')),
            'pending_duplicate_pairs':duplicate_review,'conflicting_content_keys':sorted(conflicts),
            'authored_unique_questions':len({content_id(q) for q in bank if q.get('provenance') == 'original_practice'}),
            'licensed_unique_questions':len({content_id(q) for q in bank if q.get('provenance') == 'licensed_practice'}),
            'configurations':[capacity(request,bank,clusters) for request in configurations()],
            'measurement':'Actual assembly against approved data for a fresh student. No attempt or RL observation was created.'}


def decide(left, right, decision):
    initialize_dataset()
    rows = [question(qid) for qid in (left,right)]
    keys = sorted(content_id(q) for q in rows)
    if keys[0] == keys[1]:
        raise ValueError('This pair has identical normalized content. Resolve conflicting source answers in the question review queue.')
    if any(q['status'] != 'approved' for q in rows):
        raise ValueError('Review the source questions before making a duplicate decision.')
    with connection() as db:
        db.execute('INSERT OR REPLACE INTO question_duplicate_decisions VALUES(?,?,?)', (*keys,decision))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,default=config.DB)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--decide',nargs=3,metavar=('LEFT_QUESTION_ID','RIGHT_QUESTION_ID','duplicate|distinct'))
    args = parser.parse_args()
    if args.decide:
        if args.decide[2] not in ('duplicate','distinct') or args.database.resolve() != config.DB:
            parser.error('Decisions require duplicate or distinct and the configured local database.')
        decide(*args.decide)
    with sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro',uri=True) as db:
        result = report(db)
    formatted = json.dumps(result,ensure_ascii=False,indent=2) + '\n'
    if args.output:
        args.output.write_text(formatted,encoding='utf-8')
    else:
        print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__ == '__main__':
    main()
