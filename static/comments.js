(() => {
  'use strict';

  async function updatePanel(panel, url, options) {
    if (panel.hasAttribute('aria-busy')) return;
    panel.setAttribute('aria-busy', 'true');
    const field = panel.querySelector('textarea');
    const draft = field?.value;
    const buttons = panel.querySelectorAll('button');
    buttons.forEach(button => { button.disabled = true; });
    try {
      const response = await fetch(url, options);
      if (!response.ok) throw new Error('评论请求失败，状态码 ' + response.status);
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const discussion = page.querySelector('.discussion');
      if (!discussion) throw new Error('没有收到评论内容，请确认登录状态');
      if (field && (!options.body?.has('body') || field.value !== draft)) {
        discussion.querySelector('textarea').value = field.value;
      }
      panel.replaceChildren(discussion);
    } catch (error) {
      console.error('评论请求失败', {url, error});
      if (panel.querySelector('.discussion')) {
        notifyPractice('未能确认评论状态，请刷新后检查。');
      } else {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'button';
        retry.textContent = '评论加载失败，点击重试';
        retry.onclick = () => updatePanel(panel, url, options);
        panel.replaceChildren(retry);
      }
    } finally {
      panel.removeAttribute('aria-busy');
      buttons.forEach(button => { button.disabled = false; });
    }
  }

  // 长试卷只加载视口附近的评论，翻题和筛选错题时按需加载。
  const visible = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const panel = entry.target;
      visible.unobserve(panel);
      updatePanel(panel, panel.dataset.comments, {});
    }
  }, {rootMargin: '300px'});

  function syncPanel(card) {
    const panel = card.closest('.study-layout')?.querySelector('[data-comments]') ||
      card.querySelector('[data-comments]');
    if (!panel) return;
    panel.hidden = !card.closest('.exam-result') && !hasAnswer(card);
    if (panel.hidden || panel.childElementCount) return;
    if (card.closest('#exam-paper')) visible.observe(panel);
    else updatePanel(panel, panel.dataset.comments, {});
  }

  function initPanels(root) {
    root.querySelectorAll('.question-card').forEach(syncPanel);
  }

  initPanels(document);
  document.addEventListener('practice-result', event => initPanels(event.target));
  document.addEventListener('input', event => {
    if (event.target.closest('.answer-options')) syncPanel(event.target.closest('.question-card'));
  });
  document.addEventListener('submit', event => {
    const form = event.target;
    const panel = form.closest('[data-comments]');
    if (!panel || event.defaultPrevented) return;
    event.preventDefault();
    updatePanel(panel, form.action, {
      method: 'POST', body: new FormData(form), headers: {'X-Comment-Panel': '1'}
    });
  });
  document.addEventListener('click', event => {
    const link = event.target.closest('[data-comments] nav a');
    if (!link) return;
    event.preventDefault();
    updatePanel(link.closest('[data-comments]'), link.href, {});
  });
})();
