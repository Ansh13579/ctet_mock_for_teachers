"""Conservative layout-aware PDF/image extraction, without a generative model."""
from dataclasses import dataclass, asdict
import ctypes
from pathlib import Path
import os
import re
import shutil
import unicodedata
from threading import Lock

OCR_LOCK = Lock()
LEGACY_HINDI_FONT = re.compile(r'chanakya|shree.?dev|kruti.?dev|dev.?lys|yogesh|surekh', re.I)


@dataclass
class Line:
    text: str
    page: int
    bbox: list[float]
    confidence: float | None = None
    method: str = 'text'


def normalize(text):
    # NFC retains superscripts, fractions and mathematical operators. NFKC would
    # silently change them. Never remove Hindi combining marks or punctuation.
    return '\n'.join(' '.join(line.split()) for line in unicodedata.normalize('NFC', text).replace('\x00', '').splitlines()).strip()


def tesseract_command():
    return os.getenv('CTET_TESSERACT_CMD') or shutil.which('tesseract') or (
        r'C:\Program Files\Tesseract-OCR\tesseract.exe' if Path(r'C:\Program Files\Tesseract-OCR\tesseract.exe').is_file() else 'tesseract')


def ordered_lines(lines, width, columns='auto'):
    """Detect a central gutter; retain full-width headings and page provenance."""
    if columns == '1' or not lines:
        return sorted(lines, key=lambda l: (-l.bbox[3], l.bbox[0]))
    left = [l for l in lines if l.bbox[2] <= width * .54]
    right = [l for l in lines if l.bbox[0] >= width * .46]
    split = columns == '2' or (len(left) >= 4 and len(right) >= 4 and len(left) + len(right) >= len(lines) * .7)
    if not split:
        return sorted(lines, key=lambda l: (-l.bbox[3], l.bbox[0]))
    full = [l for l in lines if l not in left and l not in right]
    # A spanning heading separates bands. Process each band's left column then
    # right column, so page-wide section headers do not land inside a question.
    result, remaining = [], list(left + [l for l in right if l not in left])
    for heading in sorted(full, key=lambda l: -l.bbox[3]):
        above = [l for l in remaining if l.bbox[3] > heading.bbox[3]]
        result.extend(sorted(above, key=lambda l: (l.bbox[0] >= width * .46, -l.bbox[3], l.bbox[0])))
        remaining = [l for l in remaining if l not in above]
        result.append(heading)
    result.extend(sorted(remaining, key=lambda l: (l.bbox[0] >= width * .46, -l.bbox[3], l.bbox[0])))
    return result


def ocr_lines(image, page, columns='auto', psm=3):
    import pytesseract
    from pytesseract import Output
    pytesseract.pytesseract.tesseract_cmd = tesseract_command()
    languages = os.getenv('CTET_OCR_LANGUAGES', 'eng+hin')
    from .config import DATA
    data_directory = Path(os.getenv('CTET_OCR_DATA_DIR',str(DATA/'ocrdata')))
    # pytesseract on Windows retains config quotes around paths with spaces.
    # A scoped environment avoids passing a literal quoted tessdata path.
    with OCR_LOCK:
        previous = os.environ.get('TESSDATA_PREFIX')
        try:
            if data_directory.is_dir():
                os.environ['TESSDATA_PREFIX'] = str(data_directory)
                available = {p.stem for p in data_directory.glob('*.traineddata')}
            else:
                available = set(pytesseract.get_languages(config=''))
            if not set(languages.split('+')) <= available:
                raise ValueError('Required OCR language packs are missing: ' + languages)
            if psm not in (3, 6):
                raise ValueError('Unsupported OCR page segmentation mode.')
            data = pytesseract.image_to_data(image, lang=languages, config=f'--psm {psm}', output_type=Output.DICT, timeout=120)
        finally:
            if previous is None:
                os.environ.pop('TESSDATA_PREFIX',None)
            else:
                os.environ['TESSDATA_PREFIX'] = previous
    groups = {}
    height = image.height
    for i, word in enumerate(data['text']):
        if not word.strip() or float(data['conf'][i]) < 0:
            continue
        key = (data['block_num'][i], data['par_num'][i], data['line_num'][i])
        groups.setdefault(key, []).append(i)
    lines = []
    for indices in groups.values():
        x0 = min(data['left'][i] for i in indices)
        y0 = min(data['top'][i] for i in indices)
        x1 = max(data['left'][i] + data['width'][i] for i in indices)
        y1 = max(data['top'][i] + data['height'][i] for i in indices)
        lines.append(Line(normalize(' '.join(data['text'][i] for i in indices)), page,
                          [x0, height-y1, x1, height-y0],
                          sum(float(data['conf'][i]) for i in indices) / (100 * len(indices)), 'ocr'))
    return lines if columns == '1' else ordered_lines(lines, image.width, columns)


