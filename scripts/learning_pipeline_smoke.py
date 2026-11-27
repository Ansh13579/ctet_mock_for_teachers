"""Real synthetic text-PDF/scanned-image ingestion and local vector retrieval."""
from pathlib import Path
import json
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from app import config, learning_knowledge as kb
    from app.storage import initialize
    from app.learning_models import LearningDocumentMetadata
    from playwright.sync_api import sync_playwright
    output = ROOT / 'test-results'
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='learning-pipeline-', dir=output) as directory:
        root = Path(directory)
        config.DB = root / 'test.sqlite3'
        initialize()
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width':1600, 'height':1000})
            page.set_content('<html><style>body{font:36px Arial;padding:65px}p{line-height:1.6}</style><h1>Scaffolding</h1><p>Scaffolding means temporary support for a learner. The teacher models a task and gives hints.</p><p>Support is gradually withdrawn as the learner gains independence. This differs from punishment.</p></html>')
            page.pdf(path=str(root / 'notes.pdf'), format='A4')
            page.screenshot(path=str(root / 'notes.png'), full_page=True)
            browser.close()
        results = {}
        for filename in ('notes.pdf', 'notes.png'):
            did = kb.register_document((root / filename).read_bytes(), filename,
                                       LearningDocumentMetadata(subject='cdp', topic='Scaffolding'))
            record = kb.process_document(did)
            assert record['status'] == 'complete' and record['eligible_chunks'] >= 1, record
            assert 'temporary' in kb.page_text(did, 1)['text'].lower()
            results[filename] = {'pages':record['pages'], 'chunks':record['chunks']}
        embedded = kb.embed_pending()
        found = kb.retrieve('How does scaffolding support learner independence?', 'cdp', topic='Scaffolding')
        assert found['chunks'] and found['method'] == 'hybrid'
        assert all(c['pages'] == [1] for c in found['chunks'])
        assert not kb.retrieve('volcano eruption magma', 'sst', topic='Volcano')['chunks']
        results['retrieval'] = {'method':found['method'], 'matches':len(found['chunks']), 'vectors':embedded['embedded']}
        (output / 'learning-pipeline-smoke.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
        print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
