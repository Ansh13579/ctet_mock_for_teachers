'use strict';

const i18n = window.CTETI18n;
const t = (key, params) => i18n.t(key, params);
const localLabels = values => new Proxy(values, {
  get: (target, key) => typeof target[key] === 'string' ? t(target[key]) : target[key],
});
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = (value = '') => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const labelKeys = {hindi:'हिन्दी', cdp:'Child Development & Pedagogy', sst:'Social Studies', english:'English', math:'Mathematics', evs:'Environmental Studies', science:'Science'};
const labels = localLabels(labelKeys);
const shortLabels = localLabels({...labelKeys, cdp:'CDP', evs:'EVS', sst:'Social Studies'});
const components = localLabels({development:'Child development', inclusion:'Inclusive education', learning:'Learning & pedagogy', comprehension:'Comprehension', pedagogy:'Pedagogy', content:'Subject knowledge'});
const paths = {
  home:'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z',
  book:'M3 4c4-1 7-1 9 1 2-2 5-2 9-1v16c-4-1-7-1-9 1-2-2-5-2-9-1z M12 5v16',
  clipboard:'M9 4H5v17h14V4h-4 M9 2h6v4H9z M8 11h8 M8 15h5',
  chart:'M4 20V10h4v10 M10 20V4h4v16 M16 20v-7h4v7',
  library:'M3 4h4v17H3z M10 4h4v17h-4z M17 4l4-1 3 17-4 1z',
  settings:'M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2',
  check:'m5 12 4 4L19 6', calendar:'M4 5h16v16H4z M8 3v4 M16 3v4 M4 10h16',
  flag:'M5 21V3 M5 4c5-5 9 5 15 0v10c-6 5-10-5-15 0',
  x:'m6 6 12 12 M6 18 18 6', chevron:'m9 5 7 7-7 7', back:'m15 5-7 7 7 7',
  info:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 11v6 M12 7h.01',
  target:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0 M12 12h.01',
  globe:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M3 12h18 M12 3c-6 5-6 13 0 18 6-5 6-13 0-18',
  users:'M15 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0 M5 21v-3a7 7 0 0 1 14 0v3 M19 4a3 3 0 0 1 0 6 M21 15v6',
  trophy:'M8 3h8v7a4 4 0 0 1-8 0z M8 5H4v3a4 4 0 0 0 4 4 M16 5h4v3a4 4 0 0 1-4 4 M12 14v6 M8 21h8',
  file:'M5 3h9l5 5v13H5z M14 3v6h5 M8 13h8 M8 17h6',
  download:'M12 3v12 m-5-5 5 5 5-5 M4 17v4h16v-4', search:'M15 15l6 6 M17 9a7 7 0 1 1-14 0 7 7 0 0 1 14 0',
};
const icon = name => `<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[name] || paths.book}"/></svg>`;
const dateText = epoch => new Intl.DateTimeFormat(i18n.getLanguage() === 'hi' ? 'hi-IN':'en-IN', {dateStyle:'medium', timeZone:'Asia/Kolkata'}).format(new Date(epoch ? epoch * 1000 : Date.now()));
const storage = {
  get(key, fallback = null) { try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch {} },
  remove(key) { try { localStorage.removeItem(key); } catch {} },
};
const state = {session:null, generation:null, authMode:'login', authEmail:'', dashboard:null, route:'dashboard', attempt:null, index:0, filter:'all', timer:null, libraryTimer:null, saveChain:Promise.resolve(), saveVersion:0, saveStatus:'Saved', submitting:false, loadingEpoch:0, jobTimer:null, pyq:null, pyqFilters:{exam:'all',year:'all',kind:'all',paper:'all',language:'all'}, pyqPage:1};

function languageControl() {
  return `<label class="language-control"><span>${t('Language')}</span><select data-language-select aria-label="${t('Interface language')}"><option value="en" lang="en" ${i18n.getLanguage() === 'en' ? 'selected':''}>English</option><option value="hi" lang="hi" ${i18n.getLanguage() === 'hi' ? 'selected':''}>हिन्दी</option></select></label>`;
}

function updateDocumentLanguage() {
  document.documentElement.lang = i18n.getLanguage();
  document.title = t('Abhyas · CTET practice');
  $('.skip-link').textContent = t('Skip to main content');
  const loading = $('.initial-loading p');
  if (loading) loading.textContent = t('Opening your practice space…');
}

function changeInterfaceLanguage(value) {
  i18n.setLanguage(value);
  updateDocumentLanguage();
  // Repaint the current attempt with the selected display text. The server's
  // answers, question order and deadline stay tied to the original attempt.
  if (state.attempt && state.route.startsWith('test/') && !state.attempt.submitted) renderExam();
  else if (state.attempt?.submitted && state.route.startsWith('result/')) renderResult();
  else if (state.session?.auth_required && !state.session.authenticated) renderAuth();
  else routePage();
}

function questionDisplay(question) {
  const inHindi = i18n.getLanguage() === 'hi';
  const englishComprehension = question.subject === 'english' && question.component === 'comprehension';
  const translation = inHindi && !englishComprehension ? question.hindi : null;
  const originalHindi = /[\u0900-\u097f]/u.test(question.stem);
  return {
    stem: translation?.stem ?? question.stem,
    options: translation?.options ?? question.options,
    passage: translation?.passage ?? question.passage,
    explanation: translation?.explanation || question.explanation,
    language: translation || originalHindi ? 'hi' : 'en',
    note: inHindi && !translation && !originalHindi
      ? englishComprehension ? 'English comprehension is shown in English.' : 'Hindi text is unavailable for this question.'
      : '',
  };
}

function attemptTitle(attempt) {
  const name = practiceTitle(attempt);
  if (!attempt.catalogue) return name;
  const exam = attempt.mode === 'subject' && attempt.catalogue.scope.startsWith('UPTET/') ? 'UPTET · ' : '';
  return `${exam}${name} · ${t('Mock Test {number}',{number:attempt.catalogue.number})}`;
}

function practiceTitle(attempt) {
  const papers = {paper1:'Paper I · Full mock', paper2_sst:'Paper II · Social Studies', paper2_science:'Paper II · Mathematics & Science'};
  if (papers[attempt.mode]) {
    const exam = attempt.title?.startsWith('UPTET ') ? 'UPTET' : 'CTET';
    return t(`${exam} ${papers[attempt.mode]}`);
  }
  // Titles are stored in English; localise known test names, not source text.
  const title = attempt.title || '';
  for (const [subject, name] of Object.entries(labelKeys)) {
    if (title.startsWith(name + ' · ')) {
      return t('{subject} · {count} questions', {subject:labels[subject], count:title.match(/· (\d+) questions$/)?.[1] || attempt.questions?.length || ''});
    }
  }
  return title;
}

async function api(path, body) {
  let response;
  try {
    response = await fetch(path, {method:body === undefined ? 'GET':'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CTET-Client':'abhyas'}, body:body === undefined ? undefined : JSON.stringify(body)});
  } catch { throw new Error(t('Cannot reach the application. Check your connection and try again.')); }
  let data;
  try { data = await response.json(); } catch { throw new Error(t('The server returned an unreadable response. Please retry.')); }
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map(x => x.msg).join('; ') : data.detail;
    const error = new Error(t(detail || 'Request failed ({status}).', {status:response.status}));
    error.status = response.status;
    throw error;
  }
  return data;
}

let toastTimer;
function toast(message) {
  const box = $('#toast'); box.textContent = t(message); box.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => box.classList.remove('show'), 5500);
}
function go(route) {
  if (location.hash === '#' + route) routePage();
  else location.hash = route;
}
function modal(html) {
  const dialog = $('#modal'); $('#modal-body').innerHTML = `<div class="modal-inner">${html}</div>`;
  if (!dialog.open) dialog.showModal();
}
function closeModal() { $('#modal').close(); }
const closeButton = () => `<button class="icon-button" data-action="close-modal" aria-label="${t('Close dialog')}">${icon('x')}</button>`;

function engineLabel(engine) {
  return t(engine === 'extracted' ? 'Reviewed source questions' : engine === 'rag' ? 'PDF-grounded AI' : engine === 'saved' ? 'Saved PDF-grounded questions' : 'Original starter bank');
}

function shell(content, active = 'dashboard') {
  const menus = [['dashboard','home','Overview'],['subjects','book','Subject practice'],['mocks','clipboard','Full mock tests'],['history','chart','My progress'],['library','library','Study library'],['pyq','file','Previous papers'],['dataset','library','Question dataset']];
  const lib = state.dashboard?.library;
  const signedIn = state.session?.auth_required && state.session?.authenticated;
  const userName = state.session?.user?.email || t('Your practice space');
  const current = {dashboard:'Overview',subjects:'Subject practice',mocks:'Full mock tests',history:'My progress',library:'Study library',pyq:'Previous papers',dataset:'Question dataset',settings:'Model & setup',result:'Test review'}[active] || 'Overview';
  $('#app').innerHTML = `<div class="shell"><aside class="sidebar" aria-label="${t('Main navigation')}">
    <a class="brand" href="#dashboard"><span class="brand-symbol" aria-hidden="true"></span><span class="brand-name">abhyas<small>${t('CTET PRACTICE')}</small></span></a>
    <div class="nav-label">${t('Your workspace')}</div><nav class="nav">${menus.map(([id, image, name]) => `<button data-route="${id}" class="${active === id ? 'active':''}" ${active === id ? 'aria-current="page"':''} title="${t(name)}">${icon(image)}<span>${t(name)}</span></button>`).join('')}</nav>
    <div class="sidebar-bottom"><div class="library-mini">${icon('library')}<strong>${t('Your study material, connected.')}</strong><p>${t('{count} readable sources in your library', {count:lib?.indexed_sources || 0})}</p></div><nav class="nav"><button data-route="settings" class="${active === 'settings' ? 'active':''}">${icon('settings')}<span>${t('Model & setup')}</span></button></nav><div class="profile"><div class="avatar">CT</div><div><strong title="${esc(userName)}">${esc(userName)}</strong><small>${t(signedIn ? 'Your personal learning record':'Saved on this computer')}</small></div></div></div>
    </aside><div class="workspace"><header class="topbar"><div class="topbar-title">${t('Your preparation')} <span aria-hidden="true">/</span> <b>${t(current)}</b></div><div class="topbar-tools">${languageControl()}${signedIn ? `<button class="text-button" data-action="logout">${t('Sign out')}</button>`:`<div class="date">${icon('calendar')}${dateText()}</div>`}</div></header><main class="content" id="main" tabindex="-1">${content}<p class="footer-note">${t('Built for focused preparation. Independent practice application; not affiliated with CBSE.')}</p></main></div></div>`;
}

