# -*- coding: utf-8 -*-
"""Chạy trên GitHub Actions: nạp mã nguồn các repo (file .zip trong thư mục) thành 1 kho làm sẵn .akb
để app AI Local tự nạp (không cần người dùng tải từng repo)."""
import sys
import tempfile
from pathlib import Path

import kb

src, out = Path(sys.argv[1]), sys.argv[2]
k = kb.KB(Path(tempfile.mkdtemp()) / "kho.db")
k.add_note("Giới thiệu kho làm sẵn",
           "Kho này chứa mã nguồn các app trong tài khoản GitHub Minhcell, được tự động tải và nạp sẵn khi build AI Local. "
           "Dùng để hỏi AI về cách các app đã được viết, tìm lại đoạn code cũ, và viết app mới dựa trên code cũ.")
total = 0
for z in sorted(src.glob("*.zip")):
    n, msgs = k.add_path(z)
    total += n
    print(f"{z.name}: {n} đoạn", *msgs[:5], sep="\n  ")
print("Tong so doan:", total, k.stats())
print("Da xuat:", k.export(out), "doan ->", out)
