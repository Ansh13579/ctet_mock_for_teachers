/* Topic learning renders a deliberately small Markdown subset through DOM APIs.
   Model HTML, image tags and links are always text, never executable markup. */
'use strict';
(() => {
  const headings = {overview:'Topic overview',concepts:'Important concepts',explanation:'Detailed explanation',application:'How it relates to your answer',takeaways:'Key points to remember'};
  let requestVersion = 0;
  const node = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  function math(parent, source, displayMode) {
    const target = node(displayMode ? 'div':'span', undefined, 'learning-math');
    parent.append(target);
    if (!window.katex || source.length > 2000) { target.textContent = source; return; }
    try { window.katex.render(source, target, {displayMode,throwOnError:false,trust:false,strict:'ignore',maxExpand:200,maxSize:10,macros:{}}); }
    catch { target.textContent = source; }
  }
  function inline(parent, content) {
    const pattern = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$[^$\n]+\$|`[^`\n]+`|\*\*[^*\n]+\*\*)/g;
    let end=0;
    for (const match of content.matchAll(pattern)) {
      parent.append(document.createTextNode(content.slice(end,match.index)));
      const value=match[0];
      if (value.startsWith('`')) parent.append(node('code',value.slice(1,-1)));
      else if (value.startsWith('**')) parent.append(node('strong',value.slice(2,-2)));
      else {
        const two=value.startsWith('$$')||value.startsWith('\\');
        math(parent,value.slice(two?2:1,two?-2:-1),value.startsWith('$$')||value.startsWith('\\['));
      }
      end=match.index+value.length;
    }
    parent.append(document.createTextNode(content.slice(end)));
  }
  function markdown(content) {
    const fragment=document.createDocumentFragment();
    const lines=String(content||'').slice(0,20000).replace(/\r/g,'').split('\n');
    const cells=line=>line.trim().replace(/^\||\|$/g,'').split('|').slice(0,12);
    let i=0;
    while(i<lines.length) {
      const line=lines[i];
      if (!line.trim()) {i++;continue;}
      if (/^\s*```/.test(line)) {
        const code=[];i++;
        while(i<lines.length&&!/^\s*```/.test(lines[i])) code.push(lines[i++]);
        const pre=node('pre');pre.append(node('code',code.join('\n')));fragment.append(pre);i++;continue;
      }
      if (/^\s*(\$\$|\\\[)/.test(line)) {
        const block=[line];i++;
        const ending=line.trim().startsWith('$$')?'$$':'\\]';
        while(i<lines.length && !(block.join('\n').trim().length>4 && block.join('\n').trim().endsWith(ending))) block.push(lines[i++]);
        const host=node('div');inline(host,block.join('\n'));fragment.append(host);continue;
      }
      if (i+1<lines.length && line.includes('|') && /^\s*\|?\s*:?-{3,}/.test(lines[i+1])) {
        const wrapper=node('div',undefined,'learning-table-scroll');const table=node('table');
        const head=node('thead'), row=node('tr');
        for(const value of cells(line)) {const th=node('th');inline(th,value.trim());row.append(th);}
        head.append(row);table.append(head);const body=node('tbody');i+=2;
        let rows=0;
        while(i<lines.length && lines[i].includes('|') && rows++<40) {
          const tr=node('tr');for(const value of cells(lines[i++])) {const td=node('td');inline(td,value.trim());tr.append(td);}body.append(tr);
        }
        table.append(body);wrapper.append(table);fragment.append(wrapper);continue;
      }
      const heading=line.match(/^\s*#{1,6}\s+(.+)/);
      if(heading) {const h=node('h3');inline(h,heading[1]);fragment.append(h);i++;continue;}
      const list=line.match(/^\s*(?:([-*+])|(\d+)\.)\s+(.+)/);
      if(list) {
        const listNode=node(list[2]?'ol':'ul'), numbered=Boolean(list[2]);
        while(i<lines.length) {
          const item=lines[i].match(/^\s*(?:([-*+])|(\d+)\.)\s+(.+)/);
          if(!item||Boolean(item[2])!==numbered) break;
          const li=node('li');inline(li,item[3]);listNode.append(li);i++;
        }
        fragment.append(listNode);continue;
      }
      const paragraph=node('p');inline(paragraph,line);fragment.append(paragraph);i++;
    }
    return fragment;
  }
  function frame(title='Study This Topic') {
    modal(`<div class="modal-head"><h2 id="modal-title">${esc(t(title))}</h2>${closeButton()}</div><div id="learning-content" class="learning-content" lang="${i18n.getLanguage()}"></div><div class="modal-actions"><button class="btn secondary" data-action="close-modal">${t('Return to test analysis')}</button></div>`);
    $('#modal').classList.add('learning-dialog');
    return $('#learning-content');
  }
  function renderExplanation(host,data,qid) {
    host.replaceChildren();
    host.append(node('h3',data.topic||t('Topic overview')));
    if(data.subtopic) host.append(node('p',data.subtopic,'muted'));
    const general=data.grounding==='general';
    if(data.status==='ready') host.append(node('p',t(general?'General AI explanation · not supported by uploaded study material':'Explanation based on retrieved study material'),'learning-grounding'));
    if(data.cached) host.append(node('p',t('Saved explanation · no new model request'),'form-hint'));
    for(const warning of data.warnings||[]) host.append(node('p',t(warning),'learning-warning'));
    if(data.status!=='ready') {
      host.append(node('p',t(data.message||'There is not enough relevant study material for a grounded explanation.')));
      if(data.status==='insufficient_context') {
        const button=node('button',t('Ask for a general AI explanation'),'btn secondary');
        button.type='button';button.dataset.learningGeneral=qid;host.append(button);
        host.append(node('p',t('General explanations use model knowledge and may be inaccurate. They do not have document citations.'),'form-hint'));
      }
      return;
    }
    for(const section of data.sections||[]) {
      if(!Object.prototype.hasOwnProperty.call(headings,section.key)) continue;
      const area=node('section',undefined,'learning-section');
      area.append(node('h3',t(headings[section.key])),markdown(section.content));host.append(area);
    }
    if(!general && data.sources?.length) {
      const refs=node('section',undefined,'learning-sources');refs.append(node('h3',t('Sources used')));
      for(const source of data.sources) {
        const item=node('details');item.append(node('summary',source.source_document||t('Source document')));
        const pageNumbers=(source.pages||[source.page_number]).map(Number).filter(n=>Number.isInteger(n)&&n>0&&n<=300);
        const links=node('div',undefined,'source-buttons');
        for(const page of [...new Set(pageNumbers)]) {
          const link=node('a',t('PDF page {page}',{page}),'source-button');
          link.href=`/api/learning/documents/${encodeURIComponent(source.document_id)}/file#page=${page}`;
          link.target='_blank';link.rel='noopener noreferrer';links.append(link);
        }
        item.append(links,node('p',String(source.excerpt||source.content||'').slice(0,1000),'learning-excerpt'));refs.append(item);
      }
      host.append(refs);
    }
  }
  async function study(qid,allowGeneral=false) {
    if(!state.attempt?.submitted||!state.attempt.questions.some(q=>q.id===qid&&q.outcome==='wrong')) return;
    const attemptId=state.attempt.id, version=++requestVersion;
    const host=frame();host.setAttribute('aria-busy','true');
    const loading=node('p',t('Preparing your topic explanation…'),'learning-loading');loading.setAttribute('role','status');host.append(loading);
    host.append(node('p',t('Only this question, your selected answer and relevant study excerpts are sent to the model. Opening a lesson does not change your marks or adaptive difficulty.'),'form-hint'));
    try {
      const data=await api('/api/learning/explain',{attempt_id:attemptId,question_id:qid,language:i18n.getLanguage(),allow_general:allowGeneral});
      if(version!==requestVersion||!host.isConnected||!$('#modal').open) return;
      renderExplanation(host,data,qid);
    } catch(error) {
      if(version!==requestVersion||!host.isConnected||!$('#modal').open) return;
      host.replaceChildren(node('p',t('The lesson could not be prepared.'),'learning-warning'),node('p',t(error.message)));
      const retry=node('button',t('Try again'),'btn secondary');retry.type='button';
      if(allowGeneral) retry.dataset.learningGeneral=qid;else retry.dataset.studyTopic=qid;
      host.append(retry);
    } finally {host.removeAttribute('aria-busy');}
  }
  async function knowledge() {
    const host=frame('Learning knowledge base');
    host.append(node('p',t('Loading study materials…')));
    try {
      const [status,data]=await Promise.all([api('/api/learning/status'),api('/api/learning/sources')]);
      if(!host.isConnected||!$('#modal').open) return;
      host.replaceChildren(node('p',t('Textbooks and study notes provide explanations. Question papers remain in the separate question bank.')));
      const usingBedrock=status.backend==='bedrock';
      const setupMessage=status.configured&&status.enabled
        ? (usingBedrock?'Amazon Bedrock explanations are enabled.':'Hugging Face explanations are enabled.')
        : (usingBedrock?'Enable topic learning and configure your AWS profile for Amazon Bedrock.':'Enable topic learning and configure HF_TOKEN and LLM_MODEL in your local environment.');
      host.append(node('p',t(setupMessage),'form-hint'));
      const docs=Array.isArray(data)?data:(data.documents||data.sources||[]);
      if(!docs.length) host.append(node('p',t('No learning materials have been imported yet.')));
      for(const doc of docs) {
        const item=node('div',undefined,'learning-document');item.append(node('strong',doc.filename||doc.source_document||doc.title));
        item.append(node('p',t(doc.status||'complete')+(doc.chunks!==undefined?' · '+doc.chunks+' '+t('chunks'):'')));
        if(doc.error) item.append(node('p',t(doc.error),'learning-warning'));
        if(doc.warning) item.append(node('p',t(doc.warning),'learning-warning'));
        host.append(item);
      }
      if(!status.local_admin) return;
      const form=node('form',undefined,'dataset-form');form.id='learning-upload';
      form.innerHTML=`<h3>${t('Import learning material')}</h3><label class="form-field"><span>${t('PDF or image')}</span><input class="input" name="file" type="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" required></label>
        <label class="form-field"><span>${t('Subject')}</span><select class="input select" name="subject" required>${Object.entries(labels).map(([key,label])=>`<option value="${esc(key)}">${esc(label)}</option>`).join('')}</select></label>
        <label class="form-field"><span>${t('Material type')}</span><select class="input select" name="kind">${[['study_notes','Study notes'],['textbook','Textbook'],['lecture','Lecture notes'],['reference','Reference material'],['worked_explanations','Worked explanations']].map(([k,l])=>`<option value="${k}">${t(l)}</option>`).join('')}</select></label>
        ${[['chapter','Chapter'],['topic','Topic'],['subtopic','Subtopic']].map(([key,label])=>`<label class="form-field"><span>${t(label)}</span><input class="input" name="${key}" maxlength="150"></label>`).join('')}
        <label class="form-field"><span>${t('Page columns')}</span><select class="input select" name="columns"><option value="auto">${t('Detect automatically')}</option><option value="1">${t('One column')}</option><option value="2">${t('Two columns')}</option></select></label>
        <label class="form-field"><span>${t('Text extraction')}</span><select class="input select" name="ocr"><option value="auto">${t('Text with OCR fallback')}</option><option value="always">${t('Always OCR')}</option><option value="never">${t('Text only')}</option></select></label>
        <button class="btn" type="submit">${t('Import learning material')}</button><p id="learning-upload-status" role="status"></p>`;
      host.append(form);const refresh=node('button',t('Refresh'),'btn secondary');refresh.type='button';refresh.dataset.learningKnowledge='';host.append(refresh);
    } catch(error) {if(host.isConnected) host.replaceChildren(node('p',t(error.message),'learning-warning'));}
  }
  document.addEventListener('click',event=>{
    const studyButton=event.target.closest('[data-study-topic]');if(studyButton) study(studyButton.dataset.studyTopic);
    const general=event.target.closest('[data-learning-general]');if(general) study(general.dataset.learningGeneral,true);
    if(event.target.closest('[data-learning-knowledge]')) knowledge();
  });
  $('#modal').addEventListener('close',()=>{requestVersion++;$('#modal').classList.remove('learning-dialog');});
  document.addEventListener('submit',async event=>{
    if(event.target.id!=='learning-upload')return;
    event.preventDefault();const form=event.target,button=form.querySelector('button[type="submit"]'),status=$('#learning-upload-status');button.disabled=true;
    try {
      const fields=new FormData(form),file=fields.get('file');
      if(!file?.size||file.size>25*1024*1024)throw new Error(t('Maximum upload size is 25 MB.'));
      const metadata=Object.fromEntries([...fields.entries()].filter(([k,v])=>k!=='file'&&v!==''));
      status.textContent=t('Uploading learning material…');
      const response=await fetch('/api/learning/upload?'+new URLSearchParams({filename:file.name,metadata:JSON.stringify(metadata)}),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/octet-stream','X-CTET-Client':'abhyas'},body:file});
      const body=await response.json();if(!response.ok)throw new Error(typeof body.detail==='string'?body.detail:t('Upload failed.'));
      status.textContent=t('Material queued for extraction. Refresh to see its status.');form.reset();
    }catch(error){status.textContent=t(error.message);}finally{button.disabled=false;}
  });
  window.CTETLearning={markdown};
})();
