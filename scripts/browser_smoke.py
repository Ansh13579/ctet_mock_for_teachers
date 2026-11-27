r"""Browser checks against an isolated local test server; never calls a model.

Run: venv\Scripts\python.exe scripts\browser_smoke.py
Requires: pip install -r requirements-dev.txt; python -m playwright install chromium
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'test-results'
OUT.mkdir(exist_ok=True)


def main():
    errors = []
    with tempfile.TemporaryDirectory(prefix='ctet-browser-') as directory:
        # Use an isolated history. Seed one readable excerpt so startup does not
        # re-extract thousands of PDF pages for a UI smoke test.
        os.environ['CTET_DATA_DIR'] = directory
        sys.path.insert(0, str(ROOT))
        from app.storage import initialize, connection
        initialize()
        with connection() as db:
            db.execute("INSERT INTO sources(id,title,path,subjects,kind,status,pages,indexed_pages,chunks) VALUES('smoke-cdp','Smoke reference','1.pdf','[\"cdp\"]','test_fixture','indexed',1,1,1)")
            db.execute("INSERT INTO chunks VALUES('smoke-cdp:p1:c0','smoke-cdp',1,'Inclusive education supports children learning together through accessible participation and appropriate teaching support.','[\"cdp\"]')")
            db.execute("INSERT INTO chunks_fts VALUES('smoke-cdp:p1:c0','Inclusive education supports children learning together through accessible participation and appropriate teaching support.')")
        log = (OUT / 'browser-server.log').open('w', encoding='utf-8')
        server = subprocess.Popen([sys.executable, 'run.py', '--port', '8011'], cwd=ROOT, env=os.environ.copy(), stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            base = 'http://127.0.0.1:8011'
            for _ in range(60):
                try:
                    if urllib.request.urlopen(base + '/api/health', timeout=1).status == 200:
                        break
                except Exception:
                    if server.poll() is not None:
                        raise RuntimeError('Test server exited; see test-results/browser-server.log')
                    time.sleep(.25)
            else:
                raise RuntimeError('Test server did not become ready')
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width':1440, 'height':1000}, device_scale_factor=1)
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base)
                expect(page.get_by_role('heading', name='Make room for progress.')).to_be_visible()
                assert page.locator('.subject-card').count() == 3
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                page.screenshot(path=str(OUT / 'dashboard-desktop.png'), full_page=True)
                page.locator('[data-setup="subject"][data-subject="cdp"]').click()
                expect(page.get_by_role('dialog')).to_be_visible()
                assert page.locator('select[name="engine"] option').count() == 4
                expect(page.locator('option[value="rag"]')).to_be_disabled()
                page.locator('#test-setup button[type="submit"]').click()
                expect(page.locator('.question-stem')).to_be_visible()
                assert page.locator('.palette button').count() == 10
                page.locator('[data-option="1"]').click()
                expect(page.locator('[data-option="1"]')).to_have_attribute('aria-checked', 'true')
                page.locator('[data-action="toggle-flag"]').click()
                expect(page.locator('.palette button').first).to_have_class(__import__('re').compile('flagged'))
                expect(page.locator('#save-state')).to_contain_text('Saved')
                # Offline answers remain in the browser and are retried online.
                page.context.set_offline(True)
                page.locator('[data-option="2"]').click()
                expect(page.locator('#save-state')).to_contain_text('Not saved')
                page.context.set_offline(False)
                page.evaluate("window.dispatchEvent(new Event('online'))")
                expect(page.locator('#save-state')).to_contain_text('Saved')
                page.locator('[data-option="1"]').click()
                expect(page.locator('#save-state')).to_contain_text('Saved')
                test_url = page.url
                page.reload()
                expect(page.locator('[data-option="1"]')).to_have_attribute('aria-checked', 'true')
                page.keyboard.press('ArrowRight')
                expect(page.locator('.question-meta')).to_contain_text('Question 2')
                page.keyboard.press('3')
                expect(page.locator('[data-option="2"]')).to_have_attribute('aria-checked', 'true')
                expect(page.locator('#save-state')).to_contain_text('Saved')
                page.screenshot(path=str(OUT / 'exam-desktop.png'), full_page=True)
                page.locator('[data-route="dashboard"]').click()
                expect(page.get_by_text('You have a test in progress')).to_be_visible()
                page.get_by_role('button', name='Resume test', exact=True).click()
                expect(page.locator('.question-stem')).to_be_visible()
                page.locator('[data-action="confirm-submit"]').click()
                expect(page.get_by_role('dialog')).to_contain_text('2 answered')
                page.locator('[data-action="submit"]').click()
                expect(page.get_by_role('heading', name='Every answer has something to teach.')).to_be_visible()
                assert page.locator('.review-card').count() == 10
                assert '8' in page.locator('.result-stats').inner_text()
                page.locator('[data-review-filter="unanswered"]').click()
                assert page.locator('.review-card').count() == 8
                page.locator('[data-review-filter="flagged"]').click()
                assert page.locator('.review-card').count() == 1
                page.locator('[data-source]').first.click()
                expect(page.get_by_role('dialog')).to_contain_text('Source reference')
                page.locator('[data-action="close-modal"]').click()
                page.locator('[data-review-filter="all"]').click()
                with page.expect_download() as download_info:
                    page.locator('[data-action="download-result"]').click()
                download = download_info.value
                download.save_as(str(OUT / 'sample-result.json'))
                assert json.loads((OUT / 'sample-result.json').read_text(encoding='utf-8'))['result']['unanswered'] == 8
                page.screenshot(path=str(OUT / 'results-desktop.png'), full_page=True)
                # A full paper must have all 150 palette entries and correct tabs.
                page.goto(base + '/#mocks')
                page.locator('[data-setup="paper2_sst"]').click()
                page.locator('select[name="engine"]').select_option('bank')
                page.locator('#test-setup button[type="submit"]').click()
                expect(page.locator('.question-stem')).to_be_visible()
                assert page.locator('.palette button').count() == 150
                assert page.locator('.section-tab').count() == 4
                page.locator('[data-exam-subject="hindi"]').click()
                expect(page.locator('.question-body')).to_have_attribute('lang', 'hi')
                expect(page.locator('.passage')).to_be_visible()
                page.set_viewport_size({'width':390, 'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                page.screenshot(path=str(OUT / 'exam-mobile.png'), full_page=True)
                page.goto(base + '/#dashboard')
                expect(page.get_by_role('heading', name='Make room for progress.')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                page.screenshot(path=str(OUT / 'dashboard-mobile.png'), full_page=True)
                page.goto(base + '/#library')
                expect(page.locator('#library-search')).to_be_visible()
                page.locator('#search-query').fill('inclusive education')
                page.locator('#search-subject').select_option('cdp')
                page.locator('#library-search button').click()
                expect(page.locator('.search-hit')).to_have_count(1)
                expect(page.locator('.search-hit')).to_contain_text('appropriate teaching support')
                page.goto(base + '/#settings')
                expect(page.locator('.model-name')).to_contain_text('us.amazon.nova-lite-v1:0')
                expect(page.locator('.source-state')).to_contain_text('Configuration required')
                assert not errors, errors
                browser.close()
            print('Browser checks passed: dashboard, save/reload/resume, keyboard controls, review flags, submit/results/filters/export, 150-question SST mock, Hindi passages, mobile overflow, PDF search, Bedrock setup.')
            print('Screenshots: test-results/')
        finally:
            server.terminate()
            try: server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
            log.close()


if __name__ == '__main__':
    main()
