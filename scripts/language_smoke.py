r"""Exercise English/Hindi UI preferences against isolated local test data.

Run: venv\Scripts\python.exe scripts\language_smoke.py
Requires the Playwright Chromium installation from requirements-dev.txt.
No model requests are made and the application's normal database is untouched.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'test-results'
BASE = 'http://127.0.0.1:8012'
DEVANAGARI = re.compile(r'[\u0900-\u097f]')
SOURCE_TITLE = 'English source title - Inclusive education'
SOURCE_TEXT = ('Inclusive education supports children learning together through '
               'accessible participation and appropriate teaching support.')


def attempt_data(attempt_id):
    with urllib.request.urlopen(BASE + '/api/attempts/' + attempt_id, timeout=5) as response:
        return json.load(response)


def wait_for_saved_answer(attempt_id, question_index, selected, flagged):
    for _ in range(40):
        data = attempt_data(attempt_id)
        question = data['questions'][question_index]
        if question.get('selected') == selected and question.get('flagged') == flagged:
            return data
        time.sleep(.1)
    raise AssertionError('The selected answer and review flag were not saved')


def set_language(page, language):
    page.locator('select[data-language-select]').select_option(language)
    expect(page.locator('html')).to_have_attribute('lang', language)
    expect(page.locator('select[data-language-select]')).to_have_value(language)
    assert page.evaluate("localStorage.getItem('ctet-ui-language')") == language


def exam_snapshot(page):
    return {
        'url': page.url,
        'index': page.locator('.palette button.current').get_attribute('data-question'),
        'stem': page.locator('.question-stem').inner_text(),
        'options': page.locator('.option-list .option').all_inner_texts(),
        'selected': page.locator('.option[aria-checked="true"]').get_attribute('data-option'),
        'flagged': 'flagged' in page.locator('.palette button.current').get_attribute('class'),
    }


def timer_seconds(page):
    parts = [int(part) for part in page.locator('#timer-value').inner_text().split(':')]
    return sum(value * 60 ** power for power, value in enumerate(reversed(parts)))


def assert_no_overflow(page):
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), \
        'The Hindi UI overflows the mobile viewport horizontally'


def assert_dashboard_language_layout(page):
    expect(page.locator('html')).to_have_attribute('translate', 'no')
    expect(page.locator('meta[name="google"]')).to_have_attribute('content', 'notranslate')
    expect(page.locator('.subject-card').first.locator('.card-meta')).to_contain_text('30 प्रश्न')
    expect(page.locator('.subject-card').first.locator('.card-meta')).to_contain_text('25 मिनट')
    icons = (('.sidebar .brand-symbol', 'अ'), ('.subject-icon.hindi-glyph', 'ह'))
    for selector, glyph in icons:
        mark = page.locator(selector)
        expect(mark).to_have_attribute('aria-hidden', 'true')
        expect(mark).to_be_empty()
        assert mark.evaluate('(node) => getComputedStyle(node, "::before").content') == f'"{glyph}"'
        bounds = mark.bounding_box()
        assert 0 < bounds['width'] <= 47 and 0 < bounds['height'] <= 47


def main():
    OUT.mkdir(exist_ok=True)
    errors = []
    with tempfile.TemporaryDirectory(prefix='ctet-language-', dir=OUT) as directory:
        os.environ['CTET_DATA_DIR'] = directory
        # dotenv must not enable live inference while running browser checks.
        os.environ['HF_ENDPOINT_URL'] = ''
        os.environ['CTET_ENABLE_GENERATION'] = 'false'
        os.environ['CTET_AUTO_EMBED'] = 'false'
        os.environ['CTET_STORAGE'] = 'local'
        os.environ['CTET_DEPLOYMENT'] = 'local'
        os.environ['AWS_LAMBDA_FUNCTION_NAME'] = ''
        sys.path.insert(0, str(ROOT))
        from app.storage import connection, initialize
        initialize()
        with connection() as db:
            db.execute('INSERT INTO sources(id,title,path,subjects,kind,status,pages,indexed_pages,chunks) VALUES(?,?,?,?,?,?,?,?,?)',
                       ('language-cdp', SOURCE_TITLE, '1.pdf', '["cdp"]', 'test_fixture', 'indexed', 1, 1, 1))
            db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)',
                       ('language-cdp:p1:c0', 'language-cdp', 1, SOURCE_TEXT, '["cdp"]'))
            db.execute('INSERT INTO chunks_fts VALUES(?,?)', ('language-cdp:p1:c0', SOURCE_TEXT))
        with (OUT / 'language-server.log').open('w', encoding='utf-8') as log:
            server = subprocess.Popen(
                [sys.executable, 'run.py', '--port', '8012'], cwd=ROOT,
                env=os.environ.copy(), stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            try:
                for _ in range(60):
                    try:
                        with urllib.request.urlopen(BASE + '/api/health', timeout=1) as response:
                            if response.status == 200:
                                break
                    except Exception:
                        if server.poll() is not None:
                            raise RuntimeError('Test server exited; see test-results/language-server.log')
                        time.sleep(.25)
                else:
                    raise RuntimeError('Test server did not become ready')

                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
                    # English is the app default, including for a Hindi browser.
                    context = browser.new_context(locale='hi-IN', viewport={'width': 1920, 'height': 920})
                    page = context.new_page()
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(BASE)
                    expect(page.get_by_role('heading', name='Make room for progress.')).to_be_visible()
                    expect(page.locator('html')).to_have_attribute('lang', 'en')
                    expect(page.locator('select[data-language-select]')).to_have_value('en')

                    set_language(page, 'hi')
                    expect(page.locator('main h1')).to_contain_text(DEVANAGARI)
                    expect(page.locator('.nav [data-route="subjects"]')).to_contain_text(DEVANAGARI)
                    expect(page.locator('select[data-language-select]')).to_have_attribute('aria-label', 'इंटरफ़ेस की भाषा')
                    page.reload()
                    expect(page.locator('html')).to_have_attribute('lang', 'hi')
                    expect(page.locator('select[data-language-select]')).to_have_value('hi')
                    expect(page.locator('main h1')).to_contain_text(DEVANAGARI)
                    assert_dashboard_language_layout(page)
                    page.screenshot(path=str(OUT / 'dashboard-hindi-desktop.png'), full_page=True)

                    page.locator('.nav [data-route="mocks"]').click()
                    expect(page.locator('main .notice')).to_contain_text('भाषा I हिन्दी और भाषा II अंग्रेज़ी')
                    expect(page.locator('main .notice')).not_to_contain_text('Language sections')
                    page.locator('[data-exam="UPTET"][data-mock-catalogue="paper1"]').click()
                    expect(page.locator('#mock-filters select[name="exam_type"]')).to_have_value('UPTET')
                    expect(page.locator('#mock-catalogue')).to_contain_text('10 में से 0 सत्यापित मॉक टेस्ट उपलब्ध')
                    page.locator('[data-action="close-modal"]').click()
                    page.locator('.nav [data-route="subjects"]').click()
                    expect(page.locator('main h1')).to_contain_text(DEVANAGARI)
                    expect(page.locator('html')).to_have_attribute('lang', 'hi')
                    page.locator('[data-mock-catalogue="subject"][data-subject="cdp"]').click()
                    expect(page.locator('#mock-filters')).to_contain_text('30 प्रश्न · 25 मिनट')
                    expect(page.locator('#mock-filters select[name="count"]')).to_have_count(0)
                    expect(page.locator('#mock-catalogue')).to_contain_text('10 में से 0 सत्यापित मॉक टेस्ट उपलब्ध')
                    expect(page.locator('[data-numbered-start]')).to_have_count(0)
                    expect(page.locator('[data-next-mock]')).to_have_count(0)
                    expect(page.locator('.mock-catalogue-row')).to_have_count(10)
                    expect(page.locator('.mock-catalogue-row').last).to_contain_text('अनुपलब्ध')
                    page.locator('[data-action="close-modal"]').click()
                    page.locator('[data-setup="subject"][data-subject="cdp"]').click()
                    expect(page.get_by_role('dialog')).to_be_visible()
                    expect(page.locator('#test-setup button[type="submit"]')).to_contain_text(DEVANAGARI)
                    expect(page.locator('#test-setup select[name="count"]')).to_contain_text(DEVANAGARI)
                    page.locator('#test-setup button[type="submit"]').click()
                    expect(page.locator('.question-stem')).to_be_visible()
                    expect(page.locator('.question-meta')).to_contain_text(DEVANAGARI)
                    expect(page.locator('.question-meta')).not_to_contain_text('Question')

                    # Use a later question so a language switch cannot quietly
                    # reopen the attempt at question one and pass this check.
                    page.locator('[data-action="next"]').click()
                    expect(page.locator('.palette button.current')).to_have_attribute('data-question', '1')
                    page.locator('[data-option="1"]').click()
                    page.locator('[data-action="toggle-flag"]').click()
                    expect(page.locator('[data-option="1"]')).to_have_attribute('aria-checked', 'true')
                    expect(page.locator('.palette button.current')).to_have_class(re.compile('flagged'))
                    attempt_id = page.url.rsplit('/', 1)[-1]
                    before = wait_for_saved_answer(attempt_id, 1, 1, True)
                    original = exam_snapshot(page)
                    expect(page.locator('.question-stem')).to_contain_text(DEVANAGARI)
                    for option in page.locator('.option-list .option').all():
                        expect(option).to_contain_text(DEVANAGARI)
                    remaining = timer_seconds(page)
                    page.wait_for_timeout(1100)
                    set_language(page, 'en')
                    expect(page.locator('.question-meta')).to_contain_text('Question 2')
                    english = exam_snapshot(page)
                    assert english['stem'] != original['stem'] and english['options'] != original['options']
                    assert english['stem'] == before['questions'][1]['stem']
                    keys = ('url', 'index', 'selected', 'flagged')
                    assert all(english[key] == original[key] for key in keys), 'English switch changed exam state'
                    expect(page.locator('select[data-language-select]')).to_have_attribute('aria-label', 'Interface language')
                    set_language(page, 'hi')
                    expect(page.locator('.question-meta')).to_contain_text(DEVANAGARI)
                    assert exam_snapshot(page) == original, 'Hindi switch changed the exam state or question content'
                    after = wait_for_saved_answer(attempt_id, 1, 1, True)
                    assert after['deadline'] == before['deadline'], 'Switching UI language reset the exam deadline'
                    assert timer_seconds(page) <= remaining, 'Switching UI language reset the countdown'

                    page.set_viewport_size({'width': 390, 'height': 844})
                    assert_no_overflow(page)
                    page.screenshot(path=str(OUT / 'exam-hindi-mobile.png'), full_page=True)
                    page.locator('[data-action="confirm-submit"]').click()
                    expect(page.get_by_role('dialog')).to_contain_text(DEVANAGARI)
                    page.locator('[data-action="submit"]').click()
                    expect(page.locator('.result-hero')).to_be_visible()
                    expect(page.locator('main h1')).to_contain_text(DEVANAGARI)
                    expect(page.locator('[data-review-filter="unanswered"]')).to_contain_text(DEVANAGARI)
                    expect(page.locator('html')).to_have_attribute('lang', 'hi')
                    assert page.locator('.review-card').count() == 10
                    expect(page.locator('.review-card .question-stem').nth(1)).to_have_text(original['stem'])
                    expect(page.locator('.review-meta').nth(1)).to_contain_text('प्रश्न 2')
                    expect(page.locator('.review-meta').nth(1)).to_contain_text('चिह्नित')
                    expect(page.locator('.review-meta').nth(1)).not_to_contain_text('Marked')
                    assert_no_overflow(page)
                    set_language(page, 'en')
                    expect(page.get_by_role('heading', name='Every answer has something to teach.')).to_be_visible()
                    expect(page.locator('[data-review-filter="unanswered"]')).to_contain_text('Unanswered')
                    expect(page.locator('.review-meta').nth(1)).to_contain_text('Question 2')
                    expect(page.locator('.review-meta').nth(1)).to_contain_text('Marked')

                    # UI metadata can be translated; evidence stays verbatim.
                    set_language(page, 'hi')
                    page.goto(BASE + '/#library')
                    expect(page.locator('#library-search')).to_be_visible()
                    expect(page.locator('#library-search button')).to_contain_text(DEVANAGARI)
                    expect(page.locator('.source-body strong').filter(has_text=SOURCE_TITLE)).to_have_text(SOURCE_TITLE)
                    page.locator('#search-query').fill('inclusive education')
                    page.locator('#search-subject').select_option('cdp')
                    page.locator('#library-search button').click()
                    expect(page.locator('.search-hit')).to_have_count(1)
                    expect(page.locator('.search-hit h3')).to_have_text(SOURCE_TITLE)
                    expect(page.locator('.search-hit p')).to_have_text(SOURCE_TEXT)
                    assert_no_overflow(page)
                    page.locator('[data-source="language-cdp"]').first.click()
                    expect(page.get_by_role('dialog')).to_contain_text(SOURCE_TITLE)
                    expect(page.locator('.source-excerpt')).to_contain_text(SOURCE_TEXT)
                    page.locator('[data-action="close-modal"]').click()
                    page.goto(BASE + '/#dashboard')
                    expect(page.locator('main h1')).to_contain_text(DEVANAGARI)
                    assert_no_overflow(page)
                    assert_dashboard_language_layout(page)
                    page.screenshot(path=str(OUT / 'dashboard-hindi-mobile.png'))

                    page.evaluate("localStorage.setItem('ctet-ui-language', 'unsupported-language')")
                    page.reload()
                    expect(page.locator('html')).to_have_attribute('lang', 'en')
                    expect(page.locator('select[data-language-select]')).to_have_value('en')
                    expect(page.get_by_role('heading', name='Make room for progress.')).to_be_visible()
                    assert not errors, errors
                    browser.close()
                print('Language checks passed: English default, Hindi questions and options, stable answer selection and deadline, translated results, verbatim source evidence, and mobile layout.')
                print('Screenshots: test-results/*hindi*.png')
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


if __name__ == '__main__':
    main()
