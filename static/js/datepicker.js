// PhytoScan · datepicker.js
// A date-and-time range picker drawn inside the page. The browser's own
// date-time popup opens outside the app's column and cannot be styled, so this
// one opens as a panel under its two fields, in the app's colours and language.
//
// Values are local time as "YYYY-MM-DDTHH:MM"; '' means that end is open.

function rangePicker({ from, to, panel, onChange }) {
  const ends = { from, to };
  let active = null;     // 'from' or 'to' while the panel is open
  let month = null;      // the first day of the month on show

  const t = s => (window.PhytoI18n ? PhytoI18n.t(s) : s);
  const locale = () => (window.PhytoI18n && PhytoI18n.current() === 'ms' ? 'ms-MY' : 'en-GB');
  const pad = n => String(n).padStart(2, '0');
  const dayKey = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = v => (v ? new Date(v) : null);          // no zone: read as local time
  const get = end => ends[end].dataset.value || '';
  const other = end => (end === 'from' ? 'to' : 'from');

  function showLabel(end) {
    const d = parse(get(end));
    const thisYear = d && d.getFullYear() === new Date().getFullYear();   // the year only when it is not this one
    const text = d
      ? d.toLocaleString(locale(), { day: 'numeric', month: 'short', ...(thisYear ? {} : { year: 'numeric' }),
                                     hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
      : t(end === 'from' ? 'Any start' : 'Any end');
    ends[end].querySelector('.dp-text').textContent = text;
    ends[end].title = d ? text : '';
    ends[end].classList.toggle('dp-empty', !d);
  }

  /** Set one end. Returns true when the other end moved to keep the range the right way round. */
  function set(end, value) {
    ends[end].dataset.value = value;
    let moved = false;
    if (get('from') && get('to') && get('from') > get('to')) {
      ends[other(end)].dataset.value = value;
      moved = true;
    }
    showLabel('from');
    showLabel('to');
    onChange();
    return moved;
  }

  function chosenTime() {
    const value = get(active);
    if (value) return value.slice(11, 16).split(':');
    return active === 'from' ? ['00', '00'] : ['23', '59'];   // a whole day by default
  }

  function render(focus) {
    const loc = locale();
    const chosen = get(active).slice(0, 10);
    const lo = active === 'to' ? get('from').slice(0, 10) : '';
    const hi = active === 'from' ? get('to').slice(0, 10) : '';
    const today = dayKey(new Date());
    const [hh, mm] = chosenTime();

    const lead = month.getDay();                                   // weeks start on Sunday
    const days = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
    const cells = Math.ceil((lead + days) / 7) * 7;
    let grid = '';
    for (let i = 0; i < 7; i++) {                                  // 1 Nov 2026 was a Sunday
      const wd = new Date(2026, 10, 1 + i).toLocaleDateString(loc, { weekday: 'narrow' });
      grid += `<span class="dp-wd" aria-hidden="true">${wd}</span>`;
    }
    for (let i = 0; i < cells; i++) {
      const d = new Date(month.getFullYear(), month.getMonth(), 1 - lead + i);
      const k = dayKey(d);
      const cls = ['dp-day', d.getMonth() !== month.getMonth() ? 'out' : '', k === today ? 'today' : '']
        .filter(Boolean).join(' ');
      const off = (lo && k < lo) || (hi && k > hi);
      grid += `<button type="button" class="${cls}" data-day="${k}" aria-pressed="${k === chosen}"
        aria-label="${d.toLocaleDateString(loc, { dateStyle: 'full' })}"${off ? ' disabled' : ''}>${d.getDate()}</button>`;
    }
    const options = (n, sel) => Array.from({ length: n }, (_, i) =>
      `<option value="${pad(i)}"${pad(i) === sel ? ' selected' : ''}>${pad(i)}</option>`).join('');

    panel.innerHTML = `
      <div class="dp-head">
        <button type="button" class="dp-nav" data-step="-1" aria-label="${t('Previous month')}">
          <i class="ph-bold ph-caret-left" aria-hidden="true"></i></button>
        <div class="dp-title" translate="no" aria-live="polite">${month.toLocaleDateString(loc, { month: 'long', year: 'numeric' })}</div>
        <button type="button" class="dp-nav" data-step="1" aria-label="${t('Next month')}">
          <i class="ph-bold ph-caret-right" aria-hidden="true"></i></button>
      </div>
      <div class="dp-grid" translate="no">${grid}</div>
      <div class="dp-foot">
        <div class="dp-time" role="group" aria-label="${t('Time')}">
          <span>${t('Time')}</span>
          <span class="select-wrap"><select data-part="h" aria-label="${t('Hour')}" translate="no">${options(24, hh)}</select></span>
          <span aria-hidden="true">:</span>
          <span class="select-wrap"><select data-part="m" aria-label="${t('Minute')}" translate="no">${options(60, mm)}</select></span>
        </div>
        <button type="button" class="dp-link" data-act="clear">${t('Clear')}</button>
        <button type="button" class="btn btn-primary dp-done" data-act="done">${t('Done')}</button>
      </div>`;
    if (focus) panel.querySelector(focus)?.focus();
  }

  function open(end) {
    if (active === end) { close(); return; }
    active = end;
    const start = parse(get(end)) || parse(get(other(end))) || new Date();
    month = new Date(start.getFullYear(), start.getMonth(), 1);
    ends.from.setAttribute('aria-expanded', String(end === 'from'));
    ends.to.setAttribute('aria-expanded', String(end === 'to'));
    panel.hidden = false;
    showLabel('from');                   // in case the language changed since they were written
    showLabel('to');
    render();
    panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' });   // the time and Done can sit below the fold
  }

  function close() {
    active = null;
    panel.hidden = true;
    ends.from.setAttribute('aria-expanded', 'false');
    ends.to.setAttribute('aria-expanded', 'false');
  }

  ends.from.addEventListener('click', () => open('from'));
  ends.to.addEventListener('click', () => open('to'));

  panel.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || b.disabled || !active) return;
    if (b.dataset.step) {
      month.setMonth(month.getMonth() + Number(b.dataset.step));
      render(`[data-step="${b.dataset.step}"]`);
    } else if (b.dataset.day) {
      set(active, `${b.dataset.day}T${chosenTime().join(':')}`);
      const [y, m] = b.dataset.day.split('-').map(Number);
      month = new Date(y, m - 1, 1);                                // a day from the next month turns the page
      render(`[data-day="${b.dataset.day}"]`);
    } else if (b.dataset.act === 'clear') {
      set(active, '');
      render('[data-act="clear"]');
    } else if (b.dataset.act === 'done') {
      const end = active;
      close();
      ends[end].focus();
    }
  });

  panel.addEventListener('change', e => {
    const part = e.target.dataset.part;
    const day = get(active).slice(0, 10);
    if (!part || !day) return;                    // a time with no day yet waits for the day
    const h = panel.querySelector('[data-part="h"]').value;
    const m = panel.querySelector('[data-part="m"]').value;
    if (!/^\d\d$/.test(h) || !/^\d\d$/.test(m)) return;
    if (set(active, `${day}T${h}:${m}`)) render(`[data-part="${part}"]`);
  });

  panel.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || !active) return;
    const end = active;
    close();
    ends[end].focus();
  });

  document.addEventListener('click', e => {
    if (active && !panel.contains(e.target) && !from.contains(e.target) && !to.contains(e.target)
        && document.contains(e.target)) close();
  });

  showLabel('from');
  showLabel('to');
  return { value: get, close };
}
