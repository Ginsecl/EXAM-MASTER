const mobile = matchMedia('(max-width: 760px)');

const sidebar = document.querySelector('#sidebar');
const scrim = document.querySelector('#nav-scrim');
let menuTrigger;
function toggleMenu(open) {
  if (open) menuTrigger = document.activeElement;
  document.body.classList.toggle('nav-open', open);
  document.querySelectorAll('[data-menu]').forEach(button => button.setAttribute('aria-expanded', String(open)));
  if (scrim) scrim.hidden = !open;
  if (sidebar) sidebar.toggleAttribute('inert', mobile.matches && !open);
  const workspace = document.querySelector('.workspace');
  if (workspace) workspace.toggleAttribute('inert', open);
  if (open) sidebar?.querySelector('.nav-list a')?.focus();
  else menuTrigger?.focus();
}
document.addEventListener('click', event => {
  if (event.target.closest('[data-menu]')) toggleMenu(!document.body.classList.contains('nav-open'));
});
const collapse = document.querySelector('.sidebar-toggle');
if (collapse) {
  function setCollapsed(value) {
    document.body.classList.toggle('nav-small', value);
    collapse.title = value ? '展开侧栏' : '折叠侧栏';
    collapse.setAttribute('aria-label', collapse.title);
    collapse.setAttribute('aria-expanded', String(!value));
  }
  let initial = matchMedia('(max-width: 1199px)').matches;
  try { initial = (localStorage.getItem('nav-small') ?? String(initial)) === 'true'; } catch {}
  setCollapsed(initial);
  collapse.onclick = () => {
    const small = !document.body.classList.contains('nav-small');
    setCollapsed(small);
    try { localStorage.setItem('nav-small', String(small)); } catch {}
  };
}
scrim?.addEventListener('click', () => toggleMenu(false));
function setLayout() {
  toggleMenu(false);
  document.querySelectorAll('[data-mobile-collapse]').forEach(details => { details.open = !mobile.matches; });
}
mobile.addEventListener('change', setLayout);
setLayout();
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && document.body.classList.contains('nav-open')) toggleMenu(false);
  if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.target.matches('input,textarea,select')) {
    const search = document.querySelector('input[type="search"]');
    if (search) { event.preventDefault(); search.focus(); }
  }
});
document.addEventListener('submit', event => {
  const form = event.target;
  if (form.matches('form[data-confirm]') && !confirm(form.dataset.confirm)) event.preventDefault();
  if (form.matches('.comment-form') && !form.elements.body.value.trim()) {
    event.preventDefault();
    form.elements.body.focus();
    notifyPractice('请填写评论内容。');
  }
});
const type = document.querySelector('#question-type');
function updateType() {
  if (!type) return;
  document.querySelector('#editor-options').hidden = ['判断题', '填空题'].includes(type.value);
  document.querySelector('#answer-hint').textContent = {
    '单选题': '填写一个选项字母，例如 B。', '多选题': '填写全部正确选项，例如 ACD，顺序不限。',
    '判断题': '填写“正确”或“错误”。', '填空题': '填写完整答案，文字顺序需要一致。'
  }[type.value];
}
type?.addEventListener('change', updateType);
updateType();
const examMode = document.querySelector('#exam-mode');
function updateDuration() {
  if (examMode) document.querySelector('#exam-duration').hidden = examMode.value !== 'timed';
}
examMode?.addEventListener('change', updateDuration);
updateDuration();
function restoreDraft() {
  const draftForm = document.querySelector('form[data-draft]');
  const clear = document.querySelector('[data-clear-draft]');
  try { if (clear) localStorage.removeItem(clear.dataset.clearDraft); } catch { /* Storage may be unavailable. */ }
  if (draftForm) {
    const key = draftForm.dataset.draft;
    let draft = {};
    try { draft = JSON.parse(localStorage.getItem(key) || '{}'); } catch { /* Start with an empty draft. */ }
    for (const input of draftForm.elements) {
      if (!input.name.startsWith('answer')) continue;
      if (!draft?.[input.name]) continue;
      if (['checkbox', 'radio'].includes(input.type)) input.checked = draft[input.name].includes(input.value);
      else input.value = draft[input.name][0];
    }
    const root = draftForm.closest('#exam-paper') || draftForm;
    root.addEventListener('input', event => {
      if (event.target.form !== draftForm) return;
      const answers = {};
      for (const [name, value] of new FormData(draftForm)) (answers[name] ??= []).push(value);
      try { localStorage.setItem(key, JSON.stringify(answers)); } catch { /* Answer submission still works. */ }
    });
  }
}
restoreDraft();
// Keep the current question (including scrollable code blocks) in place. The
// server's normal POST → result page remains the sole source of grading state.
function bindAnswer() {
  const answerForm = document.querySelector('#answer-form[data-draft]');
  if (answerForm && window.fetch) {
    const result = document.querySelector('#answer-result');
    const controls = [...answerForm.elements].filter(el => el.name === 'answer' || el.type === 'submit');

    function reveal(node) {
      const bottom = innerHeight - document.querySelector('.focus-dock').offsetHeight - 12;
      const rect = node.getBoundingClientRect();
      const distance = Math.min(rect.top - 12, rect.bottom - bottom);
      if (distance > 0) {
        scrollBy({top: distance, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
      }
    }

    function showError(message) {
      const notice = document.createElement('div');
      notice.className = 'notice error';
      notice.setAttribute('role', 'alert');
      notice.textContent = message;
      result.replaceChildren(notice);
      reveal(notice);
    }

    answerForm.addEventListener('submit', async event => {
      event.preventDefault();
      if (practiceBusy || !answerForm.hasAttribute('data-draft')) return;
      const body = new FormData(answerForm);
      if (!body.getAll('answer').some(value => value.trim())) {
        showError('请先填写或选择答案。');
        return;
      }
      practiceBusy = true;
      controls.forEach(el => { el.disabled = true; });
      try {
        const response = await fetch(answerForm.action, {method: 'POST', body});
        if (!response.ok) throw new Error();
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        const graded = page.querySelector('#answer-result');
        if (!graded?.querySelector('.feedback')) {
          if (!page.querySelector('#answer-form') && response.redirected) {
            location.assign(response.url);
            return;
          }
          showError(page.querySelector('#main > .notice')?.textContent || '未收到判分结果，请查看学习记录。');
          return;
        }
        history.replaceState(history.state, '', response.url);
        try { localStorage.removeItem(answerForm.dataset.draft); } catch { /* Storage unavailable. */ }
        answerForm.removeAttribute('data-draft');
        const options = page.querySelectorAll('#answer-form .answer-option');
        answerForm.querySelectorAll('.answer-option').forEach((label, i) => {
          label.className = options[i].className;
        });
        document.querySelector('.review-before')?.remove();
        for (const selector of ['.study-head', '.study-rail', '.study-actions', '.mobile-tools', '.focus-dock', '#settings-sheet', '#number-map', '#favorite-form']) {
          document.querySelector(selector)?.replaceWith(page.querySelector(selector));
        }
        const comments = document.querySelector('#comments');
        if (!comments.querySelector('.discussion')) comments.replaceWith(page.querySelector('#comments'));
        result.replaceChildren(...graded.childNodes);
        result.dispatchEvent(new Event('practice-result', {bubbles: true}));
        setupPractice();
        reveal(result);
      } catch {
        if (!answerForm.hasAttribute('data-draft')) location.replace(location.href);
        else showError('未能确认提交结果，请检查网络和学习记录后再试。');
      } finally {
        practiceBusy = false;
        if (answerForm.hasAttribute('data-draft')) controls.forEach(el => { el.disabled = false; });
      }
    });
  }
}
let practiceBusy = false;
let splitReading = false;
function setupPractice() {
  const layout = document.querySelector('.study-layout');
  if (!layout) return;
  const back = layout.querySelector('[data-return-list]');
  if (back && document.referrer) {
    const from = new URL(document.referrer);
    if (from.origin === location.origin && ['/questions', '/wrong', '/favorites'].includes(from.pathname)) {
      back.href = from.href;
      back.textContent = '返回' + ({'/questions':'题库', '/wrong':'错题集', '/favorites':'我的收藏'})[from.pathname];
    }
  }
  const split = layout.querySelector('.split-toggle');
  const longCode = [...layout.querySelectorAll('.question-stem .code-body')]
    .some(code => code.textContent.split('\n').length >= 6);
  function displaySplit(on) {
    layout.classList.toggle('side-by-side', on);
    split.setAttribute('aria-pressed', String(on));
    split.textContent = on ? '上下阅读' : '分栏阅读';
  }
  split.hidden = !longCode;
  displaySplit(longCode && splitReading);
  split.onclick = () => {
    splitReading = !splitReading;
    displaySplit(splitReading);
  };
  const sheet = document.querySelector('#settings-sheet');
  sheet.onclose = () => {
    if (sheet.isConnected) layout.querySelector('details').before(document.querySelector('#study-settings'));
  };
  bindAnswer();
}

async function toggleFavorite(form) {
  if (practiceBusy) return;
  practiceBusy = true;
  const buttons = [...document.querySelectorAll('.star-toggle')];
  buttons.forEach(button => { button.disabled = true; });
  try {
    const response = await fetch(form.action, {method: 'POST', body: new FormData(form), headers: {Accept: 'application/json'}});
    if (response.redirected) { location.assign(response.url); return; }
    if (!response.ok) throw new Error();
    const {favorite} = await response.json();
    form.action = favorite ? form.dataset.remove : form.dataset.add;
    buttons.forEach(button => {
      button.setAttribute('aria-pressed', String(favorite));
      button.classList.toggle('saved', favorite);
      button.querySelector('span').textContent = favorite ? '已收藏' : '收藏';
    });
    const mark = document.querySelector('.number-grid [aria-current] span');
    if (mark) mark.textContent = favorite ? '☆' : '';
    notifyPractice(favorite ? '已收藏' : '已取消收藏');
  } catch {
    notifyPractice('收藏未确认，请检查网络后重试');
  } finally {
    buttons.forEach(button => { button.disabled = false; });
    practiceBusy = false;
  }
}

function notifyPractice(text) {
  document.querySelector('.practice-toast')?.remove();
  const toast = document.createElement('div');
  toast.setAttribute('role', 'status');
  toast.className = 'practice-toast';
  toast.textContent = text;
  document.body.append(toast);
  setTimeout(() => toast.remove(), 2000);
}

async function openQuestion(url) {
  if (practiceBusy) return;
  practiceBusy = true;
  const main = document.querySelector('#main');
  main.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error();
    const next = new DOMParser().parseFromString(await response.text(), 'text/html');
    if (!next.querySelector('.study-layout')) { location.assign(response.url); return; }
    document.querySelector('dialog[open]')?.close();
    if (document.body.classList.contains('nav-open')) toggleMenu(false);
    history.pushState(null, '', response.url);
    document.title = next.title;
    for (const selector of ['.mobile-tools', '.focus-dock']) {
      document.querySelector(selector).replaceWith(next.querySelector(selector));
    }
    main.replaceChildren(...next.querySelector('#main').childNodes);
    restoreDraft();
    main.dispatchEvent(new Event('practice-result', {bubbles: true}));
    setupPractice();
    main.focus({preventScroll: true});
    scrollTo(0, 0);
  } catch {
    notifyPractice('未能加载题目，请检查网络后重试');
  } finally {
    main.removeAttribute('aria-busy');
    practiceBusy = false;
  }
}

if (document.querySelector('.study-layout') && window.fetch) {
  setupPractice();
  document.addEventListener('submit', event => {
    if (event.target.id !== 'favorite-form') return;
    event.preventDefault();
    toggleFavorite(event.target);
  });
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-open], [data-close], a[data-go]');
    if (!button || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    if (button.matches('[data-close]')) { button.closest('dialog').close(); return; }
    if (button.matches('a')) {
      event.preventDefault();
      openQuestion(button.href);
      return;
    }
    const dialog = document.getElementById(button.dataset.open);
    if (dialog.id === 'settings-sheet') dialog.querySelector('#settings-slot').append(document.querySelector('#study-settings'));
    dialog.showModal();
    dialog.querySelector('[aria-current]')?.scrollIntoView({block: 'center'});
  });
  // Back/forward must restore the server's exact attempt and sequential cursor.
  let activeUrl = location.pathname + location.search;
  const rememberUrl = () => { activeUrl = location.pathname + location.search; };
  document.addEventListener('practice-result', rememberUrl);
  addEventListener('popstate', () => {
    if (location.pathname + location.search !== activeUrl) location.reload();
  });
  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.repeat || event.isComposing || event.metaKey || event.altKey || event.ctrlKey ||
        document.querySelector('dialog[open], body.nav-open, body.code-fullscreen-open') || event.target.closest('textarea,select,[contenteditable],input:not([type=radio]):not([type=checkbox]),.code-body')) return;
    const form = document.querySelector('#answer-form[data-draft]');
    const key = event.key.toUpperCase();
    if (event.shiftKey && key === 'F') {
      event.preventDefault();
      document.querySelector('#favorite-form').requestSubmit();
    } else if (!event.shiftKey && /^[A-G]$/.test(key)) {
      const option = form?.querySelector(`input[value="${key}"]`);
      option?.focus({preventScroll: true});
      option?.click();
    } else if (key === 'ENTER' && !event.target.closest('a,button,summary')) {
      event.preventDefault();
      if (form) form.requestSubmit();
      else document.querySelector('.study-actions .primary')?.click();
    } else if (key === 'ARROWLEFT' || key === 'ARROWRIGHT') {
      event.preventDefault();
      document.querySelector(key === 'ARROWLEFT' ? '[data-prev]' : '[data-next]')?.click();
    }
  });
}

