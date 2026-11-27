"""Check chapter recommendations with mocked APIs, without external downloads."""
import json
import time
from threading import Thread
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, expect
from pyq_browser_smoke import Files, ROOT


def main():
    server=ThreadingHTTPServer(('127.0.0.1',0),Files)
    Thread(target=server.serve_forever,daemon=True).start()
    requests,errors,chapter_visits,pending=[],[],[],[]
    mode=['matched']
    question={'id':'q1','subject':'sst','component':'content','stem':'How are powers divided between central and state governments?',
              'options':['Federalism','Respiration','Absorption','Evaporation'],'answer':0,'selected':1,
              'flagged':False,'outcome':'wrong','explanation':'The Constitution divides powers through federalism.',
              'sources':[{'source_id':'generic-notes','kind':'related_reading','page':None},
                         {'source_id':'verified-evidence','kind':'evidence','page':2,'title':'Specific evidence'}]}
    attempt={'id':'attempt1','title':'Science · 3 questions','mode':'subject','engine':'bank',
             'started':time.time()-90,'deadline':time.time()+90,'submitted':True,'server_time':time.time(),
             'questions':[question,{**question,'id':'q2','selected':0,'outcome':'correct'},
                          {**question,'id':'q3','selected':None,'outcome':'unanswered'}],
             'result':{'score':1,'total':3,'percentage':33.3,'correct':1,'wrong':1,'unanswered':1,'accuracy':50,
                       'time_seconds':90,'sections':{'sst':{'total':3,'correct':1,'wrong':1,'unanswered':1}}}}
    chapter={'id':'chapter-1','class_level':7,'subject':'sst','book_name':'Social Studies fixture edition',
             'chapter_number':3,'chapter_title':'Constitution fixture','topics':['Federalism'],
             'description':'This synthetic chapter fixture concerns federalism.','language':'English',
             'edition':'Synthetic test edition','verified_at':'2026-11-24T00:00:00Z','verification_status':'verified',
             'chapter_pdf_url':'https://ncert.nic.in/textbook/pdf/fixture03.pdf',
             'read_url':'https://ncert.nic.in/textbook/pdf/fixture03.pdf#page=3',
             'source_url':'https://ncert.nic.in/textbook.php?fixture',
             'view_url':'/api/reading/chapters/chapter-1/file#page=3',
             'kind':'ncert_chapter','ocr_status':'success','excerpt':'Federalism divides powers between central and state governments.','relevant_pages':[3],'relevant_section':'Federalism'}
    matched={'status':'matched','topic':'Federalism','subject':'sst','answer_basis':'starter_authored',
             'chapters':[chapter],'alternatives':[],'message':'','warnings':[],'coverage':{}}
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            context=browser.new_context(viewport={'width':1440,'height':1000})
            page=context.new_page()
            page.on('pageerror',lambda error:errors.append(str(error)))
            def respond(route):
                path=urlparse(route.request.url).path
                if path=='/api/session':body={'authenticated':True,'auth_required':False,'user':{'id':'local'}}
                elif path=='/api/dashboard':body={'attempts':[],'stats':{'completed':0,'accuracy':0,'best':0,'minutes':0},'library':{'indexed_sources':1,'chunks':1},'model':{'configured':False,'model':'test'}}
                elif path=='/api/generation/status':body={'enabled':False,'limits':{},'usage':{}}
                elif path=='/api/attempts/attempt1':body=attempt
                elif path=='/api/reading/recommend':
                    requests.append(route.request.post_data_json)
                    if mode[0]=='loading':pending.append(route);return
                    if mode[0]=='error':route.fulfill(status=503,content_type='application/json',body=json.dumps({'detail':'Reading service unavailable.'}));return
                    if mode[0]=='unmatched':body={**matched,'status':'unmatched','chapters':[],'message':'No reliable chapter match was found.'}
                    elif mode[0]=='local':body={**matched,'chapters':[{**chapter,'kind':'authoritative_reference',
                        'reading_type':'in_app_chapter','page_start':20,'page_end':26,'relevant_pages':[22],
                        'source_url':'https://scertharyana.gov.in/saksham-resource/','chapter_pdf_url':None,
                        'read_url':'/api/reading/chapters/chapter-1/open#page=3',
                        'content_url':'/api/reading/chapters/chapter-1/content'}]}
                    elif mode[0]=='metadata-only':body={**matched,'chapters':[{**chapter,'excerpt':'','relevant_pages':[]}]}
                    elif mode[0]=='alternative':body={**matched,'status':'alternative','chapters':[], 'alternatives':[{'id':'nios-reference','title':'Learning and Teaching','publisher':'NIOS','description':'Authoritative teaching resource.','verification_status':'verified','read_url':'https://www.nios.ac.in/media/documents/dled/reference.pdf#page=5','page':5}]}
                    elif mode[0]=='unsafe':body={**matched,'chapters':[{**chapter,'chapter_title':'<img src=x onerror="window.injected=true">','read_url':'javascript:alert(1)','chapter_pdf_url':'https://evil.example/file.pdf','view_url':'https://evil.example/file.pdf'}]}
                    else:body=matched
                elif path=='/api/reading/chapters/chapter-1/file':
                    route.fulfill(content_type='application/pdf',body=b'%PDF-1.7 synthetic fixture');return
                elif path=='/api/reading/chapters/chapter-1/content':
                    body={'sections':[{'page':22,'content':'Verified paragraph from the source chapter.','ocr_status':'success'}]}
                elif path=='/api/learning/explain':body={'status':'insufficient_context','grounding':'none','sections':[],'sources':[],'warnings':[]}
                else:route.fulfill(status=404,content_type='application/json',body='{}');return
                route.fulfill(content_type='application/json',body=json.dumps(body))
            context.route('**/api/**',respond)
            def official(route):
                chapter_visits.append(route.request.url)
                # The response body is synthetic; this check validates the exact
                # destination selected by one click without fetching NCERT.
                route.fulfill(content_type='text/plain',body='Synthetic direct chapter fixture')
            context.route('https://ncert.nic.in/textbook/pdf/fixture03.pdf',official)
            base=f'http://127.0.0.1:{server.server_port}'
            page.goto(base+'/#result/attempt1')
            expect(page.locator('.result-hero')).to_be_visible()
            expect(page.locator('[data-related-reading]')).to_have_count(1)
            expect(page.locator('[data-source="generic-notes"]')).to_have_count(0)
            expect(page.locator('[data-source="verified-evidence"]')).to_have_count(3)
            mode[0]='loading'
            page.locator('[data-related-reading]').click()
            expect(page.locator('.reading-loading')).to_have_text('Finding the exact chapter…')
            pending.pop().fulfill(content_type='application/json',body=json.dumps(matched))
            expect(page.locator('.reading-chapter')).to_have_count(1)
            expect(page.locator('.reading-chapter')).to_contain_text('Social Studies fixture edition')
            expect(page.locator('.reading-metadata')).to_contain_text('Synthetic test edition')
            assert requests[0]=={'attempt_id':'attempt1','question_id':'q1','language':'en'}
            read=page.get_by_role('link',name='Read Relevant Chapter',exact=True)
            expect(read).to_have_attribute('href',chapter['read_url'])
            with context.expect_page() as opened:
                read.click()
            chapter_page=opened.value
            expect(chapter_page).to_have_url(chapter['read_url'])
            assert chapter_visits==[chapter['read_url'].split('#')[0]]
            chapter_page.close()
            page.get_by_role('button',name='View in App',exact=True).click()
            expect(page.locator('.reading-viewer iframe')).to_have_attribute('src',chapter['view_url'])
            assert page.locator('.reading-content a[href*="textbook.php"]').count()==0
            page.locator('#modal [data-action="close-modal"]').first.click()
            page.locator('[data-language-select]').select_option('hi')
            mode[0]='matched'
            page.locator('[data-related-reading]').click()
            expect(page.locator('#modal-title')).to_have_text('संबंधित पाठ पढ़ें')
            expect(page.get_by_role('link',name='संबंधित अध्याय पढ़ें',exact=True)).to_be_visible()
            assert requests[-1]['language']=='hi'
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert page.locator('#modal').evaluate('(el)=>el.scrollWidth<=el.clientWidth')
            (ROOT/'test-results').mkdir(exist_ok=True)
            page.screenshot(path=str(ROOT/'test-results/reading-hindi-mobile.png'),full_page=True)
            page.locator('#modal [data-action="close-modal"]').first.click()
            page.locator('[data-language-select]').select_option('en')
            mode[0]='local'
            page.locator('[data-related-reading]').click()
            expect(page.locator('.reading-metadata')).to_contain_text('20–26')
            page.get_by_role('button',name='Read Relevant Chapter',exact=True).click()
            expect(page.locator('.reading-text')).to_contain_text('Verified paragraph from the source chapter.')
            assert page.locator('.reading-content a[href*="saksham-resource"]').count()==0
            page.locator('#modal [data-action="close-modal"]').first.click()
            mode[0]='metadata-only'
            page.locator('[data-related-reading]').click()
            expect(page.get_by_text('No verified chapter available.',exact=True)).to_be_visible()
            assert page.locator('.reading-content a').count()==0
            page.locator('#modal [data-action="close-modal"]').first.click()
            mode[0]='unmatched'
            page.locator('[data-related-reading]').click()
            expect(page.get_by_text('No verified chapter available.',exact=True)).to_be_visible()
            assert page.locator('.reading-content a').count()==0
            expect(page.get_by_role('button',name='AI Topic Explanation',exact=True)).to_be_visible()
            page.locator('#modal [data-action="close-modal"]').first.click()
            mode[0]='alternative'
            page.locator('[data-related-reading]').click()
            expect(page.get_by_role('link',name='Open authoritative resource',exact=True)).to_be_visible()
            assert page.get_by_role('link',name='Read Relevant Chapter',exact=True).count()==0
            page.locator('#modal [data-action="close-modal"]').first.click()
            mode[0]='unsafe'
            page.locator('[data-related-reading]').click()
            expect(page.locator('.reading-chapter')).to_contain_text('<img src=x')
            assert page.locator('.reading-content img,.reading-content script,.reading-content iframe,.reading-content a').count()==0
            assert page.evaluate('window.injected') is None
            page.locator('#modal [data-action="close-modal"]').first.click()
            mode[0]='error'
            page.locator('[data-related-reading]').click()
            expect(page.get_by_text('Related reading could not be loaded.',exact=True)).to_be_visible()
            expect(page.get_by_role('button',name='Try again',exact=True)).to_be_visible()
            assert not errors,errors
            browser.close()
        print('Related Reading UI passed: wrong-only actions, exact chapter navigation, metadata, local viewer, Hindi, mobile, alternatives, unmatched/error states and safe content.')
    finally:
        server.shutdown();server.server_close()


if __name__=='__main__':main()
