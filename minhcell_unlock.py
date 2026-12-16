# -*- coding: utf-8 -*-
"""Khóa kích hoạt bằng mã (dùng chung TaoMaKhoa.apk) cho app PC viết bằng Python + Qt.

Gọi ngay sau khi tạo QApplication:
    import minhcell_unlock; minhcell_unlock.require("TenApp")
Chưa kích hoạt / hết hạn → hiện hộp nhập mã; đóng hộp mà không có mã → thoát app.
Mã máy 28 hex, mã vĩnh viễn (128 hex) hoặc mã có hạn (136 hex) như các app Android.
"""
import hashlib
import json
import os
import secrets
import sys
import time

PUBKEY = "BBEKRpBYPPtPeG9028ZstI0jEN2uyJQLXt3OY2z8OAfzcpvq0N63CyuYIjtTgKPDDOtgO9Az3hpNJgHwRZ112uA"

# ---------------- ECDSA P-256 (chỉ kiểm chữ ký, không cần thư viện ngoài) ----------------
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_A = _P - 3
_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
      0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    if p[0] == q[0]:
        if (p[1] + q[1]) % _P == 0:
            return None
        l = (3 * p[0] * p[0] + _A) * pow(2 * p[1], -1, _P) % _P
    else:
        l = (q[1] - p[1]) * pow(q[0] - p[0], -1, _P) % _P
    x = (l * l - p[0] - q[0]) % _P
    return x, (l * (p[0] - x) - p[1]) % _P


def _mul(k, p):
    r = None
    while k:
        if k & 1:
            r = _add(r, p)
        p = _add(p, p)
        k >>= 1
    return r


def _b64url(s):
    s = s.strip().replace('+', '-').replace('/', '_').replace('=', '')
    import base64
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def _verify(msg, sig_hex):
    try:
        raw = _b64url(PUBKEY)
        if len(raw) != 65 or raw[0] != 4:
            return False
        q = (int.from_bytes(raw[1:33], 'big'), int.from_bytes(raw[33:65], 'big'))
        sig = bytes.fromhex(sig_hex)
        if len(sig) != 64:
            return False
        r, s = int.from_bytes(sig[:32], 'big'), int.from_bytes(sig[32:], 'big')
        if not (1 <= r < _N and 1 <= s < _N):
            return False
        e = int.from_bytes(hashlib.sha256(msg.encode('utf-8')).digest(), 'big')
        w = pow(s, -1, _N)
        pt = _add(_mul(e * w % _N, _G), _mul(r * w % _N, q))
        return pt is not None and pt[0] % _N == r
    except Exception:
        return False


# ---------------- lưu trạng thái ----------------
_APP = "app"


def _path():
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    d = os.path.join(base, 'MinhcellUnlock')
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, _APP + '.json')


def _load():
    try:
        with open(_path(), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save(s):
    try:
        with open(_path(), 'w', encoding='utf-8') as f:
            json.dump(s, f)
    except Exception:
        pass


def _machine16():
    v = ''
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                           winreg.KEY_READ | getattr(winreg, 'KEY_WOW64_64KEY', 0))
        v = winreg.QueryValueEx(k, "MachineGuid")[0]
    except Exception:
        pass
    if not v:
        s = _load()
        v = s.get('mid') or secrets.token_hex(16)
        if 'mid' not in s:
            s['mid'] = v
            _save(s)
    return hashlib.sha256(('pc|' + v).encode()).hexdigest()[:16].upper()


def device_code():
    s = _load()
    iid = s.get('installId')
    if not iid or len(iid) < 16:
        iid = secrets.token_hex(12).upper()
        s['installId'] = iid
        _save(s)
    gen = int(s.get('gen', 0))
    seed = 'dev2|' + iid + ('|' + str(gen) if gen > 0 else '')
    return hashlib.sha256(seed.encode()).hexdigest()[:12].upper() + _machine16()


def _show(code):
    return '-'.join(code[i:i + 4] for i in range(0, len(code), 4))


def _now(s):
    n = int(time.time() * 1000)
    seen = int(s.get('maxSeen', 0))
    n = max(n, seen)
    if n - seen > 30000:
        s['maxSeen'] = n
        _save(s)
    return n


def _minutes(dev, hx):
    if len(hx) == 128:
        return 0 if _verify('unlock2|' + dev, hx) else -1
    if len(hx) == 136:
        try:
            m = int(hx[128:], 16)
            if m > 0 and _verify('unlock3|' + dev + '|' + str(m), hx[:128]):
                return m
        except Exception:
            pass
    return -1


_cache = {}


def _mins_cached(dev, hx):
    k = dev + '|' + hx
    if k not in _cache:
        _cache[k] = _minutes(dev, hx)
    return _cache[k]


def remaining_ms():
    """-1 vĩnh viễn, 0 chưa kích hoạt/hết hạn, >0 còn lại (ms)."""
    s = _load()
    sig = s.get('sig')
    if not sig:
        return 0
    m = _mins_cached(device_code(), sig)
    if m < 0:
        return 0
    if m == 0:
        return -1
    left = int(s.get('start', 0)) + m * 60000 - _now(s)
    if left > 0:
        return left
    s = _load()
    s.pop('sig', None)
    s.pop('start', None)
    s['gen'] = int(s.get('gen', 0)) + 1
    s['expired'] = True
    _save(s)
    return 0


