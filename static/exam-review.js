(() => {
  'use strict';

  const examForm = document.querySelector('form[data-exam]');
  if (examForm) guardSubmit(examForm);

  const result = document.querySelector('.exam-result');
  if (result) initReview(result);

  function guardSubmit(form) {
    const cards = [...form.querySelectorAll('.question-card')];
    const dialog = document.querySelector('#exam-confirm');
    let allowSubmit = false;

    const answered = card => [...card.querySelectorAll('input:checked, textarea')]
      .some(input => input.value.trim());

    function status() {
      let done = 0;
      let firstUnanswered = -1;
      cards.forEach((card, index) => {
        if (answered(card)) done += 1;
        else if (firstUnanswered < 0) firstUnanswered = index;
      });
      return {
        total: cards.length,
        answered: done,
        unanswered: cards.length - done,
        firstUnanswered,
      };
    }

    function jumpTo(index) {
      const card = cards[index];
      if (!card) return;
      const reveal = () => {
        const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
        card.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
        card.querySelector('input, textarea')?.focus({ preventScroll: true });
      };
      const hash = '#' + card.id;
      if (location.hash !== hash) {
        window.addEventListener('hashchange', () => requestAnimationFrame(reveal), { once: true });
        location.hash = hash;
      } else {
        requestAnimationFrame(reveal);
      }
    }

    if (!dialog || typeof dialog.showModal !== 'function') {
      document.addEventListener('submit', event => {
        if (event.target !== form || !event.submitter || allowSubmit) return;
        const state = status();
        if (state.unanswered && !window.confirm(`还有 ${state.unanswered} 题未作答，未作答按错误计分。仍要交卷吗？`)) {
          event.preventDefault();
          if (state.firstUnanswered >= 0) jumpTo(state.firstUnanswered);
        }
      }, true);
      return;
    }

    const answeredPill = dialog.querySelector('#exam-confirm-answered');
    const unansweredPill = dialog.querySelector('#exam-confirm-unanswered');
    const note = dialog.querySelector('#exam-confirm-note');
    const jumpButton = dialog.querySelector('[data-confirm-jump]');

    function openConfirm() {
      if (dialog.open) return;
      const state = status();
      answeredPill.textContent = `已答 ${state.answered} 题`;
      unansweredPill.textContent = `未答 ${state.unanswered} 题`;
      unansweredPill.classList.toggle('is-zero', state.unanswered === 0);
      if (state.unanswered) {
        note.textContent = `还有 ${state.unanswered} 题未作答，未作答按错误计分。`;
        note.classList.add('is-warning');
        jumpButton.hidden = false;
        jumpButton.textContent = `跳到第一道未答（第 ${state.firstUnanswered + 1} 题）`;
      } else {
        note.textContent = '所有题目均已作答。';
        note.classList.remove('is-warning');
        jumpButton.hidden = true;
      }
      dialog.showModal();
      dialog.querySelector('[data-confirm-cancel]')?.focus();
    }

    // Capture phase on document runs before app.js's form listener, so
    // event.defaultPrevented is visible there. Auto-submit from the countdown
    // uses requestSubmit() without a submitter and is never intercepted.
    document.addEventListener('submit', event => {
      if (event.target !== form || event.defaultPrevented) return;
      if (allowSubmit || !event.submitter) return;
      event.preventDefault();
      const sheet = document.querySelector('#exam-sheet');
      if (sheet?.open) sheet.close();
      openConfirm();
    }, true);

    dialog.querySelector('[data-confirm-cancel]').addEventListener('click', () => dialog.close());
    dialog.querySelector('[data-confirm-jump]').addEventListener('click', () => {
      const state = status();
      dialog.close();
      if (state.firstUnanswered >= 0) jumpTo(state.firstUnanswered);
    });
    dialog.querySelector('[data-confirm-submit]').addEventListener('click', () => {
      dialog.close();
      allowSubmit = true;
      try {
        form.requestSubmit();
      } finally {
        allowSubmit = false;
      }
    });
    dialog.addEventListener('click', event => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside = event.clientX >= rect.left && event.clientX <= rect.right
        && event.clientY >= rect.top && event.clientY <= rect.bottom;
      if (!inside) dialog.close();
    });
  }

  function initReview(root) {
    const toggle = root.querySelector('[data-review-only-wrong]');
    if (!toggle) return;
    const summary = root.querySelector('#review-summary');
    const cards = [...root.querySelectorAll('.question-card[data-result]')];
    const total = cards.length;
    const wrong = cards.filter(card => card.dataset.result === 'wrong').length;

    function update() {
      const only = toggle.checked;
      root.classList.toggle('only-wrong', only);
      if (!summary) return;
      if (!wrong) summary.textContent = '全部答对，没有错题';
      else if (only) summary.textContent = `仅显示错题 ${wrong} / ${total} 题`;
      else summary.textContent = `共 ${total} 题，其中错题 ${wrong} 题`;
    }

    toggle.addEventListener('change', update);
    update();
  }
})();