function hasAnswer(card) {
  return [...card.querySelectorAll('.answer-options input:checked, .answer-options textarea')]
    .some(input => input.value.trim());
}

const exam = document.querySelector('form[data-exam]');
if (exam) {
  const paper = document.querySelector('#exam-paper');
  const cards = [...paper.querySelectorAll('.question-card')];
  const sheet = document.querySelector('#exam-sheet');
  const previous = document.querySelector('[data-exam-step="-1"]');
  const next = document.querySelector('[data-exam-step="1"]');
  const hashIndex = () => Math.max(0, cards.findIndex(card => '#' + card.id === location.hash));
  let current = hashIndex();
  function showQuestion(index, navigate = false) {
    current = Math.max(0, Math.min(index, cards.length - 1));
    paper.classList.toggle('paged-exam', mobile.matches);
    cards.forEach((card, i) => { card.hidden = mobile.matches && i !== current; });
    previous.disabled = current === 0;
    next.textContent = current === cards.length - 1 ? '检查交卷' : '下一题';
    document.querySelector('#exam-position').textContent = `${current + 1} / ${cards.length}`;
    if (navigate) {
      history.replaceState(null, '', '#' + cards[current].id);
      if (mobile.matches) window.scrollTo(0, 0);
    }
  }
  function openSheet() {
    let answered = 0;
    cards.forEach((card, i) => {
      const done = hasAnswer(card);
      answered += Number(done);
      const link = sheet.querySelectorAll('.question-nav a')[i];
      link.classList.toggle('answered', done);
      link.setAttribute('aria-label', `第 ${i + 1} 题，${done ? '已答' : '未答'}`);
      if (i === current) link.setAttribute('aria-current', 'true');
      else link.removeAttribute('aria-current');
    });
    document.querySelector('#exam-status').textContent = `已答 ${answered} / ${cards.length} 题 · 还有 ${cards.length - answered} 题未答`;
    sheet.showModal();
  }
  document.querySelector('[data-open-exam]').addEventListener('click', openSheet);
  document.querySelector('[data-close-exam]').addEventListener('click', () => sheet.close());
  document.querySelectorAll('[data-exam-step]').forEach(button => button.addEventListener('click', () => {
    if (button === next && current === cards.length - 1) openSheet();
    else showQuestion(current + Number(button.dataset.examStep), true);
  }));
  sheet.querySelectorAll('.question-nav a').forEach((link, i) => link.addEventListener('click', event => {
    event.preventDefault(); sheet.close(); showQuestion(i, true);
  }));
  window.addEventListener('hashchange', () => showQuestion(hashIndex(), mobile.matches));
  mobile.addEventListener('change', () => { sheet.close(); showQuestion(hashIndex(), mobile.matches); });
  showQuestion(current);
  const deadline = Number(exam.dataset.deadline);
  if (deadline) {
    let submitted = false;
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      document.querySelector('#countdown').textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
      if (!seconds && !submitted) { submitted = true; exam.requestSubmit(); }
    };
    exam.addEventListener('submit', event => { if (!event.defaultPrevented) submitted = true; });
    tick();
    setInterval(tick, 1000);
  }
}
