"""Resumable instructional-page extraction with Hindi OCR and explicit diagnostics.

The cache contains source text, never model-generated content. A failed or low
confidence page is kept for diagnosis and cannot become retrieval evidence.
"""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil

from . import config
from .paper_extraction import normalize, ocr_lines

VERSION = 'reading-pages-hin-v1'


def quality_reason(text, hindi=False):
    letters = re.findall(r'[A-Za-z\u0900-\u097f]', text)
    if len(letters) < 35:
        return 'missing_or_sparse_text'
    if len(re.findall(r'[\ufffd\ue000-\uf8ff]', text)) > max(2, len(text)*.005):
        return 'corrupt_or_private_font_encoding'
    if len(re.findall(r'[{}$]|[\x01-\x08\x0b\x0c\x0e-\x1f]', text)) / max(1,len(text)) > .025:
        return 'legacy_or_corrupt_font_encoding'
    if hindi and len(re.findall(r'[\u0900-\u097f]',text)) / len(letters) < .15:
        return 'expected_devanagari_missing_or_legacy_font'
    if len(letters)/max(1,len(text)) < .35:
        return 'unreadable_text_layer'
    return ''


def _ocr(page, number, scale, psm):
    width,height=page.get_size()
    bitmap=page.render(scale=min(scale,4000/max(width,height)))
    try:
        image=bitmap.to_pil().copy()
    finally:
        bitmap.close()
    try:
        lines=[asdict(line) for line in ocr_lines(image,number,'1',psm=psm)]
    finally:
        image.close()
    # Keep line/word order and paragraph breaks; retain low-confidence lines in
    # diagnostics, but do not put them in the readable evidence text.
    usable=[line for line in lines if line['confidence'] is not None and line['confidence'] >= .50]
    text='\n'.join(line['text'] for line in usable)
    weight=sum(max(1,len(line['text'])) for line in usable)
    confidence=sum(line['confidence']*max(1,len(line['text'])) for line in usable)/weight if weight else 0
    return lines,normalize(text),confidence


def _page(job):
    path,number,hindi=job
    import pypdfium2 as pdfium
    result={'page':number,'text':'','lines':[],'method':'text','confidence':None,
            'status':'failed','reason':'','attempts':0}
    try:
        with pdfium.PdfDocument(path) as pdf:
            page=pdf[number-1]
            try:
                layer=page.get_textpage()
                try:
                    native=normalize(layer.get_text_range())
                finally:
                    layer.close()
                reason=quality_reason(native,hindi)
                result['text_layer_reason']=reason
                result['native_characters']=len(native)
                if not reason:
                    result.update(text=native,lines=[{'text':native,'page':number,'bbox':[0,0,*page.get_size()],
                                                     'method':'text','confidence':None}],status='success')
                    return result
                best=None
                for attempt,(scale,psm) in enumerate(((2.5,3),(3.2,6)),1):
                    lines,text,confidence=_ocr(page,number,scale,psm)
                    reason=quality_reason(text,hindi)
                    if best is None or (not reason,confidence,len(text)) > (not best[3],best[2],len(best[1])):
                        best=(lines,text,confidence,reason)
                    result['attempts']=attempt
                    if not reason and confidence>=.65:
                        break
                lines,text,confidence,reason=best
                result.update(lines=lines,text=text,confidence=round(confidence,4),method='ocr',
                              status='success' if not reason and confidence>=.65 else 'needs_review',
                              reason=reason or ('low_ocr_confidence' if confidence<.65 else ''))
            finally:
                page.close()
    except Exception as exc:
        # Do not expose paths, environment variables or provider details.
        result.update(status='failed',reason='page_extraction_failed:'+type(exc).__name__)
    return result


def source_path(source):
    path=(config.ROOT/'resources'/source['path']).resolve()
    if not path.is_relative_to((config.ROOT/'resources').resolve()) or not path.is_file() or path.suffix.lower()!='.pdf':
        raise ValueError('Source PDF is unavailable or outside the resource directory.')
    if not source.get('sha256') or hashlib.sha256(path.read_bytes()).hexdigest()!=source['sha256']:
        raise ValueError('Source PDF checksum does not match the verified manifest.')
    return path


def cache_path(source):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',source['id']):
        raise ValueError('Invalid source identifier.')
    return config.DB.parent/'reading_ocr'/(source['id']+'-'+source['sha256'][:12]+'.json')


def _save(path,payload):
    if shutil.disk_usage(path.parent).free < 96*1024*1024:
        raise ValueError('Disk reserve reached. Free space before resuming OCR.')
    temporary=path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
    temporary.replace(path)


def summary(payload):
    pages=payload.get('pages',[])
    return {'source_id':payload['source_id'],'total_pages':payload['total_pages'],'processed_pages':len(pages),
            'successful_pages':sum(p['status']=='success' for p in pages),
            'ocr_successful_pages':sum(p['status']=='success' and p['method']=='ocr' for p in pages),
            'needs_review_pages':sum(p['status']=='needs_review' for p in pages),
            'failed_pages':sum(p['status']=='failed' for p in pages),
            'unprocessed_pages':payload['total_pages']-len(pages),
            'failed_or_review':[{'page':p['page'],'status':p['status'],'reason':p['reason'],'confidence':p['confidence']}
                               for p in pages if p['status']!='success']}


def extract_document(source,retry=False,page_limit=None,force=False,workers=2,progress=None):
    """Process at most four pages concurrently and commit every batch.

    Native extraction is attempted before OCR. Cached results are tied to both
    source hash and extraction version; retries target failed/review pages only.
    """
    if not 1<=workers<=4 or page_limit is not None and page_limit<1:
        raise ValueError('Use 1–4 extraction workers and a positive page limit.')
    path=source_path(source)
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(path) as pdf:
        total=len(pdf)
    if not 1<=total<=1000:
        raise ValueError('Unexpected source page count; split large bundles first.')
    target=cache_path(source);target.parent.mkdir(parents=True,exist_ok=True)
    payload={'version':VERSION,'source_id':source['id'],'sha256':source['sha256'],
             'total_pages':total,'pages':[],'engine':'PDFium + Tesseract eng+hin'}
    if target.is_file() and not force:
        previous=json.loads(target.read_text(encoding='utf-8'))
        if previous.get('version')==VERSION and previous.get('sha256')==source['sha256']:
            payload=previous
    current={p['page']:p for p in payload['pages']}
    selected=range(1,min(total,page_limit or total)+1)
    pending=[n for n in selected if n not in current or retry and current[n]['status']!='success']
    hindi=str(source.get('language','')).casefold() in ('hindi','hin','hi')
    def commit(batch):
        for result in batch: current[result['page']]=result
        payload['pages']=sorted(current.values(),key=lambda p:p['page'])
        payload['updated_at']=datetime.now(timezone.utc).isoformat()
        _save(target,payload)
        if progress: progress(summary(payload))
    if workers==1:
        for start in range(0,len(pending),5):
            commit([_page((str(path),n,hindi)) for n in pending[start:start+5]])
    elif pending:
        with ProcessPoolExecutor(max_workers=workers) as executor:
            for start in range(0,len(pending),5):
                jobs=[(str(path),n,hindi) for n in pending[start:start+5]]
                commit(list(executor.map(_page,jobs)))
    return payload
