from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from fnmatch import fnmatch
from threading import Thread
from urllib.parse import urlparse
import os

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth
from .config import ROOT, allowed_hosts, is_cloud, model_settings
from .storage import initialize, connection
from .models import TestRequest, SaveRequest, SearchRequest
from .blueprint import LABELS
from .library import discover_sources, build_index, library_status, search
from .exams import assemble_bank, create_attempt, attempt, history, load_bank
from .generation import (GenerationLimitError, cached_questions, create_job, job_record, job_history,
                         status as generation_status, update_job)
from .jobs import enqueue, run_local
from .repository import ConflictError, get_store
from .pyq import pyq_catalogue, get_record, local_pdf_path, s3_object_key, SAVED_STATUSES
from . import question_dataset, adaptive, mock_catalogue
from .dataset_models import PaperMetadata, QuestionReview, DatasetSearch, PageTranscription
from .embeddings import EmbeddingUnavailable
from pathlib import Path
import json

POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ctet-generation')
INGEST_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ctet-paper-import')


@asynccontextmanager
async def lifespan(application):
    if not is_cloud():
        initialize()
        from .reading import sync_catalogue
        sync_catalogue()
        from .learning_knowledge import recover_interrupted
        recover_interrupted()
        if os.getenv('CTET_AUTO_EMBED','true').lower()=='true':
            INGEST_POOL.submit(_embed_questions)
        with connection() as db:
            db.execute("UPDATE paper_documents SET status='failed',error='Import interrupted by server restart. Upload the same file and metadata to resume.' WHERE status IN ('queued','processing')")
        discover_sources()
        for row in get_store().query('USER#local', 'JOB#'):
            if row['status'] in ('running', 'queued'):
                update_job('local', row['id'], {'status': 'failed', 'error': 'Server restarted. Please start generation again.'})
        with connection() as db:
            chunks = db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
        if chunks == 0:
            Thread(target=build_index, daemon=True, name='ctet-index').start()
    yield


app = FastAPI(title='Abhyas CTET', lifespan=lifespan)
from .learning_routes import router as learning_router
app.include_router(learning_router)
from .reading_routes import router as reading_router
app.include_router(reading_router)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())


