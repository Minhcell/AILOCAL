// AI LOCAL TRÍ THỨC — bản Android (chạy offline: llama.cpp WebAssembly + kho kiến thức IndexedDB)
'use strict';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const bridge = window.AndroidBridge || null;
const toast = (t) => (bridge ? bridge.toast(t) : console.log(t));
const awake = (on) => { try { bridge && bridge.keepAwake(on); } catch (e) { /* */ } };

// ============================================================ CÀI ĐẶT
const DEF = { model: '', ctx: 6144, temp: 0.3, k: 5, ref: 4000, hist: 2 };
const S = { cfg: Object.assign({}, DEF), builtinInfo: null, history: [], view: [], busy: false, cancel: null, sumStop: false };
try { Object.assign(S.cfg, JSON.parse(localStorage.getItem('ailocal_cfg') || '{}')); } catch (e) { /* */ }
const saveCfg = () => { try { localStorage.setItem('ailocal_cfg', JSON.stringify(S.cfg)); } catch (e) { /* */ } };

// ============================================================ LỜI NHẮC CHO AI (giống bản PC)
const SYS_RAG = `Bạn là "AI Local Trí Thức" — trợ lý AI chạy offline trên điện thoại của người dùng, trả lời bằng tiếng Việt.
Bạn được cung cấp các TÀI LIỆU THAM KHẢO lấy từ kho kiến thức riêng của người dùng (hội thoại cũ với Claude, code các app đã làm, tài liệu, sách, ghi chú), đánh số [1], [2]...
Quy tắc:
- Ưu tiên dùng thông tin trong tài liệu tham khảo. Khi dùng, ghi số nguồn ngay sau ý đó, ví dụ: ... [2].
- Tổng hợp các ý từ nhiều nguồn thành câu trả lời mạch lạc, có cấu trúc.
- Nếu tài liệu không có thông tin cần thiết, nói rõ "Kho kiến thức chưa có thông tin này", rồi trả lời theo hiểu biết chung và ghi rõ đó là hiểu biết chung.
- Không bịa tên file, số liệu, đường dẫn không có trong tài liệu. Trả lời ngắn gọn, đúng trọng tâm.`;
const SYS_CODE = `Bạn là lập trình viên giỏi, chạy offline, trả lời bằng tiếng Việt.
Bạn có thể nhận các ĐOẠN CODE/KINH NGHIỆM CŨ từ kho kiến thức của người dùng (đánh số [1], [2]...). Hãy học theo cách làm trong đó nếu phù hợp.
Quy tắc: viết code HOÀN CHỈNH, CHẠY ĐƯỢC, không lược bớt; đặt code trong khối \`\`\` có ghi ngôn ngữ; chú thích ngắn bằng tiếng Việt; sau code giải thích ngắn cách chạy và ghi nguồn [n] nếu dựa vào code cũ. Khi sửa code: giữ nguyên chức năng và giao diện đang có, chỉ sửa phần được yêu cầu.`;
const SYS_FREE = `Bạn là "AI Local Trí Thức" — trợ lý AI chạy offline, trả lời bằng tiếng Việt, rõ ràng, chính xác, ngắn gọn. Nếu không chắc chắn, hãy nói là không chắc.`;
const SYS_SUM = `Bạn tóm tắt một cuộc hội thoại giữa người dùng và trợ lý AI (Claude) để lưu vào kho ý tưởng. Trả lời bằng tiếng Việt, ĐÚNG khuôn dạng sau, mỗi mục 1-4 gạch đầu dòng ngắn:

**Ý tưởng / mục tiêu:**
- ...
**Đã làm / kết quả:**
- ...
**Công nghệ, cách làm chính:**
- ...
**Bài học, lưu ý:**
- ...
**Việc còn dở / hướng phát triển:**
- ... (ghi "Không có" nếu không có)`;

function buildRefs(hits) {
  return hits.map((d, i) => `[${i + 1}] (${KIND_NAME[d.k] || d.k}) ${d.t}${d.r && (d.k === 'doc' || d.k === 'code') ? ' — ' + d.r : ''}\n${d.x}`).join('\n\n');
}

