/* Browser + Node. AES-256-GCM, key derived with HKDF from a random 128-bit secret. */
(function (g) {
  const E = new TextEncoder(), D = new TextDecoder(), S = crypto.subtle, BUCKET = 4096;
  const b64 = (u) => { let s = ''; for (const x of u) s += String.fromCharCode(x); return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
  const unb64 = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
  const rnd = (n) => crypto.getRandomValues(new Uint8Array(n));
  const newToken = () => b64(rnd(6)) + '.' + b64(rnd(16));
  async function key(secret, salt) {
    const m = await S.importKey('raw', E.encode(secret), 'HKDF', false, ['deriveKey']);
    return S.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt, info: E.encode('cv-vault-v1') }, m,
      { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
  }
  async function seal(token, data) {
    const [id, secret] = token.split('.');
    const json = E.encode(JSON.stringify(data));
    const buf = rnd(Math.ceil((json.length + 4) / BUCKET) * BUCKET);   // random padding hides the size
    new DataView(buf.buffer).setUint32(0, json.length);
    buf.set(json, 4);
    const salt = rnd(16), iv = rnd(12);
    const ct = await S.encrypt({ name: 'AES-GCM', iv, additionalData: E.encode(id) }, await key(secret, salt), buf);
    return { id, salt: b64(salt), iv: b64(iv), ct: b64(new Uint8Array(ct)) };
  }
  async function open(vault, token) {
    try {
      const [id, secret] = String(token).trim().split('.');
      const s = vault.slots.find((x) => x.id === id);
      if (!s || !secret) return null;
      const buf = new Uint8Array(await S.decrypt({ name: 'AES-GCM', iv: unb64(s.iv), additionalData: E.encode(id) },
        await key(secret, unb64(s.salt)), unb64(s.ct)));
      const n = new DataView(buf.buffer).getUint32(0);
      return JSON.parse(D.decode(buf.slice(4, 4 + n)));
    } catch { return null; }
  }
  async function build(items) {                       // items: [{ token, data }]
    const slots = [];
    for (const it of items) slots.push(await seal(it.token, it.data));
    const avg = Math.max(...slots.map((s) => s.ct.length));
    const total = Math.ceil((slots.length + 1) / 10) * 10;   // decoys hide how many visitors exist
    while (slots.length < total) slots.push(await seal(newToken(), { d: 'x'.repeat(avg * 0.7) }));
    slots.sort((a, b) => (a.id < b.id ? -1 : 1));
    return { v: 1, slots };
  }
  g.Vault = { newToken, seal, open, build };
})(globalThis);
