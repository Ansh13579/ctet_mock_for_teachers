"""Authenticated local learning APIs; answers always come from owned attempts."""
from concurrent.futures import ThreadPoolExecutor
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from . import auth, config, learning, learning_knowledge as knowledge, learning_model
from .embeddings import EmbeddingUnavailable
from .learning_models import LearningDocumentMetadata

router = APIRouter(prefix='/api/learning')
INGEST = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ctet-learning-import')


def _local():
    if config.is_cloud():
        raise HTTPException(503, 'Topic learning is currently available in the local application only.')


def _admin(user):
    _local()
    if user['id'] != 'local':
        raise HTTPException(403, 'Import study material in the local administrator workspace.')


@router.get('/status')
def status(user=Depends(auth.current_user)):
    settings = learning_model.settings_public()
    return {**settings, 'enabled': learning.enabled(), 'local_admin': not config.is_cloud() and user['id'] == 'local',
            'knowledge': knowledge.overview() if not config.is_cloud() else {'documents': [], 'chunks': 0, 'vectors': 0}}


@router.post('/explain')
def explain(payload: learning.ExplainRequest, user=Depends(auth.current_user)):
    try:
        return learning.explain(user['id'], payload)
    except (learning.LearningError, learning_model.LearningModelError) as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


@router.get('/sources')
def sources(user=Depends(auth.current_user)):
    _local()
    return knowledge.overview()


def _process(did):
    try:
        knowledge.process_document(did)
    except (ValueError, RuntimeError):
        return  # Processing records a sanitized durable error.
    if os.getenv('CTET_AUTO_EMBED', 'true').lower() == 'true':
        try:
            knowledge.embed_pending()
        except (EmbeddingUnavailable, ImportError):
            pass  # Lexical retrieval remains available; explicit CLI embed retries.


@router.post('/upload')
async def upload(request: Request, metadata: str, filename: str, user=Depends(auth.current_user)):
    _admin(user)
    if len(metadata) > 12000 or len(filename) > 250:
        raise HTTPException(422, 'Study material metadata is too large.')
    try:
        meta = LearningDocumentMetadata.model_validate_json(metadata)
    except ValueError:
        raise HTTPException(422, 'Valid study material metadata and a subject are required.') from None
    content = bytearray()
    async for part in request.stream():
        content.extend(part)
        if len(content) > 25 * 1024 * 1024:
            raise HTTPException(413, 'Maximum upload size is 25 MB.')
    try:
        did = knowledge.register_document(bytes(content), filename, meta)
        current = knowledge.document_status(did)
        if current['status'] not in ('complete', 'processing'):
            INGEST.submit(_process, did)
        return {'document_id': did, 'status': current['status']}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get('/documents/{did}')
def document(did: str, user=Depends(auth.current_user)):
    _local()
    try:
        return knowledge.document_status(did)
    except KeyError:
        raise HTTPException(404, 'Study document not found.') from None


@router.get('/documents/{did}/file')
def document_file(did: str, user=Depends(auth.current_user)):
    _local()
    try:
        path = knowledge.source_file_path(did)
        info = knowledge.document_status(did)
        return FileResponse(path, filename=info['filename'])
    except KeyError:
        raise HTTPException(404, 'Study document not found.') from None
    except ValueError:
        raise HTTPException(409, 'The source file has changed or is unavailable. Re-import it before use.') from None
