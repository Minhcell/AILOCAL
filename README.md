# AI Local Trí Thức — AI chạy offline, học từ kho kiến thức của bạn

App chạy **offline hoàn toàn**: không cần Internet, không dùng localhost, không cần API key. AI nằm ngay trong app (llama.cpp + model Qwen2.5).
App lấy thêm kiến thức từ **kho kiến thức riêng**: các hội thoại cũ với Claude, code các app đã làm, tài liệu và sách. Nhờ vậy câu trả lời bám sát những gì bạn đã làm, không chỉ dựa vào hiểu biết chung của model.

## ⬇ Tải về cho người không rành máy tính
1. Ở máy có Internet, mở trang **Releases** (cột bên phải trang repo), tải đúng **1 file `TAI_TAT_CA.bat`**.
2. Bấm đúp vào file đó, gõ **3** rồi Enter. File tự tải bản máy tính, bản điện thoại và kho kiến thức, tự ghép, tự giải nén vào thư mục `AILocal_TaiVe`. Mất điện, mất mạng giữa chừng thì chạy lại, phần đã tải xong không phải tải lại.
3. Chép thư mục `AILocal_TaiVe\AILocal-PC-Offline` sang máy cần dùng qua USB, mở `AILocal.exe`. Chép file `Cai_tren_dien_thoai_AILocal.apk` sang điện thoại để cài.

Kho kiến thức **làm sẵn** gồm mã nguồn tất cả repo GitHub của tài khoản. Kho này được GitHub tự tải và nạp mỗi lần build, có sẵn trong bản PC và APK, mở app là tự nạp. Riêng **hội thoại Claude** phải tự xuất (Claude không cho tải tự động): cuối file `.bat` sẽ mở sẵn trang Claude, bấm *Export data* rồi chép file `.zip` trong email vào thư mục `kho_nap`.
Muốn kho làm sẵn có cả repo **riêng tư (private)**: tạo token GitHub có quyền đọc repo, thêm vào *Settings → Secrets → Actions* với tên `REPO_TOKEN`.

## Chức năng

| Thẻ | Làm gì |
|---|---|
| 💬 **Hỏi AI** | 3 chế độ: *Hỏi theo kho kiến thức* (có trích nguồn [1] [2], bấm vào để xem), *Viết / sửa code* (dựa trên code cũ trong kho), *Trò chuyện tự do*. Lọc nguồn: hội thoại Claude / code / tài liệu / ghi nhớ. Nút 👍 **Ghi nhớ** để lưu câu trả lời tốt, lần sau AI dùng lại |
| 📚 **Kho kiến thức** | Nạp: **file xuất dữ liệu Claude** (.zip / conversations.json / projects.json / memories.json), **repo GitHub** (.zip hoặc thư mục), Word .docx, PDF có chữ, Excel .xlsx, EPUB, TXT/MD/HTML/CSV, file code. ✍ **Dạy AI** (thêm ghi chú), tìm thử, xóa nguồn, 📤 xuất / 📥 nhập kho (.akb) giữa PC và điện thoại |
| 💡 **Tổng hợp ý tưởng** | Danh sách mọi hội thoại Claude. AI **tự tóm tắt** từng cuộc thành *Ý tưởng – Đã làm/Kết quả – Công nghệ – Bài học – Việc còn dở* (chạy nền, dừng/làm tiếp được). Bản tóm tắt được đưa vào kho để AI dùng lại. Xuất **danh mục ý tưởng ra Word** |
| 🧑‍💻 **Viết / sửa code** (PC) | Viết code mới, sửa / thêm chức năng, giải thích, tìm lỗi; ▶ chạy thử Python ngay trong app (lỗi → 🐞 AI sửa) |
| ⚙ **Cài đặt** | Chọn model, bộ nhớ ngữ cảnh, số luồng CPU, độ sáng tạo, số đoạn tham khảo |

**Tự học:** chép file vào thư mục `kho_nap` cạnh `AILocal.exe`, mỗi lần mở app sẽ tự nạp file mới hoặc file đã sửa (file không đổi thì bỏ qua). Kết hợp với 👍 Ghi nhớ, ✍ Dạy AI và tóm tắt hội thoại, kho kiến thức lớn dần theo thời gian.

## Cách AI dùng kho kiến thức
1. Kho lưu trong 1 file SQLite (`du_lieu/kho.db`). Tài liệu được cắt thành các đoạn khoảng 1.200 ký tự. Hội thoại Claude được cắt theo cặp *Hỏi – Đáp*, code trong câu trả lời được tách thành đoạn code riêng.
2. Khi bạn hỏi, app tìm các đoạn liên quan nhất bằng **FTS5 + BM25**, gõ có dấu hay không dấu đều tìm được. App ưu tiên đoạn chứa đủ từ khóa, đúng cụm từ, và các ghi nhớ / tóm tắt. Mỗi nguồn lấy tối đa 3 đoạn.
3. Các đoạn tìm được được đưa cho AI kèm số thứ tự. AI trả lời có ghi nguồn. Nếu kho chưa có thông tin, AI nói rõ là kho chưa có rồi mới trả lời theo hiểu biết chung.

## Cấu hình máy

| Máy | Model nên dùng | Ngữ cảnh |
|---|---|---|
| PC RAM 8 GB | `qwen2.5-3b-instruct-q4_k_m.gguf` (~1,9 GB, **có sẵn trong bản PC-Offline**) | 8192 |
| PC RAM 16 GB+ | thêm `qwen2.5-7b-instruct-q4_k_m.gguf` (~4,7 GB) vào thư mục `models` → thông minh hơn, chậm hơn | 8192–16384 |
| Điện thoại RAM 6–8 GB | `qwen2.5-1.5b-instruct-q4_k_m.gguf` (**có sẵn trong APK-1.5B**) | 4096–6144 |

Model 7B tải ở máy có Internet: huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF → file `Qwen2.5-7B-Instruct-Q4_K_M.gguf`.

## Build bằng GitHub, tải về là dùng
Mỗi lần đẩy code lên nhánh `main`, **Actions** tự build (khoảng 25–40 phút) và tạo bản mới trong **Releases**:

| File | Ghi chú |
|---|---|
| `AILocal-PC-Offline.zip` (hoặc `.zip.001/.002` + `GHEP_FILE_PC_Offline.bat`) | Kèm AI 3B. Giải nén → chạy `AILocal.exe` |
| `AILocal-PC-Lite.exe` | Không kèm AI: chép file `.gguf` vào thư mục `models` cạnh exe |
| `AILocal-Android-1.5B.apk` | Kèm AI 1.5B, cài là dùng |
| `AILocal-Android-Lite.apk` | Không kèm AI: ⚙ Cài đặt → 📥 Chép file AI vào app |

APK được ký bằng khóa cố định (`android/app/ailocal.jks`), nên cài bản mới đè lên bản cũ không mất kho dữ liệu.

## Chép kho từ PC sang điện thoại
PC: 📚 Kho → **📤 Xuất kho sang điện thoại** → ra file `.akb`. Chép file sang điện thoại → app Android → 📚 Kho → **📥 Nhập kho từ PC**.
Nên nạp các file lớn (file xuất Claude nặng, sách PDF dày) ở PC rồi xuất sang điện thoại, vì PC xử lý nhanh hơn.

## Thư mục (bản PC)
```
AILocal.exe
models/      ← file AI .gguf
kho_nap/     ← chép tài liệu vào đây để app tự nạp
du_lieu/     ← kho.db (kho kiến thức), cai_dat.json
```