function generationNotice() {
  const g = state.generation;
  if (!g) return '';
  const limits = g.limits || {}, usage = g.usage || {};
  return `<section class="panel generation-panel"><h3>${t('Generation allowance')}</h3><p>${t('Saved questions can be reused without another model request.')}</p><div class="generation-metrics"><span>${t('Today: {used} / {limit} new tests', {used:usage.daily_jobs ?? 0,limit:limits.daily_jobs ?? '—'})}</span><span>${t('Your allowance: {used} / {limit}', {used:usage.user_daily_jobs ?? 0,limit:limits.user_daily_jobs ?? '—'})}</span><span>${t('Monthly generation budget: ${amount}', {amount:limits.monthly_usd ?? '—'})}</span></div><p class="form-hint">${t('The budget tracks model usage conservatively. AWS hosting, storage and other services also use your credits.')}</p></section>`;
}

function safeSourceUrl(value) {
  try { const url = new URL(value); return url.protocol === 'https:' ? url.href : ''; }
  catch { return ''; }
}

function pyqYear(record) {
  return String(record.exam_date || '').slice(0, 4) || String(record.cycle || '').match(/20\d{2}/)?.[0] || '';
}

async function pyqPage(epoch) {
  if (!state.pyq) state.pyq = await api('/api/pyq');
  if (state.loadingEpoch !== epoch) return;
  renderPyqPage();
}

function renderPyqPage() {
  const catalogue = state.pyq || {records:[],coverage:[]};
  const records = (catalogue.records || []).filter(r => ['CTET','UPTET'].includes(r.exam));
  const byId = new Map(records.map(r => [r.id,r]));
  const f = state.pyqFilters;
  const visible = records.filter(r => (f.exam === 'all' || r.exam === f.exam)
    && (f.year === 'all' || pyqYear(r) === f.year)
    && (f.kind === 'all' || r.kind === f.kind)
    && (f.paper === 'all' || r.paper === f.paper || r.paper === 'both')
    && (f.language === 'all' || (r.language || '__unknown') === f.language))
    .sort((a,b) => String(b.exam_date || b.cycle).localeCompare(String(a.exam_date || a.cycle))
      || String(a.title || a.id).localeCompare(String(b.title || b.id)));
  const perPage = 25, pages = Math.max(1,Math.ceil(visible.length/perPage));
  state.pyqPage = Math.max(1,Math.min(state.pyqPage,pages));
  const slice = visible.slice((state.pyqPage-1)*perPage,state.pyqPage*perPage);
  const option = (value, label, current) => `<option value="${esc(value)}" ${value === current ? 'selected':''}>${esc(label)}</option>`;
  const select = (name,label,options) => `<label class="form-field"><span>${t(label)}</span><select class="input select" data-pyq-filter="${name}" aria-label="${t(label)}">${options.map(([value,text]) => option(value,text,f[name])).join('')}</select></label>`;
  const languages = [...new Set(records.map(r => r.language || '__unknown'))].sort((a,b) => a.localeCompare(b));
  const filters = select('exam','Exam',[['all',t('All exams')],['CTET','CTET'],['UPTET','UPTET']])
    + select('year','Exam year',[['all',t('All years')],...Array.from({length:11},(_,i) => [String(2026-i),String(2026-i)])])
    + select('kind','Document type',[['all',t('All documents')],['question_paper',t('Question papers')],['answer_key',t('Answer keys')],['archive',t('Original bundles')]])
    + select('paper','Paper',[['all',t('Both papers')],['I',t('Paper I')],['II',t('Paper II')]])
    + select('language','Document language',[['all',t('All languages')],...languages.map(language => [language,language === '__unknown' ? t('Not specified'):language])]);
  const provenance = record => record.verification === 'official_mirror' ? t('Mirror of official document')
    : record.official || record.verification === 'official' ? t('Official publisher'):t('Unverified mirror');
  const download = (record,label='View PDF') => `<a class="btn secondary" href="/api/pyq/${encodeURIComponent(record.id)}/download" target="_blank" rel="noopener noreferrer">${icon('download')}${t(label)}</a>`;
  const cards = slice.map(record => {
    const sourceUrl = safeSourceUrl(record.source_page || record.url);
    const keys = (record.matching_keys || []).map(id => byId.get(id)).filter(key => key?.kind === 'answer_key' && key.exam === record.exam);
    const kind = record.kind === 'answer_key' ? 'Answer key' : record.kind === 'archive' ? 'Original bundle':'Question paper';
    const metadata = [record.exam_date, record.paper && record.paper !== 'unknown' ? t('Paper {paper}',{paper:record.paper}):'',record.set ? t('Set {set}',{set:record.set}):'',record.language || t('Language not specified'),record.subject_option].filter(Boolean);
    return `<article class="panel pyq-card" data-pyq-record="${esc(record.id)}"><div class="pyq-card-heading"><div><span class="pyq-exam">${esc(record.exam)} · ${esc(record.cycle || '')}</span><h2>${esc(record.title || `${record.exam} · ${record.cycle || ''}`)}</h2></div><span class="source-state ${record.official ? '':'warning'}">${provenance(record)}</span></div><p class="pyq-metadata">${esc(t(kind))} · ${metadata.map(esc).join(' · ')}</p>${record.notes ? `<p class="pyq-note">${esc(record.notes)}</p>`:''}<div class="pyq-card-actions">${record.downloadable ? download(record):`<span class="muted">${t('Local PDF unavailable')}</span>`}${sourceUrl ? `<a class="text-button" href="${esc(sourceUrl)}" target="_blank" rel="noopener noreferrer">${t('Original source')}</a>`:''}</div>${record.kind === 'question_paper' ? `<div class="pyq-keys"><strong>${t('Answer-key references')}</strong>${keys.length ? `<p>${t(record.key_match_status === 'verified' ? 'Document match recorded. Confirm the exact booklet and question numbering before scoring.':'Candidate match only. Confirm the date, paper, set, language and subject option before scoring.')}</p><div class="pyq-key-links">${keys.map(key => key.downloadable ? download(key,'View answer key'):`<span class="muted">${t('Referenced key is not saved locally')}</span>`).join('')}</div>`:`<p>${t('No matching answer key recorded yet.')}</p>`}</div>`:''}</article>`;
  }).join('');
  const saved = records.filter(r => r.downloadable);
  const unique = new Set(saved.map(r => r.sha256 || r.id)).size;
  const coverage = (catalogue.coverage || []).filter(row => (!row.exam || ['CTET','UPTET'].includes(row.exam)) && (f.exam === 'all' || row.exam === f.exam) && (f.year === 'all' || String(row.year || '').includes(f.year) || String(row.cycle || '').includes(f.year)));
  shell(`<div class="welcome"><div><h1>${t('Learn from previous papers.')}</h1><p>${t('CTET and regular UPTET question papers and answer keys, 2016–2026.')}</p></div></div><div class="pyq-summary"><span><strong>${unique}</strong> ${t('unique saved PDFs')}</span><span><strong>${saved.filter(r => r.kind === 'question_paper').length}</strong> ${t('question paper entries')}</span><span><strong>${saved.filter(r => r.kind === 'answer_key').length}</strong> ${t('answer key entries')}</span></div><div class="notice">${icon('info')}<p>${t('These documents are references, not automatically scored tests. Different sets and languages can share or reorder questions. Check the exact answer key before scoring.')}</p></div><section class="panel pyq-filters" aria-label="${t('Filter previous papers')}">${filters}<button class="text-button" data-action="pyq-reset">${t('Reset filters')}</button></section><div class="pyq-list-head"><p id="pyq-result-count" role="status">${t('{count} catalogue entries match your filters',{count:visible.length})}</p><span>${t('Page {page} of {total}',{page:state.pyqPage,total:pages})}</span></div><div class="pyq-list">${cards || `<section class="panel empty"><h2>${t('No documents match these filters.')}</h2><p>${t('Choose another year or exam, or reset the filters.')}</p></section>`}</div><nav class="pyq-pagination" aria-label="${t('Previous papers pages')}"><button class="btn secondary" data-pyq-page="${state.pyqPage-1}" ${state.pyqPage === 1 ? 'disabled':''}>${t('Previous page')}</button><span>${t('Page {page} of {total}',{page:state.pyqPage,total:pages})}</span><button class="btn secondary" data-pyq-page="${state.pyqPage+1}" ${state.pyqPage === pages ? 'disabled':''}>${t('Next page')}</button></nav><details class="panel pyq-coverage"><summary>${t('Collection coverage and gaps')}</summary><p class="muted">${t('Missing entries are not proof that an exam was not held. Read the collection notes for each cycle.')}</p>${coverage.length ? `<ul>${coverage.map(row => `<li><strong>${esc([row.exam,row.year,row.cycle].filter(Boolean).join(' · '))}</strong>${row.status ? `<span>${esc(row.status)}</span>`:''}<p>${esc(row.notes || '')}</p></li>`).join('')}</ul>`:`<p>${t('No coverage notes match these filters.')}</p>`}</details>`, 'pyq');
}

