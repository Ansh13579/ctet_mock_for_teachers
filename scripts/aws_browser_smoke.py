"""Frontend checks with deterministic API fixtures; no AWS/model requests.

Run: venv\\Scripts\\python.exe scripts\\aws_browser_smoke.py
"""
from copy import deepcopy
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
import time
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


class WebFiles(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / 'web'), **kwargs)

    def do_GET(self):
        if self.path.startswith('/static/'):
            self.path = self.path[len('/static'):]
        super().do_GET()

    def log_message(self, *_args):
        pass


def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), WebFiles)
    Thread(target=server.serve_forever, daemon=True).start()
    errors, calls = [], []
    now = time.time()
    questions = [{
        'id': f'q-{i}', 'subject': 'cdp', 'component': 'development',
        'stem': f'Original English question {i}: which classroom supports participation?',
        'options': ['Accessible participation', 'Exclusion', 'Punishment', 'Silence'],
        'selected': None, 'flagged': False, 'origin': 'original_starter',
    } for i in range(10)]
    attempt = {
        'id': 'browser-attempt', 'title': 'Child Development & Pedagogy · 10 questions',
        'mode': 'subject', 'engine': 'bank', 'started': now, 'deadline': now + 600,
        'server_time': now, 'submitted': False, 'result': None, 'questions': questions,
    }
    session = {'auth_required': False, 'authenticated': True, 'user': {'id': 'local'}}
    generation = {
        'enabled': True, 'cache_count': 1,
        'limits': {'daily_jobs': 8, 'user_daily_jobs': 2, 'monthly_usd': 15},
        'usage': {'daily_jobs': 1, 'user_daily_jobs': 1, 'monthly_reserved_usd': 0.04},
    }

    def response(route, payload, status=200):
        route.fulfill(status=status, content_type='application/json', body=json.dumps(payload))

    def api_fixture(route):
        path, method = urlparse(route.request.url).path, route.request.method
        payload = route.request.post_data_json if method == 'POST' else None
        calls.append((path, deepcopy(payload)))
        if path == '/api/session':
            response(route, session)
        elif path == '/api/auth/signup':
            response(route, {'message': 'Account created. Check your email for a verification code.', 'confirmation_required': True})
        elif path == '/api/auth/confirm':
            response(route, {'message': 'Email confirmed. You can now sign in.'})
        elif path == '/api/auth/login':
            session.update(authenticated=True, user={'id': 'student', 'email': payload['email']})
            response(route, {'user': session['user']})
        elif path == '/api/auth/logout':
            session.update(authenticated=False, user=None)
            response(route, {'message': 'Signed out.'})
        elif path in ('/api/auth/resend', '/api/auth/forgot', '/api/auth/reset'):
            response(route, {'message': 'Request accepted.'})
        elif path == '/api/dashboard':
            response(route, {
                'attempts': [], 'stats': {'completed': 0, 'accuracy': 0, 'best': 0, 'minutes': 0},
                'library': {'indexed_sources': 1, 'chunks': 1}, 'generation': generation,
                'model': {'model': 'us.amazon.nova-lite-v1:0', 'provider': 'bedrock', 'configured': True},
            })
        elif path == '/api/generation/status':
            response(route, generation)
        elif path == '/api/tests':
            attempt['engine'] = payload['engine']
            response(route, {'attempt_id': attempt['id'], 'cached': payload['engine'] == 'saved'})
        elif path.startswith('/api/attempts/'):
            if payload:
                by_id = {q['id']: q for q in attempt['questions']}
                for update in payload.get('answers', []):
                    by_id[update['question_id']].update(selected=update['selected'], flagged=update['flagged'])
            response(route, attempt)
        else:
            response(route, {'detail': 'Fixture route not found'}, 404)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000}, locale='hi-IN')
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/api/**', api_fixture)
            base = f'http://127.0.0.1:{server.server_port}'
            page.goto(base)
            expect(page.get_by_role('heading', name='Make room for progress.')).to_be_visible()
            assert page.locator('html').get_attribute('lang') == 'en'
            expect(page.get_by_text('Today: 1 / 8 new tests')).to_be_visible()
            page.locator('[data-language-select]').select_option('hi')
            expect(page.get_by_role('heading', name='तैयारी को आगे बढ़ाएँ।')).to_be_visible()
            page.reload()
            expect(page.get_by_role('heading', name='तैयारी को आगे बढ़ाएँ।')).to_be_visible()
            assert page.locator('html').get_attribute('lang') == 'hi'
            page.locator('[data-setup="subject"][data-subject="cdp"]').click()
            assert page.locator('select[name="engine"] option').count() == 4
            page.locator('select[name="engine"]').select_option('rag')
            expect(page.locator('.fresh-set-control')).to_be_visible()
            assert not page.locator('input[name="force_new"]').is_checked()
            page.locator('select[name="engine"]').select_option('saved')
            expect(page.locator('.fresh-set-control')).to_be_hidden()
            page.locator('#test-setup button[type="submit"]').click()
            expect(page.locator('.question-stem')).to_be_visible()
            assert calls[-2][0] in ('/api/tests', '/api/attempts/browser-attempt')
            test_call = next(body for path, body in reversed(calls) if path == '/api/tests')
            assert test_call['engine'] == 'saved' and not test_call['force_new']
            original_stem = page.locator('.question-stem').inner_text()
            page.locator('[data-option="1"]').click()
            page.locator('[data-action="toggle-flag"]').click()
            page.locator('[data-action="next"]').click()
            expect(page.locator('.question-meta')).to_contain_text('प्रश्न 2')
            page.locator('[data-language-select]').select_option('en')
            expect(page.locator('.question-meta')).to_contain_text('Question 2')
            assert attempt['deadline'] == now + 600
            assert page.locator('.palette button').first.get_attribute('class').find('flagged') >= 0
            page.locator('[data-action="previous"]').click()
            assert page.locator('.question-stem').inner_text() == original_stem
            expect(page.locator('[data-option="1"]')).to_have_attribute('aria-checked', 'true')
            page.locator('[data-language-select]').select_option('hi')
            page.set_viewport_size({'width': 390, 'height': 844})
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            page.locator('[data-route="dashboard"]').click()
            expect(page.get_by_role('heading', name='तैयारी को आगे बढ़ाएँ।')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            page.goto(base + '/#settings')
            expect(page.get_by_text('us.amazon.nova-lite-v1:0', exact=True)).to_be_visible()
            assert 'HF_TOKEN' not in page.locator('#main').inner_text()
            page.goto(base + '/#subjects')
            page.locator('[data-setup="subject"][data-subject="cdp"]').click()
            page.locator('select[name="engine"]').select_option('rag')
            page.locator('[name="force_new"]').check()
            page.locator('#test-setup button[type="submit"]').click()
            expect(page.locator('.question-stem')).to_be_visible()
            test_call = next(body for path, body in reversed(calls) if path == '/api/tests')
            assert test_call['engine'] == 'rag' and test_call['force_new']
            page.context.close()

            # Account flow, including validation code and sign-out, uses no AWS.
            session.update(auth_required=True, authenticated=False, user=None)
            context = browser.new_context(viewport={'width': 390, 'height': 844})
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/api/**', api_fixture)
            page.goto(base)
            expect(page.get_by_role('heading', name='Sign in to your practice space')).to_be_visible()
            page.locator('[data-auth-mode="signup"]').click()
            page.locator('[name="email"]').fill('student@example.com')
            page.locator('[name="password"]').fill('Learning!2026pass')
            page.locator('#auth-form button[type="submit"]').click()
            expect(page.get_by_role('heading', name='Confirm your email')).to_be_visible()
            page.locator('[data-action="resend-code"]').click()
            expect(page.locator('[data-action="resend-code"]')).to_be_enabled()
            assert any(path == '/api/auth/resend' for path, _ in calls)
            page.locator('[name="code"]').fill('123456')
            page.locator('#auth-form button[type="submit"]').click()
            expect(page.get_by_role('heading', name='Sign in to your practice space')).to_be_visible()
            page.locator('[name="password"]').fill('Learning!2026pass')
            page.locator('#auth-form button[type="submit"]').click()
            expect(page.get_by_role('heading', name='Make room for progress.')).to_be_visible()
            assert not page.evaluate("JSON.stringify(localStorage).includes('Learning!2026pass')")
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            page.locator('[data-action="logout"]').click()
            expect(page.get_by_role('heading', name='Sign in to your practice space')).to_be_visible()
            page.locator('[data-auth-mode="forgot"]').click()
            page.locator('[name="email"]').fill('student@example.com')
            page.locator('#auth-form button[type="submit"]').click()
            expect(page.get_by_role('heading', name='Choose a new password')).to_be_visible()
            page.locator('[name="code"]').fill('123456')
            page.locator('[name="password"]').fill('NewLearning!2026pass')
            page.locator('#auth-form button[type="submit"]').click()
            expect(page.get_by_role('heading', name='Sign in to your practice space')).to_be_visible()
            assert any(path == '/api/auth/reset' and body['code'] == '123456' for path, body in calls)
            page.locator('[data-language-select]').select_option('hi')
            expect(page.get_by_role('heading', name='अपने अभ्यास खाते में साइन इन करें')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            browser.close()
        assert not errors, errors
        print('AWS frontend checks passed: auth, allowances, saved tests, Hindi persistence and mobile layouts.')
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
