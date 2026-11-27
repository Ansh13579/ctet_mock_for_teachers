"""Read the native identifiers and final-key rows of CBSE's December 2022 CBT PDFs."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
import re


KEY_HEADER = re.compile(r'Exam date\s*:\s*(\d{2})\.(\d{2})\.(\d{4})\s+Exam Shift\s*:\s*(Morning|Evening)\b', re.I)
KEY_ROW = re.compile(r'(\d{3})\s+([A-Z]+)\s+([\d, ]+)')
BOOKLET = re.compile(r'CTET\s+(?:(SS|MS)\s+)?L1\s+([A-Z]+)\s+L2\s+([A-Z]+)\s+P([12])', re.I)
QUESTION_ID = re.compile(r'\[Question ID\s*=\s*(\d+)\]\s*\[Question Description\s*=\s*(.+?)[_ ]Q0*(\d+)\]', re.I)
OPTION_ID = re.compile(r'^(\d)\s*\.\s*(\d)\s*\[Option ID\s*=\s*(\d+)\]', re.I)
PRINTED_NUMBER = re.compile(r'\d{1,3}\)')


@dataclass
class Item:
    source_id: int
    description: str
    number: int
    end: tuple[int, float]
    start: tuple[int, float] | None
    option_ids: list[tuple[int, int, int]] = field(default_factory=list)


def parse_final_keys(pages):
    keys = defaultdict(lambda: defaultdict(list))
    for page, text in pages:
        lines = text.splitlines()
        match = next((m for line in lines[:7] if (m := KEY_HEADER.fullmatch(line.strip()))), None)
        if not match or 'final answer key' not in ' '.join(lines[:7]).casefold():
            continue
        session = date(int(match[3]), int(match[2]), int(match[1])).isoformat(), match[4].casefold()
        for line in lines[5:]:
            row = KEY_ROW.fullmatch(line.strip())
            if row and 1 <= int(row[1]) <= 150:
                keys[session][row[2], int(row[1])].append({'page':page,'text':line.strip(), 'raw_answer':row[3].strip()})
    return keys


def subject_for(item, stream, languages):
    n, d = item.number, item.description.upper()
    if 1 <= n <= 30 and re.search(r'\bCDP\b', d.replace('_',' ')):
        return 'CDP', 'cdp'
    if 31 <= n <= 90:
        if stream == 'I' and n <= 60 and 'MATH' in d:
            return 'MATHS', 'math'
        if stream == 'I' and n > 60 and 'EVS' in d:
            return 'EVS', 'evs'
        if stream == 'SS' and re.search(r'SOCIAL[ _]SCIENCE|\bSSC\b', d.replace('_',' ')):
            return 'SSC', 'sst'
        if stream == 'MS' and ('MATH' in d or 'SCIENCE' in d):
            return 'MSC', 'math' if n <= 60 else 'science'
        return None
    if 91 <= n <= 150:
        language = languages[0 if n <= 120 else 1]
        if language in ('HINDI','ENGLISH') and language in d:
            return language, language.lower()
    return None


def resolve_session(keys, exam_date, stream):
    required = {'I':('MATHS','EVS'), 'SS':('SSC',), 'MS':('MSC',)}[stream]
    matches = [(session, records) for session, records in keys.items() if session[0] == exam_date
               and all(any(subject == name for subject, _ in records) for name in required)]
    if len(matches) != 1:
        raise ValueError('The final key does not identify one matching exam date and stream.')
    return matches[0]


def final_answer(records, key_subject, number):
    entries = records.get((key_subject, number), [])
    choices = {e['raw_answer'] for e in entries}
    if len(choices) != 1 or not choices <= set('1234'):
        return None
    letter = 'ABCD'[int(next(iter(choices))) - 1]
    return letter, entries


def match_booklet(pages):
    """Link each printed crop to its native question ID and four option IDs.

    The native PDF's text stream may list displayed numbers before metadata.
    Use page coordinates to recover the actual vertical order.
    """
    pending, items, header = [], [], None
    for page, lines in pages:
        for text, top in sorted(lines, key=lambda row: -row[1]):
            if book := BOOKLET.fullmatch(text):
                variant = (book[1] or '').upper()
                paper = book[4]
                if (paper == '1' and variant) or (paper == '2' and not variant):
                    raise ValueError('Conflicting paper and stream in the booklet heading.')
                detected = (variant or 'I', (book[2].upper(), book[3].upper()))
                if header and header != detected:
                    raise ValueError('Conflicting booklet headings.')
                header = detected
            elif PRINTED_NUMBER.fullmatch(text):
                pending.append((page, top))
            elif match := QUESTION_ID.fullmatch(text):
                start = pending[0] if len(pending) == 1 else None
                items.append(Item(int(match[1]), match[2], int(match[3]), (page, top), start))
                pending.clear()
            elif items and (option := OPTION_ID.match(text)):
                items[-1].option_ids.append(tuple(map(int, option.groups())))
    if header is None:
        raise ValueError('Missing CBT booklet heading.')
    ids = [item.source_id for item in items]
    if len(ids) != len(set(ids)) or len(items) != 150:
        raise ValueError('The booklet does not expose 150 distinct question identifiers.')
    if sorted(item.number for item in items) != list(range(1, 151)):
        raise ValueError('The booklet does not expose one question description for each position.')
    return header, items


def verified_option_order(item):
    ids = [row[2] for row in item.option_ids]
    return ([(a,b) for a,b,_ in item.option_ids] == [(n,n) for n in range(1,5)]
            and len(set(ids)) == 4 and all(option_id > 0 for option_id in ids))
