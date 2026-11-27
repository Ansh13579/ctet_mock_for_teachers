"""Blueprint-preserving assembly and measured diversity for reviewed mocks."""
from collections import Counter, defaultdict
from dataclasses import replace
import json
import random

from .blueprint import LABELS, Section, plan
from .question_duplicates import cluster_questions, comparison_text, content_id


TARGET_TESTS = 10
SUBJECT_MOCK_QUESTIONS = 30
FOCUS = ('hindi', 'cdp', 'sst')
DIFFICULTIES = ('easy', 'medium', 'hard')
DIFFICULTY_WEIGHTS = {'easy':2, 'medium':6, 'hard':2}
UPTET_COMPONENTS = {'hindi': {'content', 'comprehension', 'pedagogy'},
                    'cdp': {'development', 'inclusion', 'learning'},
                    'sst': {'content', 'pedagogy'}}


def reviewed_plan(request):
    if request.mode == 'subject' and request.exam_type == 'UPTET':
        # UPTET subject practice draws from the verified UPTET section. The
        # CTET subsection quotas do not apply to that different exam.
        return [Section(request.subject, 'any', request.count, LABELS[request.subject])]
    return plan(request)


def verified(q):
    options = q.get('options') or {}
    provenance = (q.get('answer_reference') and (q.get('explanation') or '').strip()
                  if q.get('provenance') in ('original_practice','licensed_practice') else q.get('pages'))
    return (q.get('reviewed') and q.get('source_verified') and q.get('answer_verified')
            and q.get('status') == 'approved' and provenance and q.get('document_id')
            and (q.get('question') or '').strip() and (q.get('topic') or '').strip()
            and q.get('difficulty') in DIFFICULTIES
            and q.get('subject') in LABELS and q.get('component')
            and set(options) == set('ABCD') and len({comparison_text(o) for o in options.values()} - {''}) == 4
            and q.get('correct_answer') in options
            and (q.get('answer_evidence') or q.get('answer_reference', '').strip()))


def load_pool(db, *, semantic=False):
    from . import embeddings
    from .question_dataset import has_dataset
    if not has_dataset(db):
        return [], {}, [], set()
    rows = [json.loads(r[0]) for r in db.execute("SELECT payload FROM extracted_questions WHERE status='approved'")]
    rows = [q for q in rows if verified(q)]
    decisions = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='question_duplicate_decisions'").fetchone():
        decisions = {(r[0], r[1]):r[2] for r in db.execute('SELECT * FROM question_duplicate_decisions')}
    vectors = {}
    if semantic:
        vectors = {r[0]:embeddings.unpack(r[1]) for r in db.execute(
            'SELECT question_id,vector FROM question_vectors WHERE model=?', (embeddings.VERSION,))}
    clusters, review, conflicts = cluster_questions(rows, decisions, vectors)
    neighbors = defaultdict(set)
    for pair in review:
        a, b = clusters[pair['left']], clusters[pair['right']]
        if a != b:
            neighbors[a].add(b)
            neighbors[b].add(a)
    for q in rows:
        q['content_id'] = content_id(q)
        q['duplicate_cluster_id'] = clusters[q['content_id']]
        q['possible_duplicates'] = neighbors[q['duplicate_cluster_id']]
    excluded = {clusters[key] for key in conflicts}
    return [q for q in rows if q['duplicate_cluster_id'] not in excluded], clusters, review, conflicts


def eligible(q, section, exam_type, difficulty):
    component_matches = q['component'] == section.component or (
        section.component == 'any' and q['component'] in UPTET_COMPONENTS[section.subject])
    return (q['exam_type'] == exam_type and q['subject'] == section.subject and component_matches
            and (difficulty is None or difficulty == q['difficulty'])
            and (section.level == 'both' or q['level'] in ('both', section.level))
            and (not section.passage_type or q.get('passage_type') == section.passage_type)
            and (q['component'] != 'comprehension' or bool(q.get('passage') and q.get('passage_id') and q.get('passage_type'))))


def unique_bank(rows):
    return {q['duplicate_cluster_id']:q for q in rows}


def select_test(request, pool, *, difficulty=None, previous=(), personal=None, recent=None,
                global_counts=None, rng=None):
    """Fill exact section sizes, favoring new clusters and topic coverage.

    Exclude every question cluster from previous sets in this test configuration.
    Questions seen in other configurations influence selection order.
    """
    rng = rng or random.Random(0)
    prior = set().union(*previous)
    sections = reviewed_plan(request)
    settings = {'difficulty':difficulty,'prior':prior,'personal':personal or {},'recent':recent or set(),
                'global_counts':global_counts or {},'rng':rng}
    try:
        return _assemble_sections(sections, request.exam_type, pool, **settings)
    except ValueError:
        if not any(s.subject == 'hindi' and s.passage_type == 'poem' for s in sections):
            raise
    # CBSE specifies 15 reading questions across one prose passage and one
    # poem. The supplied December 2024 booklets use a 9/6 split.
    alternate = [replace(s, count=9 if s.passage_type == 'prose' else 6)
                 if s.subject == 'hindi' and s.passage_type else s for s in sections]
    return _assemble_sections(alternate, request.exam_type, pool, **settings)


