"""Display translations that keep the attempt's question IDs and option order."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

from .seed import build_bank

RESOURCES = Path(__file__).resolve().parents[1] / 'resources'
REVIEWED_HINDI_PATH = RESOURCES / 'reviewed_hindi.json'
DEVANAGARI = re.compile(r'[\u0900-\u097f]')


def needs_hindi(question):
    # Language questions can already be native Hindi or need their English
    # comprehension text and options for the skill being assessed.
    explanation = question.get('explanation') or ''
    return ((question.get('subject'), question.get('component')) != ('english', 'comprehension')
            and (not DEVANAGARI.search(question['stem'])
                 or bool(explanation and not DEVANAGARI.search(explanation))))


def reviewed_key(question):
    # Match the immutable question fields, including past attempt snapshots.
    # Store choices in a canonical order and map them back at display time.
    fields = [question['stem'], sorted(question['options']), question.get('passage') or '',
              question.get('explanation') or '']
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode('utf-8')).hexdigest()


@lru_cache(maxsize=1)
def reviewed_translations():
    return (json.loads(REVIEWED_HINDI_PATH.read_text(encoding='utf-8'))
            if REVIEWED_HINDI_PATH.is_file() else {})


def source_digest(question):
    text = json.dumps([question['stem'], question['options'], question['explanation']], ensure_ascii=False)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


@lru_cache(maxsize=1)
def starter_translations():
    path = RESOURCES / 'starter_hindi.json'
    translations = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    originals = {question['id']: question for question in build_bank()}
    return {qid: (originals[qid], value) for qid, value in translations.items()
            if qid in originals and value['source_digest'] == source_digest(originals[qid])}


def hindi_display(question, submitted):
    """Only explicitly public translation fields can leave an active attempt."""
    if not needs_hindi(question):
        return None
    translation = question.get('hindi')
    if translation is None and question['id'].startswith('starter-'):
        entry = starter_translations().get(question['id'])
        if entry is None:
            return None
        original, translated = entry
        if question['stem'] != original['stem'] or set(question['options']) != set(original['options']):
            return None
        option_map = dict(zip(original['options'], translated['options']))
        translation = {**translated, 'options': [option_map[option] for option in question['options']]}
    if not translation:
        translated = reviewed_translations().get(reviewed_key(question))
        if translated:
            option_map = dict(zip(sorted(question['options']), translated['options']))
            translation = {**translated, 'options': [option_map[option] for option in question['options']]}
    if not translation:
        return None
    if question.get('passage') and not translation.get('passage'):
        return None
    keys = ['stem', 'options', 'passage']
    if submitted:
        keys.append('explanation')
    return {key: translation[key] for key in keys if translation.get(key)}
