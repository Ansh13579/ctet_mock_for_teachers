"""Process a verified local instructional PDF, with resumable OCR diagnostics."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_id')
    parser.add_argument('--retry',action='store_true')
    parser.add_argument('--page-limit',type=int)
    parser.add_argument('--workers',type=int,default=2,choices=range(1,5))
    args=parser.parse_args()
    from app.reading import load_manifest
    from app.reading_ocr import extract_document,summary
    source=next((r for r in load_manifest() if r['id']==args.source_id),None)
    if not source or source.get('status')!='downloaded_and_validated':
        parser.error('Choose a downloaded, validated source from resource_manifest.json.')
    def progress(result):
        print(json.dumps({k:v for k,v in result.items() if k!='failed_or_review'}),flush=True)
    payload=extract_document(source,retry=args.retry,page_limit=args.page_limit,workers=args.workers,progress=progress)
    print(json.dumps(summary(payload)),flush=True)


if __name__=='__main__':main()
