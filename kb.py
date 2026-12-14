# -*- coding: utf-8 -*-
"""
KHO KIẾN THỨC (chạy offline, không cần Internet)
- Lưu trong 1 file SQLite: nguồn (file đã nạp), đoạn văn (chunk), hội thoại Claude (để tổng hợp ý tưởng)
- Tìm kiếm toàn văn bằng FTS5 + BM25, gõ có dấu hay không dấu đều tìm được
- Nạp: xuất dữ liệu Claude (.zip / conversations.json / projects.json / memories.json),
       repo GitHub (.zip hoặc thư mục), Word .docx, PDF có chữ, TXT/MD/CSV/HTML, Excel .xlsx, EPUB, file code
"""
import gzip
import hashlib
import html
import io
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
import zipfile
from pathlib import Path

# ----------------------------------------------------------------------------- chuẩn hóa chữ
STOP = set("""
la va cua co cho khong duoc cac nhung mot nay do thi voi trong de nhu the nao gi lam sao toi anh em ban hay giup
minh chung ta ho no cai con ra vao len xuong tu den tai ve theo bi boi neu khi da dang se van con nua roi a oi nhe
nha di thoi chi vay ma hoac hay la the nao bao nhieu may o day kia nhieu it rat qua lai cung deu moi tung tat ca
xin vui long hoi muon can biet cach viet giai thich dua lam the nao
the a an and or of to in is are was were be for on with as by it this that what how why which who do does can
""".split())

CODE_EXT = {
    ".py", ".pyw", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".java", ".kt", ".kts", ".c", ".h", ".cpp", ".hpp", ".cc",
    ".cs", ".go", ".rs", ".php", ".rb", ".swift", ".dart", ".lua", ".sql", ".sh", ".bat", ".cmd", ".ps1", ".vbs",
    ".css", ".scss", ".vue", ".svelte", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".gradle", ".xml", ".pro", ".qml",
    ".cmake", ".mk", ".r", ".m", ".pas", ".asm", ".iss", ".nsi", ".spec",
}
TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".log", ".html", ".htm", ".json", ".srt", ".tex"}
DOC_EXT = {".docx", ".pdf", ".xlsx", ".xlsm", ".epub", ".zip", ".akb"}
SUPPORTED = CODE_EXT | TEXT_EXT | DOC_EXT
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".gradle", "build", "dist", ".idea", ".vscode", "venv", ".venv",
             "env", "bin", "obj", ".dart_tool", "Pods", "vendor", "site-packages", ".next", "target"}
SPECIAL_NAMES = {"dockerfile", "makefile", "readme", "license", "cmakelists.txt", "requirements.txt"}
MAX_FILE = 60 * 1024 * 1024          # bỏ qua file quá lớn (60 MB)
MAX_TEXT_FILE = 8 * 1024 * 1024       # file chữ/code quá 8 MB thường là dữ liệu, không phải tài liệu


def norm(s):
    """Chữ thường, bỏ dấu tiếng Việt (đ -> d), chỉ giữ chữ và số."""
    s = (s or "").lower().replace("đ", "d")
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^0-9a-z_]+", " ", s).strip()


def tokens(s):
    return [w for w in norm(s).split() if len(w) > 1 or w.isdigit()]


def query_terms(q):
    ts = tokens(q)
    keep = [t for t in ts if t not in STOP]
    return keep or ts


