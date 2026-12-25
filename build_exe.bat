@echo off
title Build Kurma Video Downloader (.exe)
cd /d "%~dp0"

echo ===================================================
echo   Building Kurma TikTok Downloader.exe ...
echo ===================================================

if exist "venv\Scripts\pyinstaller.exe" (
    "venv\Scripts\pyinstaller.exe" --clean --noconfirm "Kurma TikTok Downloader.spec"
) else (
    pyinstaller --clean --noconfirm "Kurma TikTok Downloader.spec"
)

if %ERRORLEVEL% EQU 0 (
    echo.
    echo [SUKSES] File .exe baru berhasil dibuat di:
    echo   dist\Kurma TikTok Downloader.exe
) else (
    echo.
    echo [GAGAL] Terjadi kesalahan saat build PyInstaller.
)

echo.
pause
