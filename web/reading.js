/* Verified chapter destinations come from the backend catalogue, never a model. */
'use strict';
(() => {
  let requestVersion=0;
  const node=(tag,text,className)=>{
    const element=document.createElement(tag);
    if(text!==undefined) element.textContent=String(text??'');
    if(className) element.className=className;
    return element;
  };
  function officialPdf(value) {
    if(typeof value!=='string'||value.length>2000) return '';
    try {
      const url=new URL(value);
      const official=['ncert.nic.in','epathshala.nic.in'].some(host=>url.hostname===host||url.hostname.endsWith('.'+host));
      if(url.protocol==='https:'&&official&&!url.username&&!url.password&&/\.pdf$/i.test(url.pathname)) return url.href;
    } catch {}
    return '';
  }
  function localChapter(value,id,action) {
    if(typeof value!=='string') return '';
    const expected='/api/reading/chapters/'+encodeURIComponent(id)+'/'+action;
    try {
      const url=new URL(value,location.origin);
      return url.origin===location.origin&&url.pathname===expected ? url.pathname+url.search+url.hash:'';
    } catch {return '';}
  }
  function readUrl(chapter) {
    if(chapter.verification_status&&chapter.verification_status!=='verified') return '';
    return officialPdf(chapter.read_url)||localChapter(chapter.read_url,chapter.id,'open')||officialPdf(chapter.chapter_pdf_url);
  }
  function resourceUrl(value) {
    if(typeof value!=='string') return '';
    try {
      const url=new URL(value,location.origin);
      if(url.origin===location.origin&&/^\/api\/reading\/resources\/[A-Za-z0-9_-]+\/(?:file|open)$/.test(url.pathname)) return url.pathname+url.search+url.hash;
      const official=['ncert.nic.in','epathshala.nic.in','nios.ac.in','cbseacademic.nic.in'].some(host=>url.hostname===host||url.hostname.endsWith('.'+host));
      return url.protocol==='https:'&&official&&!url.username&&!url.password&&/\.pdf$/i.test(url.pathname)?url.href:'';
    } catch {return '';}
  }
  function link(text,url,className='btn secondary') {
    const anchor=node('a',t(text),className);anchor.href=url;anchor.target='_blank';anchor.rel='noopener noreferrer';return anchor;
  }
  function detail(list,label,value) {
    if(value===undefined||value===null||value==='') return;
    const row=node('div');row.append(node('dt',t(label)),node('dd',value));list.append(row);
  }
  function aiButton(qid) {
    const button=node('button',t('AI Topic Explanation'),'btn ghost');
    button.type='button';button.dataset.studyTopic=qid;return button;
  }
  function frame() {
    modal(`<div class="modal-head"><h2 id="modal-title">${t('Related Reading')}</h2>${closeButton()}</div><div id="reading-content" class="reading-content" lang="${i18n.getLanguage()}"></div><div class="modal-actions"><button class="btn secondary" data-action="close-modal">${t('Return to test analysis')}</button></div>`);
    $('#modal').classList.add('reading-dialog');return $('#reading-content');
  }
  async function showViewer(chapter,card) {
    const url=localChapter(chapter.view_url,chapter.id,'file');
    if(!url) return;
    let viewer=card.querySelector('.reading-viewer');
    if(viewer) {viewer.remove();return;}
    viewer=node('section',undefined,'reading-viewer');
    const heading=node('h4',t('Chapter viewer'));
    const iframe=node('iframe');iframe.title=t('Chapter viewer')+' · '+chapter.chapter_title;
    iframe.src=url;iframe.loading='lazy';iframe.referrerPolicy='same-origin';
    viewer.append(heading,iframe,node('p',t('If your browser cannot display this PDF, use Read Chapter to open it directly.'),'form-hint'));
    card.append(viewer);
    const contentUrl=localChapter(chapter.content_url,chapter.id,'content');
    if(contentUrl) {
      const text=node('section',undefined,'reading-text');viewer.append(text);
      text.setAttribute('aria-busy','true');
      try {
        const data=await api(contentUrl);
        if(!viewer.isConnected) return;
        text.append(node('h4',t('Extracted chapter text')));
        for(const section of data.sections||[]) {
          if(section.ocr_status!=='success'||!section.content) continue;
          const page=node('section',undefined,'reading-text-page');
          page.append(node('h5',t('PDF page {page}',{page:section.page})),node('p',section.content));text.append(page);
        }
        text.append(node('p',t('OCR text may contain recognition errors. Use the chapter PDF for original layout and tables.'),'form-hint'));
      } catch {text.append(node('p',t('Chapter text could not be loaded. The verified PDF remains available.'),'form-hint'));}
      finally {text.removeAttribute('aria-busy');}
    }
  }
  function chapterCard(chapter,index,qid) {
    const card=node('article',undefined,'reading-chapter');card.dataset.chapterId=chapter.id;
    card.append(node('span',t(index===0?(chapter.kind==='authoritative_reference'?'Recommended Chapter or Section':'Recommended NCERT Reading'):'Additional relevant chapter'),'reading-label'));
    card.append(node('h3',chapter.chapter_title));
    const metadata=node('dl',undefined,'reading-metadata');
    detail(metadata,'Class',chapter.class_level);
    detail(metadata,'Subject',labels[chapter.subject]||chapter.subject);
    detail(metadata,'Textbook',chapter.book_name);
    detail(metadata,'Chapter',chapter.chapter_number);
    if(chapter.page_start&&chapter.page_end) detail(metadata,'Source PDF pages',chapter.page_start+'–'+chapter.page_end);
    detail(metadata,'Edition',chapter.edition||t('Edition not specified'));
    detail(metadata,'Document language',t(chapter.language||'Not specified'));
    card.append(metadata);
    if(chapter.relevant_section) card.append(node('p',t('Relevant section')+': '+chapter.relevant_section,'reading-topic'));
    if(chapter.topics?.length) card.append(node('p',t('Relevant topics')+': '+chapter.topics.slice(0,5).join(', '),'reading-topic'));
    if(chapter.relevant_pages?.[0]) detail(metadata,'Relevant PDF page',chapter.relevant_pages[0]);
    card.append(node('h4',t('Why this chapter?')));
    if(chapter.excerpt) card.append(node('blockquote',chapter.excerpt,'reading-excerpt'));
    if(chapter.verified_at) card.append(node('p',t('Source verified')+': '+String(chapter.verified_at).slice(0,10),'form-hint'));
    if(chapter.supplemental) card.append(node('p',t('Supplementary background reading'),'form-hint'));
    if(chapter.source_notice) card.append(node('p',t(chapter.source_notice),'reading-warning'));
    const actions=node('div',undefined,'reading-actions'),direct=readUrl(chapter);
    if(direct && chapter.reading_type==='in_app_chapter' && localChapter(chapter.view_url,chapter.id,'file')) {
      const button=node('button',t('Read Relevant Chapter'),'btn secondary');button.type='button';
      button.addEventListener('click',()=>showViewer(chapter,card));actions.append(button);
      actions.append(link('Open chapter PDF',direct,'btn ghost'));
    } else if(direct) actions.append(link('Read Relevant Chapter',direct));
    else card.append(node('p',t('A verified direct chapter link is not available.'),'reading-warning'));
    if(chapter.reading_type!=='in_app_chapter'&&localChapter(chapter.view_url,chapter.id,'file')) {
      const button=node('button',t('View in App'),'btn secondary');button.type='button';
      button.addEventListener('click',()=>showViewer(chapter,card));actions.append(button);
    }
    actions.append(aiButton(qid));card.append(actions);
    return card;
  }
  function render(host,data,qid) {
    host.replaceChildren();
    if(data.topic) host.append(node('p',t('Relevant topic')+': '+data.topic,'reading-topic'));
    if(data.answer_basis==='model_generated') host.append(node('p',t('This test answer was generated by AI and has not been independently verified.'),'reading-warning'));
    const chapters=Array.isArray(data.chapters)?data.chapters.filter(c=>c.ocr_status==='success'&&c.excerpt&&c.relevant_pages?.length).slice(0,3):[];
    for(let i=0;i<chapters.length;i++) host.append(chapterCard(chapters[i],i,qid));
    if(!chapters.length) {
      host.append(node('h3',t('No verified chapter available.')));
      host.append(node('p',t(data.message||'This topic may need an authoritative teaching resource rather than an NCERT textbook chapter.')));
    }
    const alternatives=(data.alternatives||[]).slice(0,2);
    if(alternatives.length) {
      const area=node('section',undefined,'reading-alternatives');area.append(node('h3',t('Authoritative alternative reading')));
      area.append(node('p',t('These are verified learning resources, not NCERT chapter matches.'),'form-hint'));
      for(const resource of alternatives) {
        if(resource.verification_status!=='verified') continue;
        const url=resourceUrl(resource.read_url);if(!url) continue;
        const card=node('article',undefined,'reading-resource');card.append(node('h4',resource.title));
        if(resource.publisher) card.append(node('p',resource.publisher,'reading-label'));
        if(resource.description) card.append(node('p',resource.description));
        if(resource.page) card.append(node('p',t('PDF page {page}',{page:resource.page}),'form-hint'));
        card.append(link('Open authoritative resource',url));area.append(card);
      }
      host.append(area);
    }
    for(const warning of data.warnings||[]) host.append(node('p',t(warning),'reading-warning'));
    if(data.coverage?.note) host.append(node('p',t(data.coverage.note),'form-hint'));
    if(!chapters.length) host.append(aiButton(qid));
  }
  async function recommend(qid) {
    const attempt=state.attempt;
    if(!attempt?.submitted||!attempt.questions.some(q=>q.id===qid&&q.outcome==='wrong'&&['hindi','cdp','sst'].includes(q.subject))) return;
    const version=++requestVersion,host=frame();
    host.setAttribute('aria-busy','true');const loading=node('p',t('Finding the exact chapter…'),'reading-loading');loading.setAttribute('role','status');host.append(loading);
    try {
      const data=await api('/api/reading/recommend',{attempt_id:attempt.id,question_id:qid,language:i18n.getLanguage()});
      if(version!==requestVersion||!host.isConnected||!$('#modal').open) return;
      render(host,data,qid);
    } catch(error) {
      if(version!==requestVersion||!host.isConnected||!$('#modal').open) return;
      host.replaceChildren(node('p',t('Related reading could not be loaded.'),'reading-warning'),node('p',t(error.message)));
      const retry=node('button',t('Try again'),'btn secondary');retry.type='button';retry.dataset.relatedReading=qid;host.append(retry);
    } finally {host.removeAttribute('aria-busy');}
  }
  document.addEventListener('click',event=>{
    const button=event.target.closest('[data-related-reading]');if(button) recommend(button.dataset.relatedReading);
  });
  $('#modal').addEventListener('close',()=>{requestVersion++;$('#modal').classList.remove('reading-dialog');});
})();