@app.middleware('http')
async def request_protection(request: Request, call_next):
    if request.method in ('POST', 'PUT', 'DELETE') and request.url.path.startswith('/api/'):
        if request.headers.get('x-ctet-client') != 'abhyas':
            return JSONResponse({'detail': 'Missing application request header.'}, status_code=403)
        origin = request.headers.get('origin')
        if origin:
            parsed = urlparse(origin)
            same_origin = origin == f'{request.url.scheme}://{request.headers.get("host")}'
            public_origin = os.getenv('CTET_PUBLIC_ORIGIN', '').rstrip('/')
            cloud_origin = is_cloud() and parsed.scheme == 'https' and (
                origin == public_origin if public_origin else any(fnmatch(parsed.netloc, host) for host in allowed_hosts()))
            if not same_origin and not cloud_origin:
                return JSONResponse({'detail': 'Cross-origin writes are not allowed.'}, status_code=403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'same-origin'
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


@app.exception_handler(ConflictError)
async def conflict_handler(request, exc):
    return JSONResponse({'detail': 'This record is being updated. Please try again.'}, status_code=409)


@app.get('/api/health')
def health():
    return {'status': 'ok', 'app': 'Abhyas CTET'}


@app.get('/api/session')
def session(request: Request, response: Response):
    return auth.session(request, response)


@app.post('/api/auth/signup')
def signup(payload: auth.Credentials):
    return auth.signup(payload)


@app.post('/api/auth/confirm')
def confirm(payload: auth.Confirmation):
    return auth.confirm(payload)


@app.post('/api/auth/login')
def login(payload: auth.Credentials, response: Response):
    return auth.login(payload, response)


@app.post('/api/auth/logout')
def logout(response: Response, request: Request):
    return auth.logout(response, request)


@app.post('/api/auth/resend')
def resend(payload: auth.EmailRequest):
    return auth.resend(payload)


@app.post('/api/auth/forgot')
def forgot(payload: auth.EmailRequest):
    return auth.forgot(payload)


@app.post('/api/auth/reset')
def reset(payload: auth.PasswordReset):
    return auth.reset(payload)


@app.get('/api/dashboard')
def dashboard(user=Depends(auth.current_user)):
    library, bank = library_status(), load_bank()
    return {**history(owner=user['id']), 'library': {key: library[key] for key in ['chunks', 'indexed_sources', 'index_job']},
            'model': model_settings(), 'generation': generation_status(user['id']),
            'bank_count': len(bank), 'subject_counts': {subject: sum(q['subject'] == subject for q in bank) for subject in LABELS}}


@app.get('/api/generation/status')
def generation_allowance(user=Depends(auth.current_user)):
    return generation_status(user['id'])


@app.get('/api/generation/history')
def generation_history(user=Depends(auth.current_user)):
    return {'jobs': job_history(user['id'])}


@app.get('/api/library')
def library(user=Depends(auth.current_user)):
    return {**library_status(), 'read_only': is_cloud()}


@app.get('/api/pyq')
def previous_papers(user=Depends(auth.current_user)):
    return pyq_catalogue()


@app.get('/api/pyq/{record_id}/download')
def download_previous_paper(record_id: str, user=Depends(auth.current_user)):
    record = get_record(record_id)
    if not record or record.get('status') not in SAVED_STATUSES or not record.get('path') or not record['path'].lower().endswith('.pdf'):
        raise HTTPException(404, 'This paper is not available as a validated PDF.')
    if is_cloud():
        import boto3
        bucket = os.getenv('CTET_ASSETS_BUCKET')
        if not bucket:
            raise HTTPException(503, 'The private paper collection is not configured.')
        # A short-lived link follows authorization. Bucket contents stay private;
        # no arbitrary user-supplied object key is accepted.
        url = boto3.client('s3').generate_presigned_url('get_object', Params={
            'Bucket': bucket, 'Key': s3_object_key(record),
            'ResponseContentType': 'application/pdf',
            'ResponseContentDisposition': f'inline; filename="{record_id}.pdf"'}, ExpiresIn=120)
        return RedirectResponse(url, status_code=302)
    path = local_pdf_path(record, verify_hash=True)
    if path is None:
        raise HTTPException(404, 'The PDF is missing. Check the collection report.')
    return FileResponse(path, media_type='application/pdf', filename=record_id + '.pdf', content_disposition_type='inline')


@app.post('/api/library/index')
def index_library(user=Depends(auth.current_user)):
    if is_cloud():
        raise HTTPException(403, 'Prepare and upload the study index offline to avoid cloud extraction costs.')
    if not library_status()['index_job']['running']:
        Thread(target=build_index, kwargs={'force': True}, daemon=True).start()
    return {'message': 'Indexing started. Readable pages will be available for retrieval.'}


@app.post('/api/library/search')
def search_library(payload: SearchRequest, user=Depends(auth.current_user)):
    return {'results': search(payload.query, payload.subject, 6)}


@app.get('/api/sources/{source_id}')
def source_details(source_id: str, page: int | None = None, user=Depends(auth.current_user)):
    with connection() as db:
        source = db.execute('SELECT id,title,kind,url,status,note,pages FROM sources WHERE id=?', (source_id,)).fetchone()
        if not source:
            raise HTTPException(404, 'Source not found')
        if page:
            rows = db.execute('SELECT id,page,text FROM chunks WHERE source_id=? AND page=? LIMIT 5', (source_id, page)).fetchall()
        else:
            rows = db.execute('SELECT id,page,text FROM chunks WHERE source_id=? ORDER BY page LIMIT 3', (source_id,)).fetchall()
    result={'source': dict(source), 'excerpts': [dict(r) for r in rows]}
    if not is_cloud():
        from .reading import load_manifest
        from .reading_ocr import cache_path, summary
        record=next((r for r in load_manifest() if r['id']==source_id),None)
        if record and record.get('sha256'):
            path=cache_path(record)
            if path.is_file():
                result['diagnostics']=summary(json.loads(path.read_text(encoding='utf-8')))
    return result


@app.get('/api/mocks')
def list_numbered_mocks(mode: str='subject', subject: str='cdp', count: int=mock_catalogue.SUBJECT_MOCK_QUESTIONS,
                        exam_type: str='CTET', difficulty: str | None=None, user=Depends(auth.current_user)):
    try:
        payload = mock_catalogue.CatalogueRequest(mode=mode, subject=subject, count=count,
                                                  exam_type=exam_type, difficulty=difficulty)
        return mock_catalogue.catalogue(payload, user['id'])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post('/api/mocks/start')
def start_numbered_mock(payload: mock_catalogue.CatalogueStart, user=Depends(auth.current_user)):
    try:
        return {'attempt_id':mock_catalogue.start(payload, user['id'])}
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post('/api/tests')
def start_test(payload: TestRequest, user=Depends(auth.current_user)):
    owner = user['id']
    if payload.engine == 'extracted':
        try:
            decision = adaptive.select_difficulty(owner,payload) if payload.mode != 'subject' else None
            questions = question_dataset.assemble_extracted(payload,difficulty=decision['difficulty'] if decision else payload.difficulty)
            aid = create_attempt(payload,questions,owner=owner)
            if decision:
                adaptive.save_decision(owner,aid,decision)
            return {'attempt_id':aid, 'adaptive':decision}
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
    if payload.engine == 'bank':
        try:
            return {'attempt_id': create_attempt(payload, assemble_bank(payload), owner=owner)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    saved = None if payload.force_new and payload.engine == 'rag' else cached_questions(payload)
    if saved:
        return {'attempt_id': create_attempt(payload.model_copy(update={'engine': 'saved'}), saved, owner=owner), 'cached': True}
    if payload.engine == 'saved':
        raise HTTPException(409, 'No saved generated set matches this test yet. Choose starter questions or generate a new set.')
    settings = model_settings()
    if not settings['configured']:
        raise HTTPException(409, settings['message'] + ' Missing: ' + ', '.join(settings['missing']))
    if settings['provider'] != 'bedrock':
        raise HTTPException(409, 'Budgeted generation requires the Amazon Bedrock provider.')
    if not library_status()['chunks']:
        raise HTTPException(409, 'The library is not indexed yet. Check Study Library.')
    try:
        jid = create_job(owner, payload)
    except GenerationLimitError as exc:
        raise HTTPException(429, str(exc)) from None
    try:
        if is_cloud():
            enqueue(owner, jid)
        else:
            POOL.submit(run_local, owner, jid)
    except Exception:
        update_job(owner, jid, {'status': 'failed', 'error': 'Generation could not be started. Please try again.'})
        raise HTTPException(503, 'Generation could not be started. Please try again.') from None
    return {'job_id': jid}


def local_dataset_admin(user):
    if is_cloud() or user['id'] != 'local':
        raise HTTPException(403,'Import and review papers in the local administrator workspace, then deploy the prepared dataset.')


@app.get('/api/adaptive')
def adaptive_status(user=Depends(auth.current_user)):
    return adaptive.status(user['id'])


@app.get('/api/dataset')
def dataset_status(user=Depends(auth.current_user)):
    return question_dataset.overview()


@app.post('/api/dataset/search')
def search_dataset(payload: DatasetSearch,user=Depends(auth.current_user)):
    try:
        return question_dataset.retrieve(payload)
    except EmbeddingUnavailable as exc:
        raise HTTPException(503,str(exc)) from None


@app.post('/api/dataset/upload')
async def upload_paper(request: Request,metadata: str,filename: str,user=Depends(auth.current_user)):
    local_dataset_admin(user)
    try:
        meta = PaperMetadata.model_validate_json(metadata)
    except ValueError:
        raise HTTPException(422,'Valid paper metadata is required.') from None
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > 25*1024*1024:
            raise HTTPException(413,'Maximum upload size is 25 MB.')
    try:
        did = question_dataset.register_document(bytes(content),filename,meta)
        current = question_dataset.document_status(did)
        if current['status'] not in ('complete','processing'):
            INGEST_POOL.submit(_process_paper,did)
        return {'document_id':did,'status':current['status']}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None


def _process_paper(did):
    try:
        question_dataset.process_document(did)
    except ValueError:
        pass  # A durable, sanitized failure is available in document status.


@app.get('/api/dataset/review')
def dataset_review_queue(limit:int=25,offset:int=0,user=Depends(auth.current_user)):
    local_dataset_admin(user)
    if not 1<=limit<=50 or not 0<=offset<=100000:
        raise HTTPException(422,'Invalid pagination.')
    return {'questions':question_dataset.review_queue(limit,offset)}


@app.post('/api/dataset/questions/{qid}/review')
def review_dataset_question(qid:str,payload:QuestionReview,user=Depends(auth.current_user)):
    local_dataset_admin(user)
    try:
        result = question_dataset.review(qid,payload)
        if result['status']=='approved' and os.getenv('CTET_AUTO_EMBED','true').lower()=='true':
            INGEST_POOL.submit(_embed_questions)
        return result
    except KeyError:
        raise HTTPException(404,'Question not found') from None
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None


def _embed_questions():
    try:
        question_dataset.index_embeddings()
    except (EmbeddingUnavailable,ImportError):
        # Missing vectors stay durable in SQLite and are picked up after model
        # installation or the next restart/approval. Explicit `embed` reports
        # setup errors; a missing optional encoder must not undo a valid review.
        pass


@app.get('/api/dataset/documents/{did}')
def dataset_document(did:str,user=Depends(auth.current_user)):
    try:
        return question_dataset.document_status(did)
    except KeyError:
        raise HTTPException(404,'Document not found') from None


@app.get('/api/dataset/documents/{did}/file')
def dataset_document_file(did:str,user=Depends(auth.current_user)):
    with connection() as db:
        row = db.execute('SELECT filename,path,sha256 FROM paper_documents WHERE id=?',(did,)).fetchone()
    if not row:
        raise HTTPException(404,'Document not found')
    if is_cloud():
        import boto3
        if not row['path'].startswith('dataset/') or '..' in row['path']:
            raise HTTPException(404,'Source unavailable')
        return RedirectResponse(boto3.client('s3').generate_presigned_url('get_object',Params={
            'Bucket':os.environ['CTET_ASSETS_BUCKET'],'Key':row['path']},ExpiresIn=120),status_code=302)
    path = Path(row['path']).resolve()
    from .config import DB
    if (DB.parent / 'dataset_uploads').resolve() not in path.parents or not path.is_file():
        raise HTTPException(404,'Source unavailable')
    import hashlib
    if hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:
        raise HTTPException(409,'The source file has changed. Re-import and review it before use.')
    return FileResponse(path,filename=row['filename'],content_disposition_type='inline')


@app.get('/api/dataset/documents/{did}/pages/{page}')
def extracted_page(did:str,page:int,user=Depends(auth.current_user)):
    local_dataset_admin(user)
    try:
        return question_dataset.page_text(did,page)
    except KeyError:
        raise HTTPException(404,'Extracted page not found') from None


@app.post('/api/dataset/documents/{did}/pages/{page}')
def transcribe_extracted_page(did:str,page:int,payload:PageTranscription,user=Depends(auth.current_user)):
    local_dataset_admin(user)
    try:
        return question_dataset.transcribe_page(did,page,payload.text)
    except KeyError:
        raise HTTPException(404,'Extracted page not found') from None
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None


@app.get('/api/jobs/{jid}')
def job(jid: str, user=Depends(auth.current_user)):
    try:
        row = job_record(user['id'], jid)
    except KeyError:
        raise HTTPException(404, 'Generation job not found') from None
    return {key: row[key] for key in ('id', 'status', 'progress', 'message', 'created', 'attempt_id', 'error') if key in row}


def _attempt(aid, owner, **kwargs):
    try:
        return attempt(aid, owner=owner, **kwargs)
    except KeyError:
        raise HTTPException(404, 'Test not found') from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get('/api/attempts/{aid}')
def read_attempt(aid: str, user=Depends(auth.current_user)):
    return _attempt(aid, user['id'])


@app.post('/api/attempts/{aid}/save')
def save_attempt(aid: str, payload: SaveRequest, user=Depends(auth.current_user)):
    return _attempt(aid, user['id'], updates=payload.answers)


@app.post('/api/attempts/{aid}/submit')
def submit_attempt(aid: str, payload: SaveRequest, user=Depends(auth.current_user)):
    return _attempt(aid, user['id'], updates=payload.answers, submit=True)


app.mount('/static', StaticFiles(directory=ROOT / 'web'), name='static')


@app.get('/')
def home():
    return FileResponse(ROOT / 'web/index.html')
