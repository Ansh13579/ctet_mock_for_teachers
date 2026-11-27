"""Index verified chapter metadata, OCR sections and local embeddings. No LLM."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata-only', action='store_true')
    parser.add_argument('--embed', action='store_true')
    args = parser.parse_args()
    from app import config, reading
    from app.storage import initialize
    if config.is_cloud():
        parser.error('Build chapter indexes in the local administrator workspace.')
    initialize()
    print(json.dumps(reading.index_catalogue(extract=not args.metadata_only)), flush=True)
    if args.embed:
        print(json.dumps(reading.index_embeddings()), flush=True)
    print(json.dumps(reading.catalogue_metadata()), flush=True)


if __name__ == '__main__':
    main()