// ============================================================ AI CÓ SẴN (llama.cpp WebAssembly)
class AIError extends Error { constructor(m, code) { super(m); this.code = code; } }
const AI = { wl: null, ctx: 0, name: '', loading: null };
const quietLog = { debug() {}, log() {}, warn: (...a) => console.warn(...a), error: (...a) => console.error(...a) };
const OPFS_PREFIX = '📱 ';
async function opfsDir() { const root = await navigator.storage.getDirectory(); return root.getDirectoryHandle('models', { create: true }); }
async function opfsModels() {
  try { const d = await opfsDir(); const out = []; for await (const [name, h] of d.entries()) if (h.kind === 'file' && /\.gguf$/i.test(name)) out.push(name); return out.sort(); } catch (e) { return []; }
}
async function allModels() { const l = S.builtinInfo ? [S.builtinInfo.name] : []; for (const n of await opfsModels()) l.push(OPFS_PREFIX + n); return l; }
async function importModelFile(file, onProgress) {
  if (!/\.gguf$/i.test(file.name)) throw new Error('File phải có đuôi .gguf');
  const d = await opfsDir(); const fh = await d.getFileHandle(file.name, { create: true }); const w = await fh.createWritable();
  const rd = file.stream().getReader(); let done = 0;
  try { for (;;) { const r = await rd.read(); if (r.done) break; await w.write(r.value); done += r.value.length; onProgress(done / file.size); } await w.close(); } catch (e) { try { await w.abort(); } catch (x) { /* */ } try { await d.removeEntry(file.name); } catch (x) { /* */ } throw e; }
  return OPFS_PREFIX + file.name;
}
async function modelBlob(display) {
  if (display.startsWith(OPFS_PREFIX)) { const d = await opfsDir(); return (await d.getFileHandle(display.slice(OPFS_PREFIX.length))).getFile(); }
  const r = await fetch('model/' + S.builtinInfo.file); if (!r.ok) throw new Error('không đọc được file model'); return r.blob();
}
async function aiLoad(ctx) {
  const all = await allModels();
  const name = all.includes(S.cfg.model) ? S.cfg.model : all[0] || '';
  if (AI.wl && AI.ctx === ctx && AI.name === name) return AI.wl;
  if (AI.loading) return AI.loading;
  if (!name) throw new AIError('Chưa có file AI trong app.\n→ Cài bản AILocal-Android-1.5B.apk (đã kèm AI), hoặc chép file qwen2.5-1.5b-instruct-q4_k_m.gguf vào điện thoại rồi vào ⚙ Cài đặt → "📥 Chép file AI vào app".');
  AI.loading = (async () => {
    if (AI.wl) { try { await AI.wl.exit(); } catch (e) { /* */ } AI.wl = null; }
    setLabel('⏳ Đang nạp AI vào bộ nhớ (10–60 giây)...');
    try {
      const mod = await import(new URL('vendor/wllama/index.js', location.href).href);
      const wr = await fetch('vendor/wllama/wasm/wllama.wasm'); if (!wr.ok) throw new Error('thiếu file wllama.wasm');
      const wasmUrl = URL.createObjectURL(new Blob([await wr.arrayBuffer()], { type: 'application/wasm' }));
      const wl = new mod.Wllama({ default: wasmUrl }, { suppressNativeLog: true, logger: quietLog });
      const blob = await modelBlob(name); const hc = navigator.hardwareConcurrency || 4;
      const opt = { n_ctx: ctx, n_batch: 512, n_threads: Math.max(2, Math.min(hc - 2, 6)) };
      try { await wl.loadModel([blob], Object.assign({ flash_attn: true }, opt)); } catch (e) { if (/abort|memory/i.test(String(e && e.message))) throw e; await wl.loadModel([blob], opt); }
      AI.wl = wl; AI.ctx = ctx; AI.name = name; return wl;
    } catch (e) {
      throw new AIError('Không nạp được AI: ' + (e.message || e) + '\n→ Điện thoại có thể không đủ bộ nhớ: đóng bớt ứng dụng, giảm "Bộ nhớ ngữ cảnh" trong ⚙ Cài đặt (ví dụ 4096) hoặc dùng model 1.5B.');
    } finally { showModel(); }
  })();
  try { return await AI.loading; } finally { AI.loading = null; }
}
function looping(text) {
  const tail = text.slice(-2000);
  for (let L = 8; L <= 300; L++) {
    const reps = Math.max(4, Math.min(12, Math.floor(480 / L))); if (tail.length < L * reps) break;
    const u = tail.slice(-L); if (!u.replace(/[\s=\-_*#~.+|/\\]/g, '')) continue;
    if (tail.slice(-L * reps) === u.repeat(reps)) return true;
  }
  return false;
}
async function aiChat(system, messages, emit, maxTokens = 0) {
  const ctx = +S.cfg.ctx || 6144; const wl = await aiLoad(ctx);
  const ctrl = new AbortController(); S.cancel = () => ctrl.abort();
  if (/qwen3/i.test(AI.name)) system += '\n/no_think';
  const all = [{ role: 'system', content: system }, ...messages];
  const est = Math.ceil(all.reduce((n, m) => n + m.content.length, 0) / 2.5) + 64; const room = ctx - est - 64;
  if (room < 200) throw new AIError('Nội dung dài quá bộ nhớ ngữ cảnh (khoảng ' + est + ' token).\n→ Tăng "Bộ nhớ ngữ cảnh" trong ⚙ Cài đặt, giảm "Tối đa ký tự tài liệu", hoặc hỏi ngắn hơn.');
  let produced = 0, acc = '', looped = false;
  setLabel('🤖 AI đang trả lời...');
  try {
    await wl.createChatCompletion({
      messages: all, stream: true, temperature: +S.cfg.temp || 0.3, top_k: 40, top_p: 0.95, min_p: 0.05, penalty_repeat: 1.1,
      max_tokens: maxTokens > 0 ? Math.min(maxTokens, room) : room, abortSignal: ctrl.signal,
      onData: (c) => {
        if (looped) return; const c0 = c && c.choices && c.choices[0]; const d = c0 && c0.delta;
        if (d && d.content) { produced++; emit(d.content); acc = (acc + d.content).slice(-3000); if (produced % 24 === 0 && looping(acc)) { looped = true; ctrl.abort(); } }
      },
    });
  } catch (e) {
    if (looped) return;
    if (ctrl.signal.aborted || /abort/i.test(String(e && (e.name + e.message)))) throw new AIError('Đã dừng.', -1);
    if (produced && /context|kv|n_ctx|full/i.test(String(e.message))) return;
    throw new AIError('AI báo lỗi: ' + (e.message || e));
  } finally { S.cancel = null; showModel(); }
}

// ============================================================ HIỂN THỊ
function md(text) {
  text = text.replace(/<think>[\s\S]*?(<\/think>|$)/g, '');
  const parts = text.split(/(```[^\n]*\n[\s\S]*?(?:```|$))/);
  return parts.map((p) => {
    if (p.startsWith('```')) {
      const m = /^```([^\n]*)\n([\s\S]*?)(?:```)?$/.exec(p); const code = m ? m[2] : p;
      return `<pre class="code"><button class="cpy" data-code="${esc(code)}">Chép</button><b class="muted">${esc(m ? m[1] : '')}</b>\n${esc(code.replace(/\n$/, ''))}</pre>`;
    }
    let h = esc(p);
    h = h.replace(/`([^`\n]+)`/g, '<code class="il">$1</code>').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
      .replace(/^#{1,4} (.+)$/gm, '<b style="color:#0f766e">$1</b>').replace(/^\s*[-*] (.+)$/gm, '&nbsp;• $1')
      .replace(/\[(\d{1,2})\]/g, '<a class="ref" data-ref="$1">[$1]</a>');
    return h.replace(/\n/g, '<br>');
  }).join('');
}
function setLabel(t) { $('aiLabel').textContent = t; }
function showModel() { setLabel(AI.name ? '🧠 ' + AI.name.replace(OPFS_PREFIX, '') : (S.builtinInfo || S.cfg.model ? '🧠 ' + (S.cfg.model || S.builtinInfo.name).replace(OPFS_PREFIX, '') : '⚠ chưa có model AI')); }
let renderPending = false;
function renderChat() {
  if (renderPending) return; renderPending = true;
  requestAnimationFrame(() => {
    renderPending = false;
    const log = $('chatLog');
    if (!S.view.length) {
      const st = KB.stats();
      log.innerHTML = `<div class="msg"><b>AI chạy offline trên điện thoại</b>, không cần Internet.<br>Kho: <b>${st.sources}</b> nguồn — ${st.chat} đoạn hội thoại Claude, ${st.code} đoạn code, ${st.doc} đoạn tài liệu, ${st.note} ghi nhớ, ${st.summary} tóm tắt.<br><br>• Nạp kiến thức ở thẻ 📚 Kho (hoặc nhập kho đã làm sẵn từ PC).<br>• Bấm số <b>[1]</b>, <b>[2]</b> để xem nguồn. Bấm 👍 khi câu trả lời tốt để AI ghi nhớ.</div>`;
      return;
    }
    log.innerHTML = S.view.map((v, idx) => {
      if (v.role === 'user') return `<div class="msg user">${esc(v.text).replace(/\n/g, '<br>')}</div>`;
      if (v.role === 'err') return `<div class="msg err">⚠ ${esc(v.text)}</div>`;
      let h = `<div class="msg">${v.text ? md(v.text).replace(/data-ref="/g, `data-v="${idx}" data-ref="`) : '<span class="muted">' + esc(v.status || '...') + '</span>'}</div>`;
      if (v.refs && v.refs.length) h += `<div class="refs"><b>Nguồn:</b><br>${v.refs.map((d, i) => `<a class="ref" data-ref="${i + 1}" data-v="${idx}">[${i + 1}]</a> ${esc(d.t.slice(0, 80))} <span class="muted">(${KIND_NAME[d.k] || d.k})</span>`).join('<br>')}</div>`;
      return h;
    }).join('');
    log.scrollTop = log.scrollHeight;
  });
}
function modal(title, html, buttons = []) {
  $('mTitle').textContent = title; $('mBody').innerHTML = html; const f = $('mFoot'); f.innerHTML = '';
  for (const [t, fn, cls] of buttons) { const b = document.createElement('button'); b.textContent = t; if (cls) b.className = cls; b.onclick = fn; f.appendChild(b); }
  $('modal').classList.remove('hidden');
}
const closeModal = () => $('modal').classList.add('hidden');
$('mClose').onclick = closeModal;
document.addEventListener('click', (e) => {
  const c = e.target.closest('.cpy'); if (c) { copy(c.dataset.code); return; }
  const a = e.target.closest('a.ref'); if (!a) return;
  const vi = a.dataset.v !== undefined ? +a.dataset.v : (() => { const el = a.closest('#chatLog') ? S.view.map((v, i) => [v, i]).filter(([v]) => v.refs && v.refs.length).pop() : null; return el ? el[1] : -1; })();
  const v = S.view[vi]; const d = v && v.refs ? v.refs[+a.dataset.ref - 1] : null;
  if (d) modal(d.t, `<div class="small muted">${esc(KIND_NAME[d.k] || d.k)} ${esc(d.r || '')}</div><div style="white-space:pre-wrap">${esc(d.x)}</div>`);
});
function copy(t) { if (bridge) bridge.copyText(t); else navigator.clipboard.writeText(t); }
window.onBack = () => {
  if (!$('modal').classList.contains('hidden')) { closeModal(); return true; }
  if (!$('tabChat').classList.contains('active')) { switchTab('tabChat'); return true; }
  return false;
};
function switchTab(id) {
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.id === id));
  document.querySelectorAll('#bottom button').forEach((b) => b.classList.toggle('on', b.dataset.tab === id));
  if (id === 'tabKb') renderKb(); if (id === 'tabIdeas') renderIdeas(); if (id === 'tabSet') renderSet(); if (id === 'tabChat') renderChat();
}
document.querySelectorAll('#bottom button').forEach((b) => (b.onclick = () => switchTab(b.dataset.tab)));

