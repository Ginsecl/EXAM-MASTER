(() => {
  if (window.__examMasterCodeUiReady) return;
  window.__examMasterCodeUiReady = true;

  const languages = new Map(Object.entries({
    java: 'Java', python: 'Python', c: 'C', cpp: 'C++', sql: 'SQL', html: 'HTML',
    css: 'CSS', javascript: 'JavaScript', xml: 'XML', bash: 'Bash', text: '纯文本'
  }));
  const WRAP_KEY = 'exam-master.code-wrap';
  const LINES_KEY = 'exam-master.code-lines';
  const QUESTION_SELECTOR = '.question-stem, .option-content, .explanation p';
  const TITLE_SELECTOR = '.question-title, .route-row > span:first-child';

  function readPreference(key) {
    try { return localStorage.getItem(key) === '1'; } catch { return false; }
  }

  function writePreference(key, value) {
    try { localStorage.setItem(key, value ? '1' : '0'); } catch { /* Storage may be unavailable. */ }
  }

  let wrapPreferred = readPreference(WRAP_KEY);
  let linesPreferred = readPreference(LINES_KEY);

  function element(tag, name, text = '') {
    const node = document.createElement(tag);
    node.className = name;
    node.textContent = text;
    return node;
  }

  function button(name, label) {
    const node = element('button', name, label);
    node.type = 'button';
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

  const blocks = new WeakMap();
  let fullscreen = null;
  let alignFrame = 0;
  const resizeObserver = typeof ResizeObserver === 'function'
    ? new ResizeObserver(() => scheduleAlign())
    : null;

  function syncWrapped(block, on) {
    const state = blocks.get(block);
    if (!state) return;
    state.code.classList.toggle('wrapped', on);
    state.wrap.setAttribute('aria-pressed', String(on));
  }

  function applyWrapPreference() {
    document.querySelectorAll('.code-block').forEach(block => {
      syncWrapped(block, wrapPreferred);
      const state = blocks.get(block);
      if (state?.gutter && !state.gutter.hidden && block.isConnected) alignGutter(state);
    });
    scheduleAlign();
  }

  function buildGutter(text) {
    // Auxiliary gutter lives beside the code, never inside it: copying and
    // syntax-highlight markup stay untouched and the text is not selectable.
    const gutter = element('span', 'code-lines');
    gutter.setAttribute('aria-hidden', 'true');
    const count = text.split('\n').length;
    for (let line = 1; line <= count; line++) {
      if (line > 1) gutter.append('\n');
      gutter.append(element('span', 'code-line-number', String(line)));
    }
    return gutter;
  }

  // Wrapped logical lines occupy several visual rows; size each gutter row to
  // the matching code line so the auxiliary numbers never drift.
  function alignGutter(state) {
    const {code, gutter, text} = state;
    if (!gutter || gutter.hidden || !gutter.isConnected || !code.isConnected) return;
    const numbers = gutter.querySelectorAll('.code-line-number');
    const lines = text.split('\n');
    if (!numbers.length || numbers.length !== lines.length) return;
    const style = getComputedStyle(code);
    const lineHeight = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.65 || 20;
    let heights = null;
    if (typeof document.createTreeWalker === 'function' && typeof document.createRange === 'function') {
      try {
        const walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT);
        const nodes = [];
        let total = 0;
        while (walker.nextNode()) {
          const node = walker.currentNode;
          nodes.push({node, start: total, end: total + node.data.length});
          total += node.data.length;
        }
        if (nodes.length) {
          const locate = offset => {
            if (offset <= 0) return {node: nodes[0].node, offset: 0};
            for (const entry of nodes) {
              if (offset <= entry.end) {
                return {node: entry.node, offset: Math.min(entry.node.data.length, Math.max(0, offset - entry.start))};
              }
            }
            const last = nodes[nodes.length - 1];
            return {node: last.node, offset: last.node.data.length};
          };
          const measured = [];
          let cursor = 0;
          for (const line of lines) {
            const end = cursor + line.length;
            let rows = 1;
            if (line.length) {
              const start = locate(cursor);
              const stop = locate(end);
              const range = document.createRange();
              range.setStart(start.node, start.offset);
              range.setEnd(stop.node, stop.offset);
              const tops = [];
              for (const rect of range.getClientRects()) {
                if (rect.width > 0 || rect.height > 0) tops.push(rect.top);
              }
              if (tops.length) {
                tops.sort((a, b) => a - b);
                let last = -Infinity;
                rows = 0;
                for (const top of tops) {
                  if (top - last > lineHeight * 0.5) {
                    rows++;
                    last = top;
                  }
                }
                if (!rows) rows = 1;
              }
            }
            measured.push(rows * lineHeight);
            cursor = end + 1;
          }
          heights = measured;
        }
      } catch { heights = null; }
    }
    numbers.forEach((node, index) => {
      node.style.height = heights ? heights[index] + 'px' : '';
    });
  }

  function scheduleAlign() {
    if (alignFrame || typeof requestAnimationFrame !== 'function') return;
    alignFrame = requestAnimationFrame(() => {
      alignFrame = 0;
      document.querySelectorAll('.code-block.numbered').forEach(block => {
        const state = blocks.get(block);
        if (state) alignGutter(state);
      });
    });
  }

  function syncNumbered(block, on) {
    const state = blocks.get(block);
    if (!state) return;
    block.classList.toggle('numbered', on);
    state.lines.setAttribute('aria-pressed', String(on));
    if (on && !state.gutter) {
      state.gutter = buildGutter(state.text);
      state.scroll.insertBefore(state.gutter, state.code);
    }
    if (state.gutter) state.gutter.hidden = !on;
    if (on) {
      if (block.isConnected) alignGutter(state);
      else scheduleAlign();
    }
  }

  function applyLinesPreference() {
    document.querySelectorAll('.code-block').forEach(block => syncNumbered(block, linesPreferred));
  }

  function setFullscreen(state, on) {
    if (on) {
      if (fullscreen && fullscreen !== state) setFullscreen(fullscreen, false);
      state.block.classList.add('is-fullscreen');
      state.fsButton.setAttribute('aria-pressed', 'true');
      state.fsButton.textContent = '退出全屏';
      document.body.classList.add('code-fullscreen-open');
      fullscreen = state;
      state.code.focus({preventScroll: true});
    } else if (fullscreen === state) {
      state.block.classList.remove('is-fullscreen');
      state.fsButton.setAttribute('aria-pressed', 'false');
      state.fsButton.textContent = '全屏';
      document.body.classList.remove('code-fullscreen-open');
      fullscreen = null;
      if (state.fsButton.isConnected) state.fsButton.focus({preventScroll: true});
    }
    if (state.gutter && !state.gutter.hidden && state.block.isConnected) alignGutter(state);
    scheduleAlign();
  }

  function codeBlock({text, language}) {
    const block = element('span', 'code-block');
    const bar = element('span', 'code-bar');
    const lines = button('code-lines-toggle', '行号');
    const wrap = button('code-wrap', '换行');
    const fsButton = button('code-fullscreen', '全屏');
    const copy = button('code-copy', '复制');
    lines.setAttribute('aria-pressed', 'false');
    lines.title = '显示辅助行号（不会复制）';
    wrap.setAttribute('aria-pressed', 'false');
    fsButton.setAttribute('aria-pressed', 'false');
    copy.setAttribute('aria-live', 'polite');
    bar.append(element('span', 'code-language', languages.get(language) || language), lines, wrap, fsButton, copy);
    const code = element('code', 'code-body', text);
    code.tabIndex = 0;
    // Only pass a known, explicit grammar. Unknown languages remain text nodes.
    if (language !== 'text' && window.hljs?.getLanguage(language)) {
      code.classList.add('language-' + language);
      window.hljs.highlightElement(code);
    }
    const scroll = element('span', 'code-scroll');
    scroll.append(code);
    const state = {block, code, scroll, wrap, lines, fsButton, text, gutter: null};
    blocks.set(block, state);
    resizeObserver?.observe(code);
    if (wrapPreferred) syncWrapped(block, true);
    if (linesPreferred) syncNumbered(block, true);
    scheduleAlign();

    lines.onclick = event => {
      event.preventDefault();
      event.stopPropagation();
      linesPreferred = !block.classList.contains('numbered');
      writePreference(LINES_KEY, linesPreferred);
      applyLinesPreference();
    };
    wrap.onclick = event => {
      event.preventDefault();
      event.stopPropagation();
      wrapPreferred = !code.classList.contains('wrapped');
      writePreference(WRAP_KEY, wrapPreferred);
      applyWrapPreference();
    };
    fsButton.onclick = event => {
      event.preventDefault();
      event.stopPropagation();
      setFullscreen(state, !block.classList.contains('is-fullscreen'));
    };
    copy.onclick = async event => {
      event.preventDefault();
      event.stopPropagation();
      try {
        await copyCode(text);
        copy.textContent = '已复制';
      } catch {
        copy.textContent = '请手动复制';
      }
      setTimeout(() => { copy.textContent = '复制'; }, 1800);
    };
    // Toolbar clicks must never reach or activate an enclosing answer <label>.
    bar.addEventListener('click', event => {
      event.preventDefault();
      event.stopPropagation();
    });
    // The code area (and the fullscreen overlay, which may sit inside a label)
    // must not toggle the option radio/checkbox either.
    block.addEventListener('click', event => {
      if (block.classList.contains('is-fullscreen') || event.target.closest('.code-body')) {
        event.preventDefault();
        event.stopPropagation();
      }
    });
    block.append(bar, scroll);
    return block;
  }

  function render(target, source) {
    if (fullscreen && target.contains(fullscreen.block)) setFullscreen(fullscreen, false);
    target.replaceChildren();
    for (const part of parseQuestionCode(source)) {
      if (part.language) {
        const block = codeBlock(part);
        target.append(block);
        const state = blocks.get(block);
        if (state?.gutter && !state.gutter.hidden) alignGutter(state);
      } else if (part.inline) target.append(element('code', 'inline-code', part.text));
      else target.append(part.text);
    }
  }

  function renderQuestions(root) {
    if (fullscreen && !fullscreen.block.isConnected) setFullscreen(fullscreen, false);
    if (!root || typeof root.querySelectorAll !== 'function') return;
    const nodes = [];
    if (root.nodeType === 1 && root.matches?.(QUESTION_SELECTOR)) nodes.push(root);
    root.querySelectorAll(QUESTION_SELECTOR).forEach(node => nodes.push(node));
    for (const node of nodes) {
      if (node.dataset.codeRendered === '1') continue;
      if (node.closest('.code-block')) continue;
      const owner = node.closest(QUESTION_SELECTOR);
      if (owner && owner !== node) continue;
      if (node.querySelector('.code-block')) {
        node.dataset.codeRendered = '1';
        continue;
      }
      if (!node.textContent.includes('`')) continue;
      node.dataset.codeRendered = '1';
      render(node, node.textContent);
    }
  }

  function formatTitles(root) {
    if (!root || typeof root.querySelectorAll !== 'function') return;
    const nodes = [];
    if (root.nodeType === 1 && root.matches?.(TITLE_SELECTOR)) nodes.push(root);
    root.querySelectorAll(TITLE_SELECTOR).forEach(node => nodes.push(node));
    for (const node of nodes) {
      if (node.dataset.codeTitleDone === '1') continue;
      if (!node.textContent.includes('`')) continue;
      node.dataset.codeTitleDone = '1';
      node.textContent = parseQuestionCode(node.textContent).map(part =>
        part.language ? `[${languages.get(part.language) || part.language} 代码]` : part.text
      ).join('');
    }
  }

  renderQuestions(document);
  formatTitles(document);
  document.addEventListener('practice-result', event => {
    renderQuestions(event.target);
    formatTitles(event.target);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && fullscreen) setFullscreen(fullscreen, false);
  });
  window.addEventListener('resize', scheduleAlign);
  document.fonts?.ready?.then(scheduleAlign, () => {});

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
