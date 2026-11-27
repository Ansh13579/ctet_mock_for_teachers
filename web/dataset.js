/* Local curation and student retrieval share the app's auth and language state. */
'use strict';
let datasetPoll = null;
let datasetReviewOffset = 0;
const datasetFilters = {query:'',subject:'',topic:'',difficulty:'',exam_type:'',method:'hybrid'};
const datasetOptions = (values,selected='') => values.map(([v,label])=>`<option value="${esc(v)}" ${v===selected?'selected':''}>${esc(t(label))}</option>`).join('');
const difficultyOptions = [['','All difficulties'],['easy','Easy'],['medium','Medium'],['hard','Hard']];

async function datasetPage(epoch) {
  clearTimeout(datasetPoll);
  const data = await api('/api/dataset');
  let queue = {questions:[]};
  if (!data.read_only) queue = await api(`/api/dataset/review?offset=${datasetReviewOffset}&limit=10`);
  if (epoch !== state.loadingEpoch) return;
  const field = (name,label,control)=>`<label class="form-field"><span>${t(label)}</span>${control}</label>`;
  const documents = data.documents.map(d=>`<article class="source-row"><div class="source-body"><strong>${esc(d.filename)}</strong><p>${esc(t(d.status))} · ${d.pages} ${t('pages')} · ${d.key_entries} ${t('key entries')}${d.error?` · ${esc(d.error)}`:''}</p>${d.warning?`<p>${esc(t(d.warning))}</p>`:''}${!data.read_only&&d.pages?`<button class="text-button" data-transcribe-document="${esc(d.id)}">${t('Review extracted page text')}</button>`:''}</div><a class="btn secondary" target="_blank" rel="noopener" href="/api/dataset/documents/${encodeURIComponent(d.id)}/file">${t('Original source')}</a></article>`).join('');
  const review = queue.questions.map(q=>`<article class="panel dataset-review-card"><h3>${esc(q.source)} · ${t('Question {number}',{number:q.question_number})}</h3><p>${esc(q.question.slice(0,300))}</p><p class="muted">${esc(q.issues.join(', '))}</p><button class="btn secondary" data-review-question="${esc(q.question_id)}">${t('Review question')}</button></article>`).join('');
  window.datasetQueue = queue.questions;
  const subjectOptions = [['','All subjects'],...Object.entries(labelKeys)];
  shell(`<div class="welcome"><div><h1>${t('Question dataset')}</h1><p>${t('Real source questions, reviewed answers and traceable mock tests.')}</p></div></div>
    <div class="stats"><div class="stat"><span>${t('Ready questions')}</span><strong>${data.unique_approved}</strong></div><div class="stat"><span>${t('Needs review')}</span><strong>${data.needs_review}</strong></div><div class="stat"><span>${t('Indexed vectors')}</span><strong>${data.vectors}</strong></div></div>
    <section class="panel"><h2>${t('Find reviewed questions')}</h2><form id="dataset-search" class="dataset-form">
      ${field('query','Search',`<input class="input" name="query" maxlength="400" value="${esc(datasetFilters.query)}">`)}
      ${field('subject','Subject',`<select class="input select" name="subject">${datasetOptions(subjectOptions,datasetFilters.subject)}</select>`)}
      ${field('topic','Topic',`<input class="input" name="topic" value="${esc(datasetFilters.topic)}">`)}
      ${field('difficulty','Difficulty',`<select class="input select" name="difficulty">${datasetOptions(difficultyOptions,datasetFilters.difficulty)}</select>`)}
      ${field('exam_type','Exam',`<select class="input select" name="exam_type">${datasetOptions([['','All exams'],['CTET','CTET'],['UPTET','UPTET']],datasetFilters.exam_type)}</select>`)}
      <button class="btn" type="submit">${t('Search questions')}</button></form><div id="dataset-results" aria-live="polite"></div></section>
    ${data.read_only?'':`<details class="panel dataset-import"><summary>${t('Import paper or answer key')}</summary><p>${t('Use identical identity fields for a question paper and its matching key. Check the original documents before approval.')}</p>
      <form id="dataset-upload" class="dataset-form">
      ${field('file','PDF or image',`<input class="input" type="file" name="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" required>`)}
      ${field('kind','Document type',`<select class="input select" name="kind">${datasetOptions([['question_paper','Question paper'],['sample_paper','Sample paper'],['answer_key','Answer key']])}</select>`)}
      ${field('exam_type','Exam',`<select class="input select" name="exam_type"><option>CTET</option><option>UPTET</option></select>`)}
      ${field('year','Exam year',`<input class="input" type="number" min="2016" max="2026" name="year" value="2026" required>`)}
      ${field('paper','Paper',`<select class="input select" name="paper"><option>I</option><option>II</option></select>`)}
      ${['paper_id','session','booklet','language','language_i','language_ii','subject_option'].map(name=>field(name,{paper_id:'Paper identifier',session:'Date and shift',booklet:'Booklet / set',language:'Paper language',language_i:'Language I selection',language_ii:'Language II selection',subject_option:'Subject option'}[name],`<input class="input" name="${name}" maxlength="100" ${['subject_option','language_i','language_ii'].includes(name)?'':'required'}>`)).join('')}
      ${field('columns','Page columns',`<select class="input select" name="columns">${datasetOptions([['auto','Detect automatically'],['1','One column'],['2','Two columns']])}</select>`)}
      ${field('ocr','Text extraction',`<select class="input select" name="ocr">${datasetOptions([['auto','Text with OCR fallback'],['always','Always OCR'],['never','Text only']])}</select>`)}
      <button class="btn" type="submit">${t('Upload and extract')}</button><p id="dataset-upload-status" class="muted" role="status"></p></form></details>
      <section><div class="section-head"><h2>${t('Review queue')}</h2><button class="btn secondary" data-dataset-refresh>${t('Refresh')}</button></div><p>${t('Difficulty labels are human estimates. Check passages, formulas, diagrams, numbering and the exact answer key.')}</p><div class="dataset-review-list">${review||`<p>${t('No questions waiting for review on this page.')}</p>`}</div><div class="modal-actions"><button class="btn secondary" data-review-offset="${Math.max(0,datasetReviewOffset-10)}" ${datasetReviewOffset===0?'disabled':''}>${t('Previous page')}</button><button class="btn secondary" data-review-offset="${datasetReviewOffset+10}" ${queue.questions.length<10?'disabled':''}>${t('Next page')}</button></div></section>`}
    <section class="panel"><h2>${t('Source documents')}</h2>${documents||`<p>${t('No papers have been processed yet.')}</p>`}</section>`, 'dataset');
  if (data.documents.some(d=>['queued','processing'].includes(d.status))) datasetPoll = setTimeout(()=>{if(state.route==='dataset') routePage();},2500);
}

