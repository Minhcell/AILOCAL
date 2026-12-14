// KHO KIẾN THỨC trên điện thoại (offline): lưu trong IndexedDB, tìm kiếm BM25, gõ có dấu/không dấu đều được.
// Cùng cách cắt đoạn và chấm điểm với bản PC (kb.py) để kết quả giống nhau.
'use strict';

const STOP = new Set(`la va cua co cho khong duoc cac nhung mot nay do thi voi trong de nhu the nao gi lam sao toi anh em ban hay giup
minh chung ta ho no cai con ra vao len xuong tu den tai ve theo bi boi neu khi da dang se van con nua roi a oi nhe
nha di thoi chi vay ma hoac hay la the nao bao nhieu may o day kia nhieu it rat qua lai cung deu moi tung tat ca
xin vui long hoi muon can biet cach viet giai thich dua lam the nao
the a an and or of to in is are was were be for on with as by it this that what how why which who do does can`.split(/\s+/));

const CODE_EXT = new Set('py pyw js mjs ts tsx jsx java kt kts c h cpp hpp cc cs go rs php rb swift dart lua sql sh bat cmd ps1 vbs css scss vue svelte yml yaml toml ini cfg gradle xml pro qml cmake mk r m pas asm iss nsi spec'.split(' '));
const TEXT_EXT = new Set('txt md markdown rst csv tsv log html htm json srt tex'.split(' '));
const SKIP_DIRS = new Set(['.git', 'node_modules', '__pycache__', '.gradle', 'build', 'dist', '.idea', '.vscode', 'venv', '.venv', 'bin', 'obj', 'vendor', 'target', '.next']);
const KIND_NAME = { chat: 'Hội thoại Claude', code: 'Code', doc: 'Tài liệu', note: 'Ghi nhớ', summary: 'Tóm tắt', claude: 'Dữ liệu Claude' };

function norm(s) {
  return (s || '').toLowerCase().replace(/đ/g, 'd').normalize('NFD').replace(/[̀-ͯ]/g, '')
    .replace(/[^0-9a-z_]+/g, ' ').trim();
}
function tokens(s) { return norm(s).split(' ').filter((w) => w.length > 1 || /^\d$/.test(w)); }
function queryTerms(q) { const t = tokens(q); const k = t.filter((w) => !STOP.has(w)); return k.length ? k : t; }
const extOf = (n) => { const m = /\.([^./\\]+)$/.exec(n || ''); return m ? m[1].toLowerCase() : ''; };

