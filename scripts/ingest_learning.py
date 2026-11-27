"""Import instructional PDFs/images locally; never calls an LLM."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    file = sub.add_parser('file')
    file.add_argument('path', type=Path)
    file.add_argument('--metadata', type=Path, required=True)
    sub.add_parser('status')
    sub.add_parser('embed')
    sub.add_parser('check-model')
    library = sub.add_parser('library')
    library.add_argument('--source-id', required=True)
    library.add_argument('--subject', required=True, choices=['cdp', 'hindi', 'sst', 'english', 'math', 'evs', 'science'])
    library.add_argument('--topic', default='')
    args = parser.parse_args()
    from app import config, learning_knowledge as kb
    from app.learning_models import LearningDocumentMetadata
    from app.storage import initialize, connection
    if config.is_cloud():
        parser.error('Run learning ingestion in the local administrator workspace.')
    initialize()
    try:
        if args.command == 'status':
            result = kb.overview()
        elif args.command == 'embed':
            result = kb.embed_pending()
        elif args.command == 'check-model':
            from app.learning_model import check_available
            result = check_available()
        else:
            if args.command == 'file':
                path = args.path.resolve()
                metadata = LearningDocumentMetadata.model_validate_json(args.metadata.read_text(encoding='utf-8'))
            else:
                with connection() as db:
                    row = db.execute('SELECT * FROM sources WHERE id=?', (args.source_id,)).fetchone()
                if row is None or row['kind'] not in ('official_reference', 'user_notes'):
                    raise ValueError('Choose a registered textbook or study-note source; exam papers, keys and syllabuses are excluded.')
                path = (ROOT / row['path']).resolve()
                if not path.is_relative_to(ROOT) or not path.is_file():
                    raise ValueError('Registered learning source is unavailable or outside the workspace.')
                metadata = LearningDocumentMetadata(subject=args.subject, title=row['title'], topic=args.topic)
            if path.stat().st_size > 25 * 1024 * 1024:
                raise ValueError('Maximum upload size is 25 MB; split large books into chapters first.')
            did = kb.register_document(path.read_bytes(), path.name, metadata)
            result = kb.process_document(did)
        print(json.dumps(result, ensure_ascii=True, indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(1, str(exc) + '\n')


if __name__ == '__main__':
    main()
