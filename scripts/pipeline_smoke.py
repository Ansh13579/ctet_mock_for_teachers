"""Real local OCR/PDF/embedding smoke checks, using synthetic documents only.

No AWS or paid inference calls. Fixtures and results are clearly labelled synthetic.
"""
from pathlib import Path
import json
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.dataset_models import PaperMetadata
from app.paper_extraction import extract_pages, parse_questions
from app import embeddings


def text_pdf(path):
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
    writer=PdfWriter()
    page=writer.add_blank_page(width=612,height=792)
    font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
    page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
    stream=DecodedStreamObject()
    stream.set_data(rb'BT /F1 14 Tf 40 740 Td (1. Which number is even?) Tj 0 -35 Td (A\) Three) Tj 0 -35 Td (B\) Four) Tj 0 -35 Td (C\) Five) Tj 0 -35 Td (D\) Seven) Tj ET')
    page[NameObject('/Contents')]=writer._add_object(stream)
    with path.open('wb') as file:writer.write(file)


def run():
    from PIL import Image,ImageDraw,ImageFont
    metadata=PaperMetadata(exam_type='CTET',year=2024,paper='I',paper_id='SYNTHETIC-SMOKE',session='SYNTHETIC',booklet='SYNTHETIC',language='Hindi/English')
    result={}
    with tempfile.TemporaryDirectory(prefix='ctet-pipeline-smoke-') as directory:
        root=Path(directory)
        image=Image.new('RGB',(1700,1100),'white')
        draw=ImageDraw.Draw(image)
        font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',44)
        for index,line in enumerate(['1. Which number is even?','A) Three','B) Four','C) Five','D) Seven']):
            draw.text((100,100+index*120),line,font=font,fill='black')
        image.save(root/'scan.png')
        image.save(root/'scan.pdf','PDF',resolution=150.)
        text_pdf(root/'text.pdf')
        for filename in ('text.pdf','scan.png','scan.pdf'):
            pages=[{'page':page,'lines':lines,'method':method} for page,lines,method in extract_pages(root/filename,metadata)]
            questions=parse_questions(pages)
            assert len(questions)==1,(filename,pages)
            q=questions[0]
            assert 'even' in q['question'].lower() and len(q['options'])==4,(filename,q)
            assert q['correct_answer'] is None
            result[filename]={'questions':len(questions),'methods':list({p['method'] for p in pages}),'confidence':q['ocr_confidence']}
        # Chromium shapes Indic conjuncts correctly even when a Windows Pillow
        # wheel lacks RAQM. An unshaped bitmap is not a valid Hindi OCR fixture.
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1900,'height':600})
            page.set_content('<html lang="hi"><style>body{font:54px "Nirmala UI";padding:50px;color:black;background:white}p{margin:40px 0}</style><p>बच्चे खेल और गतिविधियों से सीखते हैं।</p><p>शिक्षा और बाल विकास</p></html>')
            page.screenshot(path=str(root/'hindi.png'))
            browser.close()
        extracted=' '.join(line['text'] for _,lines,_ in extract_pages(root/'hindi.png',metadata) for line in lines)
        assert 'शिक्षा' in extracted and 'विकास' in extracted,extracted
        result['hindi_ocr']=extracted
        vectors=embeddings.encode(['बच्चे खेल और गतिविधियों से सीखते हैं।','Children learn through play and activities.','Mountains and rivers are geographical features.'])
        similarity=lambda a,b:sum(x*y for x,y in zip(a,b))
        related,unrelated=similarity(vectors[0],vectors[1]),similarity(vectors[0],vectors[2])
        assert related>unrelated,(related,unrelated)
        result['multilingual_semantics']={'related_cosine':round(related,3),'unrelated_cosine':round(unrelated,3),'dimension':len(vectors[0])}
    output=Path(__file__).resolve().parents[1]/'test-results/pipeline-smoke.json'
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__=='__main__':run()
