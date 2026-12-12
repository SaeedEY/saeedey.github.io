// Usage: node build-vault.mjs [private/cv-source.json]   (SITE_URL=https://you.github.io/repo for printed links)
import { readFileSync, writeFileSync } from 'node:fs';
import './assets/vault.js';

const file = process.argv[2] || 'private/cv-source.json';
const base = process.env.SITE_URL || 'https://YOUR-NAME.github.io/YOUR-REPO';
const src = JSON.parse(readFileSync(file, 'utf8'));
let newTokens = false;

const items = src.variants.map((v) => {
  if (!v.token) { v.token = Vault.newToken(); newTokens = true; }
  const hide = new Set(v.hideSections || []), skip = new Set(v.hideRows || []);
  const sections = src.master.sections
    .filter((s) => !hide.has(s.title))
    .map((s) => {
      const o = { ...s, title: v.titles?.[s.title] || s.title };
      if (v.text?.[s.title]) o.text = v.text[s.title];
      if (s.rows) o.rows = s.rows.filter((r) => !skip.has(r.id));
      return o;
    })
    .filter((s) => !(s.rows && !s.rows.length));
  return { token: v.token, data: { ...src.master, for: v.for || '', sections } };
});

writeFileSync('data/vault.json', JSON.stringify(await Vault.build(items)));
if (newTokens) writeFileSync(file, JSON.stringify(src, null, 2));
console.log(`vault.json written (${items.length} variants + decoys)\n`);
src.variants.forEach((v) => console.log(`${v.label}\n  ${base}/#/cv/${v.token}\n`));
