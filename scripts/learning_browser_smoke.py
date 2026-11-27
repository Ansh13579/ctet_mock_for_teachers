"""Exercise topic learning with mocked API replies; no inference or private data."""
import json
import time
from threading import Thread
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, expect
from pyq_browser_smoke import Files, ROOT


def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Files)
    Thread(target=server.serve_forever, daemon=True).start()
    requests, errors = [], []
    question = {'id':'q1','subject':'math','component':'content','stem':'What is the discriminant?',
                'options':['b² + 4ac','b² − 4ac','a² − 4bc','2ab − c'],'answer':1,'selected':0,
                'flagged':False,'outcome':'wrong','explanation':'The discriminant is b² − 4ac.'}
    attempt = {'id':'attempt1','title':'Mathematics · 3 questions','mode':'subject','engine':'bank',
               'started':time.time()-90,'deadline':time.time()+90,'submitted':True,'server_time':time.time(),
               'questions':[question,{**question,'id':'q2','selected':1,'outcome':'correct'},
                            {**question,'id':'q3','selected':None,'outcome':'unanswered'}],
               'result':{'score':1,'total':3,'percentage':33.3,'correct':1,'wrong':1,'unanswered':1,'accuracy':50,
                         'time_seconds':90,'sections':{'math':{'total':3,'correct':1,'wrong':1,'unanswered':1}}}}
    explanation = {'status':'ready','subject':'math','topic':'Discriminant','grounding':'source_grounded',
                   'warnings':[],'cached':False,'sections':[
                       {'key':'overview','content':'A **quadratic equation** has a discriminant.'},
                       {'key':'concepts','content':'$$D = b^2 - 4ac$$\n\n| Value | Roots |\n| --- | --- |\n| D > 0 | Two real roots |'},
                       {'key':'explanation','content':'1. Identify a, b and c.\n2. Evaluate the formula.\n\n`D = b*b - 4*a*c`'},
                       {'key':'application','content':'The plus sign may indicate a sign confusion. <img src=x onerror="window.injected=true">\n<script>window.injected=true</script>\n[unsafe](javascript:alert(1))'},
                       {'key':'takeaways','content':'- Remember the minus sign.\n- Check coefficients.'}],
                   'sources':[{'document_id':'doc1','chunk_id':'chunk1','source_document':'Algebra.pdf',
                               'pages':[12],'excerpt':'The discriminant is b² − 4ac.'}]}
    mode = ['ready']
    uploads=[]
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
                elif path=='/api/attempts/attempt1':body=attempt
                elif path=='/api/learning/explain':
                    requests.append(route.request.post_data_json)
                    if mode[0]=='error':
                        route.fulfill(status=503,content_type='application/json',body=json.dumps({'detail':'The learning model is temporarily unavailable.'}));return
                    body=explanation if mode[0]=='ready' else {**explanation,'status':'insufficient_context','sources':[],'sections':[]}
                    if route.request.post_data_json.get('allow_general'):
                        body={**explanation,'grounding':'general','sources':[]}
                elif path=='/api/library':body={'read_only':False,'indexed_sources':0,'chunks':0,'sources':[],'index_job':{'running':False}}
                elif path=='/api/learning/status':body={'configured':True,'enabled':True,'local_admin':True,'knowledge':{'documents':0,'chunks':0,'vectors':0}}
                elif path=='/api/learning/sources':body={'documents':[]}
                elif path=='/api/learning/upload':uploads.append(route.request.url);body={'document_id':'doc1','status':'queued'}
                else:route.fulfill(status=404,content_type='application/json',body='{}');return
                route.fulfill(content_type='application/json',body=json.dumps(body))
            page.route('**/api/**',respond)
            base=f'http://127.0.0.1:{server.server_port}'
            page.goto(base+'/#result/attempt1')
            expect(page.locator('.result-hero')).to_be_visible()
            expect(page.locator('[data-study-topic]')).to_have_count(1)
            expect(page.locator('.learning-answer-summary')).to_contain_text('Your answer: A.')
            page.locator('[data-study-topic]').click()
            expect(page.locator('.learning-section')).to_have_count(5)
            expect(page.locator('.learning-content .katex')).to_have_count(1)
            expect(page.locator('.learning-content table')).to_have_count(1)
            expect(page.locator('.learning-content ol li')).to_have_count(2)
            assert page.locator('.learning-content img, .learning-content script, .learning-content a[href^="javascript:"]').count()==0
            assert page.evaluate('window.injected') is None
            assert requests[0]=={'attempt_id':'attempt1','question_id':'q1','language':'en','allow_general':False}
            page.locator('.learning-sources summary').click()
            expect(page.locator('.learning-sources a')).to_have_attribute('href','/api/learning/documents/doc1/file#page=12')
            page.locator('#modal [data-action="close-modal"]').first.click()
            page.locator('[data-language-select]').select_option('hi')
            page.locator('[data-study-topic]').click()
            expect(page.locator('#modal-title')).to_have_text('यह विषय पढ़ें')
            expect(page.locator('.learning-section h3').first).to_have_text('विषय का परिचय')
            assert requests[-1]['language']=='hi'
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert page.locator('#modal').evaluate('(el)=>el.scrollWidth<=el.clientWidth')
            (ROOT/'test-results').mkdir(exist_ok=True)
            page.screenshot(path=str(ROOT/'test-results/learning-hindi-mobile.png'),full_page=True)
            page.locator('#modal [data-action="close-modal"]').first.click()
            page.locator('[data-language-select]').select_option('en')
            mode[0]='insufficient'
            page.locator('[data-study-topic]').click()
            expect(page.locator('[data-learning-general]')).to_be_visible()
            page.locator('[data-learning-general]').click()
            expect(page.locator('.learning-grounding')).to_contain_text('General AI explanation')
            assert not page.locator('.learning-sources').count()
            page.locator('#modal [data-action="close-modal"]').first.click()
            mode[0]='error'
            page.locator('[data-study-topic]').click()
            expect(page.get_by_text('The lesson could not be prepared.',exact=True)).to_be_visible()
            expect(page.get_by_role('button',name='Try again',exact=True)).to_be_visible()
            page.locator('#modal [data-action="close-modal"]').first.click()
            page.goto(base+'/#library')
            page.locator('[data-learning-knowledge]').click()
            expect(page.locator('#learning-upload')).to_be_visible()
            form=page.locator('#learning-upload')
            form.locator('[name="file"]').set_input_files({'name':'notes.pdf','mimeType':'application/pdf','buffer':b'%PDF fixture'})
            form.locator('[name="subject"]').select_option('math')
            form.locator('[name="topic"]').fill('Quadratic equations')
            form.locator('button[type="submit"]').click()
            expect(page.locator('#learning-upload-status')).to_contain_text('Material queued')
            assert len(uploads)==1
            assert not errors,errors
            browser.close()
        print('Learning UI passed: wrong-only buttons, trusted IDs, Hindi, math, tables, lists, safe Markdown, source links, general fallback, errors, upload and mobile layout.')
    finally:
        server.shutdown();server.server_close()


if __name__=='__main__':main()
