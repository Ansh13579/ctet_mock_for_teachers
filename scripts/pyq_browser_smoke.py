"""Check PYQ browsing with fixtures; no external downloads, AWS or model calls."""
import json
from pathlib import Path
from threading import Thread
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


class Files(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / 'web'), **kwargs)
    def do_GET(self):
        if self.path.startswith('/static/'):
            self.path = self.path[len('/static'):]
        super().do_GET()
    def log_message(self, *_):
        pass


def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Files)
    Thread(target=server.serve_forever, daemon=True).start()
    records = [
        {'id': 'ctet-2024-paper', 'exam': 'CTET', 'cycle': '2024-12', 'exam_date': '2024-12-14',
         'paper': 'I', 'kind': 'question_paper', 'language': 'Hindi, English', 'set': 'H',
         'title': 'CTET 2024 Paper I', 'official': True, 'verification': 'official', 'downloadable': True,
         'matching_keys': ['ctet-2024-key'], 'key_match_status': 'candidate', 'sha256': 'paper',
         'source_page': 'https://ctet.nic.in/archive/'},
        {'id': 'ctet-2024-key', 'exam': 'CTET', 'cycle': '2024-12', 'exam_date': '2024-12-14',
         'paper': 'I', 'kind': 'answer_key', 'language': 'Hindi, English', 'title': 'CTET 2024 Key',
         'official': True, 'verification': 'official', 'downloadable': True, 'sha256': 'key'},
        {'id': 'uptet-2021-paper', 'exam': 'UPTET', 'cycle': '2021', 'exam_date': '2022-01-23',
         'paper': 'II', 'kind': 'question_paper', 'language': 'Hindi', 'title': 'UPTET 2021 Paper II',
         'official': False, 'verification': 'unverified_mirror', 'downloadable': False,
         'source_page': 'javascript:alert(1)', 'matching_keys': []},
    ]
    # Enough fixture entries to exercise pagination, without downloading them.
    for index in range(27):
        records.append({**records[0], 'id': f'ctet-extra-{index}', 'title': f'CTET booklet {index}', 'sha256': str(index)})
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            page.on('pageerror', lambda error: errors.append(str(error)))
            def api(route):
                path = urlparse(route.request.url).path
                if path == '/api/session':
                    body = {'auth_required': False, 'authenticated': True, 'user': {'id': 'local'}}
                elif path == '/api/dashboard':
                    body = {'attempts': [], 'stats': {'completed': 0, 'accuracy': 0, 'best': 0, 'minutes': 0},
                            'library': {'indexed_sources': 1, 'chunks': 1},
                            'model': {'model': 'us.amazon.nova-lite-v1:0', 'configured': False}}
                elif path == '/api/generation/status':
                    body = {'enabled': False, 'limits': {}, 'usage': {}}
                elif path == '/api/pyq':
                    body = {'records': records, 'counts': {}, 'coverage': [{'exam': 'UPTET', 'year': 2017,
                            'status': 'downloads_pending', 'notes': 'Missing files remain visible.'}]}
                else:
                    route.fulfill(status=404, content_type='application/json', body='{}')
                    return
                route.fulfill(content_type='application/json', body=json.dumps(body))
            page.route('**/api/**', api)
            base = f'http://127.0.0.1:{server.server_port}'
            page.goto(base + '/#pyq')
            expect(page.get_by_role('heading', name='Learn from previous papers.')).to_be_visible()
            expect(page.locator('.pyq-card')).to_have_count(25)
            page.locator('[data-pyq-page="2"]').click()
            expect(page.locator('.pyq-card')).to_have_count(5)
            page.locator('[data-pyq-filter="kind"]').select_option('answer_key')
            expect(page.locator('.pyq-card')).to_have_count(1)
            page.locator('[data-action="pyq-reset"]').click()
            page.locator('[data-pyq-filter="exam"]').select_option('UPTET')
            expect(page.locator('.pyq-card')).to_have_count(1)
            expect(page.get_by_text('Local PDF unavailable')).to_be_visible()
            assert not page.locator('a[href^="javascript:"]').count()
            page.locator('[data-language-select]').select_option('hi')
            expect(page.get_by_role('heading', name='पिछले प्रश्नपत्रों से सीखें।')).to_be_visible()
            page.set_viewport_size({'width': 390, 'height': 844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.locator('[data-action="pyq-reset"]').click()
            page.locator('[data-pyq-filter="kind"]').select_option('question_paper')
            assert page.locator('.pyq-key-links a[href="/api/pyq/ctet-2024-key/download"]').count() > 0
            assert not errors, errors
            browser.close()
        print('PYQ browser checks passed: filters, pagination, candidate keys, Hindi, missing files and mobile layout.')
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
