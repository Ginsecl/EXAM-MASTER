(() => {
  const languages = new Map(Object.entries({
    java: 'Java', python: 'Python', c: 'C', cpp: 'C++', sql: 'SQL', html: 'HTML',
    css: 'CSS', javascript: 'JavaScript', xml: 'XML', bash: 'Bash', text: '纯文本'
  }));

  function element(tag, name, text = '') {
    const node = document.createElement(tag);
    node.className = name;
    node.textContent = text;
    return node;
  }

  async function copyCode(text) {
    if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
    // LAN deployments over HTTP may not expose the Clipboard API.
    const field = element('textarea', 'sr-only');
    field.value = text;
    document.body.append(field);
    try {
      field.select();
      if (!document.execCommand('copy')) throw new Error('Clipboard unavailable');
    } finally {
      field.remove();
    }
  }

  function codeBlock({text, language}) {
    const block = element('span', 'code-block');
    const bar = element('span', 'code-bar');
    const wrap = element('button', 'code-wrap', '换行');
    const copy = element('button', 'code-copy', '复制');
    wrap.type = copy.type = 'button';
    wrap.setAttribute('aria-pressed', 'false');
    copy.setAttribute('aria-live', 'polite');
    bar.append(element('span', 'code-language', languages.get(language) || language), wrap, copy);
    const code = element('code', 'code-body', text);
    code.tabIndex = 0;
    // Only pass a known, explicit grammar. Unknown languages remain text nodes.
    if (language !== 'text' && window.hljs?.getLanguage(language)) {
      code.classList.add('language-' + language);
      window.hljs.highlightElement(code);
    }
    wrap.onclick = event => {
      event.preventDefault();
      wrap.setAttribute('aria-pressed', String(code.classList.toggle('wrapped')));
    };
    copy.onclick = async event => {
      event.preventDefault();
      try {
        await copyCode(text);
        copy.textContent = '已复制';
      } catch {
        copy.textContent = '请手动复制';
      }
      setTimeout(() => { copy.textContent = '复制'; }, 1800);
    };
    block.append(bar, code);
    return block;
  }

  function render(target, source) {
    target.replaceChildren();
    for (const part of parseQuestionCode(source)) {
      if (part.language) target.append(codeBlock(part));
      else if (part.inline) target.append(element('code', 'inline-code', part.text));
      else target.append(part.text);
    }
  }

  function renderQuestions(root) {
    root.querySelectorAll('.question-stem, .option-content, .explanation p').forEach(node => {
      if (node.textContent.includes('`')) render(node, node.textContent);
    });
  }
  renderQuestions(document);
  document.addEventListener('practice-result', event => renderQuestions(event.target));
  document.querySelectorAll('.question-title, .route-row > span:first-child').forEach(node => {
    if (!node.textContent.includes('`')) return;
    node.textContent = parseQuestionCode(node.textContent).map(part =>
      part.language ? `[${languages.get(part.language) || part.language} 代码]` : part.text
    ).join('');
  });

  const tools = document.querySelector('.code-tools');
  if (!tools) return;
  const language = tools.querySelector('select');
  for (const [value, label] of languages) language.add(new Option(label, value));
  const preview = tools.querySelector('.code-preview');
  const toggle = tools.querySelector('.toggle-preview');
  const inline = tools.querySelector('.insert-inline');
  let active;
  function update() {
    const selection = active.value.slice(active.selectionStart, active.selectionEnd);
    inline.disabled = /[\n`]/.test(selection);
    if (!preview.hidden) render(preview, active.value || '暂无内容');
  }
  function activate(field) {
    if (active === field) return;
    active = field;
    field.closest('label').after(tools);
    tools.hidden = false;
    update();
  }
  for (const field of document.querySelectorAll('.editor-panel textarea')) {
    field.addEventListener('focus', () => activate(field));
    field.addEventListener('input', update);
    field.addEventListener('selectionchange', () => {
      if (field === active) inline.disabled = /[\n`]/.test(field.value.slice(field.selectionStart, field.selectionEnd));
    });
  }
  activate(document.querySelector('textarea[name=stem]'));
  toggle.onclick = () => {
    preview.hidden = !preview.hidden;
    toggle.setAttribute('aria-expanded', String(!preview.hidden));
    toggle.textContent = preview.hidden ? '预览' : '收起';
    update();
  };
  function insert(block) {
    const {selectionStart: start, selectionEnd: end, value} = active;
    const selected = value.slice(start, end) || '代码';
    const before = start && value[start - 1] !== '\n' ? '\n' : '';
    const after = end < value.length && value[end] !== '\n' ? '\n' : '';
    const prefix = block ? before + '```' + language.value + '\n' : '`';
    const suffix = block ? '\n```' + after : '`';
    active.setRangeText(prefix + selected + suffix, start, end);
    active.focus();
    active.setSelectionRange(start + prefix.length, start + prefix.length + selected.length);
    active.dispatchEvent(new Event('input', {bubbles: true}));
  }
  inline.onclick = () => insert(false);
  tools.querySelector('.insert-block').onclick = () => insert(true);
})();