def extract_pages(path, metadata, max_pages=300):
    """Yield bounded pages; failures remain explicit and never become answers."""
    from PIL import Image, ImageOps
    path = Path(path)
    if path.suffix.lower() != '.pdf':
        with Image.open(path) as image:
            if getattr(image, 'n_frames', 1) > max_pages:
                raise ValueError('Too many image pages')
            for index in page_indices(getattr(image, 'n_frames', 1), metadata):
                image.seek(index)
                frame = ImageOps.exif_transpose(image.copy()).convert('RGB')
                lines = ocr_lines(frame, index+1, metadata.columns)
                yield index+1, [asdict(line) for line in lines], 'ocr'
        return
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(path) as pdf:
        if len(pdf) > max_pages:
            raise ValueError('Maximum 300 pages per document; split large bundles first.')
        for index in page_indices(len(pdf), metadata):
            page = pdf[index]
            try:
                lines = []
                legacy_bounds = []
                if metadata.ocr != 'always':
                    textpage = page.get_textpage()
                    try:
                        legacy_bounds = any(LEGACY_HINDI_FONT.search(obj.get_font().get_family_name())
                                            for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT]))
                        if metadata.text_language == 'english':
                            lines = english_pdf_lines(textpage, index+1)
                        else:
                            for rect_index in range(textpage.count_rects()):
                                rect = list(textpage.get_rect(rect_index))
                                text = normalize(textpage.get_text_bounded(*rect))
                                if text:
                                    lines.append(Line(text, index+1, rect))
                    finally:
                        textpage.close()
                content = ' '.join(l.text for l in lines)
                readable = len(re.findall(r'[A-Za-z\u0900-\u097f]', content)) >= 35 and '\ufffd' not in content and len(re.findall(r'[\ue000-\uf8ff]', content)) < 3
                if metadata.text_language == 'hindi':
                    readable = readable and len(re.findall(r'[\u0900-\u097f]', content)) >= 20
                elif metadata.text_language == 'auto' and legacy_bounds:
                    readable = False
                method = 'text'
                if metadata.ocr == 'always' or (not readable and metadata.ocr != 'never'):
                    width, height = page.get_size()
                    scale = min(3, 3800 / max(width, height))
                    bitmap = page.render(scale=scale)
                    try:
                        image = bitmap.to_pil().copy()
                    finally:
                        bitmap.close()
                    lines = ocr_lines(image, index+1, metadata.columns)
                    method = 'ocr'
                elif metadata.text_language != 'english':
                    lines = ordered_lines(lines, page.get_width(), metadata.columns)
                yield index+1, [asdict(line) for line in lines], method
            finally:
                page.close()


def page_indices(page_count, metadata):
    last = metadata.last_page or page_count
    if not metadata.first_page <= last <= page_count:
        raise ValueError('The configured page range is outside the document.')
    return range(metadata.first_page - 1, last)


def english_pdf_lines(textpage, page_number):
    """Keep native line order and omit the legacy-font side of bilingual rows."""
    from pypdfium2 import raw
    lines, chars, indices, names = [], [], [], {}
    legacy = False
    count = textpage.count_chars()
    for index in range(count + 1):
        char = '\n' if index == count else chr(raw.FPDFText_GetUnicode(textpage, index))
        if char in '\r\n':
            value = normalize(''.join(chars))
            if value and not legacy and not re.fullmatch(r'P-I{1,2}\s+!.*!\s+\d+\s+[A-Z]', value):
                boxes = [textpage.get_charbox(i) for i in (indices[0], indices[-1])]
                bbox = [min(box[k] for box in boxes) if k < 2 else max(box[k] for box in boxes) for k in range(4)]
                lines.append(Line(value, page_number, bbox))
            chars, indices, legacy = [], [], False
        elif not char.isspace() and char != '\x00':
            obj = textpage.get_textobj(index)
            if obj is not None:
                key = ctypes.cast(obj.raw, ctypes.c_void_p).value
                if key not in names:
                    names[key] = bool(LEGACY_HINDI_FONT.search(obj.get_font().get_family_name()))
                legacy |= names[key]
            chars.append(char)
            indices.append(index)
        elif char.isspace():
            chars.append(char)
    return lines


