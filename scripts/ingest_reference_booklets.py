"""Stage checked local CBSE booklet layouts and final-key matches for review."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.dataset_models import PaperMetadata
from app.question_dataset import process_document, register_document
from app.storage import initialize


@dataclass(frozen=True)
class Booklet:
    folder: str
    filename: str
    key: str
    date: str
    paper: str
    code: str
    cdp_last: int
    hindi: tuple[int, int]
    english: tuple[int, int]
    sst: tuple[int, int] = (0, 0)
    second_core_start: int = 0
    second_core_end: int = 0


# Printed section boundaries were checked in these specific files. Applying
# them to a different booklet can attach the wrong key to a question number.
BOOKLETS = (
    Booklet('dec2024_paper1_set_H', 'SED-24-I Eng_Hin HHHH.pdf', 'CTET_Dec24_Answer_Key_P1.pdf',
            '2024-12-14','I','H',9,(35,38),(39,42),second_core_start=20,second_core_end=29),
    Booklet('dec2024_paper2_14Dec_set_D', 'SED-24-II Eng_Hin DDDD.pdf', 'CTET_Dec24_Answer_Key_P2.pdf',
            '2024-12-14','II','D',12,(66,69),(70,74),(35,60),24),
    Booklet('feb2026_p1_07Feb_Set_S','Main-S.pdf','CTET_Feb26_Answer_Key_P1_07Feb2026.pdf',
            '2026-02-07','I','S',10,(34,37),(38,42),second_core_start=20,second_core_end=29),
    Booklet('feb2026_p1_08Feb_Set_B','FSC Paper I Eng_Hin BBBB.pdf','CTET_Feb26_Answer_Key_P1_08Feb2026.pdf',
            '2026-02-08','I','B',9,(34,38),(39,42),second_core_start=19,second_core_end=28),
    Booklet('feb2026_p2_07Feb_Set_W','Main-W.pdf','CTET_Feb26_Answer_Key_P2_07Feb2026.pdf',
            '2026-02-07','II','W',12,(66,69),(70,74),(36,60),23),
    Booklet('feb2026_p2_08Feb_Set_G','FSC Paper II Eng_Hin GGGG.pdf','CTET_Feb26_Answer_Key_P2_08Feb2026.pdf',
            '2026-02-08','II','G',12,(64,68),(69,73),(35,58),23),
)


def ingest(path, metadata, refresh=False):
    result = process_document(register_document(path.read_bytes(), path.name, PaperMetadata(**metadata)), refresh=refresh)
    print(json.dumps({'file':path.name,'subject':metadata.get('subject'),'result':result}, ensure_ascii=True), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--booklet', action='append', choices=[b.code for b in BOOKLETS], help='Repeat to import a subset.')
    parser.add_argument('--refresh-unreviewed', action='store_true', help='Rerun OCR/text extraction for untouched question slices.')
    args = parser.parse_args()
    initialize()
    root = ROOT / 'resources' / '08_previous_papers_and_keys'
    for b in BOOKLETS:
        if args.booklet and b.code not in args.booklet:
            continue
        identity = {'exam_type':'CTET','year':int(b.date[:4]),'paper':b.paper,
                    'paper_id':f'CTET-{b.date}-{b.paper}-{b.code}', 'session':b.date,
                    'booklet':b.code,'language':'English/Hindi','language_i':'Hindi','language_ii':'English',
                    'subject_option':'sst' if b.paper == 'II' else '', 'official':True}
        ingest(root / b.key, {**identity, 'kind':'answer_key','ocr':'never','columns':'1',
                              'source_url':'https://ctet.nic.in/document-category/previous-year-answer-key/'})
        sections = [('cdp',(2,b.cdp_last),(1,30)), ('hindi',b.hindi,(91,120)), ('english',b.english,(121,150))]
        if b.sst[0]:
            sections.append(('sst',b.sst,(31,90)))
            ingest(root / b.key, {**identity, 'subject_option':'math_science', 'kind':'answer_key','ocr':'never',
                                  'columns':'1','source_url':'https://ctet.nic.in/document-category/previous-year-answer-key/'})
        sections.extend([('math',(b.cdp_last+1,b.second_core_start-1),(31,60)),
                         ('science' if b.sst[0] else 'evs',
                          (b.second_core_start,b.sst[0]-1 if b.sst[0] else b.second_core_end),(61,90))])
        for subject, pages, numbers in sections:
            variant = 'math_science' if b.sst[0] and subject in ('math','science') else identity['subject_option']
            ingest(root / b.folder / b.filename, {**identity, 'subject_option':variant, 'kind':'question_paper','subject':subject,
                   'first_page':pages[0],'last_page':pages[1],'first_question':numbers[0],'last_question':numbers[1],
                   'option_style':'numeric','columns':'1','text_language':'hindi' if subject == 'hindi' else 'english',
                   'source_url':'https://ctet.nic.in/category/archive/'}, args.refresh_unreviewed)


if __name__ == '__main__':
    main()