// ----------------------------------------------------------------- cắt đoạn
function splitText(text, size = 1200, overlap = 150) {
  text = (text || '').replace(/\r\n?/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  if (!text) return [];
  if (text.length <= size) return [text];
  const out = []; let i = 0; const n = text.length;
  while (i < n) {
    let j = Math.min(n, i + size);
    if (j < n) {
      const lo = i + (size >> 1);
      let cut = Math.max(text.lastIndexOf('\n\n', j), text.lastIndexOf('\n', j));
      if (cut < lo) { cut = Math.max(text.lastIndexOf('. ', j), text.lastIndexOf('; ', j)); cut = cut >= lo ? cut + 1 : -1; }
      if (cut > i) j = cut;
    }
    const piece = text.slice(i, j).trim();
    if (piece) out.push(piece);
    if (j >= n) break;
    i = Math.max(j - overlap, i + 1);
    const sp = text.indexOf(' ', i);
    if (overlap && sp > i && sp - i < 40) i = sp + 1;
  }
  return out;
}
const DEF_RE = /^\s*(?:async\s+)?(?:def|class|function|func|fun|public|private|protected|static|void|struct|interface|enum)\b/;
function splitCode(code, per = 70, overlap = 8) {
  const lines = (code || '').replace(/\r\n?/g, '\n').split('\n');
  if (lines.length <= per + 10) return code.trim() ? [[1, lines.join('\n')]] : [];
  const out = []; let i = 0;
  while (i < lines.length) {
    let j = Math.min(lines.length, i + per);
    if (j < lines.length) for (let k = j; k > i + (per >> 1); k--) if (DEF_RE.test(lines[k]) && !/^(\s{8}|\t\t)/.test(lines[k])) { j = k; break; }
    const piece = lines.slice(i, j).join('\n');
    if (piece.trim()) out.push([i + 1, piece]);
    if (j >= lines.length) break;
    i = Math.max(j - overlap, i + 1);
  }
  return out;
}
function firstDef(code) { const m = /^\s*(?:async\s+)?(?:def|class|function|func|fun)\s+([A-Za-z_]\w*)/m.exec(code); return m ? m[1] : ''; }

// ----------------------------------------------------------------- đọc file nén zip (docx, xlsx, epub, repo, file xuất Claude)
async function unzip(buf) {
  const dv = new DataView(buf); const u8 = new Uint8Array(buf);
  let eocd = -1;
  for (let i = u8.length - 22; i >= Math.max(0, u8.length - 66000); i--) if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  if (eocd < 0) throw new Error('file zip hỏng');
  let cnt = dv.getUint16(eocd + 10, true); let off = dv.getUint32(eocd + 16, true);
  if (off === 0xffffffff || cnt === 0xffff) { // zip64
    const loc = eocd - 20;
    if (dv.getUint32(loc, true) === 0x07064b50) {
      const z64 = Number(dv.getBigUint64(loc + 8, true));
      cnt = Number(dv.getBigUint64(z64 + 32, true)); off = Number(dv.getBigUint64(z64 + 48, true));
    }
  }
  const dec = new TextDecoder();
  const files = [];
  for (let k = 0; k < cnt; k++) {
    if (dv.getUint32(off, true) !== 0x02014b50) break;
    const method = dv.getUint16(off + 10, true);
    let csize = dv.getUint32(off + 20, true); let usize = dv.getUint32(off + 24, true);
    const nlen = dv.getUint16(off + 28, true), xlen = dv.getUint16(off + 30, true), clen = dv.getUint16(off + 32, true);
    let lho = dv.getUint32(off + 42, true);
    const name = dec.decode(u8.subarray(off + 46, off + 46 + nlen));
    let p = off + 46 + nlen; const pend = p + xlen;
    while (p + 4 <= pend) { // zip64 extra
      const id = dv.getUint16(p, true), sz = dv.getUint16(p + 2, true);
      if (id === 1) { let q = p + 4; if (usize === 0xffffffff) { usize = Number(dv.getBigUint64(q, true)); q += 8; } if (csize === 0xffffffff) { csize = Number(dv.getBigUint64(q, true)); q += 8; } if (lho === 0xffffffff) lho = Number(dv.getBigUint64(q, true)); }
      p += 4 + sz;
    }
    files.push({ name, method, csize, usize, lho, dir: name.endsWith('/') });
    off += 46 + nlen + xlen + clen;
  }
  async function read(f) {
    const ln = dv.getUint16(f.lho + 26, true), lx = dv.getUint16(f.lho + 28, true);
    const data = u8.subarray(f.lho + 30 + ln + lx, f.lho + 30 + ln + lx + f.csize);
    if (f.method === 0) return data;
    if (f.method !== 8) throw new Error('kiểu nén không hỗ trợ');
    const ds = new DecompressionStream('deflate-raw');
    const out = new Response(new Blob([data]).stream().pipeThrough(ds));
    return new Uint8Array(await out.arrayBuffer());
  }
  return { files, read, text: async (f) => decodeText(await read(f)) };
}
function decodeText(u8) {
  if (u8[0] === 0xff && u8[1] === 0xfe) return new TextDecoder('utf-16le').decode(u8);
  try { return new TextDecoder('utf-8', { fatal: true }).decode(u8); } catch (e) { return new TextDecoder('windows-1258').decode(u8); }
}
function htmlToText(s) {
  return s.replace(/<(script|style|head)[^>]*>[\s\S]*?<\/\1>/gi, ' ').replace(/<br\s*\/?>|<\/p>|<\/div>|<\/h\d>|<\/li>|<\/tr>/gi, '\n')
    .replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&')
    .replace(/[ \t ]+/g, ' ').replace(/\n\s*\n\s*/g, '\n\n').trim();
}
async function docxText(buf) {
  const z = await unzip(buf); const f = z.files.find((x) => x.name === 'word/document.xml');
  if (!f) throw new Error('không phải file Word .docx');
  const x = await z.text(f);
  const doc = new DOMParser().parseFromString(x, 'application/xml');
  const W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
  const body = doc.getElementsByTagNameNS(W, 'body')[0]; const out = [];
  const ptext = (p) => Array.from(p.getElementsByTagNameNS(W, 't')).map((t) => t.textContent).join('');
  for (const el of Array.from(body ? body.children : [])) {
    if (el.localName === 'p') {
      const t = ptext(el).trim(); if (!t) continue;
      const st = el.getElementsByTagNameNS(W, 'pStyle')[0]; const sv = st ? st.getAttributeNS(W, 'val') || st.getAttribute('w:val') || '' : '';
      out.push(/^(heading|title|tieude|\d)/i.test(sv) && t.length < 150 ? '\n## ' + t : t);
    } else if (el.localName === 'tbl') {
      for (const tr of Array.from(el.getElementsByTagNameNS(W, 'tr'))) {
        const cells = Array.from(tr.getElementsByTagNameNS(W, 'tc')).map((tc) => Array.from(tc.getElementsByTagNameNS(W, 'p')).map(ptext).join(' ').trim()).filter(Boolean);
        if (cells.length) out.push(cells.join(' | '));
      }
    }
  }
  return out.join('\n');
}
async function xlsxText(buf) {
  const z = await unzip(buf); const get = (n) => z.files.find((x) => x.name === n);
  const ss = [];
  if (get('xl/sharedStrings.xml')) {
    const d = new DOMParser().parseFromString(await z.text(get('xl/sharedStrings.xml')), 'application/xml');
    for (const si of Array.from(d.getElementsByTagName('si'))) ss.push(Array.from(si.getElementsByTagName('t')).map((t) => t.textContent).join(''));
  }
  const wb = new DOMParser().parseFromString(await z.text(get('xl/workbook.xml')), 'application/xml');
  const names = Array.from(wb.getElementsByTagName('sheet')).map((s) => s.getAttribute('name'));
  const out = [];
  const sheets = z.files.filter((f) => /^xl\/worksheets\/sheet\d+\.xml$/.test(f.name)).sort((a, b) => parseInt(a.name.match(/\d+/)) - parseInt(b.name.match(/\d+/)));
  for (let i = 0; i < sheets.length; i++) {
    const d = new DOMParser().parseFromString(await z.text(sheets[i]), 'application/xml');
    const rows = [];
    for (const r of Array.from(d.getElementsByTagName('row'))) {
      const vals = Array.from(r.getElementsByTagName('c')).map((c) => {
        const v = c.getElementsByTagName('v')[0]; const t = c.getAttribute('t');
        if (t === 's' && v) return ss[+v.textContent] || '';
        if (t === 'inlineStr') return Array.from(c.getElementsByTagName('t')).map((x) => x.textContent).join('');
        return v ? v.textContent : '';
      });
      if (vals.some((x) => x)) rows.push(vals.join(' | '));
      if (rows.length > 20000) break;
    }
    if (rows.length) out.push([names[i] || 'Sheet' + (i + 1), rows.join('\n')]);
  }
  return out;
}
async function epubText(buf) {
  const z = await unzip(buf); const out = [];
  for (const f of z.files.filter((x) => /\.(xhtml|html|htm)$/i.test(x.name)).sort((a, b) => a.name.localeCompare(b.name))) {
    const t = htmlToText(await z.text(f)); if (t.length > 40) out.push([f.name.replace(/^.*\//, '').replace(/\.\w+$/, ''), t]);
  }
  return out;
}
async function pdfPages(buf) {
  if (!window.pdfjsLib) throw new Error('thiếu thư viện đọc PDF');
  window.pdfjsLib.GlobalWorkerOptions.workerSrc = 'vendor/pdf.worker.min.js';
  const pdf = await window.pdfjsLib.getDocument({ data: new Uint8Array(buf) }).promise; const out = [];
  for (let i = 1; i <= pdf.numPages; i++) {
    const pg = await pdf.getPage(i); const tc = await pg.getTextContent();
    let s = ''; let lastY = null;
    for (const it of tc.items) { const y = it.transform ? it.transform[5] : null; if (lastY !== null && y !== null && Math.abs(y - lastY) > 2) s += '\n'; s += it.str; lastY = y; }
    out.push([i, s]);
  }
  return out;
}
function msgText(m) {
  let t = m.text || '';
  if (!t && Array.isArray(m.content)) t = m.content.filter((c) => c && c.type === 'text').map((c) => c.text || '').join('\n');
  return t.trim();
}
const isClaudeConvs = (o) => Array.isArray(o) && o.length && o[0] && typeof o[0] === 'object' && 'chat_messages' in o[0];
const CODE_BLOCK = /```([\w+#.-]*)[^\n]*\n([\s\S]*?)```/g;

// ----------------------------------------------------------------- IndexedDB
function idbOpen() {
  return new Promise((res, rej) => {
    const r = indexedDB.open('ailocal', 1);
    r.onupgradeneeded = () => {
      const db = r.result;
      db.createObjectStore('sources', { keyPath: 'id', autoIncrement: true }).createIndex('key', 'key', { unique: false });
      db.createObjectStore('chunks', { keyPath: 'id', autoIncrement: true }).createIndex('s', 's', { unique: false });
      db.createObjectStore('convs', { keyPath: 'uuid' });
    };
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
}
const reqP = (r) => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
const txDone = (tx) => new Promise((res, rej) => { tx.oncomplete = () => res(); tx.onerror = () => rej(tx.error); tx.onabort = () => rej(tx.error || new Error('abort')); });

// ----------------------------------------------------------------- KHO
const KB = {
  db: null, docs: [], byId: new Map(), post: new Map(), df: new Map(), totalLen: 0, sources: [], cancel: false, ready: false,

  async open(onProg) {
    try { if (navigator.storage && navigator.storage.persist) await navigator.storage.persist(); } catch (e) { /* */ }
    this.db = await idbOpen();
    this.sources = await reqP(this.db.transaction('sources').objectStore('sources').getAll());
    const all = await reqP(this.db.transaction('chunks').objectStore('chunks').getAll());
    let i = 0;
    for (const c of all) { this._index(c); if (++i % 3000 === 0 && onProg) { onProg(`Đang lập chỉ mục ${i}/${all.length}...`); await new Promise((r) => setTimeout(r, 0)); } }
    this.ready = true;
  },
  _index(c) {
    const body = norm(c.t) + ' ' + norm(c.x);
    const ws = body.split(' ').filter(Boolean);
    const d = { id: c.id, s: c.s, k: c.k, t: c.t, x: c.x, r: c.r || '', ts: c.ts || '', body, len: ws.length, alive: true };
    const idx = this.docs.length; this.docs.push(d); this.byId.set(c.id, idx); this.totalLen += ws.length;
    const tf = new Map(); for (const w of ws) tf.set(w, (tf.get(w) || 0) + 1);
    for (const [w, f] of tf) { let p = this.post.get(w); if (!p) { p = []; this.post.set(w, p); } p.push(idx, f); this.df.set(w, (this.df.get(w) || 0) + 1); }
  },
  _unindex(id) { const i = this.byId.get(id); if (i !== undefined) { this.docs[i].alive = false; this.byId.delete(id); } },

  async newSource(key, name, kind, grp = '') {
    const old = this.sources.filter((s) => s.key === key);
    for (const s of old) await this.deleteSource(s.id);
    const s = { key, name, kind, grp, n: 0, added: Date.now() };
    s.id = await reqP(this.db.transaction('sources', 'readwrite').objectStore('sources').add(s));
    this.sources.push(s);
    return s;
  },
  async addChunks(src, list) { // list: [{k,t,x,r,ts}]
    list = list.filter((c) => c.x && c.x.trim());
    if (!list.length) return 0;
    const tx = this.db.transaction(['chunks', 'sources'], 'readwrite'); const st = tx.objectStore('chunks');
    const added = [];
    for (const c of list) { const o = { s: src.id, k: c.k, t: c.t, x: c.x.trim(), r: c.r || '', ts: c.ts || '' }; const r = st.add(o); r.onsuccess = () => { o.id = r.result; added.push(o); }; }
    src.n += list.length; tx.objectStore('sources').put(src);
    await txDone(tx);
    for (const o of added) this._index(o);
    return list.length;
  },
  async deleteSource(id) {
    const tx = this.db.transaction(['chunks', 'sources', 'convs'], 'readwrite');
    const keys = await reqP(tx.objectStore('chunks').index('s').getAllKeys(id));
    for (const k of keys) { tx.objectStore('chunks').delete(k); this._unindex(k); }
    tx.objectStore('sources').delete(id);
    const cv = await reqP(tx.objectStore('convs').getAll());
    for (const c of cv) if (c.s === id) tx.objectStore('convs').delete(c.uuid);
    await txDone(tx);
    this.sources = this.sources.filter((s) => s.id !== id);
  },
  stats() {
    const r = { sources: this.sources.length, chat: 0, code: 0, doc: 0, note: 0, summary: 0 };
    for (const d of this.docs) if (d.alive) r[d.k] = (r[d.k] || 0) + 1;
    return r;
  },
  chunksOf(sid) { return this.docs.filter((d) => d.alive && d.s === sid); },

  // ---------------------------------------------------- nạp file
  async addFile(file, prog) {
    const name = file.name; const ext = extOf(name);
    if (ext === 'akb') return this.importAkb(file, prog);
    if (file.size > 300 * 1048576) return [0, [`${name}: file quá lớn`]];
    const key = `${name}|${file.size}|${file.lastModified}`;
    if (this.sources.some((s) => s.key === key)) return [0, [`${name}: đã nạp trước đó (không đổi)`]];
    const buf = await file.arrayBuffer();
    return this.ingest(key, name, ext, buf, '', prog);
  },
  async ingest(key, name, ext, buf, grp, prog) {
    const msgs = [];
    if (ext === 'zip') return this.ingestZip(key, name, buf, prog);
    if (ext === 'json') {
      let obj = null; try { obj = JSON.parse(decodeText(new Uint8Array(buf))); } catch (e) { /* */ }
      if (isClaudeConvs(obj)) { const s = await this.newSource(key, name, 'claude', grp); return [await this.claudeConvs(s, obj, prog), msgs]; }
      if (/projects\.json$/i.test(name) && Array.isArray(obj)) { const s = await this.newSource(key, name, 'claude', grp); return [await this.claudeProjects(s, obj), msgs]; }
      if (/memories\.json$/i.test(name) && obj) { const s = await this.newSource(key, name, 'claude', grp); return [await this.claudeMemories(s, obj), msgs]; }
      if (buf.byteLength > 2 * 1048576) return [0, [`${name}: file JSON dữ liệu lớn, bỏ qua`]];
    }
    if (ext === 'docx') { const s = await this.newSource(key, name, 'doc', grp); return [await this.addDoc(s, name, await docxText(buf)), msgs]; }
    if (ext === 'pdf') {
      const pages = await pdfPages(buf);
      const chars = pages.reduce((n, p) => n + p[1].trim().length, 0);
      if (chars < 8 * pages.length) return [0, [`${name}: PDF dạng ảnh scan (không có chữ), bỏ qua`]];
      const s = await this.newSource(key, name, 'doc', grp); const list = [];
      for (const [pg, t] of pages) for (const p of splitText(t)) list.push({ k: 'doc', t: `${name} — trang ${pg}`, x: p, r: `trang ${pg}` });
      return [await this.addChunks(s, list), msgs];
    }
    if (ext === 'xlsx' || ext === 'xlsm') {
      const s = await this.newSource(key, name, 'doc', grp); const list = [];
      for (const [sh, t] of await xlsxText(buf)) for (const p of splitText(t, 1500, 0)) list.push({ k: 'doc', t: `${name} — sheet ${sh}`, x: p, r: sh });
      return [await this.addChunks(s, list), msgs];
    }
    if (ext === 'epub') {
      const s = await this.newSource(key, name, 'doc', grp); const list = [];
      for (const [ch, t] of await epubText(buf)) for (const p of splitText(t)) list.push({ k: 'doc', t: `${name} — ${ch}`, x: p, r: ch });
      return [await this.addChunks(s, list), msgs];
    }
    if (ext === 'doc' || ext === 'xls') return [0, [`${name}: định dạng cũ .${ext} — hãy lưu lại thành .${ext}x rồi nạp`]];
    if (buf.byteLength > 8 * 1048576) return [0, [`${name}: file chữ quá lớn, bỏ qua`]];
    const u8 = new Uint8Array(buf);
    if (u8.subarray(0, 4096).includes(0) && !(u8[0] === 0xff && u8[1] === 0xfe)) return [0, []];
    let text = decodeText(u8);
    if (ext === 'html' || ext === 'htm') text = htmlToText(text);
    if (CODE_EXT.has(ext)) {
      const s = await this.newSource(key, name, 'code', grp);
      return [await this.addChunks(s, splitCode(text).map(([ln, p]) => { const fd = firstDef(p); return { k: 'code', t: name + (fd ? ' — ' + fd : ''), x: p, r: 'dòng ' + ln }; })), msgs];
    }
    if (!TEXT_EXT.has(ext) && ext) return [0, [`${name}: chưa hỗ trợ loại file .${ext}`]];
    const s = await this.newSource(key, name, 'doc', grp);
    return [await this.addDoc(s, name, text), msgs];
  },
  async addDoc(s, name, text) {
    const list = []; let section = '';
    for (let b of ('\n' + (text || '')).split(/\n(?=#{1,4} )/)) {
      b = b.trim(); if (!b) continue;
      const m = /^#{1,4} (.+)/.exec(b); if (m) section = m[1].trim().slice(0, 120);
      for (const p of splitText(b)) list.push({ k: 'doc', t: name + (section ? ' — ' + section : ''), x: p, r: section });
    }
    return this.addChunks(s, list);
  },
  async ingestZip(key, name, buf, prog) {
    const z = await unzip(buf);
    const by = (n) => z.files.find((f) => f.name.replace(/^.*\//, '').toLowerCase() === n);
    if (by('conversations.json')) {
      const s = await this.newSource(key, name, 'claude');
      let n = 0;
      if (prog) prog('Đang giải nén file xuất Claude...');
      const obj = JSON.parse(await z.text(by('conversations.json')));
      if (isClaudeConvs(obj)) n += await this.claudeConvs(s, obj, prog);
      try { if (by('projects.json')) n += await this.claudeProjects(s, JSON.parse(await z.text(by('projects.json')))); } catch (e) { /* */ }
      try { if (by('memories.json')) n += await this.claudeMemories(s, JSON.parse(await z.text(by('memories.json')))); } catch (e) { /* */ }
      return [n, []];
    }
    const roots = new Set(z.files.map((f) => f.name.split('/')[0]));
    const strip = roots.size === 1 && z.files.every((f) => f.name.includes('/')) ? [...roots][0] + '/' : '';
    const repo = name.replace(/\.zip$/i, ''); let n = 0; const msgs = [];
    const files = z.files.filter((f) => {
      if (f.dir || f.usize > 60 * 1048576) return false;
      const parts = f.name.split('/');
      if (parts.slice(0, -1).some((p) => SKIP_DIRS.has(p) || (p.startsWith('.') && p !== '.github'))) return false;
      const e = extOf(f.name); return (CODE_EXT.has(e) || TEXT_EXT.has(e) || ['docx', 'pdf', 'xlsx', 'epub'].includes(e)) && e !== 'zip';
    });
    for (let i = 0; i < files.length; i++) {
      if (this.cancel) { msgs.push('Đã dừng.'); break; }
      const f = files[i]; if (prog && i % 5 === 0) prog(`[${i + 1}/${files.length}] ${f.name}`);
      const fn = strip && f.name.startsWith(strip) ? f.name.slice(strip.length) : f.name;
      try { const u = await z.read(f); const [k, m] = await this.ingest(key + '::' + f.name, `${repo}/${fn}`, extOf(fn), u.buffer.slice(u.byteOffset, u.byteOffset + u.byteLength), key, null); n += k; msgs.push(...m); } catch (e) { msgs.push(`${fn}: lỗi ${e.message || e}`); }
    }
    await this.newSource(key, name + ' (gói)', 'zip', key);
    return [n, msgs];
  },
  async claudeConvs(s, convs, prog) {
    let n = 0;
    for (let ci = 0; ci < convs.length; ci++) {
      if (this.cancel) break;
      const cv = convs[ci]; if (prog && ci % 10 === 0) { prog(`Hội thoại Claude ${ci + 1}/${convs.length}`); await new Promise((r) => setTimeout(r, 0)); }
      const title = (cv.name || '').trim() || '(không tên)'; const date = (cv.created_at || '').slice(0, 10);
      const ct = date ? `${title} (${date})` : title; const uuid = cv.uuid || `${s.id}-${ci}`;
      const list = []; const body = []; let q = '', answers = [], firstQ = '';
      const flush = () => {
        if (!q && !answers.length) return;
        const a = answers.join('\n\n').trim(); const qq = q.trim();
        const whole = qq ? `Hỏi: ${qq}\n\nĐáp: ${a}` : `Đáp: ${a}`;
        if (whole.length <= 2000) list.push({ k: 'chat', t: ct, x: whole, r: uuid, ts: date });
        else {
          const head = qq ? `Hỏi: ${qq.slice(0, 400)}\n\n` : '';
          if (qq.length > 400) for (const p of splitText(qq, 1600, 100)) list.push({ k: 'chat', t: ct + ' — câu hỏi', x: 'Hỏi: ' + p, r: uuid, ts: date });
          splitText(a, 1600, 150).forEach((p, k) => list.push({ k: 'chat', t: ct, x: head + (k ? 'Đáp (tiếp): ' : 'Đáp: ') + p, r: uuid, ts: date }));
        }
        for (const m of a.matchAll(CODE_BLOCK)) {
          if (m[2].length < 200) continue;
          for (const [, p] of splitCode(m[2], 90, 6)) list.push({ k: 'code', t: `${ct} — code ${m[1] || ''}`.trim(), x: `# Yêu cầu: ${qq.slice(0, 200)}\n${p}`, r: uuid, ts: date });
        }
      };
      for (const m of cv.chat_messages || []) {
        let t = msgText(m);
        for (const att of m.attachments || []) {
          const ec = (att.extracted_content || '').trim();
          if (ec) { const fn = att.file_name || 'tệp đính kèm'; for (const p of splitText(ec)) list.push({ k: 'doc', t: `${ct} — đính kèm ${fn}`, x: p, r: uuid, ts: date }); t += `\n[Đính kèm: ${fn}]`; }
        }
        if (!t) continue;
        if (m.sender === 'human') { flush(); q = t; answers = []; if (!firstQ) firstQ = t.slice(0, 500); body.push('👤 ' + t); }
        else { answers.push(t); body.push('🤖 ' + t); }
      }
      flush();
      if (body.length) {
        const old = await reqP(this.db.transaction('convs').objectStore('convs').get(uuid));
        const summary = old ? old.summary || '' : '';
        await reqP(this.db.transaction('convs', 'readwrite').objectStore('convs').put({ uuid, s: s.id, name: title, created: cv.created_at || '', n: (cv.chat_messages || []).length, q: firstQ, body: body.join('\n\n'), summary }));
        if (summary) list.push({ k: 'summary', t: 'Tóm tắt: ' + title, x: summary, r: uuid });
      }
      n += await this.addChunks(s, list);
    }
    return n;
  },
  async claudeProjects(s, projects) {
    const list = [];
    for (const p of projects) {
      const pn = p.name || 'Project';
      if (p.description) list.push({ k: 'note', t: 'Project Claude: ' + pn, x: 'Mô tả: ' + p.description });
      if (p.prompt_template) list.push({ k: 'note', t: `Project Claude: ${pn} — hướng dẫn`, x: p.prompt_template });
      for (const d of p.docs || []) {
        const fn = d.filename || 'tài liệu';
        if (CODE_EXT.has(extOf(fn))) for (const [ln, x] of splitCode(d.content || '')) list.push({ k: 'code', t: `${pn}/${fn}`, x, r: 'dòng ' + ln });
        else for (const x of splitText(d.content || '')) list.push({ k: 'doc', t: `${pn}/${fn}`, x });
      }
    }
    return this.addChunks(s, list);
  },
  async claudeMemories(s, obj) {
    const list = [];
    for (const it of Array.isArray(obj) ? obj : [obj]) {
      if (!it || typeof it !== 'object') continue;
      if (it.conversations_memory) for (const x of splitText(it.conversations_memory)) list.push({ k: 'note', t: 'Bộ nhớ Claude', x });
      for (const [k, v] of Object.entries(it.project_memories || {})) for (const x of splitText(String(v))) list.push({ k: 'note', t: 'Bộ nhớ Claude — project ' + k, x });
    }
    return this.addChunks(s, list);
  },
  async addNote(title, text, kind = 'note') {
    let s = this.sources.find((x) => x.key === '__notes__');
    if (!s) s = await this.newSource('__notes__', 'Ghi nhớ & Dạy AI', 'note');
    const d = new Date().toISOString().slice(0, 10);
    return this.addChunks(s, splitText(text, 1800, 100).map((x) => ({ k: kind, t: title, x, ts: d })));
  },
  async convs() { return (await reqP(this.db.transaction('convs').objectStore('convs').getAll())).sort((a, b) => (b.created || '').localeCompare(a.created || '')); },
  async conv(uuid) { return reqP(this.db.transaction('convs').objectStore('convs').get(uuid)); },
  async setSummary(uuid, summary) {
    const c = await this.conv(uuid); if (!c) return;
    c.summary = summary; await reqP(this.db.transaction('convs', 'readwrite').objectStore('convs').put(c));
    const old = this.docs.filter((d) => d.alive && d.k === 'summary' && d.r === uuid);
    if (old.length) { const tx = this.db.transaction('chunks', 'readwrite'); for (const d of old) { tx.objectStore('chunks').delete(d.id); this._unindex(d.id); } await txDone(tx); }
    const src = this.sources.find((x) => x.id === c.s) || this.sources.find((x) => x.key === '__notes__') || await this.newSource('__notes__', 'Ghi nhớ & Dạy AI', 'note');
    await this.addChunks(src, [{ k: 'summary', t: 'Tóm tắt: ' + c.name, x: summary, r: uuid }]);
  },

  // ---------------------------------------------------- nhập / xuất kho với PC (.akb = JSON nén gzip)
  async importAkb(file, prog) {
    if (prog) prog('Đang giải nén kho từ PC...');
    const txt = await new Response(file.stream().pipeThrough(new DecompressionStream('gzip'))).text();
    const obj = JSON.parse(txt);
    if (obj.app !== 'AILocal') throw new Error('Không phải file kho của AI Local');
    const map = new Map();
    for (const s of obj.sources) {
      if (s.key === '__notes__') { map.set(s.id, this.sources.find((x) => x.key === '__notes__') || await this.newSource('__notes__', s.name, 'note')); continue; }
      map.set(s.id, await this.newSource('import::' + s.key, s.name, s.kind, s.grp || ''));
    }
    const groups = new Map();
    for (const [sid, k, t, x, r, ts] of obj.chunks) { if (!map.has(sid)) continue; let g = groups.get(sid); if (!g) groups.set(sid, (g = [])); g.push({ k, t, x, r, ts }); }
    let n = 0, done = 0;
    for (const [sid, list] of groups) {
      for (let i = 0; i < list.length; i += 2000) { n += await this.addChunks(map.get(sid), list.slice(i, i + 2000)); done += Math.min(2000, list.length - i); if (prog) prog(`Nhập kho ${done}/${obj.chunks.length}...`); }
    }
    const first = map.values().next().value;
    const tx = this.db.transaction('convs', 'readwrite');
    for (const c of obj.convs || []) tx.objectStore('convs').put({ uuid: c.uuid, s: first ? first.id : 0, name: c.name, created: c.created, n: c.n, q: c.q, body: c.body, summary: c.summary || '' });
    await txDone(tx);
    return [n, []];
  },
  async exportAkb() {
    const ch = await reqP(this.db.transaction('chunks').objectStore('chunks').getAll());
    const obj = { app: 'AILocal', ver: 1, time: new Date().toISOString().slice(0, 16).replace('T', ' '),
      sources: this.sources.filter((s) => s.kind !== 'zip').map((s) => ({ id: s.id, key: s.key, name: s.name, kind: s.kind, grp: s.grp || '' })),
      chunks: ch.map((c) => [c.s, c.k, c.t, c.x, c.r || '', c.ts || '']),
      convs: (await this.convs()).map((c) => ({ uuid: c.uuid, name: c.name, created: c.created, n: c.n, q: c.q, body: c.body, summary: c.summary || '' })) };
    const blob = new Blob([JSON.stringify(obj)]).stream().pipeThrough(new CompressionStream('gzip'));
    return new Uint8Array(await new Response(blob).arrayBuffer());
  },

  // ---------------------------------------------------- tìm kiếm (BM25 + thưởng cụm từ / độ phủ)
  search(query, k = 6, kinds = null, maxChars = 0) {
    const terms = [...new Set(queryTerms(query))].slice(0, 24);
    if (!terms.length) return [];
    const N = Math.max(1, this.docs.length); const avg = this.totalLen / N || 1;
    const sc = new Map();
    for (const t of terms) {
      const p = this.post.get(t); if (!p) continue;
      const df = this.df.get(t) || 0; const idf = Math.log(1 + (N - df + 0.5) / (df + 0.5));
      for (let i = 0; i < p.length; i += 2) {
        const d = this.docs[p[i]]; if (!d.alive || (kinds && !kinds.includes(d.k))) continue;
        const f = p[i + 1]; sc.set(p[i], (sc.get(p[i]) || 0) + idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * d.len / avg)));
      }
    }
    const qw = norm(query).split(' ').filter(Boolean); const bigr = qw.slice(1).map((w, i) => qw[i] + ' ' + w);
    let out = [];
    for (const [i, s] of sc) {
      const d = this.docs[i]; const bset = new Set(d.body.split(' '));
      const cover = terms.filter((t) => bset.has(t)).length / terms.length;
      const bi = bigr.filter((b) => d.body.includes(b)).length / Math.max(1, bigr.length);
      out.push({ ...d, score: s * (0.5 + cover) + 2 * bi + ((d.k === 'note' || d.k === 'summary') && cover >= 0.5 ? 1.5 : 0) });
    }
    out.sort((a, b) => b.score - a.score);
    if (out.length) { const top = out[0].score; out = out.filter((d) => d.score >= top * 0.2); }
    const res = []; const per = new Map();
    for (const d of out) { const key = d.s + '|' + d.r; if ((per.get(key) || 0) >= 3) continue; per.set(key, (per.get(key) || 0) + 1); res.push(d); if (res.length >= k) break; }
    if (maxChars) { let tot = 0; const cut = []; for (const d of res) { if (tot + d.x.length > maxChars && cut.length) break; tot += d.x.length; cut.push(d); } return cut; }
    return res;
  },
};
