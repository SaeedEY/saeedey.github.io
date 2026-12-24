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
  const row = (r) => `<div class="row"><span class="d">${fmt(r.date || '')}</span><div>` +
    (r.lines || []).map((l) => `<p>${fmt(l)}</p>`).join('') +
    (r.bullets?.length ? `<ul>${r.bullets.map((b) => `<li>${fmt(b)}</li>`).join('')}</ul>` : '') + '</div></div>';
  const section = (s) => `<section><h2>${fmt(s.title)}</h2>` + (s.text ? `<p>${fmt(s.text)}</p>` : '') +
    (/^technical skills$/i.test(s.title.trim()) && s.rows?.length
      ? `<div class="skill-grid">${s.rows.map(row).join('')}</div>`
      : (s.rows || []).map(row).join('')) +
    (s.cols ? `<div class="refs">${s.cols.map((c) => `<p>${c.map(fmt).join('<br>')}</p>`).join('')}</div>` : '') + '</section>';
  // Sort a copy of the current visitor's sections. Never merge CV variants.
  const profile = /profile|summary|objective/i;
  const work = /professional|employment|work experience|industry|internship/i;
  const skills = /skills|technolog|competenc/i;
  const orders = {
    research: [profile, /research interests/i, /education/i, /research experience/i,
      /publication|preprint/i, work, /teaching/i, /talk|conference/i, /award/i, skills],
    job: [profile, work, skills, /project/i, /education/i, /research/i, /teaching/i, /publication/i]
  };
  function rank(title, mode) {
    if (/^references/i.test(title)) return 101;
    const i = orders[mode].findIndex(re => re.test(title));
    return i < 0 ? 100 : i;
  }
  function contactLine(value) {
    return String(value || '').split(/\s+\*\s+/).filter(Boolean).map(part => {
      const url = /^https?:\/\//i.test(part) ? part :
        /^[^\s@]+@[^\s@]+$/.test(part) ? 'mailto:' + part : '';
      return '<span>' + (url ? '<a href="' + esc(url) + '">' + esc(part) + '</a>' : esc(part)) + '</span>';
    }).join(' ');
  }
  function cvHtml(c, mode) {
    const title = mode === 'job' && /^academic cv$/i.test(c.title) ? 'Résumé' : c.title;
    return '<header><h1>' + fmt(title) + '</h1><p class="sub">' + fmt(c.tagline || '') +
      '</p><p class="contact">' + contactLine(c.contact) + '</p>' +
      (c.for ? '<p class="for">' + fmt(c.for) + '</p>' : '') + '</header>' +
      [...c.sections].sort((a,b) => rank(a.title,mode)-rank(b.title,mode)).map(section).join('');
  }
  // For offline previews set this to the deployed HTTPS page, including its subfolder.
  // Optional manual override
  const ONLINE_PAGE = '';

  // Automatically detect the current website URL
  const BASE_URL = ONLINE_PAGE.trim() ||
    window.location.origin + window.location.pathname;
  let current, privateKey;
  function showQR(mode) {
    if (!privateKey) return;
    const status = $('#cv-status');
    try {
      const url = new URL(BASE_URL);
      const preview = !ONLINE_PAGE.trim() && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
      if (!preview && (url.protocol !== 'https:' || /^(localhost|127[.]|0[.]|10[.]|192[.]168[.]|172[.](1[6-9]|2[0-9]|3[01])[.]|\[::1\])/.test(url.hostname)
          || url.username || url.password)) throw Error();
      url.search = '';
      url.hash = '/cv/' + encodeURIComponent(privateKey) + '/' + mode;
      const matrix = window.cvMatrix(url.href);
      const n = matrix.length + 8;
      const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
      svg.setAttribute('viewBox','0 0 '+n+' '+n);
      svg.setAttribute('class','cv-qr');
      svg.setAttribute('role','img');
      svg.setAttribute('aria-label', 'Scan to open this private CV');
      let path = '';
      matrix.forEach((row,y)=>row.forEach((black,x)=>{
        if(black) path+='M'+(x+4)+' '+(y+4)+'h1v1h-1z';
      }));
      svg.innerHTML = '<rect width="100%" height="100%" fill="white"/><path fill="black" d="'+path+'"/>';
      const figure = document.createElement('figure');
      figure.className = 'qr-guide';
      const caption = document.createElement('figcaption');
      caption.textContent = 'Online preview';
      figure.append(svg, caption);
      $('#cv-sheet header').prepend(figure);
      status.textContent = preview ? '' : 'Private CV · Anyone with the QR code can open this version.';
    } catch {
      status.textContent = 'Private CV · QR unavailable. Check the HTTPS destination and the local QR script.';
    }
  }
  function renderCV() {
    if (!current) return;
    const mode = $('#layout').value;
    if (privateKey) sessionStorage.setItem('cv-layout', mode);
    $('#cv-sheet').className = 'sheet ' + mode;
    $('#cv-sheet').innerHTML = cvHtml(current, mode);
    showQR(mode);
    $('#sample').hidden = !/Resume Genius|20XX|your\.email@email\.com/i.test(JSON.stringify(current));
  }
  $('#layout').addEventListener('change', renderCV);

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
  async function cv(token, editing = false) {
    const [key, layout] = (token || '').split('/');
    const mode = key ? layout : sessionStorage.getItem('cv-layout');
    if (!key) editing = sessionStorage.getItem('cv-editor') === '1';
    try { token = key ? decodeURIComponent(key) : sessionStorage.getItem(KEY); }
    catch { token = ''; }
    let data = null, bad = false;
    if (token) {
      try { data = await Vault.open(await get('data/vault.json'), token); } catch { /* vault missing */ }
      if (data) { sessionStorage.setItem(KEY, token); history.replaceState(null, '', '#/cv'); }
      else { sessionStorage.removeItem(KEY); bad = true; }
    }
    const preferred = mode || data?.layout;
    $('#layout').value = preferred === 'job' ? 'job' : 'research';
    $('#layout-control').hidden = !data || !editing;
    if (data && editing) sessionStorage.setItem('cv-editor', '1');
    else sessionStorage.removeItem('cv-editor');
    if (!data) sessionStorage.removeItem('cv-layout');
    current = data || site.publicCv;
    privateKey = data ? token : null;
    $('#cv-status').textContent = data ? 'Private CV.'
      : bad ? 'This link or key is invalid or has expired. Showing the public version.'
      : 'Public version.';
    renderCV();
    $('#unlock-btn').textContent = data ? 'Lock' : 'Enter access key';
    $('#unlock-btn').dataset.open = data ? '1' : '';
    document.title = 'CV — ' + (current.tagline || site.name);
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
    if (k) cv(encodeURIComponent(k), true);
  });
  window.addEventListener('hashchange', route);
  route();
})();