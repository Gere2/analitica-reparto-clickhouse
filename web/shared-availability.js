'use strict';
// Only the public build includes this notice. No page in this flow can start a load.
(() => {
  if (self !== top) return;
  const notice = document.createElement('aside');
  notice.className = 'host-notice';
  notice.setAttribute('aria-label', 'Live server status');
  notice.hidden = true;
  notice.innerHTML = '<div role="status"><strong>Live data unavailable</strong><span>Check the host connection or continue with the slides.</span></div>' +
    '<nav aria-label="Presentation materials"><a href="/presentacion">Open slides</a><a href="/ensayo">Speaker notes</a><button type="button">Retry</button></nav>';
  document.body.append(notice);
  const retry = notice.querySelector('button');
  let pending = false, timer;
  async function check() {
    if (pending || document.hidden) return;
    clearTimeout(timer);
    pending = true;
    retry.disabled = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      for (const endpoint of ['status', 'operations']) {
        const response = await fetch('/api/' + endpoint, {cache:'no-store', signal:controller.signal});
        if (!response.ok) throw Error();
        const data = await response.json();
        if (!data || data.error || (endpoint === 'status' ? data.transport !== 'kafka' : !Array.isArray(data.couriers))) throw Error();
      }
      notice.hidden = true;
    } catch {
      notice.hidden = false;
    } finally {
      clearTimeout(timeout);
      pending = false;
      retry.disabled = false;
      timer = setTimeout(check, notice.hidden ? 60000 : 30000);
    }
  }
  retry.addEventListener('click', check);
  document.addEventListener('visibilitychange', check);
  window.addEventListener('online', check);
  check();
})();
