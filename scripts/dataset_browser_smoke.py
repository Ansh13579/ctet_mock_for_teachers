"""Check bilingual intake/review/search and subject/default-mock isolation in UI."""
import json
from threading import Thread
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from playwright.sync_api import sync_playwright, expect
from pyq_browser_smoke import Files, ROOT


def main():
    server=ThreadingHTTPServer(('127.0.0.1',0),Files)
    Thread(target=server.serve_forever,daemon=True).start()
    q={'question_id':'a'*32,'document_id':'b'*32,'source':'paper.pdf','question_number':12,
       'question':'Which expression is equivalent to x² + 1?','options':dict(zip('ABCD',['One','Two','Three','Four'])),
       'correct_answer':'B','explanation':'','subject':'math','component':'content','topic':'Algebra','difficulty':None,
       'answer_evidence':{'kind':'inline','page':1,'text':'Answer: B'},
       'issues':['human_structure_and_metadata_review_required'],'pages':[1]}
    approvals,uploads,errors=[],[],[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1000})
            page.on('pageerror',lambda error:errors.append(str(error)))
            def respond(route):
                path=urlparse(route.request.url).path
                if path=='/api/session':
                    body={'authenticated':True,'auth_required':False,'user':{'id':'local'}}
                elif path=='/api/dashboard':
                    body={'attempts':[],'stats':{'completed':0,'accuracy':0,'best':0,'minutes':0},'library':{'indexed_sources':1,'chunks':1},'model':{'configured':False,'model':'test'}}
                elif path=='/api/generation/status':
                    body={'enabled':False,'limits':{},'usage':{}}
                elif path=='/api/dataset':
                    body={'unique_approved':len(approvals),'approved':len(approvals),'needs_review':0 if approvals else 1,'vectors':0,'documents':[],'read_only':False}
                elif path=='/api/dataset/review':
                    body={'questions':[] if approvals else [q]}
                elif path.endswith('/review'):
                    payload=route.request.post_data_json;approvals.append(payload);body={**q,**payload,'status':'approved'}
                elif path=='/api/dataset/search':
                    body={'results':[q],'method':'lexical','note':''}
                elif path=='/api/dataset/upload':
                    uploads.append(parse_qs(urlparse(route.request.url).query));body={'document_id':'c'*32,'status':'queued'}
                else:
                    route.fulfill(status=404,content_type='application/json',body='{}');return
                route.fulfill(content_type='application/json',body=json.dumps(body))
            page.route('**/api/**',respond)
            base=f'http://127.0.0.1:{server.server_port}'
            page.goto(base+'/#dataset')
            expect(page.get_by_role('heading',name='Question dataset',exact=True)).to_be_visible()
            page.locator('[data-review-question]').click()
            page.locator('[name="difficulty"]').last.select_option('medium')
            page.locator('[name="source_verified"]').check();page.locator('[name="answer_verified"]').check()
            page.get_by_role('button',name='Approve question',exact=True).click()
            expect(page.get_by_text('No questions waiting for review on this page.')).to_be_visible()
            assert approvals[0]['correct_answer']=='B' and approvals[0]['approve']
            page.locator('#dataset-search [name="query"]').fill('Algebra')
            page.locator('#dataset-search button[type="submit"]').click()
            expect(page.locator('#dataset-results h3')).to_have_text(q['question'])
            page.locator('.dataset-import summary').click()
            form=page.locator('#dataset-upload')
            form.locator('[name="file"]').set_input_files({'name':'paper.pdf','mimeType':'application/pdf','buffer':b'%PDF-1.7 fixture'})
            for key,value in {'paper_id':'july-2024-I','session':'2024-07-07 AM','booklet':'D','language':'Hindi/English'}.items():
                form.locator('[name="'+key+'"]').fill(value)
            form.locator('button[type="submit"]').click()
            expect(page.locator('.dataset-import summary')).to_be_visible()
            page.wait_for_timeout(100)
            assert json.loads(uploads[0]['metadata'][0])['booklet']=='D'
            page.locator('[data-language-select]').select_option('hi')
            expect(page.get_by_role('heading',name='प्रश्न डेटासेट',exact=True)).to_be_visible()
            page.set_viewport_size({'width':390,'height':844})
            page.screenshot(path=str(ROOT/'test-results/dataset-mobile-debug.png'),full_page=True)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), page.evaluate("Array.from(document.querySelectorAll('body *')).filter(e=>e.getBoundingClientRect().right>innerWidth+2).map(e=>[e.tagName,e.className,Math.round(e.getBoundingClientRect().width)]).slice(0,25)")
            (ROOT/'test-results').mkdir(exist_ok=True)
            page.screenshot(path=str(ROOT/'test-results/dataset-hindi-mobile.png'),full_page=True)
            page.locator('[data-language-select]').select_option('en')
            page.goto(base+'/#subjects')
            page.locator('[data-setup="subject"][data-subject="cdp"]').click()
            expect(page.locator('select[name="engine"]')).to_have_value('bank')
            expect(page.locator('[data-dataset-difficulty]')).not_to_be_visible()
            page.locator('select[name="engine"]').select_option('extracted')
            expect(page.locator('[data-dataset-difficulty]')).to_be_visible()
            page.locator('[name="difficulty"]').select_option('hard')
            page.locator('[data-action="close-modal"]').first.click()
            page.goto(base+'/#mocks')
            page.locator('[data-setup="paper1"]').click()
            expect(page.locator('select[name="engine"]')).to_have_value('extracted')
            assert not errors,errors
            browser.close()
        print('Dataset UI passed: upload metadata, review, answer verification, search, Hindi, mobile and source defaults.')
    finally:
        server.shutdown();server.server_close()


if __name__=='__main__':main()
