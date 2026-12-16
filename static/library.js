(() => {
  'use strict';
  const page = document.querySelector('.library-page');
  if (!page) return;

  const storage = {
    get(key) { try { return sessionStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { sessionStorage.setItem(key, value); } catch { /* Storage unavailable. */ } },
    remove(key) { try { sessionStorage.removeItem(key); } catch { /* Storage unavailable. */ } },
  };
  const MARK_KEY = 'em:library:return';
  const currentUrl = () => location.pathname + location.search;
  const scrollKey = () => 'em:library:scroll:' + currentUrl();
  const currentY = () => Math.max(0, Math.round(window.scrollY || window.pageYOffset || 0));

  const saveScroll = () => storage.set(scrollKey(), String(currentY()));
  const saveMark = () => {
    saveScroll();
    storage.set(MARK_KEY, JSON.stringify({ url: currentUrl(), y: currentY() }));
  };

  // Remember the list position while scrolling, throttled to one write per frame.
  let ticking = false;
  window.addEventListener('scroll', () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => { ticking = false; saveScroll(); });
  }, { passive: true });
  window.addEventListener('pagehide', saveScroll);

  // Leaving for a question, practice or edit page: remember where to return.
  const isDetailPath = path => /^\/(question|practice)(\/|$)/.test(path)
    || /^\/questions\/.+\/edit$/.test(path)
    || path === '/questions/new';
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!link || link.target === '_blank' || link.hasAttribute('download')) return;
    let url;
    try { url = new URL(link.getAttribute('href'), location.href); } catch { return; }
    if (url.origin !== location.origin || !isDetailPath(url.pathname)) return;
    saveMark();
  }, true);

  // Favorite / tag forms post back to the same list URL; keep the scroll position too.
  document.querySelectorAll('.library-page form').forEach(form => {
    if (form.querySelector('input[name="next"]')) form.addEventListener('submit', saveMark);
  });

  function restoreScroll(forceSaved) {
    let y = null;
    const raw = storage.get(MARK_KEY);
    if (raw) {
      try {
        const mark = JSON.parse(raw);
        if (mark && mark.url === currentUrl() && Number.isFinite(Number(mark.y))) y = Number(mark.y);
      } catch { /* Ignore malformed mark. */ }
      storage.remove(MARK_KEY);
    }
    if (y === null) {
      let backForward = forceSaved;
      if (!backForward) {
        try {
          const nav = performance.getEntriesByType('navigation')[0];
          backForward = nav?.type === 'back_forward';
        } catch { /* Navigation timing unavailable. */ }
      }
      if (backForward) {
        const saved = storage.get(scrollKey());
        if (saved !== null && Number.isFinite(Number(saved))) y = Number(saved);
      }
    }
    if (y !== null && y > 0) {
      requestAnimationFrame(() => requestAnimationFrame(() => window.scrollTo(0, y)));
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => restoreScroll(false));
  else restoreScroll(false);
  window.addEventListener('pageshow', event => { if (event.persisted) restoreScroll(true); });

  // Subtle hint when filter controls changed but not submitted yet.
  document.querySelectorAll('.library-filters').forEach(form => {
    const submit = form.querySelector('.filter-submit');
    if (!submit) return;
    const serialize = () => [...new FormData(form).entries()].map(([key, value]) => key + '=' + value).join('&');
    const baseline = serialize();
    const sync = () => submit.classList.toggle('is-dirty', serialize() !== baseline);
    form.querySelectorAll('input, select').forEach(control => {
      if (control.disabled) return;
      control.addEventListener('change', sync);
      control.addEventListener('input', sync);
    });
    sync();
  });
})();
