"""Authenticated chapter recommendations and verified PDFs."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from . import auth, config, learning, reading

router = APIRouter(prefix='/api/reading')


@router.post('/recommend')
def recommend(payload: reading.ReadingRequest, user=Depends(auth.current_user)):
    try:
        return reading.recommend(user['id'], payload)
    except learning.LearningError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


@router.get('/status')
def status(user=Depends(auth.current_user)):
    if config.is_cloud():
        return reading.catalogue_metadata()
    from .reading_documents import status as document_status
    return {**reading.catalogue_metadata(),'ingestion':document_status()}


@router.get('/chapters/{cid}/file')
def chapter_file(cid: str, user=Depends(auth.current_user)):
    try:
        if config.is_cloud():
            return RedirectResponse(reading.cloud_file_url(cid), status_code=302, headers={'Cache-Control':'private, no-store'})
        path = reading.source_file(cid)
        return FileResponse(path, media_type='application/pdf', content_disposition_type='inline',
                            filename=path.name, headers={'Cache-Control':'private, no-store'})
    except KeyError:
        raise HTTPException(404, 'Verified chapter not found.') from None
    except (ValueError, OSError):
        raise HTTPException(409, 'The chapter copy is unavailable or changed. Revalidate the source before opening it.') from None


@router.get('/chapters/{cid}/open')
def open_chapter(cid: str, user=Depends(auth.current_user)):
    try:
        record = reading.chapter_record(cid)
        if record.get('kind')=='authoritative_reference' or not reading._fresh(record):
            return chapter_file(cid, user)
        return RedirectResponse(record['chapter_pdf_url'], status_code=302)
    except KeyError:
        raise HTTPException(404, 'Verified chapter not found.') from None


@router.get('/chapters/{cid}/content')
def chapter_content(cid: str,user=Depends(auth.current_user)):
    try:
        return reading.chapter_content(cid)
    except KeyError:
        raise HTTPException(404,'No verified readable chapter content is available.') from None
    except (ValueError,OSError):
        raise HTTPException(409,'The chapter source is unavailable or changed.') from None


@router.get('/resources/{sid}/file')
def alternative_file(sid: str, user=Depends(auth.current_user)):
    if config.is_cloud():
        raise HTTPException(404, 'Authoritative resource not found.')
    try:
        path = reading.alternative_file(sid)
        return FileResponse(path, media_type='application/pdf', content_disposition_type='inline',
                            filename=path.name, headers={'Cache-Control':'private, no-store'})
    except KeyError:
        raise HTTPException(404, 'Authoritative resource not found.') from None
    except (ValueError, OSError):
        raise HTTPException(409, 'The reference file is unavailable or changed.') from None