def is_activated():
    return remaining_ms() != 0


def try_activate(text):
    hx = ''.join(c for c in (text or '').upper() if c in '0123456789ABCDEF')
    m = _minutes(device_code(), hx)
    if m < 0:
        return None
    s = _load()
    s['sig'] = hx
    s['start'] = _now(s)
    s['expired'] = False
    _save(s)
    return m


def dur_text(ms):
    if ms < 0:
        return 'Vĩnh viễn'
    m = ms // 60000
    d, h, mm = m // 1440, (m % 1440) // 60, m % 60
    t = []
    if d:
        t.append('%d ngày' % d)
    if h:
        t.append('%d giờ' % h)
    if not d:
        t.append('%d phút' % mm)
    return ' '.join(t)


# ---------------- giao diện Qt ----------------
def _qt():
    if 'PyQt5.QtWidgets' in sys.modules and 'PySide6.QtWidgets' not in sys.modules:
        from PyQt5 import QtWidgets, QtCore, QtGui
        return QtWidgets, QtCore, QtGui
    if 'PyQt6.QtWidgets' in sys.modules and 'PySide6.QtWidgets' not in sys.modules:
        from PyQt6 import QtWidgets, QtCore, QtGui
        return QtWidgets, QtCore, QtGui
    try:
        from PySide6 import QtWidgets, QtCore, QtGui
        return QtWidgets, QtCore, QtGui
    except Exception:
        from PyQt5 import QtWidgets, QtCore, QtGui
        return QtWidgets, QtCore, QtGui


def _dialog(title_app):
    W, C, G = _qt()
    expired = bool(_load().get('expired'))
    dlg = W.QDialog()
    dlg.setWindowTitle(title_app + ' – Kích hoạt')
    dlg.setMinimumWidth(460)
    lay = W.QVBoxLayout(dlg)
    h = W.QLabel('⏰ Hết hạn sử dụng' if expired else '🔒 Cần mã mở khóa')
    f = h.font()
    f.setPointSize(f.pointSize() + 5)
    f.setBold(True)
    h.setFont(f)
    lay.addWidget(h)
    lay.addWidget(W.QLabel(('Thời hạn đã hết. Gửi mã máy mới bên dưới cho quản lý để gia hạn.' if expired
                            else 'Gửi mã máy cho quản lý để nhận mã mở khóa.')))
    code = device_code()
    row = W.QHBoxLayout()
    lb = W.QLineEdit(_show(code))
    lb.setReadOnly(True)
    fm = lb.font()
    fm.setFamily('Consolas')
    fm.setPointSize(fm.pointSize() + 2)
    lb.setFont(fm)
    row.addWidget(lb)
    bc = W.QPushButton('Sao chép')
    row.addWidget(bc)
    lay.addLayout(row)
    lay.addWidget(W.QLabel('Nhập mã mở khóa:'))
    ed = W.QPlainTextEdit()
    ed.setFixedHeight(90)
    lay.addWidget(ed)
    msg = W.QLabel('')
    msg.setStyleSheet('color:#c62828')
    lay.addWidget(msg)
    bt = W.QHBoxLayout()
    ok = W.QPushButton('Mở khóa')
    ok.setDefault(True)
    ex = W.QPushButton('Thoát')
    bt.addStretch(1)
    bt.addWidget(ex)
    bt.addWidget(ok)
    lay.addLayout(bt)

    def copy():
        W.QApplication.clipboard().setText(code)
        msg.setStyleSheet('color:#2e7d32')
        msg.setText('Đã sao chép mã máy.')

    def act():
        m = try_activate(ed.toPlainText())
        if m is None:
            msg.setStyleSheet('color:#c62828')
            msg.setText('Mã không đúng với máy này.')
            return
        W.QMessageBox.information(dlg, 'Đã kích hoạt',
                                  'Kích hoạt thành công. Thời hạn: ' + dur_text(-1 if m == 0 else m * 60000))
        dlg.accept()

    bc.clicked.connect(copy)
    ok.clicked.connect(act)
    ex.clicked.connect(dlg.reject)
    return dlg.exec() if hasattr(dlg, 'exec') else dlg.exec_()


_timer = None


def require(app_name="app"):
    """Chặn tới khi kích hoạt xong (thoát app nếu người dùng bỏ qua). Gọi sau khi tạo QApplication."""
    global _APP, _timer
    _APP = ''.join(c for c in app_name if c.isalnum()) or 'app'
    if not PUBKEY or PUBKEY.startswith('__'):
        return True
    W, C, G = _qt()
    while not is_activated():
        if not _dialog(app_name):
            sys.exit(0)
    app = W.QApplication.instance()
    if app is not None and _timer is None:
        _timer = C.QTimer(app)

        def check():
            if not is_activated():
                _timer.stop()
                while not is_activated():
                    if not _dialog(app_name):
                        os._exit(0)
                _timer.start(30000)

        _timer.timeout.connect(check)
        _timer.start(30000)
    return True
