import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.storage import initialize
from app.library import build_index, library_status

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    initialize()
    print(build_index(force=args.force))
    status = library_status()
    print(f"Indexed {status['indexed_sources']} sources into {status['chunks']} chunks.")
