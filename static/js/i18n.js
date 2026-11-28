// PhytoScan interface translation.
//
// The app is written in English. When another language is chosen, this
// replaces each piece of English text on the page (and placeholders, labels,
// tooltips and confirmation dialogs) with its translation from
// /static/i18n/<lang>.json, including content added later. Text it does not
// know stays in English. Quotes from sources (blockquote.quote), note text,
// and anything marked translate="no" are never touched.
(function () {
  'use strict';
  const KEY = 'phytoscan.lang';
  const PICK = 'phytoscan.lang.picked';      // chosen before signing in: becomes the account's
  const UI = ['en', 'ms'];                     // languages the interface itself is translated into
  const SKIP = 'script,style,textarea,blockquote.quote,.note-body,.ai-list,[translate="no"]';
  const ATTRS = ['placeholder', 'aria-label', 'title'];
  let lang = 'en', choice = 'en', dict = null, pats = [], frags = {}, observer = null;
  const store = (k, v) => { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (e) { /* optional */ } };
  const read = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };

  const norm = s => s.replace(/\s+/g, ' ').trim();
  const lowerFirst = s => s.charAt(0).toLowerCase() + s.slice(1);
  const upperFirst = s => s.charAt(0).toUpperCase() + s.slice(1);

  function tx(t, isPart) {
    if (!t) return null;
    if (Object.prototype.hasOwnProperty.call(dict, t)) return dict[t];
    if (isPart && Object.prototype.hasOwnProperty.call(frags, t)) return frags[t];
    const up = upperFirst(t);
    if (up !== t && Object.prototype.hasOwnProperty.call(dict, up)) return lowerFirst(dict[up]);
    for (const [re, rep] of pats) {
      const m = t.match(re);
      if (m) {
        return rep.replace(/\$(\d)/g, (_, i) => {
          const g = m[Number(i)] || '';
          const r = g.length < t.length ? tx(g, true) : null;
          return r == null ? g : r;
        });
      }
    }
    return null;
  }

  function translateText(node) {
    const raw = node.nodeValue;
    if (!raw || !/[A-Za-z]/.test(raw)) return;
    const p = node.parentElement;
    if (!p || p.closest(SKIP)) return;
    const t = norm(raw);
    const out = tx(t, false);
    if (out != null && out !== t) {
      const lead = raw.match(/^\s*/)[0], trail = raw.match(/\s*$/)[0];
      node.nodeValue = lead + out + trail;
    }
  }

  function translateAttrs(el) {
    if (el.closest && el.closest(SKIP)) return;
    for (const a of ATTRS) {
      const v = el.getAttribute && el.getAttribute(a);
      if (v && /[A-Za-z]/.test(v)) {
        const out = tx(norm(v), false);
        if (out != null) el.setAttribute(a, out);
      }
    }
  }

  function walk(root) {
    if (root.nodeType === 3) { translateText(root); return; }
    if (root.nodeType !== 1) return;
    translateAttrs(root);
    root.querySelectorAll('[placeholder],[aria-label],[title]').forEach(translateAttrs);
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) translateText(n);
  }

  async function enable(code) {
    try {
      const r = await fetch('/static/i18n/' + encodeURIComponent(code) + '.json', { cache: 'no-cache' });
      if (!r.ok) return;
      const data = await r.json();
      dict = data.strings || {};
      frags = data.fragments || {};
      pats = (data.patterns || []).map(([re, rep]) => [new RegExp(re), rep]);
    } catch (e) { return; }
    lang = code;
    document.documentElement.lang = code;
    const start = () => {
      walk(document.body);
      const t = tx(norm(document.title), false);
      if (t) document.title = t;
      observer = new MutationObserver(muts => {
        for (const m of muts) {
          if (m.type === 'characterData') translateText(m.target);
          else if (m.type === 'attributes') translateAttrs(m.target);
          else m.addedNodes.forEach(walk);
        }
      });
      observer.observe(document.body, { childList: true, subtree: true, characterData: true,
                                        attributes: true, attributeFilter: ATTRS });
    };
    if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
  }

  const nativeConfirm = window.confirm.bind(window);
  window.confirm = msg => nativeConfirm(dict && lang !== 'en' ? (tx(norm(String(msg)), false) || msg) : msg);

  window.PhytoI18n = {
    /** The language the interface is shown in (en or ms). */
    current: () => lang,
    /** The language the person chose (may be one with national advice only, such as th). */
    choice: () => choice,
    wasPicked: () => read(PICK) === '1',
    clearPicked: () => store(PICK, null),
    /** Switch language. Back to English reloads the page, which is written in English. */
    set(code, picked) {
      code = code || 'en';
      choice = code;
      store(KEY, code);
      if (picked) store(PICK, '1');
      const ui = UI.includes(code) ? code : 'en';
      if (ui === lang) return;
      if (ui === 'en') { location.reload(); return; }
      if (observer) { observer.disconnect(); observer = null; }
      enable(ui);
    },
    t: text => (dict && lang !== 'en' ? (tx(norm(text), false) || text) : text),
  };

  choice = read(KEY) || 'en';
  if (choice !== 'en' && UI.includes(choice)) enable(choice);
})();
