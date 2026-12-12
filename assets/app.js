(() => {
  'use strict';
  const $ = (s) => document.querySelector(s);
  const KEY = 'cvkey';                                   // kept in this tab only
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const fmt = (s) => esc(s).replace(/\*(?=\S)(.+?)(?<=\S)\*/g, '<em>$1</em>').replace(/\^(.+?)\^/g, '<sup>$1</sup>');
  const cache = {};
  const get = (u, t = 'json') => (cache[u] ||= fetch(u).then((r) => { if (!r.ok) throw new Error(u); return r[t](); }));
  const day = (d) => new Date(d).toLocaleDateString('en-GB', { dateStyle: 'long' });
  let site;

  /* ---- tiny Markdown (escaped first, so no raw HTML can get through) ---- */
  const inline = (s) => s.replace(/`(.+?)`/g, '<code>$1</code>').replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.+?)\*/g, '<em>$1</em>').replace(/\[(.+?)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" rel="noopener noreferrer">$1</a>');
  const md = (src) => esc(src).split(/\n{2,}/).map((b) => {
    const h = b.match(/^(#{1,3}) (.+)/);
    if (h) return `<h${h[1].length + 1}>${inline(h[2])}</h${h[1].length + 1}>`;
    if (/^- /.test(b)) return '<ul>' + b.split('\n').map((l) => `<li>${inline(l.slice(2))}</li>`).join('') + '</ul>';
    if (/^&gt; /.test(b)) return `<blockquote>${inline(b.replace(/^&gt; /gm, ''))}</blockquote>`;
    return `<p>${inline(b)}</p>`;
  }).join('');

  /* ---- CV template ---- */
  const row = (r) => `<div class="row"><span class="d">${fmt(r.date)}</span><div>` +
    (r.lines || []).map((l) => `<p>${fmt(l)}</p>`).join('') +
    (r.bullets?.length ? `<ul>${r.bullets.map((b) => `<li>${fmt(b)}</li>`).join('')}</ul>` : '') + '</div></div>';
  const section = (s) => `<section><h2>${fmt(s.title)}</h2>` + (s.text ? `<p>${fmt(s.text)}</p>` : '') +
    (s.rows || []).map(row).join('') +
    (s.cols ? `<div class="refs">${s.cols.map((c) => `<p>${c.map(fmt).join('<br>')}</p>`).join('')}</div>` : '') + '</section>';
  const cvHtml = (c) => `<header><h1>${fmt(c.title)}</h1><p class="sub">${fmt(c.tagline)}</p><p class="contact">${fmt(c.contact)}</p>` +
    (c.for ? `<p class="for">${fmt(c.for)}</p>` : '') + '</header>' + c.sections.map(section).join('');

  /* ---- views ---- */
  function home() {
    $('#name').textContent = site.name;
    $('#headline').textContent = site.headline;
    $('#about').innerHTML = site.about.map((p) => `<p>${inline(esc(p))}</p>`).join('') +
      (site.links?.length ? '<p>' + site.links.map((l) => `<a href="${esc(l.url)}" rel="noopener noreferrer">${esc(l.label)}</a>`).join(' &nbsp; ') + '</p>' : '');
    $('#posts').innerHTML = site.posts.map((p) => `<li><time datetime="${esc(p.date)}">${day(p.date)}</time>` +
      `<a href="#/post/${esc(p.slug)}">${esc(p.title)}</a><p>${esc(p.summary)}</p></li>`).join('');
    document.title = site.name;
  }
  async function post(slug) {
    const p = /^[\w-]+$/.test(slug) && site.posts.find((x) => x.slug === slug);
    if (!p) { location.hash = '#/'; return; }
    const text = await get(`posts/${slug}.md`, 'text').catch(() => 'This post could not be loaded.');
    $('#post').innerHTML = `<p><a href="#/">← All posts</a></p><h1>${esc(p.title)}</h1><span class="meta">${day(p.date)}</span>${md(text)}`;
    document.title = `${p.title} — ${site.name}`;
  }
  async function cv(token) {
    token ||= sessionStorage.getItem(KEY);
    let data = null, bad = false;
    if (token) {
      try { data = await Vault.open(await get('data/vault.json'), token); } catch { /* vault missing */ }
      if (data) { sessionStorage.setItem(KEY, token); history.replaceState(null, '', '#/cv'); }
      else { sessionStorage.removeItem(KEY); bad = true; }
    }
    $('#cv-sheet').innerHTML = cvHtml(data || site.publicCv);
    $('#cv-status').textContent = data ? 'Personalised version. Your key stays in this tab only.'
      : bad ? 'This link or key is invalid or has expired. Showing the public version.'
      : 'Public version. Have an access key? Use the button below.';
    $('#unlock-btn').textContent = data ? 'Lock' : 'Enter access key';
    $('#unlock-btn').dataset.open = data ? '1' : '';
    document.title = `CV — ${site.name}`;
  }

  async function route() {
    const m = location.hash.match(/^#\/?([^/]*)\/?(.*)$/) || [];
    const view = m[1] === 'cv' ? 'cv' : m[1] === 'post' ? 'post' : 'home';
    site ||= await get('data/site.json');
    $('#brand').textContent = site.name;
    $('#foot').textContent = site.footer || '';
    ['home', 'post', 'cv'].forEach((v) => { $('#' + v).hidden = v !== view; });
    document.querySelectorAll('[data-nav]').forEach((a) => a.toggleAttribute('aria-current', a.dataset.nav === view));
    if (view === 'home') home(); else if (view === 'post') await post(m[2]); else await cv(m[2]);
    window.scrollTo(0, 0);
  }

  $('#unlock-btn').addEventListener('click', () => {
    if ($('#unlock-btn').dataset.open) { sessionStorage.removeItem(KEY); route(); }
    else $('#unlock').showModal();
  });
  $('#print-btn').addEventListener('click', () => window.print());
  $('#unlock-cancel').addEventListener('click', () => $('#unlock').close());
  $('#unlock-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const k = e.target.k.value.trim();
    e.target.reset();
    $('#unlock').close();
    location.hash = '#/cv/' + encodeURIComponent(k);
  });
  window.addEventListener('hashchange', route);
  route();
})();