# ----------------------------------------------------------------------------- cắt đoạn
def split_text(text, size=1200, overlap=150):
    """Cắt văn bản thành các đoạn ~size ký tự, ưu tiên cắt ở chỗ xuống dòng/hết câu."""
    text = re.sub(r"\r\n?", "\n", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    out, i, n = [], 0, len(text)
    while i < n:
        j = min(n, i + size)
        if j < n:
            cut = max(text.rfind("\n\n", i + size // 2, j), text.rfind("\n", i + size // 2, j))
            if cut <= i:
                cut = max(text.rfind(". ", i + size // 2, j), text.rfind("; ", i + size // 2, j))
                cut = cut + 1 if cut > i else -1
            if cut > i:
                j = cut
        piece = text[i:j].strip()
        if piece:
            out.append(piece)
        if j >= n:
            break
        i = max(j - overlap, i + 1)
        # bắt đầu đoạn mới ở đầu 1 từ
        sp = text.find(" ", i, i + 40)
        if 0 < sp - i < 40 and overlap:
            i = sp + 1
    return out


DEF_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class|function|func|fun|public|private|protected|static|void|int|"
                    r"const\s+\w+\s*=|let\s+\w+\s*=|var\s+\w+\s*=|struct|interface|enum|CREATE\s+TABLE|"
                    r"[A-Za-z_][\w<>\[\], ]*\s+\w+\s*\([^;]*\)\s*\{?\s*$)", re.I)


def split_code(code, lines_per=70, overlap=8):
    lines = (code or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) <= lines_per + 10:
        return [(1, "\n".join(lines))] if code.strip() else []
    out, i = [], 0
    while i < len(lines):
        j = min(len(lines), i + lines_per)
        # ưu tiên cắt ngay trước 1 hàm/lớp mới
        if j < len(lines):
            for k in range(j, i + lines_per // 2, -1):
                if DEF_RE.match(lines[k]) and not lines[k].startswith((" " * 8, "\t\t")):
                    j = k
                    break
        piece = "\n".join(lines[i:j])
        if piece.strip():
            out.append((i + 1, piece))
        if j >= len(lines):
            break
        i = max(j - overlap, i + 1)
    return out


def first_def(code):
    for ln in code.split("\n"):
        m = re.match(r"\s*(?:async\s+)?(?:def|class|function|func|fun)\s+([A-Za-z_]\w*)", ln)
        if m:
            return m.group(1)
    return ""


CODE_BLOCK = re.compile(r"```([\w+#.-]*)[^\n]*\n(.*?)```", re.S)


# ----------------------------------------------------------------------------- đọc file
def read_text_bytes(b):
    for enc in ("utf-8-sig", "utf-16") if b[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1258", "latin-1"):
        try:
            return b.decode(enc)
        except Exception:
            pass
    return b.decode("utf-8", "replace")


def html_to_text(s):
    s = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>|</tr>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    return re.sub(r"\n\s*\n\s*", "\n\n", s).strip()


def docx_text(data):
    """Đọc .docx: đoạn văn + bảng, giữ tiêu đề (Heading) để làm mục."""
    try:
        import docx  # python-docx
        d = docx.Document(io.BytesIO(data))
        parts = []
        body = d.element.body
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        for el in body.iterchildren():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "p":
                p = Paragraph(el, d)
                t = p.text.strip()
                if not t:
                    continue
                st = (p.style.name if p.style is not None else "") or ""
                if st.lower().startswith(("heading", "title", "tiêu đề")):
                    parts.append("\n## " + t)
                else:
                    parts.append(t)
            elif tag == "tbl":
                tb = Table(el, d)
                for r in tb.rows:
                    cells = []
                    for c in r.cells:
                        ct = c.text.strip().replace("\n", " ")
                        if ct and (not cells or cells[-1] != ct):
                            cells.append(ct)
                    if cells:
                        parts.append(" | ".join(cells))
        return "\n".join(parts)
    except ImportError:
        pass
    # dự phòng: đọc thẳng XML
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        x = z.read("word/document.xml").decode("utf-8", "ignore")
    x = re.sub(r"</w:p>", "\n", x)
    return html.unescape(re.sub(r"<[^>]+>", "", x))


def pdf_pages(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    out = []
    for i, p in enumerate(r.pages):
        try:
            t = p.extract_text() or ""
        except Exception:
            t = ""
        out.append((i + 1, t))
    return out


def xlsx_text(data):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        rows = []
        for r in ws.iter_rows(values_only=True):
            vals = ["" if v is None else str(v).strip() for v in r]
            while vals and not vals[-1]:
                vals.pop()
            if any(vals):
                rows.append(" | ".join(vals))
            if len(rows) > 20000:
                break
        if rows:
            parts.append((ws.title, "\n".join(rows)))
    return parts


def epub_text(data):
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = sorted(n for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm")))
        for n in names:
            t = html_to_text(read_text_bytes(z.read(n)))
            if len(t) > 40:
                out.append((Path(n).stem, t))
    return out


def msg_text(m):
    t = m.get("text") or ""
    if not t and isinstance(m.get("content"), list):
        t = "\n".join(c.get("text", "") for c in m["content"] if isinstance(c, dict) and c.get("type") == "text")
    return t.strip()


def is_claude_convs(obj):
    return isinstance(obj, list) and obj and isinstance(obj[0], dict) and "chat_messages" in obj[0]


# ----------------------------------------------------------------------------- kho
class KB:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self.lock = threading.RLock()
        self.cancel = False
        with self.lock:
            c = self.db
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.executescript("""
            CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY, key TEXT UNIQUE, name TEXT, kind TEXT,
                path TEXT, mtime REAL, size INTEGER, added REAL, n INTEGER DEFAULT 0, grp TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, source_id INTEGER, kind TEXT, title TEXT,
                text TEXT, ref TEXT, ts TEXT);
            CREATE INDEX IF NOT EXISTS ix_chunks_src ON chunks(source_id);
            CREATE TABLE IF NOT EXISTS convs(id INTEGER PRIMARY KEY, source_id INTEGER, uuid TEXT UNIQUE, name TEXT,
                created TEXT, updated TEXT, n_msgs INTEGER, first_q TEXT, body TEXT, summary TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
            """)
            try:
                c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(body)")
                self.fts = True
            except sqlite3.OperationalError:
                self.fts = False
                c.execute("CREATE TABLE IF NOT EXISTS ntext(rowid INTEGER PRIMARY KEY, body TEXT)")
            c.commit()
        self._mem = None   # chỉ dùng khi không có FTS5

    # ------------------------------------------------------------------ nguồn
    def _source(self, key, name, kind, path="", mtime=0, size=0, grp=""):
        """Tạo nguồn mới (xóa nguồn cũ cùng key). Trả về id."""
        self._drop_key(key)
        cur = self.db.execute("INSERT INTO sources(key,name,kind,path,mtime,size,added,grp) VALUES(?,?,?,?,?,?,?,?)",
                              (key, name, kind, path, mtime, size, time.time(), grp))
        return cur.lastrowid

    def _drop_key(self, key):
        r = self.db.execute("SELECT id FROM sources WHERE key=?", (key,)).fetchone()
        if r:
            self._delete_source(r[0])

    def _delete_source(self, sid):
        ids = [x[0] for x in self.db.execute("SELECT id FROM chunks WHERE source_id=?", (sid,))]
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            q = ",".join("?" * len(part))
            if self.fts:
                self.db.execute(f"DELETE FROM fts WHERE rowid IN ({q})", part)
            else:
                self.db.execute(f"DELETE FROM ntext WHERE rowid IN ({q})", part)
        self.db.execute("DELETE FROM chunks WHERE source_id=?", (sid,))
        self.db.execute("DELETE FROM convs WHERE source_id=?", (sid,))
        self.db.execute("DELETE FROM sources WHERE id=?", (sid,))
        self._mem = None

    def delete_sources(self, ids):
        with self.lock:
            for sid in ids:
                self._delete_source(int(sid))
            self.db.commit()

    def delete_group(self, grp):
        with self.lock:
            for (sid,) in self.db.execute("SELECT id FROM sources WHERE grp=?", (grp,)).fetchall():
                self._delete_source(sid)
            self.db.commit()

    def _add(self, sid, kind, title, text, ref="", ts=""):
        text = (text or "").strip()
        if not text:
            return 0
        cur = self.db.execute("INSERT INTO chunks(source_id,kind,title,text,ref,ts) VALUES(?,?,?,?,?,?)",
                              (sid, kind, title, text, ref, ts))
        body = norm(title) + " " + norm(text)
        if self.fts:
            self.db.execute("INSERT INTO fts(rowid, body) VALUES(?,?)", (cur.lastrowid, body))
        else:
            self.db.execute("INSERT INTO ntext(rowid, body) VALUES(?,?)", (cur.lastrowid, body))
        self.db.execute("UPDATE sources SET n=n+1 WHERE id=?", (sid,))
        self._mem = None
        return 1

    def unchanged(self, key, mtime, size):
        r = self.db.execute("SELECT mtime,size FROM sources WHERE key=?", (key,)).fetchone()
        return bool(r) and abs((r[0] or 0) - mtime) < 1 and (r[1] or 0) == size

    # ------------------------------------------------------------------ nạp
    def add_path(self, path, progress=None, grp=None):
        """Nạp 1 file hoặc 1 thư mục. progress(text). Trả về (số đoạn mới, danh sách thông báo)."""
        p = Path(path)
        self.cancel = False
        if p.is_dir():
            return self.add_folder(p, progress, grp)
        return self.add_file(p, progress, grp or "")

    def add_folder(self, folder, progress=None, grp=None):
        folder = Path(folder)
        grp = grp if grp is not None else str(folder)
        files = []
        for root, dirs, fs in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for f in fs:
                fp = Path(root) / f
                if fp.suffix.lower() in SUPPORTED or f.lower() in SPECIAL_NAMES:
                    files.append(fp)
        total, msgs = 0, []
        for i, fp in enumerate(files):
            if self.cancel:
                msgs.append("Đã dừng.")
                break
            if progress:
                progress(f"[{i + 1}/{len(files)}] {fp.name}")
            n, m = self.add_file(fp, None, grp, base=folder)
            total += n
            msgs += m
        return total, msgs

    def add_file(self, fp, progress=None, grp="", base=None):
        fp = Path(fp)
        try:
            st = fp.stat()
        except OSError as e:
            return 0, [f"{fp.name}: không đọc được ({e})"]
        key = str(fp.resolve())
        if self.unchanged(key, st.st_mtime, st.st_size):
            return 0, []
        if st.st_size > MAX_FILE:
            return 0, [f"{fp.name}: file quá lớn ({st.st_size // 1048576} MB), bỏ qua"]
        try:
            data = fp.read_bytes()
        except OSError as e:
            return 0, [f"{fp.name}: không đọc được ({e})"]
        shown = str(fp.relative_to(base)) if base else fp.name
        with self.lock:
            try:
                n, msgs = self._ingest(key, shown, data, fp.suffix.lower(), str(fp), st.st_mtime, st.st_size, grp,
                                       progress)
                self.db.commit()
            except Exception as e:
                self.db.rollback()
                return 0, [f"{fp.name}: lỗi khi nạp ({type(e).__name__}: {e})"]
        return n, msgs

    def _ingest(self, key, name, data, ext, path, mtime, size, grp, progress=None):
        """Nạp nội dung 1 file (data = bytes)."""
        low = name.lower()
        if ext == ".akb":   # kho làm sẵn (xuất từ PC khác / kho GitHub build sẵn)
            n = self.import_kb(data, progress, commit=False)
            self._drop_key(key)
            self.db.execute("INSERT INTO sources(key,name,kind,path,mtime,size,added,grp,n) VALUES(?,?,?,?,?,?,?,?,0)",
                            (key, name + " (kho)", "zip", path, mtime, size, time.time(), ""))
            return n, []
        if ext == ".zip":
            return self._ingest_zip(key, name, data, path, mtime, size, grp, progress)
        if ext == ".json":
            try:
                obj = json.loads(read_text_bytes(data))
            except Exception:
                obj = None
            if is_claude_convs(obj):
                sid = self._source(key, name, "claude", path, mtime, size, grp)
                return self._claude_convs(sid, obj, progress), []
            if low.endswith("projects.json") and isinstance(obj, list):
                sid = self._source(key, name, "claude", path, mtime, size, grp)
                return self._claude_projects(sid, obj), []
            if low.endswith("memories.json") and obj is not None:
                sid = self._source(key, name, "claude", path, mtime, size, grp)
                return self._claude_memories(sid, obj), []
            if len(data) > 2 * 1024 * 1024:
                return 0, [f"{name}: file JSON dữ liệu lớn, bỏ qua"]
        if ext == ".docx":
            sid = self._source(key, name, "doc", path, mtime, size, grp)
            return self._add_doc(sid, name, docx_text(data)), []
        if ext == ".pdf":
            pages = pdf_pages(data)
            if sum(len(t.strip()) for _, t in pages) < 30 * max(1, len(pages)) // 4:
                return 0, [f"{name}: PDF dạng ảnh scan (không có chữ) — hãy chuyển sang Word/PDF có chữ rồi nạp lại"]
            sid = self._source(key, name, "doc", path, mtime, size, grp)
            n = 0
            for pg, t in pages:
                for part in split_text(t):
                    n += self._add(sid, "doc", f"{name} — trang {pg}", part, f"trang {pg}")
            return n, []
        if ext in (".xlsx", ".xlsm"):
            sid = self._source(key, name, "doc", path, mtime, size, grp)
            n = 0
            for sheet, t in xlsx_text(data):
                for part in split_text(t, 1500, 0):
                    n += self._add(sid, "doc", f"{name} — sheet {sheet}", part, sheet)
            return n, []
        if ext == ".epub":
            sid = self._source(key, name, "doc", path, mtime, size, grp)
            n = 0
            for chap, t in epub_text(data):
                for part in split_text(t):
                    n += self._add(sid, "doc", f"{name} — {chap}", part, chap)
            return n, []
        if len(data) > MAX_TEXT_FILE:
            return 0, [f"{name}: file chữ quá lớn, bỏ qua"]
        if b"\x00" in data[:4096] and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return 0, []   # file nhị phân
        text = read_text_bytes(data)
        if ext in (".html", ".htm"):
            text = html_to_text(text)
        if ext in CODE_EXT or Path(low).name in SPECIAL_NAMES - {"readme", "license"}:
            sid = self._source(key, name, "code", path, mtime, size, grp)
            n = 0
            for line, part in split_code(text):
                fd = first_def(part)
                n += self._add(sid, "code", f"{name}" + (f" — {fd}" if fd else ""), part, f"dòng {line}")
            return n, []
        sid = self._source(key, name, "doc", path, mtime, size, grp)
        return self._add_doc(sid, name, text), []

    def _add_doc(self, sid, name, text):
        """Văn bản có tiêu đề '## ' (Word/Markdown): giữ tiêu đề mục trong tên đoạn."""
        n, section = 0, ""
        blocks = re.split(r"\n(?=#{1,4} )", "\n" + (text or ""))
        for b in blocks:
            b = b.strip()
            if not b:
                continue
            m = re.match(r"#{1,4} (.+)", b)
            if m:
                section = m.group(1).strip()[:120]
            for part in split_text(b):
                n += self._add(sid, "doc", name + (f" — {section}" if section else ""), part, section)
        return n

    def _ingest_zip(self, key, name, data, path, mtime, size, grp, progress):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            return 0, [f"{name}: file zip hỏng"]
        names = z.namelist()
        base = {Path(n).name.lower(): n for n in names}
        # 1) File xuất dữ liệu Claude
        if "conversations.json" in base:
            sid = self._source(key, name, "claude", path, mtime, size, grp)
            n = 0
            obj = json.loads(read_text_bytes(z.read(base["conversations.json"])))
            if is_claude_convs(obj):
                n += self._claude_convs(sid, obj, progress)
            if "projects.json" in base:
                try:
                    n += self._claude_projects(sid, json.loads(read_text_bytes(z.read(base["projects.json"]))))
                except Exception:
                    pass
            if "memories.json" in base:
                try:
                    n += self._claude_memories(sid, json.loads(read_text_bytes(z.read(base["memories.json"]))))
                except Exception:
                    pass
            return n, []
        # 2) Repo GitHub / thư mục nén: mỗi file trong zip là 1 nguồn, cùng nhóm
        grp = grp or path
        # bỏ thư mục gốc chung (vd: REPO-main/)
        roots = {n.split("/", 1)[0] for n in names}
        strip = ""
        if len(roots) == 1 and all("/" in n for n in names):
            strip = roots.pop() + "/"
        n_all, msgs, files = 0, [], []
        for info in z.infolist():
            if info.is_dir():
                continue
            parts = info.filename.split("/")
            if any(p in SKIP_DIRS or (p.startswith(".") and p not in (".github",)) for p in parts[:-1]):
                continue
            ext = Path(info.filename).suffix.lower()
            if ext not in SUPPORTED and Path(info.filename).name.lower() not in SPECIAL_NAMES:
                continue
            if ext == ".zip" or info.file_size > MAX_FILE:
                continue
            files.append(info)
        repo = Path(name).stem
        for i, info in enumerate(files):
            if self.cancel:
                msgs.append("Đã dừng.")
                break
            if progress and i % 5 == 0:
                progress(f"[{i + 1}/{len(files)}] {info.filename}")
            fn = info.filename[len(strip):] if strip and info.filename.startswith(strip) else info.filename
            k = key + "::" + info.filename
            n, m = self._ingest(k, f"{repo}/{fn}", z.read(info), Path(fn).suffix.lower(), path, mtime,
                                info.file_size, grp)
            n_all += n
            msgs += m
        # ghi dấu file zip đã nạp để lần sau không nạp lại
        self._drop_key(key)
        self.db.execute("INSERT INTO sources(key,name,kind,path,mtime,size,added,grp,n) VALUES(?,?,?,?,?,?,?,?,0)",
                        (key, name + " (gói)", "zip", path, mtime, size, time.time(), grp))
        return n_all, msgs

    # ------------------------------------------------------------------ dữ liệu Claude
    def _claude_convs(self, sid, convs, progress=None):
        n = 0
        for ci, cv in enumerate(convs):
            if self.cancel:
                break
            if progress and ci % 10 == 0:
                progress(f"Hội thoại Claude {ci + 1}/{len(convs)}")
            msgs = cv.get("chat_messages") or []
            title = (cv.get("name") or "").strip() or "(không tên)"
            date = (cv.get("created_at") or "")[:10]
            ctitle = f"{title} ({date})" if date else title
            body, first_q = [], ""
            q = ""
            answers = []

            def flush():
                nonlocal n
                if not q and not answers:
                    return
                a = "\n\n".join(answers).strip()
                qq = q.strip()
                whole = f"Hỏi: {qq}\n\nĐáp: {a}" if qq else f"Đáp: {a}"
                if len(whole) <= 2000:
                    n += self._add(sid, "chat", ctitle, whole, cv.get("uuid", ""), date)
                else:
                    head = f"Hỏi: {qq[:400]}\n\n" if qq else ""
                    if len(qq) > 400:
                        for part in split_text(qq, 1600, 100):
                            n += self._add(sid, "chat", ctitle + " — câu hỏi", "Hỏi: " + part, cv.get("uuid", ""), date)
                    for k, part in enumerate(split_text(a, 1600, 150)):
                        n += self._add(sid, "chat", ctitle, head + ("Đáp" if k == 0 else "Đáp (tiếp)") + ": " + part,
                                       cv.get("uuid", ""), date)
                # code trong câu trả lời -> đoạn code riêng (để viết/sửa code dựa trên code cũ)
                for m in CODE_BLOCK.finditer(a):
                    code = m.group(2)
                    if len(code) < 200:
                        continue
                    for line, part in split_code(code, 90, 6):
                        n += self._add(sid, "code", f"{ctitle} — code {m.group(1) or ''}".strip(),
                                       f"# Yêu cầu: {qq[:200]}\n{part}", cv.get("uuid", ""), date)

            for m in msgs:
                t = msg_text(m)
                for att in m.get("attachments") or []:
                    ec = (att.get("extracted_content") or "").strip()
                    if ec:
                        fn = att.get("file_name") or "tệp đính kèm"
                        for part in split_text(ec):
                            n += self._add(sid, "doc", f"{ctitle} — đính kèm {fn}", part, cv.get("uuid", ""), date)
                        t += f"\n[Đính kèm: {fn}]"
                if not t:
                    continue
                if m.get("sender") == "human":
                    flush()
                    q, answers = t, []
                    if not first_q:
                        first_q = t[:500]
                    body.append("👤 " + t)
                else:
                    answers.append(t)
                    body.append("🤖 " + t)
            flush()
            if body:
                self.db.execute("INSERT OR REPLACE INTO convs(source_id,uuid,name,created,updated,n_msgs,first_q,body,"
                                "summary) VALUES(?,?,?,?,?,?,?,?,COALESCE((SELECT summary FROM convs WHERE uuid=?),''))",
                                (sid, cv.get("uuid") or f"{sid}-{ci}", title, cv.get("created_at") or "",
                                 cv.get("updated_at") or "", len(msgs), first_q, "\n\n".join(body),
                                 cv.get("uuid") or f"{sid}-{ci}"))
        # giữ lại các bản tóm tắt cũ (nếu nạp lại file xuất mới)
        for uuid, summ in self.db.execute("SELECT uuid, summary FROM convs WHERE source_id=? AND summary!=''",
                                          (sid,)).fetchall():
            name = self.db.execute("SELECT name FROM convs WHERE uuid=?", (uuid,)).fetchone()[0]
            n += self._add(sid, "summary", f"Tóm tắt: {name}", summ, uuid)
        return n

    def _claude_projects(self, sid, projects):
        n = 0
        for p in projects:
            pn = p.get("name") or "Project"
            if p.get("description"):
                n += self._add(sid, "note", f"Project Claude: {pn}", "Mô tả: " + p["description"])
            if p.get("prompt_template"):
                n += self._add(sid, "note", f"Project Claude: {pn} — hướng dẫn", p["prompt_template"])
            for d in p.get("docs") or []:
                fn = d.get("filename") or "tài liệu"
                txt = d.get("content") or ""
                if Path(fn).suffix.lower() in CODE_EXT:
                    for line, part in split_code(txt):
                        n += self._add(sid, "code", f"{pn}/{fn}", part, f"dòng {line}")
                else:
                    for part in split_text(txt):
                        n += self._add(sid, "doc", f"{pn}/{fn}", part)
        return n

    def _claude_memories(self, sid, obj):
        n = 0
        items = obj if isinstance(obj, list) else [obj]
        for it in items:
            if isinstance(it, dict):
                if it.get("conversations_memory"):
                    for part in split_text(it["conversations_memory"]):
                        n += self._add(sid, "note", "Bộ nhớ Claude", part)
                for k, v in (it.get("project_memories") or {}).items():
                    for part in split_text(str(v)):
                        n += self._add(sid, "note", f"Bộ nhớ Claude — project {k}", part)
        return n

    # ------------------------------------------------------------------ ghi nhớ / dạy AI
    def add_note(self, title, text, kind="note"):
        with self.lock:
            r = self.db.execute("SELECT id FROM sources WHERE key='__notes__'").fetchone()
            sid = r[0] if r else self.db.execute(
                "INSERT INTO sources(key,name,kind,added,grp) VALUES('__notes__','Ghi nhớ & Dạy AI','note',?,'')",
                (time.time(),)).lastrowid
            n = 0
            for part in split_text(text, 1800, 100):
                n += self._add(sid, kind, title, part, "", time.strftime("%Y-%m-%d"))
            self.db.commit()
            return n

    def set_summary(self, uuid, summary):
        with self.lock:
            r = self.db.execute("SELECT source_id,name FROM convs WHERE uuid=?", (uuid,)).fetchone()
            if not r:
                return
            self.db.execute("UPDATE convs SET summary=? WHERE uuid=?", (summary, uuid))
            old = [x[0] for x in self.db.execute("SELECT id FROM chunks WHERE kind='summary' AND ref=?", (uuid,))]
            for cid in old:
                if self.fts:
                    self.db.execute("DELETE FROM fts WHERE rowid=?", (cid,))
                self.db.execute("DELETE FROM chunks WHERE id=?", (cid,))
            self._add(r[0], "summary", f"Tóm tắt: {r[1]}", summary, uuid)
            self.db.commit()

    # ------------------------------------------------------------------ tìm kiếm
    def search(self, query, k=6, kinds=None, max_chars=None):
        terms = list(dict.fromkeys(query_terms(query)))[:24]
        if not terms:
            return []
        with self.lock:
            if self.fts:
                parts = [f'"{t}"' for t in terms]
                words = norm(query).split()
                parts += [f'"{a} {b}"' for a, b in zip(words, words[1:]) if a not in STOP or b not in STOP][:12]
                sql = ("SELECT c.id, c.source_id, c.kind, c.title, c.text, c.ref, c.ts, bm25(fts) AS s, fts.body "
                       "FROM fts JOIN chunks c ON c.id = fts.rowid WHERE fts MATCH ?")
                args = [" OR ".join(parts)]
                if kinds:
                    sql += f" AND c.kind IN ({','.join('?' * len(kinds))})"
                    args += list(kinds)
                sql += " ORDER BY s LIMIT ?"
                args.append(max(40, k * 8))
                try:
                    rows = self.db.execute(sql, args).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                cands = [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], -r[7], r[8]) for r in rows]
            else:
                cands = self._mem_search(terms, kinds, max(40, k * 8))
        # xếp lại: thưởng đoạn chứa nhiều từ khóa khác nhau, có cụm 2 từ liền nhau, là ghi nhớ/tóm tắt
        qn = norm(query)
        bigr = [f"{a} {b}" for a, b in zip(qn.split(), qn.split()[1:])]
        out = []
        for cid, sid, kind, title, text, ref, ts, s, body in cands:
            bset = set(body.split())
            cover = sum(1 for t in terms if t in bset) / len(terms)
            bi = sum(1 for b in bigr if b in body) / max(1, len(bigr))
            score = s * (0.5 + cover) + 2.0 * bi + (1.5 if kind in ("note", "summary") and cover >= 0.5 else 0)
            out.append(dict(id=cid, source_id=sid, kind=kind, title=title, text=text, ref=ref, ts=ts, score=score))
        out.sort(key=lambda d: -d["score"])
        if out:   # bỏ đoạn kém liên quan hẳn so với đoạn tốt nhất
            top = out[0]["score"]
            out = [d for d in out if d["score"] >= top * 0.2]
        # đa dạng nguồn: mỗi hội thoại / trang / mục tối đa 3 đoạn (file xuất Claude chứa rất nhiều hội thoại)
        res, per = [], {}
        for d in out:
            key = (d["source_id"], d["ref"])
            if per.get(key, 0) >= 3:
                continue
            per[key] = per.get(key, 0) + 1
            res.append(d)
            if len(res) >= k:
                break
        if max_chars:
            tot, cut = 0, []
            for d in res:
                if tot + len(d["text"]) > max_chars and cut:
                    break
                tot += len(d["text"])
                cut.append(d)
            res = cut
        return res

    def _mem_search(self, terms, kinds, limit):
        import math
        if self._mem is None:
            docs = self.db.execute("SELECT n.rowid, n.body FROM ntext n").fetchall()
            df = {}
            toks = {}
            for rid, body in docs:
                ws = body.split()
                toks[rid] = ws
                for w in set(ws):
                    df[w] = df.get(w, 0) + 1
            self._mem = (toks, df, sum(len(v) for v in toks.values()) / max(1, len(toks)))
        toks, df, avg = self._mem
        N = max(1, len(toks))
        sc = []
        for rid, ws in toks.items():
            s = 0.0
            L = len(ws)
            for t in terms:
                f = ws.count(t)
                if f:
                    idf = math.log(1 + (N - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))
                    s += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * L / avg))
            if s > 0:
                sc.append((s, rid))
        sc.sort(reverse=True)
        out = []
        for s, rid in sc[:limit * 2]:
            r = self.db.execute("SELECT id,source_id,kind,title,text,ref,ts FROM chunks WHERE id=?", (rid,)).fetchone()
            if r and (not kinds or r[2] in kinds):
                out.append((*r, s, " ".join(toks[rid])))
            if len(out) >= limit:
                break
        return out

    # ------------------------------------------------------------------ xem / thống kê
    def sources(self):
        with self.lock:
            return self.db.execute("SELECT id,name,kind,n,added,grp,path FROM sources ORDER BY added DESC, name").fetchall()

    def stats(self):
        with self.lock:
            r = dict(self.db.execute("SELECT kind, COUNT(*) FROM chunks GROUP BY kind").fetchall())
            r["sources"] = self.db.execute("SELECT COUNT(*) FROM sources WHERE kind!='zip'").fetchone()[0]
            r["convs"] = self.db.execute("SELECT COUNT(*) FROM convs").fetchone()[0]
            r["summaries"] = self.db.execute("SELECT COUNT(*) FROM convs WHERE summary!=''").fetchone()[0]
            return r

    def chunks_of(self, sid, limit=400):
        with self.lock:
            return self.db.execute("SELECT id,kind,title,text,ref FROM chunks WHERE source_id=? ORDER BY id LIMIT ?",
                                   (sid, limit)).fetchall()

    def chunk(self, cid):
        with self.lock:
            return self.db.execute("SELECT id,source_id,kind,title,text,ref,ts FROM chunks WHERE id=?", (cid,)).fetchone()

    def convs(self, filt=""):
        with self.lock:
            rows = self.db.execute("SELECT uuid,name,created,n_msgs,first_q,summary FROM convs "
                                   "ORDER BY created DESC").fetchall()
        if filt:
            terms = tokens(filt)
            rows = [r for r in rows if all(t in norm(f"{r[1]} {r[4]} {r[5]}") for t in terms)]
        return rows

    def conv(self, uuid):
        with self.lock:
            return self.db.execute("SELECT uuid,name,created,n_msgs,first_q,body,summary FROM convs WHERE uuid=?",
                                   (uuid,)).fetchone()

    # ------------------------------------------------------------------ xuất / nhập kho (PC <-> điện thoại)
    def export(self, out_path, progress=None):
        with self.lock:
            src = self.db.execute("SELECT id,key,name,kind,grp FROM sources WHERE kind!='zip'").fetchall()
            ch = self.db.execute("SELECT source_id,kind,title,text,ref,ts FROM chunks").fetchall()
            cv = self.db.execute("SELECT uuid,name,created,n_msgs,first_q,body,summary FROM convs").fetchall()
        obj = {"app": "AILocal", "ver": 1, "time": time.strftime("%Y-%m-%d %H:%M"),
               "sources": [dict(id=a, key=b, name=c, kind=d, grp=e) for a, b, c, d, e in src],
               "chunks": [[a, b, c, d, e, f] for a, b, c, d, e, f in ch],
               "convs": [dict(uuid=a, name=b, created=c, n=d, q=e, body=f, summary=g) for a, b, c, d, e, f, g in cv]}
        with gzip.open(out_path, "wt", encoding="utf-8", compresslevel=6) as f:
            json.dump(obj, f, ensure_ascii=False)
        return len(ch)

    def import_kb(self, in_path, progress=None, commit=True):
        if isinstance(in_path, (bytes, bytearray)):
            obj = json.loads(gzip.decompress(in_path).decode("utf-8"))
        else:
            with gzip.open(in_path, "rt", encoding="utf-8") as f:
                obj = json.load(f)
        if obj.get("app") != "AILocal":
            raise ValueError("Không phải file kho của AI Local")
        n = 0
        with self.lock:
            idmap = {}
            for s in obj["sources"]:
                key = s["key"]
                if key == "__notes__":
                    r = self.db.execute("SELECT id FROM sources WHERE key='__notes__'").fetchone()
                    idmap[s["id"]] = r[0] if r else self._source(key, s["name"], s["kind"])
                    continue
                idmap[s["id"]] = self._source("import::" + key, s["name"], s["kind"], grp=s.get("grp") or "")
            for i, (sid, kind, title, text, ref, ts) in enumerate(obj["chunks"]):
                if sid in idmap:
                    n += self._add(idmap[sid], kind, title, text, ref, ts)
                if progress and i % 2000 == 0:
                    progress(f"Nhập {i}/{len(obj['chunks'])}")
            any_sid = next(iter(idmap.values()), 0)
            for c in obj.get("convs", []):
                self.db.execute("INSERT OR REPLACE INTO convs(source_id,uuid,name,created,n_msgs,first_q,body,summary) "
                                "VALUES(?,?,?,?,?,?,?,?)", (any_sid, c["uuid"], c["name"], c["created"], c["n"],
                                                            c["q"], c["body"], c.get("summary") or ""))
            if commit:
                self.db.commit()
        return n

    def close(self):
        try:
            self.db.close()
        except Exception:
            pass


def file_hash(data):
    return hashlib.md5(data).hexdigest()
