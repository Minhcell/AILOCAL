@echo off
setlocal EnableDelayedExpansion
title Tai AI Local Tri Thuc - tu dong
cd /d "%~dp0"
set "BASE=https://github.com/Minhcell/AILOCAL/releases/latest/download"
set "DIR=%~dp0AILocal_TaiVe"
if not exist "%DIR%" mkdir "%DIR%"

where curl >nul 2>nul
if errorlevel 1 (
  echo May nay chua co lenh curl ^(can Windows 10 tro len^).
  echo Hay chay file nay tren may Windows 10/11 co Internet.
  pause & exit /b 1
)

echo ================================================================
echo    TAI TU DONG AI LOCAL TRI THUC  (can Internet, chi lam 1 lan)
echo ================================================================
echo  1. Ban MAY TINH  (AI 3B + kho kien thuc lam san)      ~2.2 GB
echo  2. Ban DIEN THOAI (file APK, kem AI 1.5B)             ~1.1 GB
echo  3. CA HAI  (khuyen dung)                               ~3.3 GB
echo  4. Ca hai + AI 7B thong minh hon cho may RAM 16 GB    ~8.0 GB
echo ================================================================
set /p CHON="Chon 1, 2, 3 hoac 4 roi bam Enter [3]: "
if "%CHON%"=="" set CHON=3

set PC=0& set APK=0& set BIG=0
if "%CHON%"=="1" set PC=1
if "%CHON%"=="2" set APK=1
if "%CHON%"=="3" (set PC=1& set APK=1)
if "%CHON%"=="4" (set PC=1& set APK=1& set BIG=1)

if "%PC%"=="1" call :pc || goto loi
if "%APK%"=="1" (
  call :get "AILocal-Android-1.5B.apk" "%BASE%/AILocal-Android-1.5B.apk" || goto loi
  copy /y "%DIR%\AILocal-Android-1.5B.apk" "%DIR%\Cai_tren_dien_thoai_AILocal.apk" >nul
)
call :get "Kho_kien_thuc_GitHub.akb" "%BASE%/Kho_kien_thuc_GitHub.akb"
if "%BIG%"=="1" (
  call :get "qwen2.5-7b-instruct-q4_k_m.gguf" "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf" || goto loi
  if exist "%DIR%\AILocal-PC-Offline\models" move /y "%DIR%\qwen2.5-7b-instruct-q4_k_m.gguf" "%DIR%\AILocal-PC-Offline\models\" >nul
)

echo.
echo ================================================================
echo  XONG! Tat ca nam trong thu muc:  %DIR%
echo ----------------------------------------------------------------
echo  MAY TINH : chep ca thu muc "AILocal-PC-Offline" sang may can dung
echo             (USB), mo AILocal.exe. Kho kien thuc lam san tu nap.
echo  DIEN THOAI: chep file Cai_tren_dien_thoai_AILocal.apk sang dien
echo             thoai, bam vao de cai (cho phep "cai tu nguon khac").
echo ----------------------------------------------------------------
echo  THEM HOI THOAI CLAUDE (lam tay, 1 phut):
echo   - Trang Claude se mo ra: bam "Export data" (Xuat du lieu).
echo   - Mo email Claude gui toi, tai file .zip ve.
echo   - Chep file .zip do vao thu muc AILocal-PC-Offline\kho_nap
echo ================================================================
start "" "%DIR%"
start "" "https://claude.ai/settings/data-privacy-controls"
pause
exit /b 0

:pc
if exist "%DIR%\AILocal-PC-Offline\AILocal.exe" (echo Ban may tinh da co san - bo qua.& exit /b 0)
rem Thu tai 1 file; neu GitHub chia nho thi tai tung phan .001 .002 ...
curl -L -f -s -I "%BASE%/AILocal-PC-Offline.zip" >nul 2>nul
if not errorlevel 1 (
  call :get "AILocal-PC-Offline.zip" "%BASE%/AILocal-PC-Offline.zip" || exit /b 1
) else (
  set "LIST="
  for %%N in (001 002 003 004 005) do (
    curl -L -f -s -I "%BASE%/AILocal-PC-Offline.zip.%%N" >nul 2>nul
    if not errorlevel 1 (
      call :get "AILocal-PC-Offline.zip.%%N" "%BASE%/AILocal-PC-Offline.zip.%%N" || exit /b 1
      if defined LIST (set "LIST=!LIST!+AILocal-PC-Offline.zip.%%N") else (set "LIST=AILocal-PC-Offline.zip.%%N")
    )
  )
  if not defined LIST (echo Khong tim thay ban may tinh tren GitHub.& exit /b 1)
  echo Dang ghep cac phan...
  pushd "%DIR%"
  copy /b !LIST! "AILocal-PC-Offline.zip" >nul || (popd & exit /b 1)
  del AILocal-PC-Offline.zip.0?? 2>nul
  popd
)
echo Dang giai nen (vai phut)...
powershell -NoProfile -Command "Add-Type -AssemblyName System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::ExtractToDirectory('%DIR%\AILocal-PC-Offline.zip', '%DIR%')"
if errorlevel 1 (echo Loi giai nen.& exit /b 1)
del "%DIR%\AILocal-PC-Offline.zip"
del "%DIR%\AILocal-PC-Offline.zip.ok" 2>nul
exit /b 0

:get
rem %1 = ten file, %2 = link. Tai tiep neu dang do, bo qua neu da tai xong.
if exist "%DIR%\%~1.ok" (echo Da co: %~1& exit /b 0)
echo.
echo Dang tai: %~1
curl -L -f --retry 5 --retry-delay 5 -C - -o "%DIR%\%~1" "%~2"
if errorlevel 1 (
  echo Tai lai tu dau: %~1
  del "%DIR%\%~1" 2>nul
  curl -L -f --retry 5 --retry-delay 5 -o "%DIR%\%~1" "%~2" || exit /b 1
)
echo ok> "%DIR%\%~1.ok"
exit /b 0

:loi
echo.
echo  LOI khi tai. Kiem tra Internet roi chay lai file nay
echo  (phan da tai xong se khong phai tai lai).
pause
exit /b 1