function renderAuth(message = '') {
  clearInterval(state.timer); clearInterval(state.libraryTimer); clearTimeout(state.jobTimer);
  if ($('#modal').open) closeModal();
  const mode = state.authMode, confirm = mode === 'confirm', signup = mode === 'signup', forgot = mode === 'forgot', reset = mode === 'reset';
  const title = confirm ? 'Confirm your email' : signup ? 'Create your account' : forgot ? 'Reset your password' : reset ? 'Choose a new password' : 'Sign in to your practice space';
  const description = confirm || reset ? 'Enter the verification code sent to your email.' : forgot ? 'We will send a password reset code if this account can be recovered.' : 'Keep your attempts, marks and progress together in your own account.';
  const codeField = confirm || reset ? `<label class="form-field"><span>${t('Verification code')}</span><input class="input" name="code" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]{6}" required minlength="6" maxlength="6"></label>` : '';
  const passwordField = !confirm && !forgot ? `<label class="form-field"><span>${t(reset ? 'New password':'Password')}</span><input class="input" name="password" type="password" autocomplete="${signup || reset ? 'new-password':'current-password'}" required minlength="${signup || reset ? 12:1}" maxlength="128"></label>${signup || reset ? `<p class="form-hint">${t('Use at least 12 characters, with uppercase and lowercase letters, a number and a symbol.')}</p>`:''}` : '';
  const action = confirm ? 'Confirm email' : signup ? 'Create account' : forgot ? 'Send reset code' : reset ? 'Save new password' : 'Sign in';
  $('#app').innerHTML = `<div class="auth-page"><header class="auth-header"><a class="brand" href="#dashboard"><span class="brand-symbol" aria-hidden="true"></span><span class="brand-name">abhyas<small>${t('CTET PRACTICE')}</small></span></a>${languageControl()}</header><main class="auth-card panel" id="main"><div class="eyebrow">${t('Your next chapter starts here')}</div><h1>${t(title)}</h1><p class="muted">${t(description)}</p><form id="auth-form" data-mode="${mode}"><label class="form-field"><span>${t('Email address')}</span><input class="input" name="email" type="email" autocomplete="email" required maxlength="254" value="${esc(state.authEmail)}"></label>${codeField}${passwordField}<div id="auth-error" role="alert">${message ? `<div class="error-message">${esc(t(message))}</div>`:''}</div><button class="btn wide" type="submit">${t(action)}</button></form><div class="auth-links">${confirm ? `<button class="text-button" data-action="resend-code">${t('Send a new verification code')}</button><button class="text-button" data-auth-mode="login">${t('Back to sign in')}</button>` : forgot || reset ? `<button class="text-button" data-auth-mode="login">${t('Back to sign in')}</button>` : `<button class="text-button" data-auth-mode="${signup ? 'login':'signup'}">${t(signup ? 'Already registered? Sign in':'New here? Create an account')}</button><button class="text-button" data-auth-mode="confirm">${t('I have a verification code')}</button>${!signup ? `<button class="text-button" data-auth-mode="forgot">${t('Forgot password?')}</button>`:''}`}</div><p class="form-hint">${t('Your password is sent securely to Amazon Cognito. It is never stored in this browser.')}</p></main></div>`;
}

async function submitAuth(form) {
  const button = $('button[type="submit"]', form), mode = form.dataset.mode;
  const payload = {email:form.elements.email.value.trim()};
  state.authEmail = payload.email;
  if (mode === 'confirm' || mode === 'reset') payload.code = form.elements.code.value.trim();
  if (form.elements.password) payload.password = form.elements.password.value;
  button.disabled = true;
  try {
    const result = await api('/api/auth/' + mode, payload);
    if (mode === 'signup') { state.authMode = result.confirmation_required === false ? 'login':'confirm'; renderAuth(); toast(result.message || 'Account created. Check your email for a verification code.'); }
    else if (mode === 'confirm') { state.authMode = 'login'; renderAuth(); toast(result.message || 'Email confirmed. You can now sign in.'); }
    else if (mode === 'forgot') { state.authMode = 'reset'; renderAuth(); toast(result.message || 'If this account can be recovered, a reset code has been sent.'); }
    else if (mode === 'reset') { state.authMode = 'login'; renderAuth(); toast(result.message || 'Password updated. Sign in with your new password.'); }
    else { state.session = await api('/api/session'); state.authMode = 'login'; state.dashboard = null; state.generation = null; await routePage(); }
  } catch (error) {
    $('#auth-error').innerHTML = `<div class="error-message">${esc(t(error.message))}</div>`;
    if (form.elements.password) form.elements.password.value = '';
    button.disabled = false;
  }
}

async function resendCode(button) {
  const input = $('#auth-form [name=email]');
  if (!input.reportValidity()) return;
  button.disabled = true;
  state.authEmail = input.value.trim();
  try { const result = await api('/api/auth/resend', {email:state.authEmail}); toast(result.message || 'A new verification code has been requested. Check your email.'); }
  catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}

async function signOut() {
  try {
    await state.saveChain.catch(() => {});
    await api('/api/auth/logout', {});
    clearInterval(state.timer); clearInterval(state.libraryTimer); clearTimeout(state.jobTimer);
    try { Object.keys(localStorage).filter(key => key.startsWith('ctet-draft-') || key === 'ctet-generation').forEach(key => localStorage.removeItem(key)); } catch {}
    state.attempt = null; state.dashboard = null; state.generation = null; state.saveChain = Promise.resolve();
    state.session = {auth_required:true,authenticated:false,user:null}; state.authMode = 'login';
    renderAuth();
  } catch (error) { toast(error.message); }
}

function statCards(stats) {
  return `<div class="stats">${[
    ['Tests completed', stats.completed, '', 'clipboard', 'Every attempt is a step forward'],
    ['Overall accuracy', stats.accuracy, '%', 'target', 'Across answered questions'],
    ['Best performance', stats.best, '%', 'trophy', 'Your highest test score'],
    ['Time invested', stats.minutes, 'min', 'clock', 'One focused session at a time'],
  ].map(([name,value,unit,image,note]) => `<div class="stat"><div class="stat-label">${t(name)}</div>${icon(image)}<strong>${value}<small>${t(unit)}</small></strong><div class="stat-note">${t(note)}</div></div>`).join('')}</div>`;
}

function subjectCards() {
  return `<div class="subject-grid">${[
    ['hindi','purple','hindi-glyph','हिन्दी','Comprehension, language development and teaching.','Language I'],
    ['cdp','orange','users','Child Development','How children learn, grow and participate.','Paper I & II'],
    ['sst','blue','globe','Social Studies','History, geography, civics and their pedagogy.','Paper II'],
  ].map(([id, color, image, name, description, type]) => `<article class="subject-card"><div class="subject-card-top"><div class="subject-icon ${color}${image === 'hindi-glyph' ? ' hindi-glyph':''}" aria-hidden="true">${image === 'hindi-glyph' ? '' : icon(image)}</div><span class="subject-type">${t(type)}</span></div><h3>${t(name)}</h3><p>${t(description)}</p><div class="card-meta"><span>${icon('clipboard')}${t('30 questions')}</span><span>${icon('clock')}${t('25 minutes')}</span></div><div class="card-actions"><button class="btn" data-mock-catalogue="subject" data-subject="${id}">${t('Choose a mock test')}</button><button class="text-button" data-setup="subject" data-subject="${id}">${t('Custom practice')}</button></div></article>`).join('')}</div>`;
}

function mockCards(all = false, exam = 'CTET') {
  const mocks = [
    ['paper1','PRIMARY STAGE','CTET Paper I','Build confidence across all five primary-stage sections.','CDP · Hindi · English · Mathematics · EVS'],
    ['paper2_sst','ELEMENTARY STAGE','CTET Paper II · SST','A complete paper for the Social Studies teaching route.','CDP · Hindi · English · Social Studies'],
    ['paper2_science','ELEMENTARY STAGE','CTET Paper II · Maths & Science','Practise the Mathematics and Science teaching route.','CDP · Hindi · English · Mathematics · Science'],
  ];
  return `<div class="mock-grid">${mocks.slice(0, all ? 3:2).map(([mode,badge,name,description,subjects]) => `<article class="mock-card"><div class="mock-card-top"><span class="mock-badge">${t(badge)}</span>${icon('clipboard')}</div><h3>${t(name.replace('CTET', exam))}</h3><p>${t(description)}</p>${all ? `<small class="muted">${t(subjects)}</small>`:''}<div class="card-meta"><span>${icon('file')}${t('150 questions')}</span><span>${icon('clock')}${t('2 hours 30 minutes')}</span></div><div class="card-actions"><button class="btn" data-mock-catalogue="${mode}" data-exam="${exam}">${t('Choose a mock test')}</button>${exam === 'CTET' ? `<button class="text-button" data-setup="${mode}">${t('Custom practice')}</button>` : ''}</div></article>`).join('')}</div>`;
}