// ============================================================ HỎI AI
function setBusy(b) { S.busy = b; $('btnSend').classList.toggle('hidden', b); $('btnStop').classList.toggle('hidden', !b); awake(b); }
async function send() {
  const q = $('inp').value.trim(); if (!q || S.busy) return;
  $('inp').value = '';
  const mode = $('selMode').value; let kinds = $('selFilter').value ? $('selFilter').value.split(',') : null;
  let query = q;
  if (queryTerms(q).length < 4) { const prev = S.history.filter((h) => h.role === 'user').slice(-1).map((h) => h.content); query = prev.concat([q]).join(' '); }
  let system = mode === 'code' ? SYS_CODE : mode === 'free' ? SYS_FREE : SYS_RAG;
  if (mode === 'code' && !kinds) kinds = ['code', 'chat', 'note', 'summary'];
  const msgs = S.history.slice(-(+S.cfg.hist || 0) * 2).map((h) => ({ role: h.role, content: h.content.slice(-2500) }));
  msgs.push({ role: 'user', content: q });
  S.view.push({ role: 'user', text: q });
  const v = { role: 'ai', text: '', refs: [], status: '🔎 Đang tìm trong kho...' }; S.view.push(v);
  S.history.push({ role: 'user', content: q });
  setBusy(true); renderChat();
  try {
    if (mode !== 'free') {
      const budget = Math.min(+S.cfg.ref || 4000, Math.floor((+S.cfg.ctx || 6144) * 0.45 * 2.5));
      const hits = KB.search(query, +S.cfg.k || 5, kinds, budget); v.refs = hits;
      system += hits.length ? '\n\n=== TÀI LIỆU THAM KHẢO ===\n' + buildRefs(hits) + '\n=== HẾT TÀI LIỆU ===' : '\n\n(Không tìm thấy tài liệu liên quan trong kho kiến thức.)';
    }
    v.status = AI.wl ? '🤖 AI đang trả lời...' : '⏳ Đang nạp AI (lần đầu 10–60 giây)...'; renderChat();
    await aiChat(system, msgs, (t) => { v.text += t; renderChat(); });
    S.history.push({ role: 'assistant', content: v.text });
  } catch (e) {
    if (!(e.code === -1 && v.text)) { S.view.push({ role: 'err', text: e.message || String(e) }); }
    if (v.text) S.history.push({ role: 'assistant', content: v.text }); else { S.view.splice(S.view.indexOf(v), 1); S.history.pop(); }
  } finally { setBusy(false); renderChat(); }
}
$('btnSend').onclick = send;
$('btnStop').onclick = () => S.cancel && S.cancel();
$('btnNew').onclick = () => { if (S.cancel) S.cancel(); S.history = []; S.view = []; renderChat(); };
const lastAnswer = () => { const v = S.view.filter((x) => x.role === 'ai').pop(); return v ? v.text : ''; };
$('btnCopy').onclick = () => { const a = lastAnswer(); if (a) copy(a); };
$('btnGood').onclick = () => {
  const a = lastAnswer(); if (!a) { toast('Chưa có câu trả lời'); return; }
  const q = (S.history.filter((h) => h.role === 'user').pop() || {}).content || '';
  modal('👍 Ghi nhớ vào kho', `<p class="small muted">Sửa lại cho đúng trước khi lưu — AI sẽ dùng nội dung này lần sau.</p><textarea id="gText" rows="12">${esc(`Hỏi: ${q}\n\nĐáp: ${a}`)}</textarea>`,
    [['💾 Lưu', async () => { await KB.addNote('Ghi nhớ: ' + q.slice(0, 80), $('gText').value); closeModal(); toast('Đã ghi nhớ ✔'); }, 'primary']]);
};