function datasetReviewModal(qid) {
  const q = (window.datasetQueue||[]).find(q=>q.question_id===qid);
  if (!q) return;
  const text = (name,label,value,required=false)=>`<label class="form-field"><span>${t(label)}</span><textarea class="input" name="${name}" rows="3" ${required?'required':''}>${esc(value||'')}</textarea></label>`;
  const select = (name,label,options,value)=>`<label class="form-field"><span>${t(label)}</span><select class="input select" name="${name}" required>${datasetOptions(options,value||'')}</select></label>`;
  const keys = q.answer_evidence?.matches || q.key_candidates || [];
  modal(`<div class="modal-head"><h2 id="modal-title">${t('Review question')}</h2>${closeButton()}</div><p><a target="_blank" rel="noopener" href="/api/dataset/documents/${q.document_id}/file#page=${q.pages[0]}">${t('Open original question')}</a>${keys.map(k=>` · <a target="_blank" rel="noopener" href="/api/dataset/documents/${encodeURIComponent(k.document_id)}/file#page=${k.page}">${t('View answer key')}</a>`).join('')}</p><p class="muted">${esc(q.issues.join(', '))}</p>
    <form id="dataset-review-form" data-question="${q.question_id}">
    ${text('question','Question',q.question,true)}${'ABCD'.split('').map(k=>text('option_'+k,'Option '+k,q.options[k],true)).join('')}
    ${select('correct_answer','Correct answer',[['','Select verified answer'],...Array.from('ABCD',k=>[k,k])],q.correct_answer)}
    ${text('explanation','Explanation',q.explanation)}
    ${text('answer_reference','Answer source and page',q.answer_reference)}
    ${select('subject','Subject',[['','Choose subject'],...Object.entries(labelKeys)],q.subject)}
    ${select('component','Component',[['','Choose component'],...['development','inclusion','learning','content','pedagogy','comprehension'].map(k=>[k,k])],q.component)}
    <label class="form-field"><span>${t('Topic')}</span><input class="input" name="topic" required minlength="2" value="${esc(q.topic||'')}"></label>
    <label class="form-field"><span>${t('Subtopic')}</span><input class="input" name="subtopic" maxlength="200" value="${esc(q.subtopic||'')}"></label>
    ${select('difficulty','Difficulty',[['','Choose difficulty'],...difficultyOptions.slice(1)],q.difficulty)}
    ${text('passage','Original passage',q.passage)}
    <details class="passage"><summary>${t('Hindi question text (optional)')}</summary>
    ${text('hi_stem','Hindi question',q.hindi?.stem)}
    ${Array.from('ABCD',(key,index)=>text('hi_option_'+key,'Option '+key,q.hindi?.options?.[index])).join('')}
    ${text('hi_explanation','Explanation',q.hindi?.explanation)}
    ${text('hi_passage','Reading passage',q.hindi?.passage)}</details>
    <label class="form-field"><span>${t('Passage identifier')}</span><input class="input" name="passage_id" value="${esc(q.passage_id||'')}"></label>
    ${select('passage_type','Passage type',[['','None'],['prose','prose'],['poem','poem']],q.passage_type)}
    <label class="fresh-set-control"><input type="checkbox" name="source_verified" required> ${t('I checked question text and options against the original.')}</label>
    <label class="fresh-set-control"><input type="checkbox" name="answer_verified" required> ${t('I checked the correct answer against a reliable source.')}</label>
    <div id="review-error" role="alert"></div><div class="modal-actions"><button type="button" class="btn ghost" data-action="close-modal">${t('Cancel')}</button><button class="btn" type="submit">${t('Approve question')}</button></div></form>`);
  // Empty passage type is valid for non-comprehension items.
  $('#dataset-review-form [name="passage_type"]').required=false;
}

