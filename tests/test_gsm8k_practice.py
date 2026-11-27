from fractions import Fraction

import pytest

from scripts.select_gsm8k_practice import arithmetic, checked_item


def test_only_exact_numeric_arithmetic_is_evaluated():
    assert arithmetic('3/4 + 1/8') == Fraction(7,8)
    for expression in ('2**1000000', '3//2', '7 + abc()', '5 % 2'):
        with pytest.raises(ValueError):
            arithmetic(expression)


def test_check_rejects_inconsistent_annotations_and_final_answers():
    item = {'question':'A teacher has three shelves of 18 books and gives away 8 books. How many books remain?',
            'answer':'Three shelves of 18 books each give <<3*18=54>>54 books. Giving away 8 books leaves <<54-8=46>>46 books.\n#### 46'}
    checked = checked_item(item)
    assert checked[2] == '46' and len(set(checked[2:6])) == 4
    assert '<<' not in checked[-2]
    assert checked_item({**item,'answer':item['answer'].replace('#### 46','#### 45')}) is None
    assert checked_item({**item,'answer':item['answer'].replace('3*18=54','3*18=52')}) is None
