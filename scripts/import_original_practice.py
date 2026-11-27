"""Validate and add the repository's authored practice questions to the local bank."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config
from app.dataset_models import QuestionReview
from app.mock_selection import verified
from app.question_dataset import _write_question, index_embeddings, search_text
from app.question_duplicates import comparison_text, content_id, cluster_questions
from app.storage import connection, initialize

PACK = ROOT / 'resources' / 'original_practice'
LICENSED_PACK = ROOT / 'resources' / 'licensed_practice'
REFERENCES = {
    ('cdp','development'): 'NIOS D.El.Ed. 506, Child Growth and Development, Blocks 1–2',
    ('cdp','inclusion'): 'NIOS D.El.Ed. 506, Inclusive Education, Block 3. NCERT NCF-SE 2023, Inclusion in Schools',
    ('cdp','learning'): 'NIOS D.El.Ed. 502, Learning and Teaching Process and Learning Assessment, Blocks 1 and 4',
    ('sst','pedagogy'): 'NCERT National Curriculum Framework for School Education 2023, Social Science Education',
    ('hindi','pedagogy'): 'NCERT National Curriculum Framework for School Education 2023, Language Education',
    ('hindi','comprehension'): 'उत्तर साथ में दिए गए मौलिक गद्यांश से पुष्ट होता है।',
    ('english','pedagogy'): 'NIOS D.El.Ed. 503, Learning Languages at Elementary Level, Blocks 2–3',
    ('english','comprehension'): 'Answer supported by the original reading passage supplied with the question.',
    ('english','content'): 'UPESSC UPTET syllabus, English language content and usage',
}


def records():
    ids = set()
    passages = dict(line.split('|', 1) for path in sorted(PACK.glob('*_passages.txt'))
                    for line in path.read_text(encoding='utf-8').splitlines())
    for path in sorted([*PACK.glob('*.psv'), *LICENSED_PACK.glob('*.psv')]):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            for line, row in enumerate(csv.DictReader(stream, delimiter='|'), 2):
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(f'{path.name}:{line} has a wrong field count')
                key = f'{path.stem}/{row["id"]}'
                if key in ids:
                    raise ValueError(f'Duplicate authoring ID {key}')
                ids.add(key)
                choices = [row['answer'], row['wrong1'], row['wrong2'], row['wrong3']]
                random.Random(key).shuffle(choices)
                reference = row.get('reference') or REFERENCES[row['subject'], row['component']]
                passage_id = row.get('passage_id', '')
                passage = passages[passage_id].replace(' / ', '\n') if passage_id else ''
                review = QuestionReview(question=row['question'], options=dict(zip('ABCD', choices)),
                                        correct_answer='ABCD'[choices.index(row['answer'])], explanation=row['explanation'],
                                        subject=row['subject'], component=row['component'], topic=row['topic'],
                                        difficulty=row['difficulty'], answer_reference=reference, source_verified=True,
                                        answer_verified=True, approve=True, passage=passage,
                                        passage_id=passage_id, passage_type=row.get('passage_type') or ('prose' if passage_id else ''))
                level = row.get('level', 'both')
                if level not in ('both','primary','upper'):
                    raise ValueError(f'{path.name}:{line} has an unsupported school level')
                exams = (row['exam_type'],) if row.get('exam_type') else ('CTET', 'UPTET')
                for exam in exams:
                    if exam not in ('CTET','UPTET'):
                        raise ValueError(f'{path.name}:{line} has an unsupported examination')
                    licensed = path.parent == LICENSED_PACK
                    yield {**review.model_dump(exclude={'approve'}), 'exam_type':exam, 'level':level,
                           'question_id':sha256(f'original/{exam}/{key}'.encode()).hexdigest()[:32],
                           'document_id':'original-practice-' + path.stem, 'question_number':line - 1,
                           'source':'OpenAI GSM8K (MIT)' if licensed else 'Abhyas original practice',
                           'pages':[], 'status':'approved', 'reviewed':True, 'official':False,
                           'provenance':'licensed_practice' if licensed else 'original_practice',
                           'license':'MIT' if licensed else '',
                           'source_url':row.get('source_url', ''), 'difficulty_method':'editorial_estimate',
                           'issues':[]}


def import_questions():
    if config.is_cloud():
        raise ValueError('Run the original practice import against the local question index.')
    authored = list(records())
    if not authored:
        raise ValueError('No original practice questions were found.')
    for q in authored:
        if not verified(q) or len(q['explanation'].split()) < 14:
            raise ValueError(f'{q["document_id"]}, question {q["question_number"]} lacks distinct options, evidence or an explanation.')
    if len({(q['exam_type'], content_id(q)) for q in authored}) != len(authored):
        raise ValueError('Original practice contains duplicate content.')
    initialize()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = [json.loads(row[0]) for row in db.execute("SELECT payload FROM extracted_questions WHERE status='approved'")]
        prior = {q['question_id'] for q in existing}
        new = [q for q in authored if q['question_id'] not in prior]
        if not new:
            return {'added_records':0, 'added_unique':0}
        _, _, conflicts = cluster_questions([*existing, *new])
        if conflicts & {content_id(q) for q in new}:
            raise ValueError('A practice question conflicts with an existing approved answer.')
        for q in new:
            _write_question(db,q)
    return {'added_records':len(new), 'added_unique':len({content_id(q) for q in new})}


if __name__ == '__main__':
    result = import_questions()
    if '--embed' in sys.argv[1:]:
        result.update(index_embeddings())
    print(json.dumps(result))
