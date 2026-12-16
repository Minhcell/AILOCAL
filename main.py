# -*- coding: utf-8 -*-
"""
AI LOCAL TRÍ THỨC - AI chạy offline hoàn toàn (không Internet, không localhost)
- Kho kiến thức: dữ liệu xuất từ Claude, repo GitHub, Word/PDF/Excel/TXT/EPUB, sách, ghi chú
- Hỏi đáp có trích nguồn, viết/sửa/chạy code, tổng hợp ý tưởng, tự học khi nạp thêm dữ liệu
"""
import os
import queue
import sys

if len(sys.argv) >= 3 and sys.argv[1] == "--run-python":
    # Chạy code Python của người học bằng Python có sẵn trong app (khi máy chưa cài Python)
    def _run_embedded_python():
        import io
        import runpy
        import traceback

        def _fd(fd, mode):
            try:
                raw = io.FileIO(fd, mode, closefd=False)
                if mode == "r":
                    return io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
                return io.TextIOWrapper(raw, encoding="utf-8", errors="replace",
                                        line_buffering=True, write_through=True)
            except (OSError, ValueError):
                return None
        sys.stdin = _fd(0, "r") or sys.stdin
        sys.stdout = _fd(1, "w") or sys.stdout
        sys.stderr = _fd(2, "w") or sys.stderr
        script = os.path.abspath(sys.argv[2])
        sys.argv = [script] + sys.argv[3:]
        sys.path.insert(0, os.path.dirname(script))
        try:
            runpy.run_path(script, run_name="__main__")
        except SystemExit as e:
            c = e.code
            sys.exit(c if isinstance(c, int) else (0 if c is None else 1))
        except BaseException:
            et, ev, tb = sys.exc_info()
            t = tb
            while t is not None and os.path.abspath(t.tb_frame.f_code.co_filename) != script:
                t = t.tb_next
            traceback.print_exception(et, ev, t)
            sys.stderr.flush()
            sys.exit(1)
        sys.exit(0)
    _run_embedded_python()

