"""Offline PDF/image question ingestion, review export and vector indexing.

Run from the workspace with venv/Scripts/python.exe scripts/process_papers.py --help.
This tool never calls Bedrock or generates questions/answers.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import config
from app.storage import initialize, connection
from app.dataset_models import PaperMetadata
from app import question_dataset as dataset


def ocr_setup():
    import httpx
    from app.paper_extraction import tesseract_command
    directory = config.DATA / 'ocrdata'
    directory.mkdir(parents=True,exist_ok=True)
    installed = Path(tesseract_command()).parent / 'tessdata'
    for language in ('eng','hin'):
        destination = directory / (language+'.traineddata')
        if destination.is_file():
            continue
        local = installed / destination.name
        if local.is_file():
            shutil.copy2(local,destination)
        else:
            url = 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/' + destination.name
            response = httpx.get(url,follow_redirects=True,timeout=120)
            response.raise_for_status()
            if len(response.content)<100000:
                raise ValueError('The OCR language file is unexpectedly small.')
            destination.write_bytes(response.content)
    return {'ocr_data':str(directory),'languages':['hin','eng']}


def ingest_manifest(limit, metadata_map, exam, year):
    from app.pyq import load_records, local_pdf_path
    overrides = json.loads(Path(metadata_map).read_text(encoding='utf-8')) if metadata_map else {}
    results,skipped = [],[]
    seen = set()
    for record in load_records():
        if record.get('kind') not in ('question_paper','answer_key') or (exam and record.get('exam')!=exam) or (year and str(year) not in str(record.get('cycle'))):
            continue
        path = local_pdf_path(record,verify_hash=True)
        if not path or record.get('sha256') in seen:
            continue
        # Only explicit curated metadata is sufficient to align answer keys.
        # A generated template is offered instead of inventing missing IDs.
        raw = overrides.get(record['id'])
        if not raw:
            skipped.append({'record_id':record['id'],'reason':'Exact paper identity metadata is required.','title':record.get('title')})
            continue
        seen.add(record.get('sha256'))
        meta = PaperMetadata.model_validate(raw)
        if meta.exam_type != record['exam'] or meta.kind != record['kind']:
            raise ValueError('Metadata override disagrees with the catalogue exam/document kind.')
        did = dataset.register_document(path.read_bytes(),path.name,meta)
        results.append(dataset.process_document(did))
        print(json.dumps({'processed':len(results),'document_id':did}),flush=True)
        if limit and len(results)>=limit:
            break
    return {'documents':results,'skipped_count':len(skipped),'skipped':skipped}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action',required=True)
    file = sub.add_parser('file',help='Incrementally import one PDF/image with exact identity metadata.')
    file.add_argument('path',type=Path)
    file.add_argument('--metadata',type=Path,required=True)
    manifest = sub.add_parser('manifest',help='Import existing catalogue files using a verified record-ID to metadata mapping.')
    manifest.add_argument('--metadata-map',type=Path,required=True)
    manifest.add_argument('--limit',type=int,default=0)
    manifest.add_argument('--exam',choices=['CTET','UPTET'])
    manifest.add_argument('--year',type=int)
    export = sub.add_parser('export',help='Export questions with evidence/status to UTF-8 JSONL.')
    export.add_argument('--output',type=Path,default=config.DATA/'extracted_questions.jsonl')
    export.add_argument('--approved-only',action='store_true')
    sub.add_parser('embed',help='Generate missing/changed embeddings for approved question pairs only.')
    sub.add_parser('model-download',help='Explicit one-time free multilingual ONNX model download.')
    sub.add_parser('ocr-setup',help='Copy/install English and Hindi Tesseract language packs locally.')
    sub.add_parser('status')
    args = parser.parse_args()
    if args.action=='model-download':
        from app.embeddings import download_model
        result = {'model_directory':str(download_model())}
    elif args.action=='ocr-setup':
        result = ocr_setup()
    else:
        initialize()
        if args.action=='file':
            meta = PaperMetadata.model_validate_json(args.metadata.read_text(encoding='utf-8-sig'))
            did = dataset.register_document(args.path.read_bytes(),args.path.name,meta)
            result = dataset.process_document(did)
        elif args.action=='manifest':
            result = ingest_manifest(args.limit,args.metadata_map,args.exam,args.year)
        elif args.action=='export':
            with connection() as db:
                rows = db.execute('SELECT payload FROM extracted_questions' + (" WHERE status='approved'" if args.approved_only else '')).fetchall()
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(''.join(r['payload']+'\n' for r in rows),encoding='utf-8')
            result = {'questions':len(rows),'output':str(args.output)}
        elif args.action=='embed':
            result = dataset.index_embeddings()
        else:
            result = dataset.overview()
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
