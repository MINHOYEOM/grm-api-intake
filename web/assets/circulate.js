/* One-page A4 handout (brief cards, finding documents). Browser print only: no server, no network call.
   Every label comes from <template id="grm-sheet-tpl"> (partials/circulate_sheet.html), so this file holds no UI text.
   The page text is read from the DOM as shown. Nothing is rewritten; long findings are shortened with "…" only when
   they do not fit on the page. */
(function () {
  'use strict';
  var tpl = document.getElementById('grm-sheet-tpl');
  if (!tpl || !tpl.content || !window.print) return;
  document.documentElement.classList.add('grm-can-print');

  function clean(s) { return (s || '').replace(/\s+/g, ' ').trim(); }
  function txt(root, sel) { var e = root && root.querySelector(sel); return e ? clean(e.textContent) : ''; }
  function all(root, sel) { return root ? [].slice.call(root.querySelectorAll(sel)) : []; }
  function texts(root, sel) { return all(root, sel).map(function (e) { return clean(e.textContent); }).filter(Boolean); }
  function canonical() { var c = document.querySelector('link[rel="canonical"]'); return c ? c.href : location.origin + location.pathname; }
  // Cut at a sentence end if one is near, else at a space. Always marks the cut.
  function cut(s, n) {
    if (s.length <= n) return s;
    var h = s.slice(0, n), m = Math.max(h.lastIndexOf('. '), h.lastIndexOf('? '));
    if (m > n * 0.5) return h.slice(0, m + 1) + ' …';
    m = h.lastIndexOf(' ');
    return h.slice(0, m > n * 0.5 ? m : n).replace(/[\s,;·(]+$/, '') + '…';
  }

  function fromDoc() {
    var meta = texts(document, '.fd-meta .fd-chip:not([data-asof]):not([data-cat])').join(' · '), gist = txt(document, '.fd-gist p');
    var src = document.querySelector('.fd-src a[href]');
    return {
      // Without a summary on the page, who / when / how many is what happened. Say it once.
      kicker: '', title: txt(document, '.fd-h1'), meta: gist ? meta : '', what: [gist || meta],
      items: all(document, '.fd-item').map(function (it) {
        var t = texts(it, '.fd-lead, .fd-iss .fd-part:not(.fd-resp):not(.fd-judg):not(.fd-req) p');
        return { head: txt(it, '.fd-cat'), text: t.length ? t.join(' ') : txt(it, '.fd-text') };
      }),
      list: '', refs: texts(document, '#clauses .fd-cl b').join(' · '), checks: [],
      official: src ? src.href : '', url: canonical()
    };
  }

  function fromCard(card) {
    var facts = all(card, 'table.facts tr').map(function (r) { return txt(r, '.k') + ' ' + txt(r, '.v'); });
    if (!facts.length) facts = all(card, '.facts-grid .fcell').map(function (r) { return txt(r, '.fk') + ' ' + txt(r, '.fv'); });
    var items = all(card, '.insp-list > li').map(function (li) {
      var c = li.cloneNode(true), no = c.querySelector('.mono'), sev = txt(c, '.dt-badge');
      if (no) no.remove();
      all(c, '.dt-badge').forEach(function (b) { b.remove(); });
      // The clause tag repeats what the sentence already cites.
      all(c, '.dt-law').forEach(function (b) {
        var v = clean(b.textContent); b.remove();
        if (clean(c.textContent).indexOf(v) < 0) c.appendChild(document.createTextNode(' (' + v + ')'));
      });
      return { head: sev, text: clean(c.textContent) };
    });
    var list = '';
    if (!items.length) {
      items = all(card, 'details.detail .obs-row').filter(function (r) { return r.querySelector('.obs-num'); }).map(function (r) {
        return { head: '', text: txt(r, '.obs-ko .dt-sum') || txt(r, '.dt-sum') || txt(r, '.obs-en') };
      });
    }
    if (!items.length) {
      items = texts(card, '.block:not(.merged):not(.insp) > .facts2 > li').map(function (t) { return { head: '', text: t }; });
      list = 'facts';
    }
    var off = all(card, '.src a[href]').pop(), row = card.querySelector('.grm-card-actions');
    return {
      kicker: texts(card, '.kline span').join(' · '), title: txt(card, '.c-title'),
      meta: txt(card, '.facts-meta') || facts.join(' · '),
      what: [txt(card, '.hook-line'), txt(card, '.summary')].concat(texts(card, '.insp > .facts2 > li')),
      items: items, list: list, refs: '', checks: texts(card, '.chk li'),
      official: off ? off.href : '', url: canonical().split('#')[0] + '#' + ((row && row.getAttribute('data-anchor')) || card.id)
    };
  }

  function build(d) {
    var host = document.createElement('div');
    host.className = 'gs-host';
    host.appendChild(tpl.content.cloneNode(true));
    function q(n) { return host.querySelector('[data-gs="' + n + '"]'); }
    function put(n, v) { var e = q(n); if (!e) return; if (v) e.textContent = v; else (e.closest('[data-gs-box]') || e).remove(); }
    put('kicker', d.kicker); put('title', d.title); put('meta', d.meta); put('refs', d.refs);
    put('official', d.official); put('url', d.url);
    var what = d.what.filter(function (v, i, a) { return v && a.indexOf(v) === i; });
    if (!what.length) q('what').closest('section').remove();
    what.forEach(function (v) { var p = document.createElement('p'); p.textContent = v; q('what').appendChild(p); });
    var facts = q('h-facts'), finds = q('h-items');
    (d.list === 'facts' ? finds : facts).remove();
    if (!d.items.length) q('items').closest('section').remove();
    document.body.appendChild(host);

    var page = host.querySelector('.gs'), ol = q('items'), more = q('more'), body = q('rows'), blank = body.querySelector('tr');
    var moreText = more.textContent; more.remove();
    function over() { return page.scrollHeight > page.clientHeight + 1; }
    function draw(cap, n) {
      ol.textContent = '';
      d.items.slice(0, n).forEach(function (it) {
        var li = document.createElement('li');
        if (it.head) { var b = document.createElement('b'); b.textContent = it.head; li.appendChild(b); li.appendChild(document.createTextNode(' ')); }
        li.appendChild(document.createTextNode(cut(it.text, cap)));
        ol.appendChild(li);
      });
      more.remove();
      if (n < d.items.length) { more.textContent = moreText.replace('{n}', d.items.length - n); ol.parentNode.appendChild(more); }
    }
    function row(t) { var r = blank.cloneNode(true); if (t) r.cells[0].textContent = t; body.appendChild(r); return r; }
    blank.remove();
    d.checks.slice(0, 5).forEach(row);
    row(); row(); if (!d.checks.length) { row(); row(); }

    var n = d.items.length, longest = d.items.reduce(function (m, it) { return Math.max(m, it.text.length); }, 0);
    draw(longest, n);
    if (over() && n) {
      draw(90, n);
      while (n > 1 && over()) draw(90, --n);
      var lo = 90, hi = longest;
      while (hi - lo > 8) { var mid = (lo + hi) >> 1; draw(mid, n); if (over()) hi = mid; else lo = mid; }
      draw(lo, n);
    }
    // Spare room becomes more lines to write on.
    for (var k = body.rows.length; k < 9; k++) { var r = row(); if (over()) { r.remove(); break; } }
    return host;
  }

  var busy = false;
  function print(d) {
    if (busy || !d.title) return;
    busy = true;
    var host = build(d), title = document.title, root = document.documentElement, ended = false;
    function end() {
      if (ended) return; ended = true; busy = false;
      host.remove(); document.title = title; root.classList.remove('gs-on');
      window.removeEventListener('afterprint', end);
    }
    window.addEventListener('afterprint', end);
    document.title = 'GRM ' + d.title.replace(/[\\/:*?"<>|]+/g, ' ').slice(0, 90);   // the browser offers this as the PDF file name
    root.classList.add('gs-on');
    var wait = document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve();
    Promise.race([wait, new Promise(function (r) { setTimeout(r, 1200); })]).then(function () { window.print(); });
  }

  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest && e.target.closest('button[data-sheet]');
    if (!b) return;
    var card = b.closest('article.card');
    print(card ? fromCard(card) : fromDoc());
  });
  window.grmSheet = { build: build, fromCard: fromCard, fromDoc: fromDoc };
})();