async function datasetTranscriptionModal(did,page=1) {
  try {
    const data=await api(`/api/dataset/documents/${encodeURIComponent(did)}/pages/${page}`);
    modal(`<div class="modal-head"><h2 id="modal-title">${t('Review extracted page text')}</h2>${closeButton()}</div><p>${t('Correct OCR text and reading order against the original. Questions remain pending until separately approved.')}</p><p><a href="/api/dataset/documents/${encodeURIComponent(did)}/file#page=${page}" target="_blank" rel="noopener">${t('Original source')}</a></p>
      <form id="dataset-page-select" data-document="${esc(did)}"><label class="form-field"><span>${t('PDF page {page}',{page})}</span><input class="input" type="number" name="page" min="1" max="300" value="${page}" required></label><button class="btn secondary" type="submit">${t('Open page')}</button></form>
      <form id="dataset-transcription" data-document="${esc(did)}" data-page="${page}"><label class="form-field"><span>${t('Extracted text')}</span><textarea class="input" name="text" rows="16" maxlength="120000" required>${esc(data.text)}</textarea></label><div id="transcription-error" role="alert"></div><div class="modal-actions"><button class="btn" type="submit">${t('Save transcription and reparse')}</button></div></form>`);
  } catch(error){toast(error.message);}
}