if len(sys.argv) >= 2 and sys.argv[1] == "--ai-worker":
    # Tiến trình con chạy AI (llama.cpp) ngay trong app. Giao tiếp bằng stdin/stdout, không dùng mạng.
    def _ai_worker():
        import io
        import json as _json
        import queue as _queue
        import threading as _th

        rin = io.TextIOWrapper(io.FileIO(0, "r", closefd=False), encoding="utf-8", errors="replace")
        rout = io.FileIO(1, "w", closefd=False)
        wlock = _th.Lock()

        def send(obj):
            data = (_json.dumps(obj, ensure_ascii=True) + "\n").encode("ascii")
            with wlock:
                rout.write(data)
                rout.flush()

        jobs = _queue.Queue()
        stop_ev = _th.Event()

        def reader():
            for line in rin:
                line = line.strip()
                if not line:
                    continue
                try:
                    m = _json.loads(line)
                except Exception:
                    continue
                if m.get("cmd") == "stop":
                    stop_ev.set()
                else:
                    jobs.put(m)
            jobs.put({"cmd": "quit"})

        _th.Thread(target=reader, daemon=True).start()
        try:
            if os.name == "nt":
                # cho Windows tìm các DLL đi kèm (llama, ggml, Visual C++) trong thư mục của app
                base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.argv[0])))
                for d in (base, os.path.join(base, "llama_cpp", "lib")):
                    if os.path.isdir(d):
                        try:
                            os.add_dll_directory(d)
                        except Exception:
                            pass
                        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            from llama_cpp import Llama
        except Exception as e:
            send({"t": "error", "msg": f"Thiếu thư viện chạy AI (llama_cpp): {e}"})
            Llama = None
        llm = None
        while True:
            m = jobs.get()
            cmd = m.get("cmd")
            if cmd == "quit":
                break
            try:
                if cmd == "load":
                    if Llama is None:
                        raise RuntimeError("Bản app này thiếu thư viện chạy AI (llama_cpp).")
                    llm = None
                    cpu = os.cpu_count() or 4
                    kw = dict(model_path=m["model"], n_ctx=int(m.get("ctx") or 16384), verbose=False,
                              n_batch=512, n_threads=max(2, min(cpu - 1 if cpu <= 4 else cpu // 2 + 1, 16)),
                              n_threads_batch=max(2, cpu))
                    if m.get("threads"):
                        kw["n_threads"] = int(m["threads"])
                    # KHÔNG dùng draft_model (LlamaPromptLookupDecoding): llama-cpp-python 0.3.16 bị lỗi với file Qwen
                    # (yêu cầu dài hơn 512 token là hỏng) và còn tính toán thừa cho mọi token -> rất chậm.
                    try:
                        llm = Llama(flash_attn=True, **kw)
                    except Exception:
                        llm = Llama(**kw)
                    send({"t": "loaded"})
                elif cmd == "chat":
                    if llm is None:
                        raise RuntimeError("Chưa nạp model.")
                    stop_ev.clear()
                    mt = int(m.get("max_tokens") or 0)
                    it = llm.create_chat_completion(messages=m["messages"], stream=True,
                                                    temperature=float(m.get("temperature", 0.2)),
                                                    top_k=40, top_p=0.95, min_p=0.05, repeat_penalty=1.1,
                                                    max_tokens=mt if mt > 0 else -1)
                    finish, produced, acc = None, 0, []

                    def looping(text):
                        # AI nhỏ hay bị lặp mãi 1 đoạn -> phát hiện để dừng, không chờ vô tận
                        tail = text[-2000:]
                        for L in range(8, 301):
                            reps = max(4, min(12, 480 // L))
                            u = tail[-L:]
                            if not u.strip(" \t\r\n=-_*#~.+|/\\"):     # dòng kẻ trang trí "=====" không tính là lặp
                                continue
                            if len(tail) >= L * reps and tail[-L * reps:] == u * reps:
                                return True
                        return False
                    try:
                        for ch in it:
                            if stop_ev.is_set():
                                break
                            c0 = (ch.get("choices") or [{}])[0]
                            d = (c0.get("delta") or {}).get("content")
                            if d:
                                produced += 1
                                send({"t": "tok", "s": d})
                                acc.append(d)
                                if produced % 24 == 0 and looping("".join(acc[-600:])):
                                    finish = "loop"
                                    break
                            if c0.get("finish_reason"):
                                finish = c0["finish_reason"]
                    except ValueError as e:
                        # Hết bộ nhớ ngữ cảnh khi đang đoán trước token -> coi như bị cắt vì quá dài (app sẽ tự viết tiếp)
                        if produced and "broadcast" in str(e):
                            finish = "length"
                        else:
                            raise
                    try:
                        it.close()
                    except Exception:
                        pass
                    send({"t": "stopped" if stop_ev.is_set() else "done", "finish": finish})
            except Exception as e:
                send({"t": "error", "msg": f"{type(e).__name__}: {e}"})
        sys.exit(0)
    _ai_worker()

if len(sys.argv) >= 3 and sys.argv[1] == "--self-test":
    # Kiểm tra khi build: kho kiến thức (SQLite FTS5), đọc Word/PDF/Excel có trong exe
    def _self_test(out):
        import json as _j
        import tempfile as _t
        res = {}
        try:
            import kb as _kb
            d = _t.mkdtemp()
            k = _kb.KB(os.path.join(d, "t.db"))
            res["fts5"] = k.fts
            k.add_note("Thử nghiệm", "Máy chủ mạng nội bộ đặt tại phòng kỹ thuật")
            res["search"] = len(k.search("may chu mang noi bo"))
            import docx, pypdf, openpyxl  # noqa
            docx.Document()
            res["libs"] = "ok"
        except Exception as e:
            res["error"] = f"{type(e).__name__}: {e}"
        with open(out, "w", encoding="utf-8") as f:
            _j.dump(res, f)
        sys.exit(0)
    _self_test(sys.argv[2])

import atexit
import codecs
import html
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QTabWidget,
                               QTextBrowser, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import kb as kbmod

APP_NAME = "AI Local Trí Thức"
IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000


def _base_dir():
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def _data_dir():
    """Dữ liệu để cạnh app (chép cả thư mục sang máy khác / USB là mang theo được kho)."""
    d = _base_dir() / "du_lieu"
    try:
        d.mkdir(exist_ok=True)
        t = d / ".ghi_thu"
        t.write_text("1")
        t.unlink()
        return d
    except Exception:
        d = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AILocalTriThuc"
        d.mkdir(parents=True, exist_ok=True)
        return d


BASE_DIR = _base_dir()
APP_DIR = _data_dir()
AUTO_DIR = BASE_DIR / "kho_nap"
try:
    AUTO_DIR.mkdir(exist_ok=True)
except Exception:
    AUTO_DIR = APP_DIR / "kho_nap"
    AUTO_DIR.mkdir(exist_ok=True)
CFG_FILE = APP_DIR / "cai_dat.json"


class AIError(Exception):
    def __init__(self, msg, code=None, body=""):
        super().__init__(msg)
        self.code = code
        self.body = body
class BuiltinAI:
    """AI có sẵn: chạy model .gguf bằng llama.cpp trong một tiến trình con của chính app,
    trao đổi qua stdin/stdout (ống dẫn) — không dùng mạng, không dùng localhost."""
    proc = None
    threads = 0
    key = None
    q = None
    logf = None
    lock = threading.Lock()

    @staticmethod
    def app_dir():
        return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent

    @classmethod
    def folder(cls):
        """Thư mục chính để chép model vào (tạo sẵn nếu được)."""
        d = cls.app_dir() / "models"
        try:
            d.mkdir(exist_ok=True)
            return d
        except Exception:
            d = APP_DIR / "models"
            d.mkdir(parents=True, exist_ok=True)
            return d

    @classmethod
    def folders(cls):
        base = cls.app_dir()
        return [base / "models", base / "ai", APP_DIR / "models"]

    @classmethod
    def models(cls):
        out, seen = [], set()
        for d in cls.folders():
            try:
                if not d.is_dir():
                    continue
                for f in sorted(d.rglob("*.gguf")):
                    n = f.name.lower()
                    if "mmproj" in n or f.stat().st_size < 50_000:
                        continue
                    key = str(f.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        out.append(f)
            except Exception:
                pass
        return out

    @classmethod
    def available(cls):
        try:
            return bool(cls.models())
        except Exception:
            return False

    @classmethod
    def resolve(cls, name):
        if name and os.path.isfile(name):
            return Path(name)
        ms = cls.models()
        for m in ms:
            if name and (m.name == name or m.stem == name or str(m) == name):
                return m
        return ms[0] if ms else None

    @classmethod
    def _cmd(cls):
        if getattr(sys, "frozen", False):
            return [sys.executable, "--ai-worker"]
        return [sys.executable, str(Path(__file__).resolve()), "--ai-worker"]

    @classmethod
    def _tail(cls):
        try:
            return (APP_DIR / "ai-worker.log").read_text(encoding="utf-8", errors="replace")[-1200:]
        except Exception:
            return ""

    @classmethod
    def _died(cls, code):
        tail = cls._tail()
        cls.stop()
        if code in (3221225501, -1073741795, -4, 132):
            return AIError("Máy tính này không chạy được AI có sẵn: CPU không hỗ trợ lệnh AVX2 "
                           "(thường là máy đời cũ, trước năm 2013).\n→ Máy này không chạy được AI offline.")
        return AIError(f"AI có sẵn bị dừng đột ngột (mã {code}).\n{tail}\n"
                       "→ Thường do máy không đủ RAM cho model này (3B cần khoảng 4 GB trống, 1.5B khoảng 2 GB). "
                       "Hãy đóng bớt chương trình, giảm 'Bộ nhớ ngữ cảnh' trong ⚙ Cài đặt (ví dụ 4096), hoặc chọn bản 1.5B.")

    @classmethod
    def _send(cls, obj):
        try:
            cls.proc.stdin.write((json.dumps(obj, ensure_ascii=True) + "\n").encode("ascii"))
            cls.proc.stdin.flush()
        except Exception:
            pass

    @classmethod
    def _wait(cls, should_stop, on_stop=None, timeout=None):
        """Chờ 1 thông điệp từ tiến trình AI. Trả về dict hoặc None nếu hết giờ."""
        t0 = time.time()
        while True:
            if should_stop() and on_stop:
                on_stop()
                on_stop = None
            try:
                return cls.q.get(timeout=0.2)
            except Exception:
                pass
            if cls.proc is None or cls.proc.poll() is not None:
                try:
                    return cls.q.get_nowait()
                except Exception:
                    raise cls._died(None if cls.proc is None else cls.proc.returncode)
            if timeout and time.time() - t0 > timeout:
                return None

    @classmethod
    def ensure(cls, name, ctx, should_stop=lambda: False):
        model = cls.resolve(name)
        if not model:
            raise AIError("Chưa có model AI nào trong máy.\n"
                          f"→ Chép file model .gguf (ví dụ Qwen2.5-3B-Instruct-Q4_K_M.gguf) vào thư mục:\n   {cls.folder()}\n"
                          "rồi thử lại. Hoặc vào ⚙ Cài đặt → 'Chọn file .gguf...'.")
        key = (str(model), int(ctx), int(cls.threads or 0))
        if cls.proc and cls.proc.poll() is None and cls.key == key:
            return model
        cls.stop()
        APP_DIR.mkdir(parents=True, exist_ok=True)
        cls.logf = open(APP_DIR / "ai-worker.log", "wb")
        cls.proc = subprocess.Popen(cls._cmd(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=cls.logf,
                                    cwd=str(model.parent), creationflags=0x08000000 if os.name == "nt" else 0)
        cls.q = queue.Queue()
        proc, qq = cls.proc, cls.q

        def pump():
            for raw in proc.stdout:
                try:
                    qq.put(json.loads(raw.decode("ascii", "ignore")))
                except Exception:
                    pass
        threading.Thread(target=pump, daemon=True).start()
        cls._send({"cmd": "load", "model": str(model), "ctx": int(ctx), "threads": int(cls.threads or 0)})
        while True:
            if should_stop():
                cls.stop()
                raise AIError("Đã dừng.")
            m = cls._wait(should_stop, timeout=1)
            if m is None:
                continue
            if m.get("t") == "loaded":
                cls.key = key
                return model
            if m.get("t") == "error":
                cls.stop()
                msg = m.get("msg", "")
                if "llama_cpp" in msg or ".dll" in msg.lower():
                    raise AIError("Máy này thiếu thư viện để chạy AI có sẵn:\n" + msg[:400] +
                                  "\n\n→ Cài 'Microsoft Visual C++ Redistributable (x64)': file vc_redist.x64.exe "
                                  "(tải ở máy có Internet tại aka.ms/vs/17/release/vc_redist.x64.exe, chép qua USB), "
                                  "cài xong mở lại app.")
                if "architecture" in msg.lower():
                    raise AIError("File AI " + model.name + " thuộc loại mới mà bản app này chưa chạy được:\n" + msg[:300] +
                                  "\n→ Hãy dùng file Qwen2.5 (1.5B / 3B / 7B) dạng .gguf, xem link tải trong README.")
                raise AIError("Không nạp được model " + model.name + ":\n" + msg +
                              "\n→ File model có thể bị hỏng/tải chưa xong (so dung lượng với trang tải), hoặc máy không đủ RAM.")

    @classmethod
    def chat(cls, prof, system, messages, should_stop, meta=None):
        with cls.lock:
            model = cls.ensure(prof.get("model", ""), int(prof.get("num_ctx") or 16384), should_stop)
            if "qwen3" in model.name.lower():
                system = system + "\n/no_think"
            cls._send({"cmd": "chat", "messages": [{"role": "system", "content": system}] + messages,
                       "temperature": float(prof.get("temperature", 0.2)),
                       "max_tokens": int(prof.get("max_tokens") or 0)})
            sent_stop = [False]

            def do_stop():
                if not sent_stop[0]:
                    sent_stop[0] = True
                    cls._send({"cmd": "stop"})
            while True:
                m = cls._wait(should_stop, do_stop)
                if m is None:
                    continue
                t = m.get("t")
                if t == "tok":
                    if not sent_stop[0]:
                        yield m.get("s", "")
                elif t in ("done", "stopped"):
                    if meta is not None:
                        meta["finish"] = m.get("finish")
                    return
                elif t == "error":
                    msg = m.get("msg", "")
                    hint = ""
                    if "context" in msg.lower() or "exceed" in msg.lower():
                        hint = "\n→ Nội dung dài quá bộ nhớ ngữ cảnh. Tăng 'Bộ nhớ ngữ cảnh' trong Cài đặt (ví dụ 16384) hoặc chia nhỏ yêu cầu."
                    raise AIError("AI có sẵn báo lỗi: " + msg + hint)

    @classmethod
    def stop(cls):
        p, cls.proc, cls.key = cls.proc, None, None
        if p and p.poll() is None:
            try:
                p.stdin.close()
            except Exception:
                pass
            try:
                p.wait(1.5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        if cls.logf:
            try:
                cls.logf.close()
            except Exception:
                pass
            cls.logf = None


atexit.register(BuiltinAI.stop)


atexit.register(BuiltinAI.stop)

# ============================================================================ CÀI ĐẶT
DEFAULT_CFG = {
    "model": "", "num_ctx": 8192, "threads": 0, "temperature": 0.3, "top_k": 6, "ref_chars": 5000,
    "max_tokens": 0, "auto_scan": True, "history_turns": 3, "font": 11,
}


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        cfg.update(json.loads(CFG_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    try:
        CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


# ============================================================================ LỜI NHẮC CHO AI
SYS_RAG = """Bạn là "AI Local Trí Thức" — trợ lý AI chạy offline trên máy của người dùng, trả lời bằng tiếng Việt.
Bạn được cung cấp các TÀI LIỆU THAM KHẢO lấy từ kho kiến thức riêng của người dùng (hội thoại cũ với Claude, code các app đã làm, tài liệu, sách, ghi chú), đánh số [1], [2]...
Quy tắc:
- Ưu tiên dùng thông tin trong tài liệu tham khảo. Khi dùng, ghi số nguồn ngay sau ý đó, ví dụ: ... [2].
- Tổng hợp các ý từ nhiều nguồn thành câu trả lời mạch lạc, có cấu trúc (gạch đầu dòng, bước 1-2-3 khi hợp).
- Nếu tài liệu không có thông tin cần thiết, nói rõ "Kho kiến thức chưa có thông tin này", rồi trả lời theo hiểu biết chung và ghi rõ đó là hiểu biết chung.
- Không bịa tên file, số liệu, đường dẫn không có trong tài liệu.
- Trả lời ngắn gọn, đúng trọng tâm, thực tế."""

SYS_CODE = """Bạn là lập trình viên giỏi, chạy offline trên máy người dùng, trả lời bằng tiếng Việt.
Bạn có thể nhận các ĐOẠN CODE/KINH NGHIỆM CŨ từ kho kiến thức của người dùng (đánh số [1], [2]...). Hãy học theo cách làm, thư viện, cấu trúc trong đó nếu phù hợp với yêu cầu.
Quy tắc:
- Viết code HOÀN CHỈNH, CHẠY ĐƯỢC, không lược bớt, không dùng "..." thay code.
- Đặt toàn bộ code trong 1 khối ``` có ghi ngôn ngữ. Chú thích ngắn bằng tiếng Việt ở chỗ quan trọng.
- Sau khối code: giải thích ngắn cách hoạt động, cách chạy, và ghi nguồn [n] nếu đã dựa vào code cũ.
- Khi sửa code: giữ nguyên các chức năng và giao diện đang có, chỉ sửa đúng phần được yêu cầu, trả lại TOÀN BỘ file đã sửa."""

SYS_FREE = """Bạn là "AI Local Trí Thức" — trợ lý AI chạy offline, trả lời bằng tiếng Việt, rõ ràng, chính xác, ngắn gọn.
Nếu không chắc chắn, hãy nói là không chắc."""

SYS_SUM = """Bạn tóm tắt một cuộc hội thoại giữa người dùng và trợ lý AI (Claude) để lưu vào kho ý tưởng. Trả lời bằng tiếng Việt, ĐÚNG khuôn dạng sau, mỗi mục 1-4 gạch đầu dòng ngắn:

**Ý tưởng / mục tiêu:**
- ...
**Đã làm / kết quả:**
- ...
**Công nghệ, cách làm chính:**
- ...
**Bài học, lưu ý:**
- ...
**Việc còn dở / hướng phát triển:**
- ... (ghi "Không có" nếu không có)"""

SYS_EXPLAIN = """Bạn là giáo viên lập trình, giải thích bằng tiếng Việt dễ hiểu: đoạn code làm gì, từng phần chính hoạt động thế nào, cách chạy, điểm cần lưu ý."""
SYS_BUG = """Bạn là chuyên gia kiểm tra code. Tìm lỗi (cú pháp, logic, ngoại lệ, bảo mật, hiệu năng) trong code, giải thích bằng tiếng Việt, rồi đưa ra TOÀN BỘ code đã sửa trong 1 khối ```. Giữ nguyên chức năng và giao diện đang có."""

KIND_NAME = {"chat": "Hội thoại Claude", "code": "Code", "doc": "Tài liệu", "note": "Ghi nhớ", "summary": "Tóm tắt",
             "claude": "Dữ liệu Claude", "zip": "Gói zip"}
FILTERS = [("Tất cả kho", None), ("Hội thoại Claude + tóm tắt", ("chat", "summary", "note")), ("Chỉ code", ("code",)),
           ("Chỉ tài liệu, sách", ("doc",)), ("Chỉ ghi nhớ / dạy AI", ("note", "summary"))]


def build_refs(hits):
    out = []
    for i, d in enumerate(hits, 1):
        out.append(f"[{i}] ({KIND_NAME.get(d['kind'], d['kind'])}) {d['title']}" + (f" — {d['ref']}" if d['ref'] and
                   d['kind'] in ('doc', 'code') else "") + f"\n{d['text']}")
    return "\n\n".join(out)


def first_code_block(text):
    m = re.search(r"```[\w+#.-]*[^\n]*\n(.*?)```", text, re.S)
    if m:
        return m.group(1).rstrip()
    m = re.search(r"```[\w+#.-]*[^\n]*\n(.*)$", text, re.S)   # bị cắt giữa chừng
    return m.group(1).rstrip() if m else ""


# ============================================================================ LUỒNG CHẠY NỀN
class AIWorker(QThread):
    """Gọi AI offline (có thể kèm tìm kiếm trong kho). Phát token dần ra giao diện."""
    token = Signal(str)
    refs = Signal(list)
    status = Signal(str)
    done = Signal(str, str)   # toàn bộ câu trả lời, lỗi

    def __init__(self, cfg, system, messages, kb=None, query="", kinds=None, max_tokens=0, k=None):
        super().__init__()
        self.cfg, self.system, self.messages = cfg, system, messages
        self.kb, self.query, self.kinds, self.max_tokens, self.k = kb, query, kinds, max_tokens, k
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        acc = []
        try:
            system = self.system
            if self.kb is not None and self.query:
                self.status.emit("🔎 Đang tìm trong kho kiến thức...")
                hits = self.kb.search(self.query, k=self.k or int(self.cfg["top_k"]), kinds=self.kinds,
                                      max_chars=self.budget())
                self.refs.emit(hits)
                if hits:
                    system += "\n\n=== TÀI LIỆU THAM KHẢO ===\n" + build_refs(hits) + "\n=== HẾT TÀI LIỆU ==="
                else:
                    system += "\n\n(Không tìm thấy tài liệu liên quan trong kho kiến thức.)"
            self.status.emit("⏳ Đang nạp AI vào bộ nhớ (lần đầu 10–60 giây)..." if not BuiltinAI.proc else "🤖 AI đang trả lời...")
            BuiltinAI.threads = int(self.cfg.get("threads") or 0)
            prof = {"model": self.cfg.get("model", ""), "num_ctx": int(self.cfg["num_ctx"]),
                    "temperature": float(self.cfg["temperature"]), "max_tokens": int(self.max_tokens or self.cfg.get("max_tokens") or 0)}
            first = True
            for t in BuiltinAI.chat(prof, system, self.messages, lambda: self._stop):
                if first:
                    self.status.emit("🤖 AI đang trả lời...")
                    first = False
                acc.append(t)
                self.token.emit(t)
            self.done.emit("".join(acc), "")
        except Exception as e:
            self.done.emit("".join(acc), "" if str(e) == "Đã dừng." and acc else str(e))

    def budget(self):
        # số ký tự tài liệu đưa cho AI: không quá ~45% bộ nhớ ngữ cảnh (tiếng Việt ~2.5 ký tự/token)
        return min(int(self.cfg["ref_chars"]), int(int(self.cfg["num_ctx"]) * 0.45 * 2.5))


class IngestWorker(QThread):
    progress = Signal(str)
    done = Signal(int, list)

    def __init__(self, kb, paths):
        super().__init__()
        self.kb, self.paths = kb, paths

    def run(self):
        total, msgs = 0, []
        for p in self.paths:
            if self.kb.cancel:
                break
            self.progress.emit(f"Đang nạp: {Path(p).name}")
            try:
                n, m = self.kb.add_path(p, self.progress.emit)
            except Exception as e:
                n, m = 0, [f"{Path(p).name}: lỗi {e}"]
            total += n
            msgs += m
        self.done.emit(total, msgs)


class SummaryWorker(QThread):
    """AI tự tóm tắt các hội thoại Claude thành Ý tưởng / Kết quả / Bài học (tự học)."""
    progress = Signal(str)
    one = Signal(str, str)
    done = Signal(int, str)

    def __init__(self, kb, cfg, uuids):
        super().__init__()
        self.kb, self.cfg, self.uuids = kb, cfg, uuids
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        n, err = 0, ""
        BuiltinAI.threads = int(self.cfg.get("threads") or 0)
        lim = int(int(self.cfg["num_ctx"]) * 0.6 * 2.5)
        for i, u in enumerate(self.uuids):
            if self._stop:
                break
            c = self.kb.conv(u)
            if not c:
                continue
            body = c[5]
            if len(body) > lim:
                body = body[:int(lim * 0.65)] + "\n\n[...lược bớt đoạn giữa...]\n\n" + body[-int(lim * 0.35):]
            self.progress.emit(f"🤖 Đang tóm tắt {i + 1}/{len(self.uuids)}: {c[1]}")
            prof = {"model": self.cfg.get("model", ""), "num_ctx": int(self.cfg["num_ctx"]), "temperature": 0.2,
                    "max_tokens": 500}
            try:
                out = "".join(BuiltinAI.chat(prof, SYS_SUM, [{"role": "user", "content":
                                             f"Tên hội thoại: {c[1]}\nNgày: {c[2][:10]}\n\n{body}"}], lambda: self._stop))
            except Exception as e:
                err = str(e)
                break
            if self._stop:
                break
            out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
            if out:
                self.kb.set_summary(u, out)
                n += 1
                self.one.emit(u, out)
        self.done.emit(n, err)


class RunWorker(QThread):
    output = Signal(str, str)
    finished_run = Signal(int)

    def __init__(self, cmd, cwd, stdin_text):
        super().__init__()
        self.cmd, self.cwd, self.stdin_text = cmd, cwd, stdin_text
        self.proc = None

    def stop(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                if IS_WIN:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True,
                                   creationflags=CREATE_NO_WINDOW)
                else:
                    p.kill()
            except Exception:
                pass

    def _reader(self, stream, kind):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            try:
                b = stream.read1(4096)
            except Exception:
                break
            if not b:
                break
            t = dec.decode(b)
            if t:
                self.output.emit(t, kind)

    def run(self):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        try:
            self.proc = subprocess.Popen(self.cmd, cwd=self.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
        except Exception as e:
            self.output.emit(f"Không chạy được: {e}\n", "err")
            self.finished_run.emit(-1)
            return
        t1 = threading.Thread(target=self._reader, args=(self.proc.stdout, "out"), daemon=True)
        t2 = threading.Thread(target=self._reader, args=(self.proc.stderr, "err"), daemon=True)
        t1.start()
        t2.start()
        try:
            if self.stdin_text:
                self.proc.stdin.write(self.stdin_text.encode("utf-8"))
            self.proc.stdin.close()
        except Exception:
            pass
        code = self.proc.wait()
        t1.join(3)
        t2.join(3)
        self.finished_run.emit(code)


def python_cmd():
    """Ưu tiên Python cài trên máy (đủ thư viện); không có thì dùng Python có sẵn trong app."""
    for n in ("python", "python3"):
        p = shutil.which(n)
        if p and "WindowsApps" not in p:
            return [p], "Python trên máy"
    if IS_WIN:
        py = shutil.which("py")
        if py:
            return [py, "-3"], "Python trên máy"
    if getattr(sys, "frozen", False):
        return [sys.executable, "--run-python"], "Python có sẵn trong app (thư viện chuẩn)"
    return [sys.executable], "Python"


def _bundle_stdlib_for_runner():
    """KHÔNG BAO GIỜ ĐƯỢC GỌI. Chỉ để PyInstaller đóng gói sẵn thư viện chuẩn cho nút ▶ Chạy Python."""
    import tkinter, tkinter.ttk, tkinter.messagebox, tkinter.filedialog  # noqa
    import sqlite3, csv, math, random, statistics, decimal, fractions, datetime, calendar  # noqa
    import collections, itertools, functools, string, textwrap, pathlib, glob, zipfile, gzip  # noqa
    import hashlib, uuid, struct, heapq, bisect, copy, pprint, enum, dataclasses, typing  # noqa
    import urllib.request, urllib.parse, xml.etree.ElementTree, html.parser, unittest, logging  # noqa
    import argparse, platform, tempfile, timeit, traceback, asyncio, concurrent.futures  # noqa


# ============================================================================ GIAO DIỆN
def md_to_html(md):
    """Markdown đơn giản -> HTML cho khung trả lời (code, đậm, tiêu đề, gạch đầu dòng, [n] nguồn)."""
    parts = re.split(r"(```[^\n]*\n.*?(?:```|$))", md, flags=re.S)
    out = []
    for p in parts:
        if p.startswith("```"):
            m = re.match(r"```([^\n]*)\n(.*?)(?:```)?$", p, re.S)
            lang, code = (m.group(1).strip(), m.group(2)) if m else ("", p)
            out.append('<div style="background:#f4f6f8;border:1px solid #d0d7de;border-radius:6px;padding:6px;'
                       'margin:4px 0"><div style="color:#888;font-size:9pt">' + html.escape(lang or "code") +
                       '</div><pre style="font-family:Consolas,monospace;margin:0;white-space:pre-wrap">' +
                       html.escape(code.rstrip("\n")) + "</pre></div>")
            continue
        h = html.escape(p)
        h = re.sub(r"`([^`\n]+)`", r'<code style="background:#eef;font-family:Consolas,monospace">\1</code>', h)
        h = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", h)
        h = re.sub(r"(?m)^#{1,4} (.+)$", r"<b style='font-size:12pt;color:#1a4d8f'>\1</b>", h)
        h = re.sub(r"(?m)^\s*[-*] (.+)$", r"&nbsp;&nbsp;• \1", h)
        h = re.sub(r"\[(\d{1,2})\]", r'<a href="ref:\1" style="color:#c25400;text-decoration:none"><b>[\1]</b></a>', h)
        out.append(h.replace("\n", "<br>"))
    return "".join(out)


class ChunkDialog(QDialog):
    def __init__(self, parent, title, text, sub=""):
        super().__init__(parent)
        self.setWindowTitle(title[:120])
        self.resize(900, 640)
        v = QVBoxLayout(self)
        if sub:
            lb = QLabel(sub)
            lb.setWordWrap(True)
            v.addWidget(lb)
        t = QTextBrowser()
        t.setPlainText(text)
        t.setFont(QFont("Consolas", 10))
        v.addWidget(t)
        b = QDialogButtonBox(QDialogButtonBox.Close)
        b.rejected.connect(self.reject)
        v.addWidget(b)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = load_cfg()
        self.kb = kbmod.KB(APP_DIR / "kho.db")
        self.worker = None
        self.history = []        # [(role, text)]
        self.cur_refs = []
        self.view_items = []     # [(role, text, refs)]
        self.ing = None
        self.sumw = None
        self.runw = None
        self.setWindowTitle(APP_NAME + " — AI offline, không cần Internet")
        f = QApplication.font()
        f.setPointSize(int(self.cfg.get("font") or 11))
        QApplication.setFont(f)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(self.ui_chat(), "💬 Hỏi AI")
        self.tabs.addTab(self.ui_kb(), "📚 Kho kiến thức")
        self.tabs.addTab(self.ui_ideas(), "💡 Tổng hợp ý tưởng")
        self.tabs.addTab(self.ui_code(), "🧑‍💻 Viết / sửa code")
        self.tabs.addTab(self.ui_settings(), "⚙ Cài đặt")
        self.statusBar().showMessage("Sẵn sàng")
        self.refresh_sources()
        self.refresh_convs()
        self.refresh_models()
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self.render_chat)
        if self.cfg.get("auto_scan", True):
            QTimer.singleShot(800, lambda: self.scan_auto(silent=True))

    # ------------------------------------------------------------------ TAB HỎI AI
    def ui_chat(self):
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        self.cb_mode = QComboBox()
        self.cb_mode.addItems(["📚 Hỏi theo kho kiến thức", "🧑‍💻 Viết / sửa code (dựa trên code cũ)",
                               "💬 Trò chuyện tự do (không dùng kho)"])
        self.cb_filter = QComboBox()
        self.cb_filter.addItems([a for a, _ in FILTERS])
        top.addWidget(QLabel("Chế độ:"))
        top.addWidget(self.cb_mode, 2)
        top.addWidget(QLabel("Tìm trong:"))
        top.addWidget(self.cb_filter, 1)
        self.lb_model = QLabel()
        top.addWidget(self.lb_model)
        v.addLayout(top)
        sp = QSplitter(Qt.Vertical)
        self.chat_view = QTextBrowser()
        self.chat_view.setOpenLinks(False)
        self.chat_view.anchorClicked.connect(self.on_ref_click)
        sp.addWidget(self.chat_view)
        bottom = QWidget()
        bv = QVBoxLayout(bottom)
        bv.setContentsMargins(0, 0, 0, 0)
        self.inp = QPlainTextEdit()
        self.inp.setPlaceholderText("Nhập câu hỏi / yêu cầu... (Ctrl+Enter để gửi)")
        bv.addWidget(self.inp)
        row = QHBoxLayout()
        self.bt_send = QPushButton("➤ Gửi (Ctrl+Enter)")
        self.bt_send.clicked.connect(self.send)
        self.bt_stop = QPushButton("■ Dừng")
        self.bt_stop.clicked.connect(self.stop_ai)
        self.bt_stop.setEnabled(False)
        bt_new = QPushButton("🆕 Cuộc mới")
        bt_new.clicked.connect(self.new_chat)
        bt_good = QPushButton("👍 Ghi nhớ câu trả lời này")
        bt_good.setToolTip("Lưu câu hỏi + câu trả lời vào kho: lần sau AI dùng lại (AI tự học)")
        bt_good.clicked.connect(self.remember_answer)
        bt_copy = QPushButton("📋 Chép câu trả lời")
        bt_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.last_answer()))
        for b in (self.bt_send, self.bt_stop, bt_new, bt_good, bt_copy):
            row.addWidget(b)
        bv.addLayout(row)
        sp.addWidget(bottom)
        sp.setSizes([600, 160])
        v.addWidget(sp)
        QShortcut(QKeySequence("Ctrl+Return"), self.inp, activated=self.send)
        QShortcut(QKeySequence("Ctrl+Enter"), self.inp, activated=self.send)
        self.render_chat()
        return w

    def render_chat(self):
        if not self.view_items:
            st = self.kb.stats()
            self.chat_view.setHtml(
                f"<h2>{APP_NAME}</h2><p>AI chạy <b>offline</b> trên máy này, không cần Internet.</p>"
                f"<p>Kho kiến thức: <b>{st['sources']}</b> nguồn — {st.get('chat', 0)} đoạn hội thoại Claude, "
                f"{st.get('code', 0)} đoạn code, {st.get('doc', 0)} đoạn tài liệu, {st.get('note', 0)} ghi nhớ, "
                f"{st['convs']} hội thoại ({st['summaries']} đã tóm tắt).</p>"
                "<p>• Nạp thêm kiến thức ở thẻ <b>📚 Kho kiến thức</b> hoặc chép file vào thư mục <b>kho_nap</b> cạnh app.<br>"
                "• Hỏi bằng tiếng Việt có dấu hay không dấu đều được. Bấm số <b>[1]</b>, <b>[2]</b> trong câu trả lời để xem nguồn.<br>"
                "• Bấm <b>👍 Ghi nhớ</b> khi câu trả lời tốt để AI học lại lần sau.</p>")
            return
        parts = []
        for role, text, refs in self.view_items:
            if role == "user":
                parts.append('<div style="background:#e8f1ff;border-radius:6px;padding:6px;margin:6px 0">'
                              "<b>👤 Bạn:</b><br>" + html.escape(text).replace("\n", "<br>") + "</div>")
            elif role == "status":
                parts.append(f'<div style="color:#888"><i>{html.escape(text)}</i></div>')
            elif role == "error":
                parts.append('<div style="color:#b00020"><b>⚠ Lỗi:</b><br>' + html.escape(text).replace("\n", "<br>") + "</div>")
            else:
                parts.append("<div><b>🤖 AI:</b><br>" + md_to_html(re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.S)) + "</div>")
                if refs:
                    src = "".join(f'<a href="ref:{i}" style="text-decoration:none">[{i}]</a> {html.escape(d["title"][:90])} '
                                  f'<span style="color:#888">({KIND_NAME.get(d["kind"], d["kind"])})</span><br>'
                                  for i, d in enumerate(refs, 1))
                    parts.append(f'<div style="font-size:9pt;color:#555;border-top:1px dashed #ccc;margin-top:4px">'
                                 f"<b>Nguồn tham khảo:</b><br>{src}</div>")
        self.chat_view.setHtml("".join(parts))
        self.chat_view.moveCursor(QTextCursor.End)

    def on_ref_click(self, url):
        s = url.toString()
        if s.startswith("ref:"):
            i = int(s[4:]) - 1
            refs = next((r for role, t, r in reversed(self.view_items) if role == "ai" and r), [])
            if 0 <= i < len(refs):
                d = refs[i]
                ChunkDialog(self, d["title"], d["text"], f"Loại: {KIND_NAME.get(d['kind'], d['kind'])}  {d['ref'] or ''}").exec()

    def last_answer(self):
        for role, t, r in reversed(self.view_items):
            if role == "ai":
                return t
        return ""

    def new_chat(self):
        self.stop_ai()
        self.history, self.view_items = [], []
        self.render_chat()

    def send(self):
        q = self.inp.toPlainText().strip()
        if not q or self.worker:
            return
        self.inp.clear()
        mode = self.cb_mode.currentIndex()
        kinds = FILTERS[self.cb_filter.currentIndex()][1]
        # câu hỏi ngắn kiểu "còn cái kia thì sao?" -> ghép câu hỏi trước để tìm kiếm cho đúng
        query = q
        if len(kbmod.query_terms(q)) < 4:
            prev = [t for r, t in self.history if r == "user"][-1:]
            query = " ".join(prev + [q])
        if mode == 1:
            system, use_kb = SYS_CODE, True
            kinds = kinds or ("code", "chat", "note", "summary")
        elif mode == 2:
            system, use_kb = SYS_FREE, False
        else:
            system, use_kb = SYS_RAG, True
        msgs = []
        turns = int(self.cfg.get("history_turns") or 3)
        for r, t in self.history[-turns * 2:]:
            msgs.append({"role": r, "content": t[-3000:]})
        msgs.append({"role": "user", "content": q})
        self.view_items.append(("user", q, None))
        self.view_items.append(("ai", "", []))
        self.history.append(("user", q))
        self.start_ai(system, msgs, self.kb if use_kb else None, query, kinds, target="chat")

    def start_ai(self, system, msgs, kb, query, kinds, target, max_tokens=0):
        self.worker = AIWorker(self.cfg, system, msgs, kb, query, kinds, max_tokens)
        self.worker_target = target
        self.worker.token.connect(self.on_token)
        self.worker.refs.connect(self.on_refs)
        self.worker.status.connect(lambda s: self.statusBar().showMessage(s))
        self.worker.done.connect(self.on_done)
        self.set_busy(True)
        self.worker.start()

    def set_busy(self, b):
        self.bt_send.setEnabled(not b)
        self.bt_stop.setEnabled(b)
        for x in getattr(self, "code_btns", []):
            x.setEnabled(not b)
        self.bt_code_stop.setEnabled(b)

    def on_refs(self, hits):
        if self.worker_target == "chat":
            r, t, _ = self.view_items[-1]
            self.view_items[-1] = (r, t, hits)
        else:
            self.code_refs = hits

    def on_token(self, t):
        if self.worker_target == "chat":
            r, old, refs = self.view_items[-1]
            self.view_items[-1] = (r, old + t, refs)
            if not self._render_timer.isActive():
                self._render_timer.start(120)
        else:
            self.code_answer += t
            if not self._render_timer2.isActive():
                self._render_timer2.start(150)

    def on_done(self, text, err):
        target = self.worker_target
        self.worker = None
        self.set_busy(False)
        if target == "chat":
            if text:
                self.history.append(("assistant", text))
            else:
                self.view_items.pop()
                if self.history and self.history[-1][0] == "user":
                    self.history.pop()
            if err:
                self.view_items.append(("error", err, None))
            self.render_chat()
        else:
            self.render_code_answer()
            if err:
                self.code_out.append("<p style='color:#b00020'>⚠ " + html.escape(err).replace("\n", "<br>") + "</p>")
            if text and self.code_mode in ("write", "fix", "bug"):
                code = first_code_block(text)
                if code:
                    self.code_prev = self.code_edit.toPlainText()
                    self.code_edit.setPlainText(code)
        self.statusBar().showMessage("Xong" if not err else "Có lỗi — xem thông báo")

    def stop_ai(self):
        if self.worker:
            self.worker.stop()

    def remember_answer(self):
        q = next((t for r, t in reversed(self.history) if r == "user"), "")
        a = self.last_answer()
        if not a:
            QMessageBox.information(self, APP_NAME, "Chưa có câu trả lời để ghi nhớ.")
            return
        text, ok = QInputDialog.getMultiLineText(self, "👍 Ghi nhớ vào kho",
                                                 "Có thể sửa lại cho đúng trước khi lưu (AI sẽ dùng nội dung này lần sau):",
                                                 f"Hỏi: {q}\n\nĐáp: {a}")
        if ok and text.strip():
            self.kb.add_note("Ghi nhớ: " + q[:80], text)
            self.refresh_sources()
            self.statusBar().showMessage("Đã ghi nhớ vào kho kiến thức ✔")

    # ------------------------------------------------------------------ TAB KHO KIẾN THỨC
    def ui_kb(self):
        w = QWidget()
        v = QVBoxLayout(w)
        r1 = QHBoxLayout()
        btns = [("➕ Nạp file", self.add_files), ("📁 Nạp thư mục", self.add_folder),
                ("🤖 Nạp dữ liệu Claude", self.add_claude), ("🐙 Nạp repo GitHub (.zip)", self.add_repo),
                ("🔄 Quét thư mục kho_nap", lambda: self.scan_auto(False)),
                ("📂 Mở kho_nap", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(AUTO_DIR))))]
        for t, f in btns:
            b = QPushButton(t)
            b.clicked.connect(f)
            r1.addWidget(b)
        v.addLayout(r1)
        r2 = QHBoxLayout()
        for t, f in [("✍ Dạy AI (thêm ghi chú)", self.teach), ("📤 Xuất kho sang điện thoại", self.export_kb),
                     ("📥 Nhập kho (.akb)", self.import_kb), ("🗑 Xóa nguồn đã chọn", self.delete_sources)]:
            b = QPushButton(t)
            b.clicked.connect(f)
            r2.addWidget(b)
        self.bt_ing_stop = QPushButton("■ Dừng nạp")
        self.bt_ing_stop.setEnabled(False)
        self.bt_ing_stop.clicked.connect(lambda: setattr(self.kb, "cancel", True))
        r2.addWidget(self.bt_ing_stop)
        v.addLayout(r2)
        self.lb_stats = QLabel()
        self.lb_stats.setWordWrap(True)
        v.addWidget(self.lb_stats)
        self.lb_prog = QLabel("")
        self.lb_prog.setStyleSheet("color:#1a4d8f")
        v.addWidget(self.lb_prog)
        sp = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.src_filter = QLineEdit()
        self.src_filter.setPlaceholderText("Lọc danh sách nguồn theo tên...")
        self.src_filter.textChanged.connect(self.refresh_sources)
        lv.addWidget(self.src_filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Nguồn", "Loại", "Số đoạn", "Ngày nạp"])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(self.show_source)
        lv.addWidget(self.tree)
        sp.addWidget(left)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.kb_q = QLineEdit()
        self.kb_q.setPlaceholderText("🔎 Thử tìm trong kho (gõ rồi Enter)...")
        self.kb_q.returnPressed.connect(self.kb_search)
        rv.addWidget(self.kb_q)
        self.kb_res = QListWidget()
        self.kb_res.itemClicked.connect(lambda it: self.kb_prev.setPlainText(it.data(Qt.UserRole)))
        rv.addWidget(self.kb_res, 1)
        self.kb_prev = QTextBrowser()
        rv.addWidget(self.kb_prev, 2)
        sp.addWidget(right)
        sp.setSizes([600, 500])
        v.addWidget(sp)
        return w

    def refresh_sources(self):
        if not hasattr(self, "tree"):
            return
        st = self.kb.stats()
        self.lb_stats.setText(
            f"<b>Kho:</b> {st['sources']} nguồn | hội thoại Claude: {st.get('chat', 0)} đoạn ({st['convs']} cuộc, "
            f"{st['summaries']} đã tóm tắt) | code: {st.get('code', 0)} | tài liệu: {st.get('doc', 0)} | "
            f"ghi nhớ: {st.get('note', 0)} | tóm tắt: {st.get('summary', 0)}<br>"
            f"<span style='color:#666'>File kho: {APP_DIR / 'kho.db'} — Thư mục tự nạp: {AUTO_DIR}</span>")
        flt = kbmod.norm(self.src_filter.text())
        self.tree.clear()
        groups = {}
        for sid, name, kind, n, added, grp, path in self.kb.sources():
            if kind == "zip":
                continue
            if flt and flt not in kbmod.norm(name):
                continue
            it = QTreeWidgetItem([name, KIND_NAME.get(kind, kind), str(n), time.strftime("%d/%m/%Y", time.localtime(added or 0))])
            it.setData(0, Qt.UserRole, sid)
            if grp:
                g = groups.get(grp)
                if g is None:
                    g = QTreeWidgetItem([("📁 " + Path(grp).name) or grp, "Nhóm", "", ""])
                    g.setData(0, Qt.UserRole, "grp:" + grp)
                    groups[grp] = g
                    self.tree.addTopLevelItem(g)
                g.addChild(it)
                g.setText(2, str(int(g.text(2) or 0) + n))
            else:
                self.tree.addTopLevelItem(it)
        if hasattr(self, "chat_view") and not self.view_items:
            self.render_chat()

    def show_source(self, it, col=0):
        sid = it.data(0, Qt.UserRole)
        if isinstance(sid, str):
            return
        rows = self.kb.chunks_of(sid)
        text = "\n\n──────────\n\n".join(f"[{KIND_NAME.get(k, k)}] {t} {('— ' + r) if r else ''}\n{x}" for _, k, t, x, r in rows)
        ChunkDialog(self, it.text(0), text, f"{len(rows)} đoạn").exec()

    def kb_search(self):
        self.kb_res.clear()
        for d in self.kb.search(self.kb_q.text(), k=20):
            it = QListWidgetItem(f"[{KIND_NAME.get(d['kind'], d['kind'])}] {d['title']}  ({d['score']:.1f})")
            it.setData(Qt.UserRole, d["text"])
            self.kb_res.addItem(it)
        if not self.kb_res.count():
            self.kb_res.addItem("(không tìm thấy)")

    def ingest(self, paths):
        if self.ing:
            QMessageBox.information(self, APP_NAME, "Đang nạp dữ liệu, chờ xong rồi nạp tiếp.")
            return
        self.kb.cancel = False
        self.ing = IngestWorker(self.kb, paths)
        self.ing.progress.connect(self.lb_prog.setText)
        self.ing.done.connect(self.on_ingested)
        self.bt_ing_stop.setEnabled(True)
        self.lb_prog.setText("Đang nạp...")
        self.ing.start()

    def on_ingested(self, n, msgs):
        self.ing = None
        self.bt_ing_stop.setEnabled(False)
        self.lb_prog.setText(f"✔ Đã nạp thêm {n} đoạn kiến thức." + (f"  ({len(msgs)} thông báo)" if msgs else ""))
        self.refresh_sources()
        self.refresh_convs()
        if msgs and not getattr(self, "_silent", False):
            ChunkDialog(self, "Thông báo khi nạp", "\n".join(msgs[:500])).exec()
        self._silent = False

    def add_files(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Chọn file để nạp vào kho", "",
                                             "Tài liệu & code (*.akb *.docx *.pdf *.txt *.md *.xlsx *.epub *.html *.htm *.csv "
                                             "*.json *.zip *.py *.js *.java *.kt *.cs *.cpp *.c *.h *.php *.sql *.go);;Tất cả (*.*)")
        if fs:
            self.ingest(fs)

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục (tài liệu, sách, hoặc mã nguồn repo)")
        if d:
            self.ingest([d])

    def add_claude(self):
        QMessageBox.information(self, "Nạp dữ liệu Claude",
                                "Cách lấy dữ liệu (làm ở máy có Internet):\n"
                                "1. Vào claude.ai → Cài đặt (Settings) → Quyền riêng tư (Privacy) → Xuất dữ liệu (Export data).\n"
                                "2. Mở email Claude gửi, tải file .zip về.\n"
                                "3. Chép file .zip qua USB sang máy này, chọn file đó ở bước tiếp theo.\n\n"
                                "App đọc toàn bộ hội thoại, code, project và bộ nhớ Claude trong file. Nạp lại file mới "
                                "vẫn giữ các bản tóm tắt cũ.")
        fs, _ = QFileDialog.getOpenFileNames(self, "Chọn file xuất dữ liệu Claude", "",
                                             "Dữ liệu Claude (*.zip conversations.json projects.json memories.json *.json)")
        if fs:
            self.ingest(fs)

    def add_repo(self):
        QMessageBox.information(self, "Nạp repo GitHub",
                                "Ở máy có Internet: mở repo trên GitHub → nút Code → Download ZIP.\n"
                                "Chép các file .zip sang máy này rồi chọn (chọn được nhiều file cùng lúc).\n"
                                "Hoặc dùng nút 📁 Nạp thư mục nếu đã có thư mục mã nguồn.")
        fs, _ = QFileDialog.getOpenFileNames(self, "Chọn file .zip của repo", "", "Repo nén (*.zip)")
        if fs:
            self.ingest(fs)

    def scan_auto(self, silent=False):
        """Tự học: nạp mọi file mới / đã sửa trong thư mục kho_nap (file không đổi thì bỏ qua)."""
        items = [str(p) for p in AUTO_DIR.iterdir()] if AUTO_DIR.exists() else []
        if not items:
            if not silent:
                QMessageBox.information(self, APP_NAME, f"Thư mục kho_nap đang trống:\n{AUTO_DIR}\n\n"
                                        "Chép file/thư mục tài liệu, sách, file xuất Claude, repo .zip vào đây — "
                                        "mỗi lần mở app sẽ tự nạp phần mới.")
            return
        self._silent = silent
        self.ingest(items)

    def teach(self):
        d = QDialog(self)
        d.setWindowTitle("✍ Dạy AI — thêm kiến thức của bạn")
        d.resize(760, 520)
        v = QVBoxLayout(d)
        t = QLineEdit()
        t.setPlaceholderText("Tiêu đề (vd: Quy trình build APK, Địa chỉ máy chủ LAN...)")
        x = QPlainTextEdit()
        x.setPlaceholderText("Nội dung: kinh nghiệm, cách làm, kết quả, quy định, câu trả lời chuẩn...")
        v.addWidget(t)
        v.addWidget(x)
        b = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        b.accepted.connect(d.accept)
        b.rejected.connect(d.reject)
        v.addWidget(b)
        if d.exec() and x.toPlainText().strip():
            self.kb.add_note(t.text().strip() or "Ghi chú", x.toPlainText())
            self.refresh_sources()
            self.statusBar().showMessage("Đã thêm vào kho ✔")

    def export_kb(self):
        fn, _ = QFileDialog.getSaveFileName(self, "Xuất kho kiến thức", str(Path.home() / f"kho_tri_thuc_{time.strftime('%Y%m%d')}.akb"),
                                            "Kho AI Local (*.akb)")
        if fn:
            try:
                n = self.kb.export(fn)
                QMessageBox.information(self, APP_NAME, f"Đã xuất {n} đoạn kiến thức ra:\n{fn}\n\n"
                                        "Chép file này sang điện thoại, mở app AI Local trên điện thoại → "
                                        "Kho → 📥 Nhập kho từ PC.")
            except Exception as e:
                QMessageBox.warning(self, APP_NAME, f"Không xuất được: {e}")

    def import_kb(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Nhập kho kiến thức", "", "Kho AI Local (*.akb)")
        if fn:
            try:
                n = self.kb.import_kb(fn)
                self.refresh_sources()
                self.refresh_convs()
                QMessageBox.information(self, APP_NAME, f"Đã nhập {n} đoạn kiến thức.")
            except Exception as e:
                QMessageBox.warning(self, APP_NAME, f"Không nhập được: {e}")

    def delete_sources(self):
        its = self.tree.selectedItems()
        if not its:
            return
        if QMessageBox.question(self, APP_NAME, f"Xóa {len(its)} nguồn đã chọn khỏi kho? (file gốc trên máy không bị xóa)") != QMessageBox.Yes:
            return
        ids = []
        for it in its:
            sid = it.data(0, Qt.UserRole)
            if isinstance(sid, str) and sid.startswith("grp:"):
                self.kb.delete_group(sid[4:])
            else:
                ids.append(sid)
        self.kb.delete_sources(ids)
        self.refresh_sources()
        self.refresh_convs()

    # ------------------------------------------------------------------ TAB TỔNG HỢP Ý TƯỞNG
    def ui_ideas(self):
        w = QWidget()
        v = QVBoxLayout(w)
        r = QHBoxLayout()
        self.idea_filter = QLineEdit()
        self.idea_filter.setPlaceholderText("Lọc theo tên / nội dung (vd: apk, đo sóng, excel...)")
        self.idea_filter.textChanged.connect(self.refresh_convs)
        r.addWidget(self.idea_filter, 2)
        for t, f in [("🤖 Tóm tắt cuộc đang chọn", self.sum_selected), ("🤖 Tóm tắt tất cả cuộc chưa tóm tắt (chạy nền)", self.sum_all),
                     ("📄 Xuất danh mục ý tưởng (Word)", self.export_ideas)]:
            b = QPushButton(t)
            b.clicked.connect(f)
            r.addWidget(b)
        self.bt_sum_stop = QPushButton("■ Dừng")
        self.bt_sum_stop.setEnabled(False)
        self.bt_sum_stop.clicked.connect(lambda: self.sumw and self.sumw.stop())
        r.addWidget(self.bt_sum_stop)
        v.addLayout(r)
        self.lb_ideas = QLabel("")
        v.addWidget(self.lb_ideas)
        sp = QSplitter(Qt.Horizontal)
        self.ideas = QTreeWidget()
        self.ideas.setHeaderLabels(["Ngày", "Tên hội thoại", "Số tin", "Tóm tắt"])
        self.ideas.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.ideas.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.ideas.itemSelectionChanged.connect(self.show_conv)
        sp.addWidget(self.ideas)
        self.idea_view = QTextBrowser()
        sp.addWidget(self.idea_view)
        sp.setSizes([520, 600])
        v.addWidget(sp)
        return w

    def refresh_convs(self):
        if not hasattr(self, "ideas"):
            return
        rows = self.kb.convs(self.idea_filter.text())
        self.ideas.clear()
        for uuid, name, created, n, fq, summ in rows:
            it = QTreeWidgetItem([created[:10], name, str(n), "✔" if summ else ""])
            it.setData(0, Qt.UserRole, uuid)
            it.setToolTip(1, fq[:300])
            self.ideas.addTopLevelItem(it)
        done = sum(1 for r in rows if r[5])
        self.lb_ideas.setText(f"{len(rows)} hội thoại — {done} đã tóm tắt. Nạp file xuất dữ liệu Claude ở thẻ 📚 Kho kiến thức để có danh sách.")

    def show_conv(self):
        its = self.ideas.selectedItems()
        if not its:
            return
        c = self.kb.conv(its[0].data(0, Qt.UserRole))
        if not c:
            return
        uuid, name, created, n, fq, body, summ = c
        h = f"<h3>{html.escape(name)}</h3><p style='color:#666'>{created[:10]} — {n} tin nhắn</p>"
        if summ:
            h += "<div style='background:#fff8e1;padding:6px;border-radius:6px'>" + md_to_html(summ) + "</div><hr>"
        else:
            h += "<p><i>Chưa tóm tắt — bấm 🤖 Tóm tắt.</i></p><hr>"
        b = body if len(body) < 60000 else body[:60000] + "\n\n[...còn nữa...]"
        h += md_to_html(b)
        self.idea_view.setHtml(h)

    def sum_selected(self):
        u = [it.data(0, Qt.UserRole) for it in self.ideas.selectedItems()]
        if u:
            self.start_sum(u)

    def sum_all(self):
        u = [r[0] for r in self.kb.convs() if not r[5]]
        if not u:
            QMessageBox.information(self, APP_NAME, "Không còn hội thoại nào chưa tóm tắt.")
            return
        if QMessageBox.question(self, APP_NAME, f"AI sẽ tự tóm tắt {len(u)} hội thoại (mỗi cuộc khoảng 30–120 giây trên máy RAM 8 GB).\n"
                                "Có thể bấm Dừng bất cứ lúc nào, lần sau làm tiếp. Bắt đầu?") == QMessageBox.Yes:
            self.start_sum(u)

    def start_sum(self, uuids):
        if self.sumw or self.worker:
            QMessageBox.information(self, APP_NAME, "AI đang bận, chờ xong hoặc bấm Dừng.")
            return
        self.sumw = SummaryWorker(self.kb, self.cfg, uuids)
        self.sumw.progress.connect(self.lb_ideas.setText)
        self.sumw.one.connect(lambda u, s: (self.refresh_convs_keep(), self.show_conv()))
        self.sumw.done.connect(self.on_sum_done)
        self.bt_sum_stop.setEnabled(True)
        self.bt_send.setEnabled(False)
        self.sumw.start()

    def refresh_convs_keep(self):
        sel = {it.data(0, Qt.UserRole) for it in self.ideas.selectedItems()}
        self.ideas.blockSignals(True)
        self.refresh_convs()
        for i in range(self.ideas.topLevelItemCount()):
            it = self.ideas.topLevelItem(i)
            if it.data(0, Qt.UserRole) in sel:
                it.setSelected(True)
        self.ideas.blockSignals(False)

    def on_sum_done(self, n, err):
        self.sumw = None
        self.bt_sum_stop.setEnabled(False)
        self.bt_send.setEnabled(True)
        self.refresh_convs_keep()
        self.refresh_sources()
        self.lb_ideas.setText(f"✔ Đã tóm tắt {n} hội thoại." + (f"  ⚠ {err}" if err else ""))
        if err:
            QMessageBox.warning(self, APP_NAME, err)

    def export_ideas(self):
        rows = self.kb.convs(self.idea_filter.text())
        if not rows:
            return
        fn, _ = QFileDialog.getSaveFileName(self, "Xuất danh mục ý tưởng", str(Path.home() / "Danh_muc_y_tuong.docx"),
                                            "Word (*.docx)")
        if not fn:
            return
        try:
            import docx
            from docx.shared import Pt
            d = docx.Document()
            st = d.styles["Normal"]
            st.font.name = "Times New Roman"
            st.font.size = Pt(13)
            d.add_heading("DANH MỤC Ý TƯỞNG VÀ KẾT QUẢ", 0)
            d.add_paragraph(f"Tổng hợp từ {len(rows)} hội thoại — ngày {time.strftime('%d/%m/%Y')}")
            for i, (uuid, name, created, n, fq, summ) in enumerate(rows, 1):
                d.add_heading(f"{i}. {name}", 2)
                d.add_paragraph(f"Ngày: {created[:10]}  —  {n} tin nhắn")
                d.add_paragraph("Yêu cầu ban đầu: " + fq[:600])
                for line in (summ or "(chưa tóm tắt)").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    if line.startswith(("- ", "* ")):
                        d.add_paragraph(line[2:], style="List Bullet")
                    else:
                        p = d.add_paragraph()
                        p.add_run(line.replace("**", "")).bold = line.startswith("**")
            d.save(fn)
            QDesktopServices.openUrl(QUrl.fromLocalFile(fn))
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"Không xuất được: {e}")

    # ------------------------------------------------------------------ TAB CODE
    def ui_code(self):
        w = QWidget()
        v = QVBoxLayout(w)
        sp = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        r = QHBoxLayout()
        for t, f in [("📂 Mở file", self.code_open), ("💾 Lưu", self.code_save), ("↶ Hoàn tác AI", self.code_undo)]:
            b = QPushButton(t)
            b.clicked.connect(f)
            r.addWidget(b)
        lv.addLayout(r)
        self.code_edit = QPlainTextEdit()
        self.code_edit.setFont(QFont("Consolas", 11))
        self.code_edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.code_edit.setPlaceholderText("Code hiện tại (dán code cần sửa vào đây, hoặc để AI viết mới)")
        lv.addWidget(self.code_edit)
        self.code_stdin = QLineEdit()
        self.code_stdin.setPlaceholderText("Dữ liệu nhập cho chương trình (mỗi dòng cách nhau bằng dấu |)")
        lv.addWidget(self.code_stdin)
        rr = QHBoxLayout()
        self.bt_run = QPushButton("▶ Chạy Python")
        self.bt_run.clicked.connect(self.code_run)
        self.bt_run_stop = QPushButton("■ Dừng chạy")
        self.bt_run_stop.clicked.connect(lambda: self.runw and self.runw.stop())
        rr.addWidget(self.bt_run)
        rr.addWidget(self.bt_run_stop)
        lv.addLayout(rr)
        self.run_out = QPlainTextEdit()
        self.run_out.setReadOnly(True)
        self.run_out.setFont(QFont("Consolas", 10))
        self.run_out.setMaximumHeight(180)
        lv.addWidget(self.run_out)
        sp.addWidget(left)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.code_req = QPlainTextEdit()
        self.code_req.setPlaceholderText("Yêu cầu (vd: Viết app Python đọc file Excel thuê bao và xuất báo cáo theo tháng...)")
        self.code_req.setMaximumHeight(110)
        rv.addWidget(self.code_req)
        self.cb_lang = QComboBox()
        self.cb_lang.setEditable(True)
        self.cb_lang.addItems(["Python", "Kotlin (Android)", "Java", "JavaScript / HTML", "C#", "C++", "SQL", "PowerShell / Batch"])
        rl = QHBoxLayout()
        rl.addWidget(QLabel("Ngôn ngữ:"))
        rl.addWidget(self.cb_lang, 1)
        self.ck_code_kb = QCheckBox("Dựa trên code cũ trong kho")
        self.ck_code_kb.setChecked(True)
        rl.addWidget(self.ck_code_kb)
        rv.addLayout(rl)
        rb = QHBoxLayout()
        self.code_btns = []
        for t, mode in [("🤖 Viết code mới", "write"), ("🛠 Sửa / thêm chức năng", "fix"),
                        ("📖 Giải thích code", "explain"), ("🐞 Tìm lỗi & sửa", "bug")]:
            b = QPushButton(t)
            b.clicked.connect(lambda _=False, m=mode: self.code_ai(m))
            rb.addWidget(b)
            self.code_btns.append(b)
        self.bt_code_stop = QPushButton("■ Dừng")
        self.bt_code_stop.setEnabled(False)
        self.bt_code_stop.clicked.connect(self.stop_ai)
        rb.addWidget(self.bt_code_stop)
        rv.addLayout(rb)
        self.code_out = QTextBrowser()
        self.code_out.setOpenLinks(False)
        self.code_out.anchorClicked.connect(self.on_code_ref)
        rv.addWidget(self.code_out)
        sp.addWidget(right)
        sp.setSizes([650, 550])
        v.addWidget(sp)
        self.code_answer, self.code_mode, self.code_prev, self.code_refs = "", "", "", []
        self._render_timer2 = QTimer(self)
        self._render_timer2.setSingleShot(True)
        self._render_timer2.timeout.connect(self.render_code_answer)
        return w

    def render_code_answer(self):
        h = md_to_html(re.sub(r"<think>.*?(</think>|$)", "", self.code_answer, flags=re.S))
        if self.code_refs:
            h += "<hr><small><b>Nguồn tham khảo:</b><br>" + "".join(
                f'<a href="ref:{i}">[{i}]</a> {html.escape(d["title"][:90])}<br>' for i, d in enumerate(self.code_refs, 1)) + "</small>"
        self.code_out.setHtml(h)
        self.code_out.moveCursor(QTextCursor.End)

    def on_code_ref(self, url):
        s = url.toString()
        if s.startswith("ref:"):
            i = int(s[4:]) - 1
            if 0 <= i < len(self.code_refs):
                d = self.code_refs[i]
                ChunkDialog(self, d["title"], d["text"]).exec()

    def code_ai(self, mode):
        if self.worker or self.sumw:
            return
        req = self.code_req.toPlainText().strip()
        code = self.code_edit.toPlainText().strip()
        lang = self.cb_lang.currentText()
        if mode == "write":
            if not req:
                QMessageBox.information(self, APP_NAME, "Nhập yêu cầu trước.")
                return
            sysm, user = SYS_CODE, f"Ngôn ngữ: {lang}\nYêu cầu: {req}"
        elif not code:
            QMessageBox.information(self, APP_NAME, "Dán code vào khung bên trái trước.")
            return
        elif mode == "fix":
            if not req:
                QMessageBox.information(self, APP_NAME, "Nhập cần sửa / thêm gì.")
                return
            sysm, user = SYS_CODE, f"Ngôn ngữ: {lang}\nCode hiện tại:\n```\n{code}\n```\n\nYêu cầu sửa: {req}"
        elif mode == "explain":
            sysm, user = SYS_EXPLAIN, f"Giải thích code {lang} sau" + (f" (chú ý: {req})" if req else "") + f":\n```\n{code}\n```"
        else:
            sysm, user = SYS_BUG, f"Ngôn ngữ: {lang}\n" + (f"Hiện tượng lỗi: {req}\n" if req else "") + \
                (f"Kết quả chạy gần nhất:\n{self.run_out.toPlainText()[-1500:]}\n" if self.run_out.toPlainText().strip() else "") + \
                f"Code:\n```\n{code}\n```"
        lim = int(int(self.cfg["num_ctx"]) * 0.5 * 2.5)
        if len(user) > lim:
            QMessageBox.warning(self, APP_NAME, f"Code quá dài so với bộ nhớ ngữ cảnh ({len(user)} ký tự). "
                                "Tăng 'Bộ nhớ ngữ cảnh' trong ⚙ Cài đặt (máy RAM 16 GB: 16384) hoặc chỉ dán phần cần sửa.")
            return
        self.code_mode, self.code_answer, self.code_refs = mode, "", []
        self.code_out.setHtml("<i>⏳ Đang xử lý...</i>")
        use_kb = self.ck_code_kb.isChecked() and mode in ("write", "fix")
        self.start_ai(sysm, [{"role": "user", "content": user}], self.kb if use_kb else None,
                      f"{lang} {req}", ("code", "chat", "note", "summary"), target="code")

    def code_undo(self):
        if self.code_prev:
            cur = self.code_edit.toPlainText()
            self.code_edit.setPlainText(self.code_prev)
            self.code_prev = cur

    def code_open(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Mở file code")
        if fn:
            try:
                self.code_edit.setPlainText(kbmod.read_text_bytes(Path(fn).read_bytes()))
                self.code_file = fn
            except Exception as e:
                QMessageBox.warning(self, APP_NAME, str(e))

    def code_save(self):
        fn, _ = QFileDialog.getSaveFileName(self, "Lưu code", getattr(self, "code_file", "") or str(Path.home() / "code.py"))
        if fn:
            Path(fn).write_text(self.code_edit.toPlainText(), encoding="utf-8")
            self.code_file = fn

    def code_run(self):
        if self.runw:
            return
        code = self.code_edit.toPlainText()
        if not code.strip():
            return
        d = Path(tempfile.mkdtemp(prefix="ailocal_"))
        f = d / "chuong_trinh.py"
        f.write_text(code, encoding="utf-8")
        cmd, desc = python_cmd()
        self.run_out.setPlainText(f"▶ Chạy bằng {desc}...\n")
        self.runw = RunWorker(cmd + [str(f)], str(d), "\n".join(self.code_stdin.text().split("|")) + "\n")
        self.runw.output.connect(lambda t, k: (self.run_out.moveCursor(QTextCursor.End), self.run_out.insertPlainText(t)))
        self.runw.finished_run.connect(self.on_run_done)
        self.runw.start()

    def on_run_done(self, code):
        self.runw = None
        self.run_out.appendPlainText(f"\n■ Kết thúc (mã {code})" + ("  → bấm 🐞 Tìm lỗi & sửa để AI sửa giúp" if code else ""))

    # ------------------------------------------------------------------ TAB CÀI ĐẶT
    def ui_settings(self):
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("AI offline (file model .gguf)")
        f = QFormLayout(g)
        self.cb_models = QComboBox()
        self.cb_models.currentIndexChanged.connect(self.on_model_pick)
        r = QHBoxLayout()
        r.addWidget(self.cb_models, 1)
        b1 = QPushButton("📂 Mở thư mục models")
        b1.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(BuiltinAI.folder()))))
        b2 = QPushButton("Chọn file .gguf...")
        b2.clicked.connect(self.pick_model_file)
        b3 = QPushButton("🔄")
        b3.clicked.connect(self.refresh_models)
        for b in (b1, b2, b3):
            r.addWidget(b)
        f.addRow("Model AI:", r)
        self.sp_ctx = QSpinBox()
        self.sp_ctx.setRange(2048, 32768)
        self.sp_ctx.setSingleStep(1024)
        self.sp_ctx.setValue(int(self.cfg["num_ctx"]))
        f.addRow("Bộ nhớ ngữ cảnh (token):", self.sp_ctx)
        self.sp_thr = QSpinBox()
        self.sp_thr.setRange(0, 64)
        self.sp_thr.setValue(int(self.cfg.get("threads") or 0))
        self.sp_thr.setSpecialValueText("Tự động")
        f.addRow("Số luồng CPU:", self.sp_thr)
        self.sp_temp = QDoubleSpinBox()
        self.sp_temp.setRange(0, 1.5)
        self.sp_temp.setSingleStep(0.1)
        self.sp_temp.setValue(float(self.cfg["temperature"]))
        f.addRow("Độ sáng tạo (0 = chính xác):", self.sp_temp)
        self.sp_k = QSpinBox()
        self.sp_k.setRange(1, 20)
        self.sp_k.setValue(int(self.cfg["top_k"]))
        f.addRow("Số đoạn tham khảo mỗi câu hỏi:", self.sp_k)
        self.sp_ref = QSpinBox()
        self.sp_ref.setRange(1000, 40000)
        self.sp_ref.setSingleStep(500)
        self.sp_ref.setValue(int(self.cfg["ref_chars"]))
        f.addRow("Tối đa ký tự tài liệu đưa cho AI:", self.sp_ref)
        self.sp_hist = QSpinBox()
        self.sp_hist.setRange(0, 10)
        self.sp_hist.setValue(int(self.cfg.get("history_turns") or 3))
        f.addRow("Nhớ số lượt hỏi trước:", self.sp_hist)
        self.ck_auto = QCheckBox("Tự nạp file mới trong thư mục kho_nap khi mở app (tự học)")
        self.ck_auto.setChecked(bool(self.cfg.get("auto_scan", True)))
        f.addRow(self.ck_auto)
        self.sp_font = QSpinBox()
        self.sp_font.setRange(8, 20)
        self.sp_font.setValue(int(self.cfg.get("font") or 11))
        f.addRow("Cỡ chữ (mở lại app):", self.sp_font)
        v.addWidget(g)
        bs = QPushButton("💾 Lưu cài đặt")
        bs.clicked.connect(self.save_settings)
        v.addWidget(bs)
        info = QLabel(
            "<b>Gợi ý theo RAM:</b><br>"
            "• RAM 8 GB: model 3B (qwen2.5-3b-instruct-q4_k_m.gguf, ~1.9 GB), ngữ cảnh 8192.<br>"
            "• RAM 16 GB trở lên: có thể chép thêm model 7B (qwen2.5-7b-instruct-q4_k_m.gguf, ~4.7 GB) vào thư mục models "
            "để trả lời thông minh hơn (chậm hơn), ngữ cảnh 8192–16384.<br>"
            "• Máy yếu: model 1.5B, ngữ cảnh 4096.<br><br>"
            f"<b>Thư mục dữ liệu:</b> {APP_DIR}<br><b>Thư mục models:</b> {BuiltinAI.folder()}<br>"
            f"<b>Thư mục tự nạp (kho_nap):</b> {AUTO_DIR}")
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(info)
        v.addStretch(1)
        return w

    def refresh_models(self):
        self.cb_models.blockSignals(True)
        self.cb_models.clear()
        ms = BuiltinAI.models()
        extra = self.cfg.get("model", "")
        for m in ms:
            self.cb_models.addItem(f"{m.name}  ({m.stat().st_size / 1e9:.1f} GB)", str(m))
        if extra and os.path.isfile(extra) and all(str(m) != extra for m in ms):
            self.cb_models.addItem(Path(extra).name, extra)
        if not self.cb_models.count():
            self.cb_models.addItem("(chưa có model — chép file .gguf vào thư mục models)", "")
        idx = max(0, self.cb_models.findData(extra)) if extra else 0
        if extra and self.cb_models.findData(extra) < 0:
            # cấu hình cũ chỉ lưu tên file
            for i in range(self.cb_models.count()):
                if Path(self.cb_models.itemData(i) or "").name == Path(extra).name:
                    idx = i
        self.cb_models.setCurrentIndex(idx)
        self.cb_models.blockSignals(False)
        self.on_model_pick()

    def on_model_pick(self):
        self.cfg["model"] = self.cb_models.currentData() or ""
        name = Path(self.cfg["model"]).name if self.cfg["model"] else "chưa có model"
        self.lb_model.setText(f"🧠 {name}")

    def pick_model_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Chọn file model", "", "Model AI (*.gguf)")
        if fn:
            self.cfg["model"] = fn
            save_cfg(self.cfg)
            self.refresh_models()

    def save_settings(self):
        self.cfg.update(num_ctx=self.sp_ctx.value(), threads=self.sp_thr.value(), temperature=self.sp_temp.value(),
                        top_k=self.sp_k.value(), ref_chars=self.sp_ref.value(), auto_scan=self.ck_auto.isChecked(),
                        history_turns=self.sp_hist.value(), font=self.sp_font.value())
        self.on_model_pick()
        save_cfg(self.cfg)
        BuiltinAI.stop()   # nạp lại AI với cài đặt mới ở lần hỏi sau
        self.statusBar().showMessage("Đã lưu cài đặt ✔")

    def closeEvent(self, e):
        save_cfg(self.cfg)
        for wk in (self.worker, self.sumw):
            if wk:
                wk.stop()
        self.kb.cancel = True
        BuiltinAI.stop()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    import minhcell_unlock; minhcell_unlock.require("AILocal")  # khóa mã kích hoạt
    app.setApplicationName(APP_NAME)
    w = MainWindow()
    w.resize(1280, 800)
    w.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