def _assemble_sections(sections, exam_type, pool, *, difficulty, prior, personal, recent, global_counts, rng):
    selected, used, used_passages = [], set(prior), set()
    difficulty_counts = Counter()

    for section in sections:
        matches = [q for q in pool if eligible(q, section, exam_type, difficulty)
                   and q['duplicate_cluster_id'] not in used and used.isdisjoint(q.get('possible_duplicates', ()))]
        if section.passage_type:
            groups = defaultdict(list)
            for q in matches:
                text = comparison_text(q.get('passage'))
                if text and q.get('passage_id') and text not in used_passages:
                    groups[q['document_id'], q['passage_id'], text].append(q)
            options = [(key, unique_bank(items)) for key, items in groups.items()]
            options = [(key, items) for key, items in options if len(items) >= section.count]
            # Favor a complete passage group with questions the student has seen least.
            rng.shuffle(options)
            if options:
                key, bank = min(options, key=lambda pair: (
                    max(0, section.count - len(pair[1].keys() - personal.keys())),
                    len(pair[1]) - section.count,
                    sum(global_counts.get(k, 0) for k in pair[1]) / len(pair[1])))
                used_passages.add(key[2])
            else:
                bank = {}
        else:
            bank = unique_bank(matches)
        if len(bank) < section.count:
            raise ValueError(f'{section.subject}/{section.component}: {len(bank)} unused eligible questions, {section.count} required.')
        topics = Counter()
        topic_by_key = {key:comparison_text(q['topic']) for key, q in bank.items()}
        used_before = {key:(key in personal, key in recent) for key in bank}
        tied = list(bank)
        rng.shuffle(tied)

        def priority(key):
            level = bank[key]['difficulty']
            balance = (difficulty_counts[level] + 1) / DIFFICULTY_WEIGHTS[level] if difficulty is None else 0
            return (*used_before[key], topics[topic_by_key[key]], balance,
                    personal.get(key,0), global_counts.get(key,0))

        for _ in range(section.count):
            if not tied:
                raise ValueError(f'{section.subject}/{section.component}: possible duplicates need review.')
            key = min(tied, key=priority)
            tied.remove(key)
            topics[topic_by_key[key]] += 1
            difficulty_counts[bank[key]['difficulty']] += 1
            selected.append(bank[key])
            used.add(key)
            blocked = bank[key].get('possible_duplicates')
            if blocked:
                tied = [candidate for candidate in tied if candidate not in blocked]
    return selected


def test_questions(rows):
    return [{'id':q['question_id'],'stem':q['question'],'options':[q['options'][k] for k in 'ABCD'],
             'hindi':q.get('hindi'),'answer':'ABCD'.index(q['correct_answer']),
             'explanation':q.get('explanation') or 'No explanation is provided in the source.',
             'subject':q['subject'],'subject_label':LABELS[q['subject']],'component':q['component'],
             'topic':q['topic'],'subtopic':q.get('subtopic',''),'difficulty':q['difficulty'],
             'level':q['level'],'origin':'extracted','passage':q.get('passage',''),
             'passage_id':q.get('passage_id',''),'passage_type':q.get('passage_type',''),
             'source_document':q['document_id'],'source_filename':q['source'],'source_pages':q['pages'],
             'provenance':q.get('provenance'),
             'source_url':q.get('source_url'),
             'source_question_number':q['question_number'],'fingerprint':q.get('fingerprint'),
             'answer_evidence':q.get('answer_evidence'),'answer_reference':q.get('answer_reference'),
             'duplicate_cluster_id':q['duplicate_cluster_id'],'content_id':q['content_id'],
             'reviewed':True} for q in rows]


def overlap_metrics(sets):
    sizes = [len(items) for items in sets]
    distinct = len(set().union(*sets))
    return {'question_slots':sum(sizes),'distinct_questions':distinct,
            'repeated_slots':sum(sizes)-distinct,
            'max_pairwise_overlap':max((len(a & b) for i, a in enumerate(sets) for b in sets[:i]), default=0),
            'max_pairwise_overlap_pct':round(max((100 * len(a & b) / min(len(a), len(b))
                                                for i, a in enumerate(sets) for b in sets[:i] if a and b), default=0), 1)}