function historyRows(attempts, limit = 100) {
  if (!attempts.length) return `<div class="empty">${icon('chart')}<h3>${t("Your first attempt starts the story.")}</h3><p>${t("Complete a subject test or a full mock to see your scores, accuracy and section breakdown here.")}</p></div>`;
  return attempts.slice(0,limit).map(a => `<div class="history-row"><div><strong>${esc(attemptTitle(a))}</strong><small>${dateText(a.started)} · ${engineLabel(a.engine)}${a.adaptive ? ' / '+esc(t(a.adaptive.difficulty)):''} · ${t(a.submitted ? 'Completed':'In progress')}</small></div><div class="history-right">${a.result ? `<span class="history-score">${a.result.score}<small> / ${a.result.total}</small></span>`:''}<button class="btn ghost" data-route="${a.submitted ? 'result':'test'}/${a.id}">${t(a.submitted ? 'Review':'Resume')}</button></div></div>`).join('');
}

function dashboard() {
  const data = state.dashboard;
  const active = data.attempts.find(a => !a.submitted);
  shell(`<div class="welcome"><div><h1>${t("Make room for progress.")}</h1><p>${t("A little practice today. More confidence on exam day.")}</p></div><span class="pill">${icon('check')}${t('Aligned to your CTET syllabus')}</span></div>
    ${active ? `<div class="resume-card"><div><strong>${t("You have a test in progress")}</strong><small>${esc(attemptTitle(active))} · ${t('The timer continues while you are away.')}</small></div><button class="btn" data-route="test/${active.id}">${t("Resume test")}</button></div>`:''}
    <section class="hero"><div><div class="eyebrow">${t("Your next chapter starts here")}</div><h2>${t("Practice with purpose.")}<br>${t("Teach with confidence.")}</h2><p>${t("Focus on a subject, work through a full paper, and turn every answer into a learning opportunity.")}</p><button class="btn" data-route="mocks">${t("Find your next mock")}</button></div><div class="hero-art" aria-hidden="true"><svg viewBox="0 0 200 160"><path d="M30 43q36-14 70 4 34-18 70-4v78q-36-14-70 4-34-18-70-4z M100 47v78 M44 61q22-7 42 3 M44 77q22-7 42 3 M44 93q22-7 42 3 M114 64q22-10 42-4 M114 80q22-10 42-4 M114 96q22-10 42-4 M69 25l6-12 M130 25l-6-12 M20 65l-12-4 M180 65l12-4"/></svg></div></section>
    ${statCards(data.stats)}${generationNotice()}<div class="section-head"><div><h2>${t("One subject. A sharper understanding.")}</h2><p>${t("Choose where you want to make progress.")}</p></div><button class="text-button" data-route="subjects">${t("All subject tests")}</button></div>${subjectCards()}
    <div class="section-head"><div><h2>${t("Ready for the full picture?")}</h2><p>${t("Build exam stamina with a complete CTET mock.")}</p></div><button class="text-button" data-route="mocks">${t("Explore all mocks")}</button></div>${mockCards()}
    <div class="section-head"><div><h2>${t("Your recent practice")}</h2><p>${t("Pick up where you left off, or revisit what you learned.")}</p></div><button class="text-button" data-route="history">${t("View progress")}</button></div><section class="panel">${historyRows(data.attempts, 3)}</section>`, 'dashboard');
}

function subjectsPage() {
  shell(`<div class="welcome"><div><h1>${t("Small sessions. Strong foundations.")}</h1><p>${t("Focused practice in Hindi, Child Development and Social Studies.")}</p></div></div>${subjectCards()}<section class="panel"><h3>${t('Custom practice')}</h3><p class="muted">${t('Use custom practice for 10, 20 or 30 questions and optional AI generation.')}</p><button class="btn secondary" data-route="settings">${t("Check model setup")}</button></section>`, 'subjects');
}

function mocksPage() {
  shell(`<div class="welcome"><div><h1>${t("Meet the complete exam.")}</h1><p>${t("150 questions in 2 hours 30 minutes.")}</p></div><span class="pill">${icon('check')}${t('No negative marking')}</span></div>${mockCards(true)}<section><div class="section-head"><h2>UPTET</h2></div>${mockCards(true, 'UPTET')}</section><div class="notice">${icon('info')}<p>${t('Full mocks use Hindi as Language I and English as Language II. Paper II offers Social Studies or Mathematics and Science.')}</p></div>`, 'mocks');
}

function historyPage() {
  const data = state.dashboard;
  shell(`<div class="welcome"><div><h1>${t("See how far you’ve come.")}</h1><p>${t("Your attempts, scores and next learning opportunities.")}</p></div></div>${statCards(data.stats)}<section class="panel"><h2>${t("All attempts")}</h2>${historyRows(data.attempts)}</section>`, 'history');
}

function settingsPage() {
  const model = state.dashboard.model;
  shell(`<div class="welcome"><div><h1>${t('Your model. Your materials.')}</h1><p>${t('Create grounded questions with Amazon Bedrock and reuse saved tests.')}</p></div></div><div class="settings-grid"><section class="panel"><h3>${t('Selected model')}</h3><div class="model-name">${esc(model.model)}</div><span class="source-state ${model.configured ? '':'warning'}">${t(model.configured ? 'Bedrock configuration ready':'Configuration required')}</span><p style="margin-top:18px">${esc(t(model.message || 'Amazon Bedrock uses your server’s AWS credentials.'))}</p><p>${t('An on-demand foundation model is used only when a new question set is generated. Taking a saved test makes no model request.')}</p><a class="btn secondary" href="https://aws.amazon.com/bedrock/pricing/" target="_blank" rel="noopener noreferrer">${t('View Bedrock pricing')}</a></section><section class="panel"><h3>${t('Model configuration')}</h3><p>${t('On AWS, the app uses its IAM role. For local generation, configure an AWS profile on your computer and restart the server after changing the environment.')}</p><pre class="code-box">CTET_MODEL_PROVIDER=bedrock
CTET_BEDROCK_MODEL_ID=us.amazon.nova-lite-v1:0
AWS_DEFAULT_REGION=us-east-1
CTET_ENABLE_GENERATION=true</pre><p>${t('Model availability and charges depend on your AWS region and account. No AWS secret key is sent to this browser.')}</p><button class="btn secondary" data-action="refresh-settings">${t('Refresh connection status')}</button></section></div>${generationNotice()}<div class="notice">${icon('info')}<p>${t('Starter tests, saved generated tests and PDF search do not require a new inference request. Fresh generation sends retrieved excerpts to Amazon Bedrock for generation and automated review.')}</p></div><section class="panel"><h3>${t('How a new question is prepared')}</h3><p class="muted">${t('Relevant PDF excerpts are retrieved by subject, the model creates original questions, citations are checked against the actual text, and an automated review checks the answers. Generated questions can still contain errors; inspect explanations and evidence during review.')}</p></section>`, 'settings');
}

async function libraryPage(epoch) {
  const data = await api('/api/library');
  if (epoch !== state.loadingEpoch) return;
  shell(`<div class="welcome"><div><h1>${t("A library behind every lesson.")}</h1><p>${t("Search the readable text in your saved study resources.")}</p></div>${data.read_only ? `<span class="pill">${t('Prepared study index')}</span>`:`<button class="btn secondary" data-action="reindex">${icon('library')}${t('Rebuild index')}</button>`}</div>
    <div class="stats"><div class="stat"><div class="stat-label">${t("Readable sources")}</div><strong>${data.indexed_sources}</strong></div><div class="stat"><div class="stat-label">${t("Searchable excerpts")}</div><strong>${data.chunks.toLocaleString('en-IN')}</strong></div><div class="stat"><div class="stat-label">${t("Need text extraction")}</div><strong>${data.sources.filter(s => s.status === 'needs_ocr').length}</strong></div><div class="stat"><div class="stat-label">${t("Reference papers")}</div><strong>${data.sources.filter(s => s.status === 'reference_only').length}</strong></div></div>
    <section class="panel learning-entry"><div><h2>${t("Learning knowledge base")}</h2><p>${t("Add topic-based study material for explanations after a test.")}</p></div><button class="btn secondary" data-learning-knowledge>${t("Manage learning materials")}</button></section>
    <div id="index-state">${indexProgress(data.index_job)}</div>
    <form class="library-toolbar" id="library-search"><label class="sr-only" for="search-query">${t("Search your library")}</label><input class="input" id="search-query" name="query" type="search" placeholder="Try ‘inclusive education’ or ‘भाषा अर्जन’" required minlength="2" maxlength="400"><label class="sr-only" for="search-subject">${t("Filter subject")}</label><select class="input select" id="search-subject" name="subject"><option value="">${t("All subjects")}</option>${Object.entries(labels).map(([id,l]) => `<option value="${id}">${l}</option>`).join('')}</select><button class="btn" type="submit">${icon('search')}${t('Search')}</button></form>
    <div id="search-results" aria-live="polite"></div><div class="section-head"><div><h2>${t("Source collection")}</h2><p>${t("Unreadable pages are flagged and excluded from generated-question evidence.")}</p></div></div><div class="source-list" id="source-list">${data.sources.map(sourceRow).join('')}</div>`, 'library');
  if (data.index_job.running) state.libraryTimer = setInterval(async () => {
    try {
      const next = await api('/api/library');
      if (epoch !== state.loadingEpoch) return;
      $('#index-state').innerHTML = indexProgress(next.index_job);
      if (!next.index_job.running) { clearInterval(state.libraryTimer); libraryPage(epoch); }
    } catch {}
  }, 3000);
}

function indexProgress(job) {
  return job.running ? `<div class="index-progress"><p>${esc(t(job.message))} · ${t('{done} / {total} sources',{done:job.done,total:job.total})}</p><div class="progress-track"><span style="width:${job.total ? job.done/job.total*100:0}%"></span></div></div>`:'';
}

