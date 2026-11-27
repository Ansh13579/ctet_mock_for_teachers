"""Incremental OCR and verified section ingestion for Hindi, CDP and SST."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-id', action='append', help='Manifest source ID; repeat to select several.')
    parser.add_argument('--subject', action='append', choices=['hindi', 'cdp', 'sst'])
    parser.add_argument('--page-limit', type=int, help='Process a bounded initial page batch; incomplete chapters stay unverified.')
    parser.add_argument('--retry', action='store_true', help='Retry failed/review pages in the OCR cache.')
    parser.add_argument('--force', action='store_true', help='Reprocess cached extraction deliberately.')
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--embed', action='store_true', help='Build missing vectors after ingestion, no paid API calls.')
    args = parser.parse_args()
    from app import reading_documents as documents, reading
    from app.storage import initialize
    initialize()
    try:
        if args.status:
            result = documents.status()
        elif args.list:
            result = {'sources': [{k: item[k] for k in ('id', 'title', 'reading_subject', 'pages')}
                                  for item in documents.load_sources(args.subject or documents.SUBJECTS)]}
        else:
            if not args.source_id and not args.subject:
                parser.error('Select --source-id or --subject, or use --list / --status.')
            result = documents.ingest_manifest(args.subject or documents.SUBJECTS, args.source_id,
                                               args.page_limit, args.retry, args.force)
            if args.embed:
                result['embeddings'] = reading.index_embeddings()
        print(json.dumps(result, ensure_ascii=True, indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(1, str(exc) + '\n')


if __name__ == '__main__':
    main()
