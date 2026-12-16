const mobile = matchMedia('(max-width: 760px)');
const menus = document.querySelectorAll('[data-menu]');
const sidebar = document.querySelector('#sidebar');
const scrim = document.querySelector('#nav-scrim');
let menuTrigger;
function toggleMenu(open) {
  if (open) menuTrigger = document.activeElement;
  document.body.classList.toggle('nav-open', open);
  menus.forEach(button => button.setAttribute('aria-expanded', String(open)));
  if (scrim) scrim.hidden = !open;
  if (sidebar) sidebar.toggleAttribute('inert', mobile.matches && !open);
  const workspace = document.querySelector('.workspace');
  if (workspace) workspace.toggleAttribute('inert', open);
  if (open) sidebar?.querySelector('.nav-list a')?.focus();
  else menuTrigger?.focus();
}
menus.forEach(button => button.addEventListener('click', () => toggleMenu(!document.body.classList.contains('nav-open'))));
scrim?.addEventListener('click', () => toggleMenu(false));
function setLayout() {
  toggleMenu(false);
  document.querySelectorAll('[data-mobile-collapse]').forEach(details => { details.open = !mobile.matches; });
}
mobile.addEventListener('change', setLayout);
setLayout();
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') toggleMenu(false);
  if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.target.matches('input,textarea,select')) {
    const search = document.querySelector('input[type="search"]');
    if (search) { event.preventDefault(); search.focus(); }
  }
});
document.querySelectorAll('form[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => { if (!confirm(form.dataset.confirm)) event.preventDefault(); });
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
const draftForm = document.querySelector('form[data-draft]');
const clear = document.querySelector('[data-clear-draft]');
try { if (clear) localStorage.removeItem(clear.dataset.clearDraft); } catch { /* Storage may be unavailable. */ }
if (draftForm) {
  const key = draftForm.dataset.draft;
  let draft = {};
  try { draft = JSON.parse(localStorage.getItem(key) || '{}'); } catch { /* Start with an empty draft. */ }
  for (const input of draftForm.querySelectorAll('[name^="answer"]')) {
    if (!draft?.[input.name]) continue;
    if (['checkbox', 'radio'].includes(input.type)) input.checked = draft[input.name].includes(input.value);
    else input.value = draft[input.name][0];
  }
  draftForm.addEventListener('input', () => {
    const answers = {};
    for (const [name, value] of new FormData(draftForm)) (answers[name] ??= []).push(value);
    try { localStorage.setItem(key, JSON.stringify(answers)); } catch { /* Answer submission still works. */ }
  });
}
// Keep the current question (including scrollable code blocks) in place. The
// server's normal POST → result page remains the sole source of grading state.
const answerForm = document.querySelector('#answer-form[data-draft]');
if (answerForm && window.fetch) {
  const result = document.querySelector('#answer-result');
  const controls = [...answerForm.elements].filter(el => el.name === 'answer' || el.type === 'submit');
  let pending = false;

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
    if (pending || !answerForm.hasAttribute('data-draft')) return;
    const body = new FormData(answerForm);
    if (!body.getAll('answer').some(value => value.trim())) {
      showError('请先填写或选择答案。');
      return;
    }
    pending = true;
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
      answerForm.querySelector('.answer-hint').remove();
      for (const selector of ['.focus-progress', '.answer-sheet', '.mobile-tools', '.focus-dock .primary']) {
        document.querySelector(selector).replaceWith(page.querySelector(selector));
      }
      result.replaceChildren(...graded.childNodes);
      result.dispatchEvent(new Event('practice-result', {bubbles: true}));
      reveal(result);
    } catch {
      if (!answerForm.hasAttribute('data-draft')) location.replace(location.href);
      else showError('未能确认提交结果，请检查网络和学习记录后再试。');
    } finally {
      pending = false;
      if (answerForm.hasAttribute('data-draft')) controls.forEach(el => { el.disabled = false; });
    }
  });
}
const exam = document.querySelector('form[data-exam]');
if (exam) {
  const cards = [...exam.querySelectorAll('.question-card')];
  const sheet = document.querySelector('#exam-sheet');
  const previous = document.querySelector('[data-exam-step="-1"]');
  const next = document.querySelector('[data-exam-step="1"]');
  const hashIndex = () => Math.max(0, cards.findIndex(card => '#' + card.id === location.hash));
  let current = hashIndex();
  function showQuestion(index, navigate = false) {
    current = Math.max(0, Math.min(index, cards.length - 1));
    exam.classList.toggle('paged-exam', mobile.matches);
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
      const done = [...card.querySelectorAll('input:checked,textarea')].some(input => input.value.trim());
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
    exam.addEventListener('submit', () => { submitted = true; });
    tick();
    setInterval(tick, 1000);
  }
}
