"""Verify NCERT chapter PDFs against publisher book entries, contents and titles.

Offline admin collector. No LLM calls. Never generates URLs from class/title;
the publisher's literal chapter-renderer expression supplies each PDF address.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import sys
from threading import Lock
import time
from urllib.parse import urljoin

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.ncert_catalogue import DIRECTORY, CATALOGUE, official_url, validate_record

PAGE = DIRECTORY / 'official_textbooks.html'
BOOKS = DIRECTORY / 'discovered_books.json'
MAX_BYTES = 25 * 1024 * 1024
PDF_LOCK = Lock()
SUBJECTS = {'Mathematics':'math','Science':'science','Social Science':'sst',
            'The World Around Us':'evs','Environmental Studies':'evs','Hindi':'hindi','English':'english',
            'Biology':'science','Physics':'science','Chemistry':'science','History':'sst',
            'Geography':'sst','Political Science':'sst','Economics':'sst','Psychology':'cdp'}


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    data=json.dumps(value,ensure_ascii=False,indent=2)
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(data,encoding='utf-8')
    temp.replace(path)


def client():
    return httpx.Client(verify=ssl.create_default_context(),timeout=35,follow_redirects=False,
                        headers={'User-Agent':'CTET-Reading-Research/1.0'})


def request(session,url,headers=None):
    for _ in range(5):
        if not official_url(url):
            raise ValueError('A request or redirect left the official NCERT hosts.')
        for attempt in range(3):
            try:
                response=session.get(url,headers=headers)
                break
            except (httpx.TransportError,httpx.TimeoutException):
                if attempt==2: raise
                time.sleep(.4*(attempt+1))
        if response.status_code in (301,302,303,307,308):
            url=urljoin(url,response.headers.get('location',''))
            continue
        response.raise_for_status()
        return response
    raise ValueError('Too many official redirects.')


def pdf_bytes(session,url):
    parts,start,total=[],0,None
    while total is None or start<total:
        r=request(session,url,{'Range':f'bytes={start}-{start+262143}'})
        content=r.content
        if r.status_code==200:
            if start or len(content)>MAX_BYTES or not content.startswith(b'%PDF-') or b'%%EOF' not in content[-2048:]:
                raise ValueError('Official PDF was truncated or is not a complete PDF.')
            return content
        m=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',r.headers.get('content-range',''))
        if not m: raise ValueError('Official PDF range response is invalid.')
        low,high,length=map(int,m.groups())
        if low!=start or len(content)!=high-low+1 or length>MAX_BYTES or total is not None and total!=length:
            raise ValueError('Official PDF range was incomplete or too large.')
        total=length;start=high+1;parts.append(content)
    data=b''.join(parts)
    if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-2048:]:
        raise ValueError('Official PDF was truncated.')
    return data


def renderer_url(html,book,chapter):
    if not 1<=chapter<=book['chapters']:
        raise ValueError('Chapter is outside the official book entry.')
    pattern=(r'if\s*\(\s*ss\s*==\s*'+str(chapter)+r'\s*\)\s*\{[^}]*?'
             r'omyFrame\.src\s*=\s*["\']([^"\']+)["\']\s*\+\s*name\s*\+\s*["\']([^"\']+\.pdf)["\']')
    m=re.search(pattern,html,re.S)
    if not m: raise ValueError('NCERT chapter renderer could not be verified.')
    url=urljoin(book['source_url'],m[1]+book['code']+m[2])
    if not official_url(url,direct_pdf=True): raise ValueError('Invalid official chapter URL.')
    return url


def discover(html):
    html=re.sub(r'/\*.*?\*/','',html,flags=re.S)
    html=re.sub(r'(?m)^\s*//.*$','',html)
    tokens=re.finditer(r'(if\s*\(\s*\(?\s*document\.test\.tclass\.value\s*==\s*["\']?(\d+)["\']?\s*\))|'
        r'(document\.test\.tsubject\.options\[sind\]\.text\s*==\s*["\']([^"\']+)["\'])|'
        r'document\.test\.tbook\.options\[(\d+)\]\.(text|value)\s*=\s*["\']([^"\']*)["\']',html)
    grade,subject,values,records=None,'',{},[]
    for t in tokens:
        if t[2]: grade,subject,values=int(t[2]),'',{}
        elif t[4]: subject,values=unescape(t[4]).strip(),{}
        elif grade:
            item=values.setdefault(t[5],{});item[t[6]]=unescape(t[7]).strip()
            if item.get('text') and item.get('value'):
                m=re.search(r'textbook\.php\?([a-z0-9]+)=0-(\d+)',item['value'],re.I)
                if m and 1<=grade<=12:
                    records.append({'class_level':grade,'subject_name':subject,'book_name':item['text'],
                        'code':m[1],'chapters':int(m[2]),'source_url':'https://ncert.nic.in/textbook.php',
                        'book_entry_url':urljoin('https://ncert.nic.in/',item['value'])})
                item.clear()
    return list({(b['class_level'],b['code']):b for b in records}.values())


def language(book):
    code=book['code'];name=book['book_name']
    if book['subject_name']=='Hindi' or '(Hindi)' in name or len(code)>1 and code[1]=='h': return 'Hindi'
    if book['subject_name']=='English' or '(English)' in name or len(code)>1 and code[1]=='e': return 'English'
    return ''


def text_pdf(content):
    import pypdfium2 as pdfium
    pages=[]
    with PDF_LOCK:
        with pdfium.PdfDocument(content) as pdf:
            if not 1<=len(pdf)<=300: raise ValueError('Unexpected chapter page count.')
            for i in range(len(pdf)):
                p=pdf[i]
                try:
                    t=p.get_textpage()
                    try: pages.append(t.get_text_range())
                    finally: t.close()
                finally: p.close()
    return pages


def ocr_pdf_pages(content,indices):
    import pypdfium2 as pdfium
    from app.paper_extraction import ocr_lines
    result=[]
    for index in indices:
        with PDF_LOCK:
            with pdfium.PdfDocument(content) as pdf:
                p=pdf[index]
                try:
                    bm=p.render(scale=2.5)
                    try: image=bm.to_pil().copy()
                    finally: bm.close()
                finally: p.close()
        result.append('\n'.join(line.text for line in ocr_lines(image,index+1,'1') if line.confidence is not None and line.confidence>=.70))
    return result


def normalized(value):
    return re.sub(r'\W+','',value.casefold())


def chapter_title(page_text,number,front_text=''):
    front_text=re.sub(r'(?im)(Chapter\s+\d+)\s*\n',r'\1 ',front_text)
    for line in front_text.splitlines():
        m=re.match(r'^\s*(?:Chapter\s+)?'+str(number)+r'(?:\.(?!\d)\s+|\s*:\s*|\s+)(.{3,150}?)\s+\d+\s*$',line.strip(),re.I)
        if not m: continue
        candidate=re.split(r'\s*\(',m[1].strip(' .–-'),maxsplit=1)[0].strip()
        if len(candidate)>=2 and normalized(candidate) in normalized(page_text[:5000]): return candidate
    raise ValueError('Chapter title was not confirmed by both contents and actual chapter PDF.')


def frontmatter(session,book,html,offline=False):
    m=re.search(r'omyFrame\.src\s*=\s*["\']([^"\']+)["\']\s*\+\s*name\s*\+\s*["\'](ps\.pdf)["\']',html)
    if not m: raise ValueError('Publisher preliminary-section link missing.')
    url=urljoin(book['source_url'],m[1]+book['code']+m[2])
    path=DIRECTORY/'frontmatter'/(book['code']+'.pdf')
    if path.is_file() and path.stat().st_size: content=path.read_bytes()
    elif offline: raise ValueError('Preliminary pages are not cached.')
    else:
        content=pdf_bytes(session,url);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(content)
    pages=text_pdf(content);text='\n'.join(pages)
    if language(book)=='Hindi':
        cache=path.with_suffix('.ocr.txt')
        if cache.is_file(): ocr=cache.read_text(encoding='utf-8')
        else:
            ocr='\n'.join(ocr_pdf_pages(content,range(max(0,len(pages)-4),len(pages))))
            cache.write_text(ocr,encoding='utf-8')
        text+='\n'+ocr
    edition=[s.strip() for s in text.splitlines() if re.search(r'\b(?:edition|reprint|revised)\b|संस्करण|पुनर्मुद्रण',s,re.I)]
    return {'text':text,'url':url,'edition':next((s for s in edition if len(s)>6),'Publication version not stated in extracted text'),'edition_evidence':edition[:15]}


def collect_book(book,numbers,html,force=False,offline=False):
    rows,errors=[],[]
    with client() as session:
        try: front=frontmatter(session,book,html,offline)
        except Exception as exc:
            return [],[{'book':book['code'],'stage':'frontmatter','error':type(exc).__name__}]
        for number in numbers:
            try:
                if shutil.disk_usage(ROOT).free<128*1024*1024: raise ValueError('Disk reserve reached; collection paused.')
                url=renderer_url(html,book,number)
                path=DIRECTORY/'files'/(book['code']+f'-{number:02}.pdf')
                if path.is_file() and path.stat().st_size and not force: content=path.read_bytes()
                elif offline: raise ValueError('Chapter PDF is not cached.')
                else: content=pdf_bytes(session,url)
                pages=text_pdf(content);first=pages[0];used_ocr=False
                try: title=chapter_title(first,number,front['text'])
                except ValueError:
                    if language(book)!='Hindi': raise
                    first=ocr_pdf_pages(content,[0])[0];title=chapter_title(first,number,front['text']);used_ocr=True
                if not re.search(r'NCERT|National Council|राष्ट्रीय|परिषद',front['text'],re.I): raise ValueError('Publisher identity is missing.')
                tokens=[w for w in re.findall(r'[A-Za-z]{4,}',book['book_name']) if w.lower() not in {'english','hindi','part'}]
                aliases={'malhar':['मल्हार'],'sarangi':['सारंगी'],'veena':['वीणा']}
                tokens += [v for w in tokens.copy() for v in aliases.get(w.lower(),[])]
                if tokens and not any(normalized(w) in normalized(front['text']) for w in tokens): raise ValueError('Book title did not match preliminary pages.')
                record={'id':f'ncert-{book["code"]}-{number:02}','class_level':book['class_level'],'subject':SUBJECTS[book['subject_name']],
                    'book_name':book['book_name'],'book_code':book['code'],'chapter_number':number,'chapter_title':title,'topics':[title],
                    'description':' '.join(first.split())[:600],'language':language(book),'edition':front['edition'],'edition_evidence':front['edition_evidence'],
                    'source_url':book['book_entry_url'],'chapter_pdf_url':url,'verification_status':'verified','verified_at':now(),
                    'sha256':hashlib.sha256(content).hexdigest(),'file':path.relative_to(ROOT).as_posix(),'pages':len(pages),
                    'verification_evidence':{'chapter_title_checked':True,'contents_title_checked':True,'book_identity_checked':True,'publisher_renderer_checked':True,
                        'title_ocr_used':used_ocr,'chapter_first_page':' '.join(first.split())[:1500],'frontmatter_url':front['url'],
                        'publisher_renderer_snapshot':'official_textbooks.html'}}
                if not validate_record(record): raise ValueError('Invalid verified record.')
                path.parent.mkdir(parents=True,exist_ok=True)
                if force or not path.is_file() or path.stat().st_size!=len(content): path.write_bytes(content)
                record['link_verified_at'] = datetime.fromtimestamp(path.stat().st_mtime,timezone.utc).isoformat()
                record['link_status'] = 'verified'
                rows.append(record)
            except Exception as exc:
                errors.append({'book':book['code'],'chapter':number,'stage':'chapter','error':type(exc).__name__,
                    'reason':str(exc)[:200] if isinstance(exc,ValueError) else 'Official download or PDF parsing failed.'})
    return rows,errors


def selected_books(books):
    return [b for b in books if b['subject_name'] in SUBJECTS and language(b) in ('English','Hindi')]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--discover',action='store_true');parser.add_argument('--books',nargs='*')
    parser.add_argument('--chapters',default='1,2');parser.add_argument('--workers',type=int,default=4,choices=range(1,9))
    parser.add_argument('--limit-books',type=int,default=0);parser.add_argument('--revalidate',action='store_true')
    parser.add_argument('--local-only',action='store_true',help='Rebuild catalogue evidence from cached PDFs, without downloads.')
    args=parser.parse_args();DIRECTORY.mkdir(parents=True,exist_ok=True)
    if args.discover or not PAGE.is_file():
        if args.local_only: parser.error('No cached publisher snapshot.')
        with client() as session: html=request(session,'https://ncert.nic.in/textbook.php').text
        books=discover(html)
        if not books: raise SystemExit('Official selector format changed; no catalogue was replaced.')
        PAGE.write_text(html,encoding='utf-8');atomic_json(BOOKS,books)
    html=PAGE.read_text(encoding='utf-8');books=json.loads(BOOKS.read_text(encoding='utf-8'))
    selected=[b for b in books if b['code'] in args.books] if args.books else selected_books(books)
    if args.limit_books: selected=selected[:args.limit_books]
    try: existing=json.loads(CATALOGUE.read_text(encoding='utf-8'))
    except (OSError,ValueError): existing={'chapters':[]}
    records={r['id']:r for r in existing['chapters'] if validate_record(r)};errors=[]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs={}
        for book in selected:
            nums=list(range(1,book['chapters']+1)) if args.chapters=='all' else [int(n) for n in args.chapters.split(',') if 1<=int(n)<=book['chapters']]
            jobs[pool.submit(collect_book,book,nums,html,args.revalidate,args.local_only)]=book
        for job in as_completed(jobs):
            rows,failures=job.result();records.update({r['id']:r for r in rows});errors.extend(failures)
            if args.revalidate and failures:
                failed_numbers={f.get('chapter') for f in failures}
                for cid,record in records.items():
                    if record.get('book_code')==jobs[job]['code'] and (None in failed_numbers or record['chapter_number'] in failed_numbers):
                        record['link_status']='unavailable'
                        record['last_validation_attempt']=now()
            print(jobs[job]['code'],len(rows),'verified,',len(failures),'pending',flush=True)
            result={'schema_version':1,'updated_at':now(),'chapters':sorted(records.values(),key=lambda r:(r['class_level'],r['subject'],r['id'])),
                    'coverage':{'complete':False,'classes':sorted({r['class_level'] for r in records.values()}),'verified_chapters':len(records),
                                'notes':['Representative verified chapters; full textbook and language coverage is not claimed.']}}
            atomic_json(CATALOGUE,result)
    atomic_json(DIRECTORY/'collection_errors.json',errors)
    print(json.dumps({'verified_chapters':len(records),'pending_checks':len(errors)}))


if __name__=='__main__': main()