function sourceRow(source) {
  const states = {indexed:'Searchable', needs_ocr:'Needs OCR', reference_only:'PYQ reference', pending:'Pending', error:'Extraction issue'};
  return `<article class="source-row">${icon('file')}<div class="source-body"><strong>${esc(source.title)}</strong><p>${t('{indexed} / {pages} pages indexed · {chunks} excerpts',{indexed:source.indexed_pages,pages:source.pages,chunks:source.chunks})}${source.note ? ` · ${esc(source.note)}`:''}</p><button class="text-button" style="font-size:.78rem;margin-top:6px" data-source="${esc(source.id)}">${t("View source details")}</button></div><span class="source-state ${['needs_ocr','error'].includes(source.status) ? 'warning':source.status === 'indexed' ? '':'pending'}">${t(states[source.status] || esc(source.status))}</span></article>`;
}

async function setup(mode, subject = 'cdp') {
  if (!state.dashboard) state.dashboard = await api('/api/dashboard');
  const names = {subject:labels[subject] + ' · ' + t('Subject practice'), paper1:t('CTET Paper I'), paper2_sst:t('CTET Paper II · Social Studies'), paper2_science:t('CTET Paper II · Maths & Science')};
  const connected = state.dashboard.model.configured && state.generation?.enabled !== false;
  modal(`<div class="modal-head"><h2 id="modal-title">${names[mode]}</h2>${closeButton()}</div><p>${t(mode === 'subject' ? 'Pick a comfortable session length and begin.':'A complete 150-question mock with the CTET section balance.')}</p><form id="test-setup" data-mode="${mode}" data-subject="${subject}">${mode === 'subject' ? `<label class="form-field"><span>${t('Session length')}</span><select class="input select" name="count"><option value="10">${t('10 questions · 10 minutes')}</option><option value="20">${t('20 questions · 20 minutes')}</option><option value="30">${t('30 questions · 30 minutes')}</option></select></label>`:`<div class="test-summary"><span>${t('150 questions')}</span><span>${t('2 hours 30 minutes')}</span><span>${t('+1 correct · No penalty')}</span></div><p class="form-hint">${t('Hindi I + English II. The timer continues if you leave this page.')}</p>`}${mode === 'subject' ? `<label class="form-field" data-dataset-difficulty hidden><span>${t('Extracted-question difficulty')}</span><select class="input select" name="difficulty"><option value="">${t('All difficulties')}</option><option value="easy">${t('Easy')}</option><option value="medium">${t('Medium')}</option><option value="hard">${t('Hard')}</option></select></label>`:''}<label class="form-field"><span>${t('Question source')}</span><select class="input select" name="engine"><option value="bank">${t('Original starter bank · Ready now')}</option><option value="extracted">${t('Reviewed source questions \u00b7 Full mocks adapt difficulty')}</option><option value="saved">${t('Saved PDF-grounded questions · No new model request')}</option><option value="rag" ${connected ? '':'disabled'}>${t(connected ? 'PDF-grounded AI · Reuse saved or generate within allowance':'PDF-grounded AI · Set up Bedrock to generate')}</option></select></label>${mode !== 'subject' ? `<p class="form-hint">${t('Reviewed full mocks choose easy, medium or hard from your full-mock performance. Starter and AI tests are uncalibrated and do not train this policy.')}</p>`:''}<label class="fresh-set-control" hidden><input type="checkbox" name="force_new"> <span>${t('Request a fresh question set (uses AWS credits)')}</span></label><p class="form-hint">${t('Saved tests reuse an existing question set. AI checks for a matching saved set first; creating a new set uses the generation allowance and AWS credits.')}</p>${state.generation ? `<p class="form-hint">${t('Your allowance: {used} / {limit}',{used:state.generation.usage?.user_daily_jobs ?? 0,limit:state.generation.limits?.user_daily_jobs ?? '—'})}</p>`:''}<div id="setup-error" role="alert"></div><div class="modal-actions"><button class="btn ghost" type="button" data-action="close-modal">${t('Cancel')}</button><button class="btn" type="submit">${t('Start test')}</button></div></form>`);
}

function openMockCatalogue(button) {
  const {mockCatalogue:mode, subject = 'cdp', exam = 'CTET'} = button.dataset;
  const names = {subject:labels[subject], paper1:t('Paper I'),
                 paper2_sst:t('Paper II · Social Studies'), paper2_science:t('Paper II · Maths & Science')};
  modal(`<div class="modal-head"><h2 id="modal-title">${names[mode]} · ${t('Verified mocks')}</h2>${closeButton()}</div>
    <form id="mock-filters" data-mode="${mode}" data-subject="${subject}">
    ${mode === 'subject' ? `<p class="form-hint">${t('{count} questions · {minutes} minutes',{count:30,minutes:25})}</p>` : ''}
    <div class="mock-filters">
    <label>${t('Exam')}<select name="exam_type" class="input select">${['CTET','UPTET'].map(name => `<option ${name === exam ? 'selected' : ''}>${name}</option>`).join('')}</select></label>
    ${mode === 'subject' ? `<label>${t('Difficulty')}<select name="difficulty" class="input select"><option value="">${t('All difficulties')}</option>${['easy','medium','hard'].map(level => `<option value="${level}">${t(level)}</option>`).join('')}</select></label>` : ''}
    </div></form>
    <div id="mock-catalogue" aria-live="polite"></div>`);
  return loadMockCatalogue($('#mock-filters'));
}

function catalogueSettings(form) {
  return {mode:form.dataset.mode, subject:form.dataset.subject,
          exam_type:form.elements.exam_type?.value || 'CTET',
          difficulty:form.elements.difficulty?.value || null};
}

async function loadMockCatalogue(form) {
  const container = $('#mock-catalogue');
  if (!container) return;
  const requested = catalogueSettings(form);
  const params = new URLSearchParams(Object.entries(requested).filter(([,value]) => value !== null));
  container.textContent = t('Preparing…');
  try {
    const data = await api(`/api/mocks?${params}`);
    if (!container.isConnected || JSON.stringify(requested) !== JSON.stringify(catalogueSettings(form))) return;
    const metrics = data.coverage.issued;
    const items = [...data.items, ...data.unavailable.map(number => ({number,status:'unavailable'}))]
      .sort((left, right) => left.number - right.number);
    container.innerHTML = `<p>${t('{count} of {total} verified mocks available',{count:data.items.length,total:data.target})}</p>
      <div class="mock-progress"><p>${t('{attempted} attempted · {unattempted} ready to start',{attempted:data.attempted,unattempted:data.unattempted})}</p>
      ${data.next_number ? `<button class="btn" data-next-mock="${data.next_number}">${t('Start next mock · Test {number}',{number:data.next_number})}</button>` : ''}</div>
      ${data.shortage ? `<p class="form-hint">${t('More reviewed questions are needed to offer additional mocks without repeats.')}</p>` : ''}
      ${metrics.question_slots ? `<p class="form-hint">${t('{unique} distinct questions across {slots} question slots · Highest overlap {overlap}%',{unique:metrics.distinct_questions,slots:metrics.question_slots,overlap:metrics.max_pairwise_overlap_pct})}</p>` : ''}
      <p id="mock-start-error" role="alert"></p>
      <div class="mock-catalogue-list">${items.map(item => `<article class="mock-catalogue-row"><div>
      <strong>${t('Mock Test {number}',{number:item.number})}</strong>
      <small>${requested.exam_type} · ${t('{count} questions · {minutes} minutes',{count:data.questions,minutes:data.duration_seconds / 60})}</small>
      <small>${item.difficulty ? esc(t(item.difficulty)) + ' · ' : ''}${t({available:'Unattempted',in_progress:'In progress',completed:'Completed',unavailable:'Unavailable'}[item.status])}${item.score != null ? ` · ${t('Score')} ${item.score}/${data.questions}` : ''}</small>
      ${item.fallback ? `<small>${t(item.difficulty === 'mixed' ? 'A complete test is available at mixed difficulty.' : 'A complete test is available at a lower difficulty.')}</small>` : ''}</div>
      ${item.attempt_id ? `<button class="btn secondary" data-route="${item.status === 'completed' ? 'result':'test'}/${esc(item.attempt_id)}">${t(item.status === 'completed' ? 'Review':'Resume')}</button>` :
      item.status === 'available' ? `<button class="btn secondary" data-numbered-start="${item.number}">${t('Start test')}</button>` : ''}</article>`).join('')}</div>`;
  } catch (error) {
    if (container.isConnected) container.textContent = t(error.message);
  }
}