// ============================================================ KHO
async function runIngest(files) {
  if (S.ingesting) { toast('Đang nạp, chờ xong đã'); return; }
  S.ingesting = true; KB.cancel = false; awake(true);
  $('btnKbStop').classList.remove('hidden');
  let total = 0; const msgs = [];
  for (const f of files) {
    if (KB.cancel) break;
    $('kbProg').textContent = 'Đang nạp: ' + f.name;
    try { const [n, m] = await KB.addFile(f, (t) => ($('kbProg').textContent = t)); total += n; msgs.push(...m); } catch (e) { msgs.push(`${f.name}: lỗi ${e.message || e}`); }
  }
  S.ingesting = false; awake(false); $('btnKbStop').classList.add('hidden');
  $('kbProg').textContent = `✔ Đã nạp thêm ${total} đoạn kiến thức.`;
  if (msgs.length) modal('Thông báo khi nạp', `<div class="small" style="white-space:pre-wrap">${esc(msgs.slice(0, 300).join('\n'))}</div>`);
  renderKb();
}
$('btnAddFiles').onclick = () => $('fileKb').click();
$('fileKb').onchange = (e) => { const fs = Array.from(e.target.files || []); e.target.value = ''; if (fs.length) runIngest(fs); };
$('btnImportAkb').onclick = () => $('fileAkb').click();
$('fileAkb').onchange = (e) => { const fs = Array.from(e.target.files || []); e.target.value = ''; if (fs.length) runIngest(fs); };
$('btnKbStop').onclick = () => (KB.cancel = true);
$('btnTeach').onclick = () => modal('✍ Dạy AI — thêm kiến thức', '<input id="tTitle" placeholder="Tiêu đề"><br><br><textarea id="tText" rows="10" placeholder="Nội dung: kinh nghiệm, cách làm, quy định, câu trả lời chuẩn..."></textarea>',
  [['💾 Lưu', async () => { const x = $('tText').value.trim(); if (!x) return; await KB.addNote($('tTitle').value.trim() || 'Ghi chú', x); closeModal(); toast('Đã thêm vào kho ✔'); renderKb(); }, 'primary']]);