document.addEventListener('click',e=>{
  const review=e.target.closest('[data-review-question]'); if(review) datasetReviewModal(review.dataset.reviewQuestion);
  const page=e.target.closest('[data-review-offset]'); if(page){datasetReviewOffset=Number(page.dataset.reviewOffset);routePage();}
  if(e.target.closest('[data-dataset-refresh]')) routePage();
  const transcribe=e.target.closest('[data-transcribe-document]');if(transcribe)datasetTranscriptionModal(transcribe.dataset.transcribeDocument);
});

document.addEventListener('submit',async e=>{
  const form=e.target;
  if(!['dataset-upload','dataset-search','dataset-review-form','dataset-page-select','dataset-transcription'].includes(form.id)) return;
  e.preventDefault(); const button=form.querySelector('button[type="submit"]');button.disabled=true;
  try {
    const fields=new FormData(form);
    if(form.id==='dataset-page-select'){
      await datasetTranscriptionModal(form.dataset.document,Number(fields.get('page')));
    } else if(form.id==='dataset-transcription'){
      await api(`/api/dataset/documents/${encodeURIComponent(form.dataset.document)}/pages/${form.dataset.page}`,{text:fields.get('text')});
      closeModal();await routePage();
    } else if(form.id==='dataset-upload'){
      const file=fields.get('file'); if(!file?.size||file.size>25*1024*1024) throw new Error(t('Maximum upload size is 25 MB.'));
      const meta=Object.fromEntries([...fields.entries()].filter(([k])=>k!=='file'));meta.year=Number(meta.year);
      const params=new URLSearchParams({metadata:JSON.stringify(meta),filename:file.name});
      const response=await fetch('/api/dataset/upload?'+params,{method:'POST',credentials:'same-origin',headers:{'X-CTET-Client':'abhyas','Content-Type':'application/octet-stream'},body:file});
      const data=await response.json();if(!response.ok)throw new Error(data.detail||t('Upload failed.'));
      await routePage();
    } else if(form.id==='dataset-search'){
      Object.assign(datasetFilters,Object.fromEntries(fields));
      const data=await api('/api/dataset/search',Object.fromEntries(Object.entries(datasetFilters).map(([k,v])=>[k,v||null]).filter(([k,v])=>v!==null)));
      $('#dataset-results').innerHTML=`${data.note?`<p class="muted">${esc(t(data.note))}</p>`:''}${data.results.map(q=>`<article class="search-hit"><h3>${esc(q.question)}</h3><p>${esc(q.topic)} · ${esc(t(q.difficulty))} · ${esc(q.source)}</p></article>`).join('')||`<p>${t('No reviewed questions match these filters.')}</p>`}`;
    } else {
      const payload=Object.fromEntries(fields);payload.options=Object.fromEntries(Array.from('ABCD',k=>[k,payload['option_'+k]]));
      'ABCD'.split('').forEach(k=>delete payload['option_'+k]);payload.approve=true;payload.source_verified=fields.has('source_verified');payload.answer_verified=fields.has('answer_verified');
      const hindi={stem:fields.get('hi_stem')||'',options:Array.from('ABCD',key=>fields.get('hi_option_'+key)||''),
        explanation:fields.get('hi_explanation')||'',passage:fields.get('hi_passage')||''};
      if([hindi.stem,...hindi.options,hindi.explanation,hindi.passage].some(value=>value.trim())) payload.hindi=hindi;
      for(const name of Object.keys(payload)) if(name.startsWith('hi_')) delete payload[name];
      const data=await api(`/api/dataset/questions/${form.dataset.question}/review`,payload);
      if(data.status!=='approved')throw new Error(t('Conflicting duplicate answers require further review.'));
      closeModal();await routePage();
    }
  } catch(error){
    const target=form.id==='dataset-review-form'?$('#review-error'):form.id==='dataset-transcription'?$('#transcription-error'):form.id==='dataset-upload'?$('#dataset-upload-status'):$('#dataset-results');
    if(target)target.textContent=error.message;else toast(error.message);
  } finally{button.disabled=false;}
});
