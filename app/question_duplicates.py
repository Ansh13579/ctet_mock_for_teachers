"""Normalize question content and identify exact and likely duplicate items."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from hashlib import sha256
import json
import math
import os
import re
import unicodedata


def comparison_text(value):
    # Devanagari vowel signs, virama and other combining marks carry meaning.
    characters = []
    text = unicodedata.normalize('NFKC', value or '').casefold().replace('−','-')
    for index, char in enumerate(text):
        category = unicodedata.category(char)[0]
        if category != 'C':
            numeric_punctuation = char in './-:' and (text[index-1:index].isdecimal() or text[index+1:index+2].isdecimal())
            characters.append(str(unicodedata.decimal(char)) if char.isdecimal()
                              else char if category in 'LMNS' or numeric_punctuation else ' ')
    return ' '.join(''.join(characters).split())


def _digest(*values):
    return sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def content_id(question):
    options = question['options']
    return _digest(comparison_text(question.get('question', question.get('stem'))),
                   sorted(comparison_text(o) for o in (options.values() if isinstance(options, dict) else options)),
                   comparison_text(question.get('passage')))


def _threshold(name, default):
    value = float(os.getenv(name, default))
    if not .5 <= value <= 1:
        raise ValueError(f'{name} must be between 0.5 and 1.')
    return value


def _meaning_markers(stem):
    words = {'not','never','except','incorrect','false','true','least','most','नहीं','नही','असत्य','सत्य','गलत','केवल'}
    return re.findall(r'\d+(?:[./-]\d+)*', stem), [word for word in stem.split() if word in words]


def _semantic_candidates(items, vectors, threshold):
    if not vectors:
        return {}
    groups = defaultdict(list)
    for key, q in items.items():
        if q['question_id'] in vectors:
            groups[q['subject'], comparison_text(q.get('passage'))].append(key)
    pairs = defaultdict(dict)
    try:
        import numpy as np
    except ImportError:
        np = None
    for keys in groups.values():
        keys.sort()
        if np is None:
            normalized = []
            for key in keys:
                vector = vectors[items[key]['question_id']]
                length = max(math.sqrt(sum(x*x for x in vector)), 1e-12)
                unit = tuple(x/length for x in vector)
                for other, old_unit in normalized:
                    score = sum(a*b for a,b in zip(unit,old_unit))
                    if score >= threshold:
                        pairs[key][other] = score
                normalized.append((key,unit))
            continue
        matrix = np.asarray([vectors[items[key]['question_id']] for key in keys], dtype=np.float32)
        matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
        for start in range(0, len(keys), 128):
            scores = matrix[start:start + 128] @ matrix[:start + 128].T
            for row, col in zip(*np.nonzero(scores >= threshold)):
                if col < start + row:
                    pairs[keys[start + row]][keys[col]] = float(scores[row, col])
    return pairs


def cluster_questions(questions, decisions=None, vectors=None):
    """Return content-to-cluster mapping, uncertain pairs and conflicting keys.

    Candidate pairs come from shared tokens, option sets, or embedding proximity.
    Only near-identical stems with the same options and answer are auto-merged.
    Semantic matches can nominate a pair for review but cannot merge it.
    """
    decisions = decisions or {}
    vectors = vectors or {}
    review_at = _threshold('CTET_DUPLICATE_REVIEW_THRESHOLD', '.82')
    merge_at = _threshold('CTET_DUPLICATE_MERGE_THRESHOLD', '.96')
    semantic_at = _threshold('CTET_DUPLICATE_SEMANTIC_THRESHOLD', '.93')
    if review_at > merge_at:
        raise ValueError('Duplicate review threshold must be at or below the merge threshold.')
    items, answers, question_keys = {}, defaultdict(set), defaultdict(set)
    for q in questions:
        key = content_id(q)
        answer = comparison_text(q['options'][q['correct_answer']])
        answers[key].add(answer)
        items[key] = q
        question_keys[q['question_id']].add(key)
    conflicts = {key for key, values in answers.items() if len(values) > 1}
    conflicts.update(key for keys in question_keys.values() if len(keys) > 1 for key in keys)
    parent = {key:key for key in items}
    members = {key:{key} for key in items}

    def root(key):
        while parent[key] != key:
            key = parent[key]
        return key

    distinct = {pair for pair, value in decisions.items() if value == 'distinct'}

    def merge(a, b):
        a, b = sorted((root(a), root(b)))
        if a == b:
            return
        if any(tuple(sorted((x, y))) in distinct for x in members[a] for y in members[b]):
            return
        parent[b] = a
        members[a].update(members.pop(b))

    for (a, b), decision in sorted(decisions.items()):
        if decision == 'duplicate' and a in items and b in items:
            if answers[a] == answers[b]:
                merge(a, b)
            else:
                conflicts.update((a, b))

    semantic_pairs = _semantic_candidates(items, vectors, semantic_at)
    token_index, option_index, stem_index, profiles = defaultdict(list), defaultdict(list), defaultdict(list), {}
    review = []
    for key, q in sorted(items.items()):
        stem = comparison_text(q['question'])
        tokens = set(stem.split())
        passage = comparison_text(q.get('passage'))
        scope = q['subject'], passage
        options = frozenset(comparison_text(o) for o in q['options'].values())
        nearby = Counter(other for token in tokens for other in token_index[scope, token])
        candidates = {other for other, count in nearby.items() if count >= 2}
        candidates.update(option_index[scope, options])
        candidates.update(stem_index[scope, stem])
        semantics = semantic_pairs.get(key, {})
        candidates.update(semantics)
        for other in sorted(candidates):
            if (other, key) in decisions:
                continue
            old_stem, old_tokens, old_options = profiles[other]
            token_score = len(tokens & old_tokens) / max(1, len(tokens | old_tokens))
            semantic = semantics.get(other, 0.)
            if stem != old_stem and options != old_options and token_score < .35 and not semantic:
                continue
            ratio = SequenceMatcher(None, stem, old_stem, autojunk=False).ratio()
            if (options == old_options and ratio >= merge_at and _meaning_markers(stem) == _meaning_markers(old_stem)
                    and (stem == old_stem or min(len(stem), len(old_stem)) >= 40)):
                if answers[key] == answers[other]:
                    merge(other, key)
                    continue
                conflicts.update((key, other))
            elif max(ratio, token_score) < review_at and not semantic:
                continue
            review.append({'left':other,'right':key,'left_id':items[other]['question_id'],
                           'right_id':q['question_id'],'similarity':round(max(ratio,token_score), 3),
                           'semantic':round(semantic, 3)})
        for token in tokens:
            token_index[scope, token].append(key)
        option_index[scope, options].append(key)
        stem_index[scope, stem].append(key)
        profiles[key] = stem, tokens, options
    return {key:root(key) for key in items}, review, conflicts