QUESTION = re.compile(r'^\s*(?:(?:Q(?:uestion)?\.?|प्रश्न)\s*)?(\d{1,3})\s*[.)।:]\s*(.*)', re.I)
DIGITS = '1234१२३४'
OPTION = re.compile(r'(?:^|\s)(?:\(([A-Da-d1-4१-४कखगघ])\)(?!\s*[:=])|([A-Da-d])[.)])\s*')
NUMBERED_OPTION = re.compile(r'(?:^|\s)\(([1-4१-४])\)(?!\s*[:=])\s*')
ANSWER = re.compile(r'^\s*(?:correct\s+answer|answer|ans\.?|उत्तर|सही\s*उत्तर)\s*[:：.\-]?\s*\(?([A-Da-d1-4१-४कखगघ])\)?\s*$', re.I)
EXPLANATION = re.compile(r'^\s*(?:explanation|solution|व्याख्या|हल)\s*[:：.\-]?\s*(.*)', re.I)


def option_letter(value):
    if value in 'कखगघ':
        return 'ABCD'['कखगघ'.index(value)]
    return 'ABCD'[int(value)-1] if value in DIGITS else value.upper()


def parse_questions(pages, metadata=None):
    option = NUMBERED_OPTION if metadata and metadata.option_style == 'numeric' else OPTION
    questions, current, active, explaining = [], None, None, False
    for page in pages:
        for line in page['lines']:
            for text in line['text'].splitlines():
                text = normalize(text)
                answer, explanation, start = ANSWER.match(text), EXPLANATION.match(text), QUESTION.match(text)
                options = list(option.finditer(text))
                if answer and current:
                    proposed = option_letter(answer[1])
                    candidates = current.setdefault('inline_answer_candidates',[])
                    candidates.append(proposed)
                    if len(set(candidates)) != 1:
                        current['issues'].append('conflicting_inline_answers')
                    current['correct_answer'] = proposed if len(set(candidates))==1 else None
                    current['answer_evidence'] = {'page':line['page'], 'text':text, 'kind':'inline'} if len(set(candidates))==1 else None
                    active = None
                    continue
                if explanation and current:
                    current['explanation'] = explanation[1]
                    explaining, active = True, None
                    continue
                if start:
                    if current:
                        questions.append(current)
                    current = {'question_number':int(start[1]), 'question':start[2], 'options':{},
                               'correct_answer':None, 'explanation':'', 'pages':[line['page']],
                               'ocr_confidence':None, 'issues':[], 'evidence':[], 'answer_evidence':None}
                    active, explaining = None, False
                    text = start[2]
                    options = list(option.finditer(text))
                if not current:
                    continue
                if line['page'] not in current['pages']:
                    current['pages'].append(line['page'])
                current['evidence'].append(line)
                confidence = line.get('confidence')
                if confidence is not None:
                    current['ocr_confidence'] = min(confidence, current['ocr_confidence'] if current['ocr_confidence'] is not None else 1)
                if options:
                    prefix = text[:options[0].start()].strip()
                    if start:
                        current['question'] = prefix
                    elif prefix:
                        current['question'] += '\n' + prefix
                    for i, match in enumerate(options):
                        active = option_letter(next(group for group in match.groups() if group))
                        value = text[match.end():options[i+1].start() if i+1 < len(options) else len(text)].strip()
                        if active in current['options']:
                            current['issues'].append('repeated_option_label')
                        current['options'][active] = value
                elif not start:
                    if explaining:
                        current['explanation'] += '\n' + text
                    elif active:
                        current['options'][active] += '\n' + text
                    else:
                        current['question'] += '\n' + text
    if current:
        questions.append(current)
    if metadata:
        questions = [q for q in questions if metadata.first_question <= q['question_number'] <= metadata.last_question]
    counts = {}
    for q in questions:
        counts[q['question_number']] = counts.get(q['question_number'], 0)+1
    for q in questions:
        q['question'] = normalize(q['question'])
        q['options'] = {k:normalize(v) for k,v in q['options'].items()}
        if set(q['options']) != set('ABCD') or not all(q['options'].values()) or len(set(q['options'].values())) != 4:
            q['issues'].append('incomplete_or_duplicate_options')
        if not q['question']:
            q['issues'].append('missing_question_text')
        if counts[q['question_number']] > 1:
            q['issues'].append('repeated_question_number')
        if q['ocr_confidence'] is not None and q['ocr_confidence'] < .9:
            q['issues'].append('low_ocr_confidence')
        if any(re.search(r'[=∑∫√±²³½¼×÷]|\b(?:figure|diagram|चित्र|आकृति)\b', l['text'], re.I) for l in q['evidence']):
            q['issues'].append('check_math_or_diagram_against_original')
    return questions