$('btnExportAkb').onclick = async () => {
  try {
    $('kbProg').textContent = 'Đang xuất kho...';
    const u8 = await KB.exportAkb(); let bin = ''; for (let i = 0; i < u8.length; i += 0x8000) bin += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
    const name = `kho_tri_thuc_${new Date().toISOString().slice(0, 10)}.akb`;
    if (bridge) bridge.saveFile(name, 'application/octet-stream', btoa(bin)); else { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([u8])); a.download = name; a.click(); }
    $('kbProg').textContent = '✔ Đã xuất ' + name;
  } catch (e) { $('kbProg').textContent = 'Lỗi xuất kho: ' + (e.message || e); }
};
$('kbQ').onkeydown = (e) => { if (e.key === 'Enter') kbSearch(); };
$('kbQ').onsearch = kbSearch;
function kbSearch() {
  const hits = KB.search($('kbQ').value, 15);
  $('kbRes').innerHTML = hits.length ? hits.map((d, i) => `<div class="item" data-hit="${i}"><div class="t">${esc(d.t)}</div><div class="s">${esc(KIND_NAME[d.k] || d.k)} · điểm ${d.score.toFixed(1)}</div><div class="x">${esc(d.x.slice(0, 240))}</div></div>`).join('') : '<div class="muted small">(không tìm thấy)</div>';
  $('kbRes').querySelectorAll('.item').forEach((el) => (el.onclick = () => { const d = hits[+el.dataset.hit]; modal(d.t, `<div style="white-space:pre-wrap">${esc(d.x)}</div>`); }));
}
function renderKb() {
  const st = KB.stats();
  $('kbStats').innerHTML = `<b>Kho:</b> ${st.sources} nguồn · hội thoại Claude ${st.chat} đoạn · code ${st.code} · tài liệu ${st.doc} · ghi nhớ ${st.note} · tóm tắt ${st.summary}`;
  const groups = new Map(); const singles = [];
  for (const s of KB.sources) { if (s.kind === 'zip') continue; if (s.grp) { if (!groups.has(s.grp)) groups.set(s.grp, []); groups.get(s.grp).push(s); } else singles.push(s); }
  const rows = [];
  for (const [g, list] of groups) rows.push({ id: 'g:' + g, name: '📁 ' + g.split('|')[0].replace(/\.zip$/i, ''), kind: 'Nhóm ' + list.length + ' file', n: list.reduce((a, s) => a + s.n, 0), ids: list.map((s) => s.id) });
  for (const s of singles) rows.push({ id: s.id, name: s.name, kind: KIND_NAME[s.kind] || s.kind, n: s.n, ids: [s.id], added: s.added });
  $('srcList').innerHTML = rows.length ? rows.map((r, i) => `<div class="item"><div class="row"><div style="flex:1"><div class="t">${esc(r.name)}</div><div class="s">${esc(r.kind)} · ${r.n} đoạn${r.added ? ' · ' + new Date(r.added).toLocaleDateString('vi-VN') : ''}</div></div><button data-view="${i}">👁</button><button data-del="${i}">🗑</button></div></div>`).join('') : '<div class="muted small">Chưa có nguồn nào.</div>';
  $('srcList').querySelectorAll('[data-del]').forEach((b) => (b.onclick = async () => {
    const r = rows[+b.dataset.del]; if (!confirm('Xóa "' + r.name + '" khỏi kho?')) return;
    for (const id of r.ids) await KB.deleteSource(id);
    const marker = KB.sources.find((s) => s.kind === 'zip' && 'g:' + s.grp === r.id); if (marker) await KB.deleteSource(marker.id);
    renderKb();
  }));
  $('srcList').querySelectorAll('[data-view]').forEach((b) => (b.onclick = () => {
    const r = rows[+b.dataset.view]; const ch = r.ids.flatMap((id) => KB.chunksOf(id)).slice(0, 200);
    modal(r.name, ch.map((d) => `<div class="item"><div class="t">${esc(d.t)}</div><div style="white-space:pre-wrap;font-size:13px">${esc(d.x)}</div></div>`).join('') || '(trống)');
  }));
}

