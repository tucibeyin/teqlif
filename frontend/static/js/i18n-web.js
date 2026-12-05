/* teqlif informational pages — multi-language engine v1
 * Supported: tr (default), en, ar (RTL), ru, de
 * Usage: set window.I18N_PAGE = { tr: {...}, en: {...}, ... } before this script.
 */
(function () {
  'use strict';

  var SUPPORTED = ['tr', 'en', 'ar', 'ru', 'de'];
  var RTL = { ar: true };
  var LABELS = { tr: 'TR', en: 'EN', ar: 'عر', ru: 'RU', de: 'DE' };

  var CSS = [
    '.i18n-sw{display:flex;gap:2px;align-items:center;margin-left:.75rem}',
    '.i18n-btn{background:none;border:none;padding:4px 8px;font-size:.72rem;font-weight:700;',
    'letter-spacing:.04em;cursor:pointer;border-radius:5px;color:var(--text-muted,#6b7280);',
    'transition:background .15s,color .15s;line-height:1.1}',
    '.i18n-btn:hover{background:var(--border,#e5e7eb);color:var(--text-main,#111827)}',
    '.i18n-btn.i18n-active{background:var(--primary,#06b6d4);color:#fff}',
    '[dir=rtl] .accordion-header{flex-direction:row-reverse;text-align:right}',
    '[dir=rtl] .accordion-header .icon{margin-left:0;margin-right:1rem}',
    '[dir=rtl] .terms-section ul,[dir=rtl] .policy-section ul,',
    '[dir=rtl] .accordion-content-inner ul{padding-left:0;padding-right:1.25rem}',
    '[dir=rtl] .accordion-content-inner{text-align:right}',
    '[dir=rtl] .category-title{flex-direction:row-reverse}',
    '[dir=rtl] .contact-card{flex-direction:row-reverse;text-align:right}'
  ].join('');

  function detect() {
    try {
      var s = localStorage.getItem('teqlif_lang');
      if (s && SUPPORTED.indexOf(s) !== -1) return s;
    } catch (e) {}
    var n = ((navigator.language || 'tr').split('-')[0] || 'tr').toLowerCase();
    return SUPPORTED.indexOf(n) !== -1 ? n : 'tr';
  }

  function apply(lang) {
    var data = window.I18N_PAGE && window.I18N_PAGE[lang];
    if (!data) return;

    document.documentElement.lang = lang;
    document.documentElement.dir = RTL[lang] ? 'rtl' : 'ltr';

    if (data._title) document.title = data._title;
    var m = document.querySelector('meta[name=description]');
    if (m && data._description) m.setAttribute('content', data._description);

    var t = document.querySelectorAll('[data-i18n]');
    for (var i = 0; i < t.length; i++) {
      var v = data[t[i].getAttribute('data-i18n')];
      if (v !== undefined) t[i].textContent = v;
    }

    var h = document.querySelectorAll('[data-i18n-html]');
    for (var j = 0; j < h.length; j++) {
      var w = data[h[j].getAttribute('data-i18n-html')];
      if (w !== undefined) h[j].innerHTML = w;
    }

    var btns = document.querySelectorAll('.i18n-btn');
    for (var k = 0; k < btns.length; k++) {
      btns[k].className = 'i18n-btn' +
        (btns[k].getAttribute('data-lang') === lang ? ' i18n-active' : '');
    }
  }

  function set(lang) {
    if (SUPPORTED.indexOf(lang) === -1) return;
    try { localStorage.setItem('teqlif_lang', lang); } catch (e) {}
    apply(lang);
  }

  function inject() {
    var style = document.createElement('style');
    style.textContent = CSS;
    document.head.appendChild(style);

    var nav = document.querySelector('nav');
    if (!nav) return;

    var wrap = document.createElement('div');
    wrap.className = 'i18n-sw';
    SUPPORTED.forEach(function (l) {
      var btn = document.createElement('button');
      btn.className = 'i18n-btn';
      btn.setAttribute('data-lang', l);
      btn.setAttribute('aria-label', l);
      btn.textContent = LABELS[l];
      btn.addEventListener('click', function () { set(l); });
      wrap.appendChild(btn);
    });
    nav.appendChild(wrap);
  }

  document.addEventListener('DOMContentLoaded', function () {
    inject();
    apply(detect());
  });

  window.teqlifI18n = { set: set };
})();