def parse_key(pages, metadata=None):
    """Only explicit number/option pairs. Grid/CBT IDs stay in the review queue."""
    entries = []
    pair = re.compile(r'(?:^|[\s,;|])(?:Q\.?\s*)?(\d{1,6})\s*[.):=\-]?\s+\(?([A-Da-d1-4१-४कखगघ]|[89Z]|DROP(?:PED)?)\)?(?=$|[\s,;|])', re.I)
    for page in pages:
        header = '\n'.join(line['text'] for line in page['lines'][:8])
        booklet = re.search(r'\bSet\s*[:\-]+\s*([A-Z0-9]+)\b',header,re.I)
        paper = re.search(r'\bPAPER\s*[- ]\s*(II|I)\b',header,re.I)
        language = re.search(r'\b\d{2}-([A-Z]+)\b',header,re.I)
        if metadata:
            if booklet and booklet[1].casefold()!=metadata.booklet.casefold():
                continue
            if paper and paper[1].upper()!=metadata.paper:
                continue
            printed_subject = 'sst' if re.search(r'\bSOCIAL\s+(?:SCIENCE|STUDIES)|\b(?:SST|SOS)\b',header,re.I) else 'math_science' if re.search(r'\bMATH(?:EMATICS|S)?(?:\s*(?:AND|&)\s*SCIENCE|\))',header,re.I) else None
            selected_subject = metadata.subject_option.casefold().strip()
            selected_subject = 'sst' if selected_subject in ('sst','social studies','social science') else 'math_science' if selected_subject in ('math_science','maths & science','mathematics and science') else None
            if printed_subject and selected_subject and printed_subject!=selected_subject:
                continue
            expected_date = re.search(r'20\d{2}-\d{2}-\d{2}',metadata.session)
            printed_date = re.search(r'EXAM(?:\s+DATE)?\s*[-:]?\s*(\d{2})[/-](\d{2})[/-](20\d{2})',header,re.I)
            if expected_date and printed_date and expected_date[0]!=f'{printed_date[3]}-{printed_date[2]}-{printed_date[1]}':
                continue
        explicit_table = bool(re.search(r'QNO\s+ANS',header,re.I))
        for line in page['lines']:
            matches = list(pair.finditer(line['text']))
            residue = pair.sub('',line['text']).strip(' ,;|')
            # A numeric header/grid can resemble several number/answer pairs.
            # Do not choose between those interpretations without a review.
            ambiguous = bool(residue) or (len(matches)>1 and all(m[2].isdigit() for m in matches) and not explicit_table)
            for match in matches:
                raw = match[2].upper()
                number = int(match[1])
                if metadata and explicit_table and metadata.exam_type == 'CTET' and metadata.paper == 'II' and 31 <= number <= 90 and printed_subject != selected_subject:
                    continue
                if metadata and language:
                    # This branch recognizes the explicit CTET QNO/ANS key
                    # layout, where printed language pages contain both roles.
                    if explicit_table and metadata.exam_type=='CTET' and (metadata.language_i or metadata.language_ii):
                        selected = metadata.language_i if 91<=number<=120 else metadata.language_ii if 121<=number<=150 else ''
                    else:
                        selected = metadata.language
                    if selected.strip().casefold()!=language[1].casefold():
                        continue
                allowed = DIGITS if metadata and explicit_table and metadata.exam_type == 'CTET' else 'ABCDकखगघ' + DIGITS
                entries.append({'question_number':number, 'answer':option_letter(raw) if raw in allowed and not ambiguous else None,
                                'raw_answer':raw, 'page':line['page'], 'text':line['text'],
                                'confidence':line.get('confidence'), 'ambiguous_row':ambiguous})
    return entries