// ============================================================ Ý TƯỞNG
let ideaRows = [];
async function renderIdeas() {
  const all = await KB.convs(); const f = tokens($('ideaQ').value);
  ideaRows = f.length ? all.filter((c) => { const b = norm(`${c.name} ${c.q} ${c.summary}`); return f.every((t) => b.includes(t)); }) : all;
  const done = all.filter((c) => c.summary).length;
  if (!S.summarizing) $('ideaInfo').textContent = `${ideaRows.length} hội thoại — ${done}/${all.length} đã tóm tắt. (Nạp file xuất dữ liệu Claude ở thẻ 📚 Kho)`;
  $('ideaList').innerHTML = ideaRows.slice(0, 400).map((c, i) => `<div class="item" data-i="${i}"><div class="t">${c.summary ? '✔ ' : ''}${esc(c.name)}</div><div class="s">${esc((c.created || '').slice(0, 10))} · ${c.n} tin</div><div class="x">${esc((c.summary || c.q || '').slice(0, 200))}</div></div>`).join('');
  $('ideaList').querySelectorAll('.item').forEach((el) => (el.onclick = () => showConv(ideaRows[+el.dataset.i].uuid)));
}
$('ideaQ').oninput = () => renderIdeas();
async function showConv(uuid) {
  const c = await KB.conv(uuid); if (!c) return;
  const body = c.body.length > 40000 ? c.body.slice(0, 40000) + '\n\n[...còn nữa...]' : c.body;
  modal(c.name, `<div class="small muted">${esc((c.created || '').slice(0, 10))} · ${c.n} tin nhắn</div>${c.summary ? `<div class="sum">${md(c.summary)}</div>` : '<p class="muted"><i>Chưa tóm tắt.</i></p>'}<hr>${md(body)}`,
    [['🤖 Tóm tắt cuộc này', () => { closeModal(); summarize([uuid]); }, 'primary']]);
}
async function summarize(uuids) {
  if (S.busy || S.summarizing) { toast('AI đang bận'); return; }
  S.summarizing = true; S.sumStop = false; awake(true);
  $('btnSumStop').classList.remove('hidden'); $('btnSumAll').disabled = true;
  const lim = Math.floor((+S.cfg.ctx || 6144) * 0.55 * 2.5); let n = 0, err = '';
  for (let i = 0; i < uuids.length && !S.sumStop; i++) {
    const c = await KB.conv(uuids[i]); if (!c) continue;
    let body = c.body; if (body.length > lim) body = body.slice(0, Math.floor(lim * 0.65)) + '\n\n[...lược bớt...]\n\n' + body.slice(-Math.floor(lim * 0.35));
    $('ideaInfo').textContent = `🤖 Đang tóm tắt ${i + 1}/${uuids.length}: ${c.name}`;
    let out = '';
    try { await aiChat(SYS_SUM, [{ role: 'user', content: `Tên hội thoại: ${c.name}\nNgày: ${(c.created || '').slice(0, 10)}\n\n${body}` }], (t) => (out += t), 500); } catch (e) { if (e.code !== -1) err = e.message; break; }
    out = out.replace(/<think>[\s\S]*?<\/think>/g, '').trim();
    if (out) { await KB.setSummary(c.uuid, out); n++; }
  }
  S.summarizing = false; awake(false); $('btnSumStop').classList.add('hidden'); $('btnSumAll').disabled = false;
  await renderIdeas(); $('ideaInfo').textContent = `✔ Đã tóm tắt ${n} hội thoại.` + (err ? ' ⚠ ' + err : '');
}
$('btnSumAll').onclick = async () => {
  const u = (await KB.convs()).filter((c) => !c.summary).map((c) => c.uuid);
  if (!u.length) { toast('Không còn cuộc nào chưa tóm tắt'); return; }
  if (confirm(`AI sẽ tóm tắt ${u.length} hội thoại (mỗi cuộc 1–3 phút trên điện thoại). Có thể Dừng bất cứ lúc nào. Bắt đầu?`)) summarize(u);
};
$('btnSumStop').onclick = () => { S.sumStop = true; if (S.cancel) S.cancel(); };

