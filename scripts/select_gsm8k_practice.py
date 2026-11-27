"""Extract syllabus-aligned, arithmetically checked MCQs from the MIT GSM8K corpus."""
import argparse
import ast
from collections import Counter
import csv
from difflib import SequenceMatcher
from fractions import Fraction
from hashlib import sha256
import json
import operator
from pathlib import Path
import re
import shutil

REVISION = '3101c7d5072418e28b9008a6636bde82a006892c'
SOURCE = f'https://github.com/openai/grade-school-math/blob/{REVISION}/grade_school_math/data/train.jsonl'
DATA_SHA256 = '17f347dc51477c50d4efb83959dbb7c56297aba886e5544ee2aaed3024813465'
LICENSE_SHA256 = '86bbb73e855821d7c401912fd4bf82e34313e6e3b6fd6f909f2b6cc9e209a53b'
DEST = Path(__file__).resolve().parents[1] / 'resources' / 'licensed_practice'
OPERATIONS = {ast.Add:operator.add, ast.Sub:operator.sub, ast.Mult:operator.mul, ast.Div:operator.truediv}
ARITHMETIC = re.compile(r'\d(?:[\d.+*/() \-]{0,79})')
CALCULATIONS = re.compile(r'<<([^<>]+)=([^=<>]+)>>')
TOPICS = {
    'Fractions and decimals':r'\b(half|quarter|one-third|fraction|thirds|fourths)\b',
    'Comparing quantities':r'\b(percent|percentage|discount|ratio|proportion)\b|%',
    'Time and measurement':r'\b(hours?|minutes?|seconds?|days?|weeks?|lit[re]{2}s?|met[re]{2}s?|kilograms?|kilomet[re]{2}s?)\b',
    'Data and groups':r'\b(groups?|rows?|classes|teams?|shelves|piles|tables|boxes|packages|packets)\b',
    'Number operations':r'\b(students?|books?|pages?|marbles?|cards?|flowers?|plants?|seeds?|apples?|bananas?|oranges?|chairs?)\b',
}
# Clarify two upstream assumptions and fix the name in one worked solution.
CORRECTIONS = {
    1: ('Natalia sold one clip to each of 48 friends in April. In May, she sold half as many clips as in April. '
        'How many clips did she sell altogether during the two months?', '', ''),
    4: ('', 'Maila', 'Julie'),
    5: ('James writes a 3-page letter to each of two different friends twice a week. '
        'How many pages does he write in 52 weeks?', '', ''),
}


def arithmetic(expression):
    if not ARITHMETIC.fullmatch(expression):
        raise ValueError('Arithmetic outside the supported operators')

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int,float):
            return Fraction(str(node.value))
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATIONS:
            return OPERATIONS[type(node.op)](visit(node.left),visit(node.right))
        raise ValueError('Unsupported arithmetic expression')

    return visit(ast.parse(expression, mode='eval').body)


def checked_item(source):
    question = ' '.join(source['question'].split())
    if not (45 <= len(question) <= 350 and question.endswith('?') and re.search(r'\b(how many|how long|what is)\b',question,re.I)):
        return None
    if re.search(r'[$£€]|\b(dollars?|miles?|inches?|gallons?|pounds?|feet|yards?|shoot|gun|bullets?|cigarettes?)\b',question,re.I):
        return None
    topic = next((name for name, pattern in TOPICS.items() if re.search(pattern,question,re.I)),None)
    if topic is None:
        return None
    explanation, marker, result = source['answer'].rpartition('####')
    calculations = CALCULATIONS.findall(explanation)
    if not marker or not 2 <= len(calculations) <= 5 or not re.fullmatch(r'[\d,]+',result.strip()):
        return None
    answer = int(result.strip().replace(',',''))
    if not 3 <= answer <= 10000:
        return None
    try:
        verified_steps = [arithmetic(expr.strip()) for expr, _ in calculations]
        declared_steps = [Fraction(declared.strip().replace(',','')) for _,declared in calculations]
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError):
        return None
    if verified_steps != declared_steps or verified_steps[-1] != answer:
        return None
    explanation = ' '.join(CALCULATIONS.sub('',explanation).split())
    if not 15 <= len(explanation.split()) <= 135:
        return None
    erroneous = list(dict.fromkeys(int(x) for x in verified_steps[:-1] if x.denominator == 1
                                   and x != answer and answer/4 <= x <= 4*answer))
    for delta in (max(2,answer//8), max(3,answer//5), max(4,answer//4)):
        for x in (answer-delta,answer+delta):
            if x > 0 and x not in erroneous:
                erroneous.append(x)
    if len(erroneous) < 3:
        return None
    return (topic, question, str(answer), *(str(x) for x in erroneous[:3]), explanation,
            'hard' if len(calculations) >= 4 else 'medium')


def template(question):
    question = re.sub(r'\b\d+(?:[.,]\d+)*\b',' number ',question)
    question = re.sub(r'\b[A-Z][a-z]+\b',' person ',question)
    return ' '.join(re.findall(r'[a-z]+',question.casefold()))


def select(data):
    selected, seen, counts = [], {}, Counter()
    limits = {'Fractions and decimals':50,'Comparing quantities':65,'Time and measurement':50,
              'Data and groups':55,'Number operations':55}
    for number, line in enumerate(data.splitlines(),1):
        source = json.loads(line)
        if number in CORRECTIONS:
            question, old, updated = CORRECTIONS[number]
            if question:
                source['question'] = question
            if old:
                source['answer'] = source['answer'].replace(old,updated)
        candidate = checked_item(source)
        if candidate is None:
            continue
        topic, question, answer, wrong1, wrong2, wrong3, explanation, difficulty = candidate
        if counts[topic] == limits[topic]:
            continue
        signature = template(question)
        if signature in seen or any(SequenceMatcher(None, signature, old, autojunk=False).ratio() >= .87
                                    for old in seen if .8 <= len(old)/len(signature) <= 1.25):
            continue
        seen[signature] = number
        counts[topic] += 1
        selected.append({'id':f'gsm8k-train-{number}', 'subject':'math','component':'content','difficulty':difficulty,
                         'topic':topic,'level':'upper' if topic == 'Comparing quantities' else 'both',
                         'reference':f'OpenAI GSM8K, training item {number}, MIT. Calculations checked against the worked solution.',
                         'source_url':f'{SOURCE}#L{number}', 'question':question,'answer':answer,'wrong1':wrong1,
                         'wrong2':wrong2,'wrong3':wrong3,'explanation':explanation})
    return selected, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('questions',type=Path)
    parser.add_argument('licence',type=Path)
    args = parser.parse_args()
    data = args.questions.read_bytes()
    if sha256(data).hexdigest() != DATA_SHA256 or sha256(args.licence.read_bytes()).hexdigest() != LICENSE_SHA256:
        parser.error('The intended upstream revision and MIT license are required.')
    selected, counts = select(data)
    DEST.mkdir(exist_ok=True)
    with (DEST / 'gsm8k.psv').open('w',encoding='utf-8',newline='') as output:
        writer = csv.DictWriter(output,delimiter='|',fieldnames=list(selected[0]))
        writer.writeheader()
        writer.writerows(selected)
    shutil.copyfile(args.licence,DEST / 'GSM8K-LICENSE.txt')
    print(json.dumps({'questions':len(selected),'topics':counts}))


if __name__ == '__main__':
    main()