async function startNumberedMock(button) {
  const form = $('#mock-filters');
  const controls = [...$('#modal').querySelectorAll('#mock-filters select, [data-numbered-start], [data-next-mock]')];
  const status = $('#mock-start-error');
  status.textContent = '';
  controls.forEach(control => { control.disabled = true; });
  try {
    const data = await api('/api/mocks/start', {...catalogueSettings(form),number:Number(button.dataset.numberedStart || button.dataset.nextMock)});
    if (!form.isConnected || !$('#modal').open) return;
    closeModal();
    go('test/' + data.attempt_id);
  } catch (error) {
    if (status.isConnected) status.textContent = t(error.message);
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
}

async function startFromForm(form) {
  const button = $('button[type="submit"]',form); button.disabled = true; button.textContent = t('Preparing…');
  const payload = {mode:form.dataset.mode,subject:form.dataset.subject,count:Number(form.elements.count?.value || 10),engine:form.elements.engine.value,difficulty:form.elements.engine.value === 'extracted' ? (form.elements.difficulty?.value || null) : null,force_new:form.elements.engine.value === 'rag' && !!form.elements.force_new?.checked};
  try {
    const data = await api('/api/tests', payload);
    if (data.attempt_id) { closeModal(); if (data.cached) toast('Using saved questions. No new model request.'); go('test/' + data.attempt_id); }
    else { storage.set('ctet-generation',data.job_id); watchJob(data.job_id); }
  } catch (error) {
    $('#setup-error').innerHTML = `<div class="error-message">${esc(t(error.message))}</div>`;
    button.disabled = false; button.textContent = t('Start test');
  }
}

function watchJob(id) {
  clearTimeout(state.jobTimer);
  modal(`<h2 id="modal-title">${t("Preparing your test")}</h2><p>${t("Finding evidence, writing questions and checking their answers. Your exam timer has not started.")}</p><div class="spinner" aria-hidden="true"></div><p id="job-message" role="status">${t("Retrieving your materials…")}</p><div class="progress-track"><span id="job-progress" style="width:0%"></span></div><div class="modal-actions"><button class="btn ghost" data-action="close-modal">${t("Continue browsing")}</button></div>`);
  pollJob(id);
}

async function pollJob(id) {
  try {
    const job = await api('/api/jobs/' + encodeURIComponent(id));
    if (job.status === 'completed') {
      storage.remove('ctet-generation'); if ($('#job-message')) closeModal();
      toast('Your generated test is ready.'); go('test/' + job.attempt_id); return;
    }
    if (job.status === 'failed') {
      storage.remove('ctet-generation');
      modal(`<div class="modal-head"><h2 id="modal-title">${t("The test could not be prepared")}</h2>${closeButton()}</div><p>${esc(t(job.error || job.message))}</p><p>${t("No incomplete test was started. You can use the starter bank while resolving the model connection.")}</p><div class="modal-actions"><button class="btn" data-action="close-modal">${t("Close")}</button></div>`); return;
    }
    if ($('#job-message')) { $('#job-message').textContent = t(job.message); $('#job-progress').style.width = job.progress + '%'; }
  } catch (error) { toast(error.message); }
  state.jobTimer = setTimeout(() => pollJob(id), 3000);
}

async function openSource(id, page) {
  try {
    const data=await api('/api/sources/'+encodeURIComponent(id)+(page?'?page='+Number(page):''));
    const excerpts=data.excerpts||[];
    const heading=excerpts.length?'Extracted source evidence':'Chapter content could not be extracted or verified.';
    const diagnostic=data.diagnostics;
    modal(`<div class="modal-head"><h2 id="modal-title">${t('Source reference')}</h2>${closeButton()}</div><h3 style="font-size:1rem;line-height:1.6;margin-top:10px">${esc(data.source.title)}</h3><p class="form-hint">${t(heading)}</p>${excerpts.map(ex=>`<div class="source-excerpt"><small>${t('PDF page {page}',{page:ex.page})} - ${esc(ex.id)}</small>${esc(ex.text)}</div>`).join('')}${data.source.note?`<p class="form-hint">${esc(data.source.note)}</p>`:''}${diagnostic?`<p class="form-hint">${t('OCR pages: {ok} readable, {review} need review, {failed} failed, {pending} unprocessed.',{ok:diagnostic.successful_pages,review:diagnostic.needs_review_pages,failed:diagnostic.failed_pages,pending:diagnostic.unprocessed_pages})}</p>`:''}${excerpts.length&&/^https:\/\//.test(data.source.url||'')?`<a class="text-button" href="${esc(data.source.url)}" target="_blank" rel="noopener noreferrer">${t('Publisher provenance (not a chapter)')}</a>`:''}`);
  } catch(error) {toast(error.message);}
}

async function openAttempt(id, review, epoch) {
  const data = await api('/api/attempts/' + encodeURIComponent(id));
  if (epoch !== state.loadingEpoch) return;
  state.attempt = data; state.index = 0; state.filter = 'all'; state.submitting = false;
  if (data.submitted) {
    storage.remove('ctet-draft-' + id);
    if (!review) { go('result/' + id); return; }
    renderResult(); return;
  }
  if (review) { go('test/' + id); return; }
  const draft = storage.get('ctet-draft-' + id);
  if (draft?.answers) for (const q of data.questions) {
    const local = draft.answers[q.id];
    if (local && (local.selected === null || Number.isInteger(local.selected) && local.selected >= 0 && local.selected <= 3)) Object.assign(q, local);
  }
  state.clockOffset = data.server_time * 1000 - Date.now();
  state.saveStatus = draft ? 'Saving…':'Saved';
  renderExam();
  if (draft) queueSave();
  state.timer = setInterval(updateTimer,1000);
}

function currentUpdates() {
  return state.attempt.questions.map(q => ({question_id:q.id,selected:q.selected ?? null,flagged:!!q.flagged}));
}

function persistDraft() {
  storage.set('ctet-draft-' + state.attempt.id, {answers:Object.fromEntries(state.attempt.questions.map(q => [q.id,{selected:q.selected ?? null,flagged:!!q.flagged}]))});
}

function queueSave() {
  if (!state.attempt || state.attempt.submitted) return Promise.resolve();
  const id = state.attempt.id, updates = currentUpdates(), version = ++state.saveVersion;
  persistDraft(); state.saveStatus = 'Saving…'; updateSaveState();
  state.saveChain = state.saveChain.catch(() => {}).then(async () => {
    try {
      const saved = await api('/api/attempts/' + id + '/save',{answers:updates});
      if (version === state.saveVersion) {
        storage.remove('ctet-draft-' + id); state.saveStatus = 'Saved'; updateSaveState();
      }
      if (saved.submitted && state.attempt?.id === id && state.route.startsWith('test/')) {
        clearInterval(state.timer); state.attempt = saved; go('result/' + id);
      }
    } catch (error) {
      state.saveStatus = 'Not saved · retry'; updateSaveState();
      toast('Answer kept in this browser. Reconnect and retry saving before the timer ends.');
      throw error;
    }
  });
  // A detached save must not cause an unhandled rejection; explicit submit awaits it.
  state.saveChain.catch(() => {});
  return state.saveChain;
}

function updateSaveState() {
  const box = $('#save-state');
  if (box) box.innerHTML = `${icon(state.saveStatus === 'Saved' ? 'check':'info')}<button class="text-button" style="font-size:inherit" data-action="retry-save">${esc(t(state.saveStatus))}</button>`;
}

function renderExam() {
  const a = state.attempt;
  const q = a.questions[state.index];
  const subjects = [...new Set(a.questions.map(x => x.subject))];
  const answered = a.questions.filter(x => x.selected !== null && x.selected !== undefined).length;
  const text = questionDisplay(q);
  $('#app').innerHTML = `<div class="exam-page"><header class="exam-header"><div class="exam-brand"><span class="brand-symbol" aria-hidden="true"></span><div><strong>${esc(attemptTitle(a))}</strong><small>${engineLabel(a.engine)}${a.adaptive ? ' / '+esc(t(a.adaptive.difficulty)):''} · ${t('Your answers save automatically')}</small></div></div><div class="exam-header-right">${languageControl()}<div class="timer" id="exam-timer" aria-label="${t('Time remaining')}">${icon('clock')}<div><small>${t("TIME REMAINING")}</small><span id="timer-value">--:--</span></div></div><button class="btn" data-action="confirm-submit">${t("Submit test")}</button></div></header><main class="exam-layout" id="main"><div class="exam-main"><nav class="section-tabs" aria-label="${t('Test subjects')}">${subjects.map(s => `<button class="section-tab ${q.subject === s ? 'active':''}" data-exam-subject="${s}">${shortLabels[s]}</button>`).join('')}</nav><section class="question-card"><div class="question-meta"><span><strong>${t('Question {number}',{number:state.index+1})}</strong> ${t('of {total}',{total:a.questions.length})}</span><span class="marking">${t("+1 correct · No negative marks")}</span></div><div class="question-body" lang="${text.language}">${text.note ? `<p class="form-hint">${t(text.note)}</p>` : ''}${text.passage ? `<div class="passage"><small>${t('Read the {type} and answer',{type:t(q.passage_type === 'poem' ? 'poem':'passage')})}</small><p>${esc(text.passage)}</p></div>`:''}<div class="question-stem">${esc(text.stem)}</div><div class="option-list" role="radiogroup" aria-label="${t('Answer choices')}">${text.options.map((option, i) => `<button class="option ${q.selected === i ? 'selected':''}" role="radio" aria-checked="${q.selected === i}" data-option="${i}"><span class="option-letter">${'ABCD'[i]}</span><span>${esc(option)}</span></button>`).join('')}</div></div></section><div class="question-controls"><div class="control-group"><button class="btn ghost" data-action="toggle-flag">${icon('flag')}${t(q.flagged ? 'Remove review mark':'Mark for review')}</button><button class="btn ghost" data-action="clear-answer">${t("Clear answer")}</button></div><div class="control-group"><button class="btn secondary" data-action="previous" ${state.index === 0 ? 'disabled':''}>${t("Previous")}</button><button class="btn" data-action="next" ${state.index === a.questions.length-1 ? 'disabled':''}>${t("Save & next")}</button></div></div><div class="control-group"><button class="text-button" data-route="dashboard">${t("Save & return to overview")}</button></div><p class="keyboard-hint">${t("Keyboard: 1–4 select an option · Left / right change question · M marks for review")}</p></div><aside class="palette-panel"><h3>${t("Question overview")}</h3><div class="test-progress"><span>${t('{count} answered',{count:answered})}</span><span>${t('{count} remaining',{count:a.questions.length-answered})}</span></div><div class="progress-track"><span style="width:${answered/a.questions.length*100}%"></span></div><div class="palette" aria-label="${t('Question navigation')}">${a.questions.map((item,i) => `<button data-question="${i}" class="${item.selected !== null && item.selected !== undefined ? 'answered ':''}${item.flagged ? 'flagged ':''}${i === state.index ? 'current':''}" aria-label="${t('Question {number}{flagged}{answered}',{number:i+1,flagged:item.flagged ? t(', marked for review'):'',answered:t(item.selected !== null && item.selected !== undefined ? ', answered':', unanswered')})}" ${i === state.index ? 'aria-current="step"':''}>${i+1}</button>`).join('')}</div><div class="palette-legend"><span><i class="legend-box answered"></i>${t("Answered")}</span><span><i class="legend-box flagged"></i>${t("Review")}</span><span><i class="legend-box"></i>${t("Unanswered")}</span></div><div class="save-state" id="save-state"></div></aside></main></div>`;
  updateTimer(); updateSaveState();
}

function updateTimer() {
  if (!state.attempt || state.attempt.submitted || !$('#timer-value')) return;
  const remaining = Math.max(0,Math.ceil(state.attempt.deadline - (Date.now()+state.clockOffset)/1000));
  const hours = Math.floor(remaining/3600), minutes = Math.floor(remaining%3600/60), seconds = remaining%60;
  $('#timer-value').textContent = `${hours ? String(hours).padStart(2,'0') + ':':''}${String(minutes).padStart(2,'0')}:${String(seconds).padStart(2,'0')}`;
  $('#exam-timer').classList.toggle('urgent', remaining < 300);
  if (remaining === 0 && !state.submitting) submitTest(true);
}

function editAnswer(selected) {
  if (state.submitting) return;
  state.attempt.questions[state.index].selected = selected;
  queueSave(); renderExam();
  if (selected !== null) $(`[data-option="${selected}"]`)?.focus({preventScroll:true});
}
function changeQuestion(index) {
  state.index = Math.max(0,Math.min(index,state.attempt.questions.length-1));
  renderExam();
  const stem = $('.question-stem');
  if (stem) { stem.tabIndex = -1; stem.focus({preventScroll:true}); stem.scrollIntoView({block:'nearest'}); }
}
function confirmSubmit() {
  const a = state.attempt;
  const answered = a.questions.filter(q => q.selected !== null && q.selected !== undefined).length;
  const flagged = a.questions.filter(q => q.flagged).length;
  modal(`<div class="modal-head"><h2 id="modal-title">${t("Finish this attempt?")}</h2>${closeButton()}</div><p>${t("Your score and explanations will be available after submission. Submitted answers cannot be changed.")}</p><div class="test-summary"><span>${t('{count} answered',{count:answered})}</span><span>${t('{count} unanswered',{count:a.questions.length-answered})}</span><span>${t('{count} marked for review',{count:flagged})}</span></div><div class="modal-actions"><button class="btn ghost" data-action="close-modal">${t("Keep practising")}</button><button class="btn" data-action="submit">${t("Submit & review")}</button></div>`);
}

async function submitTest(expired = false) {
  if (state.submitting || !state.attempt || state.attempt.submitted) return;
  state.submitting = true; const id = state.attempt.id;
  $$('[data-action="submit"],[data-action="confirm-submit"]').forEach(b => b.disabled = true);
  try {
    await state.saveChain.catch(() => {});
    const result = await api('/api/attempts/' + id + '/submit',{answers:currentUpdates()});
    clearInterval(state.timer); storage.remove('ctet-draft-' + id); closeModal();
    state.attempt = result;
    if (expired) toast('Time is up. Your saved answers have been scored.');
    go('result/' + id);
  } catch (error) {
    state.submitting = false; toast(error.message);
    $$('[data-action="submit"],[data-action="confirm-submit"]').forEach(b => b.disabled = false);
    if (expired) { clearInterval(state.timer); state.timer = setInterval(() => submitTest(true),10000); }
  }
}

function renderResult() {
  const a = state.attempt, r = a.result;
  const seconds = r.time_seconds;
  shell(`<div class="welcome"><div><h1>${t("Every answer has something to teach.")}</h1><p>${esc(attemptTitle(a))} · ${engineLabel(a.engine)}${a.adaptive ? ' / '+esc(t(a.adaptive.difficulty)):''}</p></div><button class="btn secondary" data-action="download-result">${icon('download')}${t('Save result')}</button></div><section class="result-hero"><div class="score-donut" style="--score:${r.percentage}%"><div><strong>${r.score}<span style="font-size:1rem;color:var(--muted)">/${r.total}</span></strong><small>${t('{percent}% score',{percent:r.percentage})}</small></div></div><div class="result-details"><h2>${t(r.percentage >= 80 ? 'A strong step forward.':r.percentage >= 50 ? 'Good work. Keep building.':'You have a clear place to begin.')}</h2><p>${t("Review the reasoning, revisit a source, and take your next step.")}</p><div class="result-stats"><div><strong class="correct-text">${r.correct}</strong><small>${t("Correct")}</small></div><div><strong class="wrong-text">${r.wrong}</strong><small>${t("Incorrect")}</small></div><div><strong>${r.unanswered}</strong><small>${t("Unanswered")}</small></div><div><strong>${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}</strong><small>${t("Time taken")}</small></div></div></div></section><div class="breakdown">${Object.entries(r.sections).map(([subject,stats]) => `<div class="breakdown-card"><strong>${shortLabels[subject]}</strong><p><span>${t('{correct} / {total} correct',{correct:stats.correct,total:stats.total})}</span><span>${Math.round(stats.correct/stats.total*100)}%</span></p><div class="progress-track"><span style="width:${stats.correct/stats.total*100}%"></span></div></div>`).join('')}</div><div class="result-actions"><button class="btn" data-route="subjects">${t("Practise a subject")}</button><button class="btn secondary" data-route="mocks">${t("Explore full mocks")}</button></div><div class="section-head"><div><h2>${t("Look closer at your answers")}</h2><p>${t(a.engine === 'extracted' ? 'Review the explanation and the source or study reference for each question.' : a.engine !== 'bank' ? 'Generated explanations include retrieved evidence and automatic review. Check important claims against the source.':'Original starter questions. Reading references are related study material, not exact source-page citations.')}</p></div></div><div class="review-toolbar">${[['all','All questions'],['wrong','Incorrect'],['unanswered','Unanswered'],['flagged','Marked for review']].map(([id,name]) => `<button class="filter-chip ${state.filter === id ? 'active':''}" data-review-filter="${id}">${t(name)}</button>`).join('')}</div><div id="review-list">${reviewList()}</div>`, 'result');
}

function reviewList() {
  const questions = state.attempt.questions;
  const shown = questions.map((q,i) => ({q,i})).filter(({q}) => state.filter === 'all' || state.filter === 'flagged' && q.flagged || q.outcome === state.filter);
  if (!shown.length) return `<div class="panel empty"><h3>${t("No questions in this group.")}</h3><p>${t("Choose another filter to continue your review.")}</p></div>`;
  return shown.map(({q,i}) => {
    const text = questionDisplay(q);
    return `<article class="review-card" lang="${text.language}"><div class="review-meta"><span>${t('Question {number}',{number:i+1})} · ${esc(shortLabels[q.subject])} · ${esc(components[q.component] || q.component)}</span><span class="${q.outcome === 'correct' ? 'correct-text':q.outcome === 'wrong' ? 'wrong-text':''}">${t(q.outcome === 'correct' ? 'Correct':q.outcome === 'wrong' ? 'Incorrect':'Unanswered')}${q.flagged ? ' · '+t('Marked'):''}</span></div>${text.note ? `<p class="form-hint">${t(text.note)}</p>` : ''}${text.passage ? `<details class="passage"><summary>${t("Reading passage")}</summary><p>${esc(text.passage)}</p></details>`:''}<div class="question-stem">${esc(text.stem)}</div>${text.options.map((option,j) => `<div class="option ${j === q.answer ? 'correct':j === q.selected ? 'incorrect':''}"><span class="option-letter">${'ABCD'[j]}</span><span>${esc(option)}</span>${j === q.answer ? `<small class="option-status correct-text">${icon('check')}</small>`:j === q.selected ? `<small class="option-status wrong-text">${icon('x')}</small>`:''}</div>`).join('')}${q.outcome === 'wrong' ? `<div class="learning-answer-summary"><p><strong>${t('Your answer')}:</strong> ${esc('ABCD'[q.selected])}. ${esc(text.options[q.selected])}</p><p><strong>${t('Correct answer')}:</strong> ${esc('ABCD'[q.answer])}. ${esc(text.options[q.answer])}</p><div class="reading-result-actions">${['hindi','cdp','sst'].includes(q.subject) ? `<button class="btn secondary" data-related-reading="${esc(q.id)}">${icon('book')}${t('Related Reading')}</button>` : ''}<button class="btn ghost" data-study-topic="${esc(q.id)}">${t('Study This Topic')}</button></div></div>`:''}<div class="explanation"><strong>${t("WHY THIS ANSWER")}</strong>${esc(text.explanation)}${["original_practice","licensed_practice"].includes(q.provenance) ? `<p class="form-hint">${esc(q.provenance === "licensed_practice" ? q.source_filename : t("Original practice question"))} &middot; ${esc(q.answer_reference || "")}</p>` : q.source_document ? `<div class="source-buttons"><a class="source-button" target="_blank" rel="noopener" href="/api/dataset/documents/${encodeURIComponent(q.source_document)}/file#page=${q.source_pages?.[0] || 1}">${esc(q.source_filename)} ? ${t('Question {number}',{number:q.source_question_number})} ? ${t('PDF page {page}',{page:q.source_pages?.[0] || 1})}</a></div>`:''}${q.sources?.some(s => s.kind !== 'related_reading') ? `<div class="source-buttons">${q.sources.filter(s => s.kind !== 'related_reading').map(s => `<button class="source-button" data-source="${esc(s.source_id)}" ${s.page ? `data-page="${s.page}"`:''}>${icon('book')}${s.kind === 'related_reading' ? t('Related reading'):esc(s.title || s.source_id)}${s.page ? t(' · p. {page}',{page:s.page}):''}</button>`).join('')}</div>`:''}${q.evidence_quote ? `<details style="margin-top:12px"><summary>${t("Retrieved evidence")}</summary><p style="margin:10px 0 0;white-space:pre-wrap">${esc(q.evidence_quote)}</p></details>`:''}</div></article>`;
  }).join('');
}

function downloadResult() {
  const a = state.attempt;
  const blob = new Blob([JSON.stringify({title:a.title,date:dateText(a.started),engine:a.engine,result:a.result,questions:a.questions},null,2)],{type:'application/json;charset=utf-8'});
  const url = URL.createObjectURL(blob), link = document.createElement('a');
  link.href = url; link.download = 'ctet-result-' + a.id.slice(0,8) + '.json'; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function routePage() {
  if (!state.session) return;
  if (state.session.auth_required && !state.session.authenticated) { renderAuth(); return; }
  const route = location.hash.slice(1) || 'dashboard';
  state.route = route; const epoch = ++state.loadingEpoch;
  clearInterval(state.timer); clearInterval(state.libraryTimer);
  if (state.attempt && !state.attempt.submitted) {
    persistDraft();
    if (!route.startsWith('test/')) state.saveChain.catch(() => {});
  }
  if ($('#modal').open && !$('#job-message')) closeModal();
  try {
    if (route.startsWith('test/') || route.startsWith('result/')) {
      await openAttempt(route.split('/')[1],route.startsWith('result/'),epoch); return;
    }
    state.attempt = null;
    state.dashboard = await api('/api/dashboard');
    try { state.generation = await api('/api/generation/status'); } catch (error) { if (error.status === 401) throw error; state.generation = null; }
    if (epoch !== state.loadingEpoch) return;
    if (route === 'library') await libraryPage(epoch);
    else if (route === 'pyq') await pyqPage(epoch);
    else if (route === 'dataset') await datasetPage(epoch);
    else if (route === 'subjects') subjectsPage();
    else if (route === 'mocks') mocksPage();
    else if (route === 'history') historyPage();
    else if (route === 'settings') settingsPage();
    else dashboard();
  } catch (error) {
    if (epoch !== state.loadingEpoch) return;
    if (error.status === 401) { state.session = {auth_required:true,authenticated:false,user:null}; state.attempt = null; renderAuth('Your session expired. Sign in to continue.'); return; }
    shell(`<section class="panel empty">${icon('info')}<h1>${t("Couldn’t open this page")}</h1><p>${esc(t(error.message))}</p><div class="modal-actions" style="justify-content:center"><button class="btn" data-action="retry-page">${t("Retry")}</button><button class="btn secondary" data-route="dashboard">${t("Overview")}</button></div></section>`);
  }
}

document.addEventListener('click',async event => {
  const b = event.target.closest('button,[data-route]');
  if (!b || b.disabled) return;
  if (b.dataset.authMode) { state.authMode = b.dataset.authMode; renderAuth(); return; }
  if (b.dataset.pyqPage !== undefined) { state.pyqPage = Number(b.dataset.pyqPage); renderPyqPage(); $('#main')?.focus(); return; }
  if (b.dataset.route) { go(b.dataset.route); return; }
  if (b.dataset.setup) { await setup(b.dataset.setup,b.dataset.subject); return; }
  if (b.dataset.mockCatalogue) { await openMockCatalogue(b); return; }
  if (b.dataset.numberedStart || b.dataset.nextMock) { await startNumberedMock(b); return; }
  if (b.dataset.source) { await openSource(b.dataset.source,b.dataset.page); return; }
  if (b.dataset.option !== undefined && state.attempt && !state.attempt.submitted) { editAnswer(Number(b.dataset.option)); return; }
  if (b.dataset.question !== undefined) { changeQuestion(Number(b.dataset.question)); return; }
  if (b.dataset.examSubject) { changeQuestion(state.attempt.questions.findIndex(q => q.subject === b.dataset.examSubject)); return; }
  if (b.dataset.reviewFilter) { state.filter = b.dataset.reviewFilter; renderResult(); return; }
  const action = b.dataset.action;
  if (action === 'logout') await signOut();
  else if (action === 'pyq-reset') { state.pyqFilters = {exam:'all',year:'all',kind:'all',paper:'all',language:'all'}; state.pyqPage = 1; renderPyqPage(); }
  else if (action === 'resend-code') await resendCode(b);
  else if (action === 'close-modal') closeModal();
  else if (action === 'next') changeQuestion(state.index+1);
  else if (action === 'previous') changeQuestion(state.index-1);
  else if (action === 'clear-answer') editAnswer(null);
  else if (action === 'toggle-flag') { state.attempt.questions[state.index].flagged = !state.attempt.questions[state.index].flagged; queueSave(); renderExam(); }
  else if (action === 'confirm-submit') confirmSubmit();
  else if (action === 'submit') await submitTest();
  else if (action === 'retry-save') queueSave();
  else if (action === 'download-result') downloadResult();
  else if (action === 'retry-page' || action === 'refresh-settings') routePage();
  else if (action === 'reload') location.reload();
  else if (action === 'reindex') {
    b.disabled = true;
    try { const data = await api('/api/library/index',{}); toast(data.message); setTimeout(routePage,500); }
    catch (error) { toast(error.message); b.disabled = false; }
  }
});

document.addEventListener('submit',async event => {
  if (event.target.id === 'auth-form') { event.preventDefault(); await submitAuth(event.target); }
  else if (event.target.id === 'test-setup') { event.preventDefault(); await startFromForm(event.target); }
  else if (event.target.id === 'library-search') {
    event.preventDefault(); const form = event.target, button = $('button',form); button.disabled = true;
    const epoch = state.loadingEpoch;
    try {
      const data = await api('/api/library/search',{query:form.elements.query.value,subject:form.elements.subject.value || null});
      if (state.loadingEpoch !== epoch) return;
      $('#search-results').innerHTML = data.results.length ? `<h2 style="margin-top:26px">${t("Relevant excerpts")}</h2>${data.results.map(r => `<article class="search-hit"><h3>${esc(r.title)}</h3><small>${t('PDF page {page}',{page:r.page})} · ${esc(r.source_id)}</small><p>${esc(r.text)}</p><button class="text-button" data-source="${esc(r.source_id)}" data-page="${r.page}">${t("View source")}</button></article>`).join('')}`:`<div class="panel empty"><h3>${t("No matching excerpt yet.")}</h3><p>${t("Try a shorter phrase, an English equivalent or a different subject. Scanned pages are excluded from search.")}</p></div>`;
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; }
  }
});

document.addEventListener('keydown',event => {
  if (!state.route.startsWith('test/') || !state.attempt || state.attempt.submitted || $('#modal').open || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName) || event.altKey || event.ctrlKey || event.metaKey) return;
  if (/^[1-4]$/.test(event.key)) { event.preventDefault(); editAnswer(Number(event.key)-1); }
  else if (event.key === 'ArrowRight') { event.preventDefault(); changeQuestion(state.index+1); }
  else if (event.key === 'ArrowLeft') { event.preventDefault(); changeQuestion(state.index-1); }
  else if (event.key.toLowerCase() === 'm') { event.preventDefault(); $('[data-action="toggle-flag"]')?.click(); }
});

document.addEventListener('change', event => {
  if (event.target.matches('#mock-filters select')) loadMockCatalogue(event.target.form);
  if (event.target.matches('[data-pyq-filter]')) {
    const name = event.target.dataset.pyqFilter;
    state.pyqFilters[name] = event.target.value; state.pyqPage = 1;
    renderPyqPage(); $(`[data-pyq-filter="${name}"]`)?.focus();
  }
  if (event.target.matches('[data-language-select]')) changeInterfaceLanguage(event.target.value);
  if (event.target.matches('#test-setup [name=engine]')) {
    const form = event.target.form; const difficultyControl = $('[data-dataset-difficulty]',form); if(difficultyControl) difficultyControl.hidden = event.target.value !== 'extracted'; $('.fresh-set-control', form).hidden = event.target.value !== 'rag';
    if (event.target.value !== 'rag') form.elements.force_new.checked = false;
  }
});
window.addEventListener('hashchange',routePage);
window.addEventListener('online',() => { if (state.attempt && !state.attempt.submitted) queueSave(); });
window.addEventListener('beforeunload',() => {
  if (state.attempt && !state.attempt.submitted) persistDraft();
});
$('#modal').addEventListener('click',event => { if (event.target === $('#modal')) closeModal(); });
updateDocumentLanguage();
(async () => {
  try {
    state.session = await api('/api/session');
    await routePage();
    const pendingJob = storage.get('ctet-generation');
    if (pendingJob && state.session.authenticated) watchJob(pendingJob);
  } catch (error) {
    $('#app').innerHTML = `<main class="auth-card panel" id="main"><h1>${t('Couldn’t open this page')}</h1><p>${esc(t(error.message))}</p><button class="btn" data-action="reload">${t('Retry')}</button></main>`;
  }
})();