// ============================================================ CÀI ĐẶT
async function renderSet() {
  const list = await allModels(); const sel = $('selModel');
  sel.innerHTML = list.length ? list.map((m) => `<option ${m === S.cfg.model ? 'selected' : ''}>${esc(m)}</option>`).join('') : '<option value="">(chưa có model)</option>';
  $('selCtx').value = String(S.cfg.ctx); $('inTemp').value = S.cfg.temp; $('inK').value = S.cfg.k; $('inRef').value = S.cfg.ref; $('inHist').value = S.cfg.hist;
}
$('btnSaveSet').onclick = () => {
  Object.assign(S.cfg, { model: $('selModel').value, ctx: +$('selCtx').value, temp: +$('inTemp').value, k: +$('inK').value, ref: +$('inRef').value, hist: +$('inHist').value });
  saveCfg(); showModel(); toast('Đã lưu cài đặt ✔');
};
$('btnImportModel').onclick = () => $('fileModel').click();
$('fileModel').onchange = async (e) => {
  const f = e.target.files && e.target.files[0]; e.target.value = ''; if (!f) return;
  awake(true);
  try { const name = await importModelFile(f, (r) => ($('setProg').textContent = `Đang chép ${f.name}: ${Math.floor(r * 100)}%`)); S.cfg.model = name; saveCfg(); $('setProg').textContent = '✔ Đã chép xong ' + f.name; renderSet(); showModel(); } catch (err) { $('setProg').textContent = 'Lỗi: ' + (err.message || err); }
  awake(false);
};
$('btnDelModel').onclick = async () => {
  const m = $('selModel').value; if (!m.startsWith(OPFS_PREFIX)) { toast('Chỉ xóa được model đã chép vào app'); return; }
  if (!confirm('Xóa ' + m + '?')) return;
  const d = await opfsDir(); await d.removeEntry(m.slice(OPFS_PREFIX.length)); if (S.cfg.model === m) S.cfg.model = ''; saveCfg(); renderSet();
};

// ============================================================ KHỞI ĐỘNG
(async () => {
  renderChat();
  try { const r = await fetch('model/model-info.json'); if (r.ok) S.builtinInfo = await r.json(); } catch (e) { /* bản Lite */ }
  showModel();
  try { await KB.open((t) => setLabel(t)); } catch (e) { modal('Lỗi', 'Không mở được kho dữ liệu: ' + esc(e.message || e)); }
  showModel(); renderChat();
  // Kho làm sẵn đi kèm APK (mã nguồn các repo GitHub): tự nạp lần đầu và khi có bản mới
  try {
    const r = await fetch('kho/info.json');
    if (r.ok) {
      const info = await r.json();
      if (localStorage.getItem('kho_san_ver') !== info.ver) {
        const b = await (await fetch('kho/kho_san.akb')).blob();
        awake(true);
        const [n] = await KB.importAkb(b, (t) => setLabel('📦 Nạp kho làm sẵn: ' + t));
        localStorage.setItem('kho_san_ver', info.ver);
        toast(`Đã nạp sẵn ${n} đoạn kiến thức (mã nguồn các app)`);
        awake(false);
      }
    }
  } catch (e) { console.warn('kho san', e); }
  showModel(); renderChat();
})();
$('inp').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) send(); });
