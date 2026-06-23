@echo off
echo ============================================
echo  UE Data Converter - Build Script
echo ============================================
echo.

cd /d "%~dp0"

echo [1/3] Cleaning previous build...
if exist dist rmdir /s /q dist
if exist build rmdir /s /q build
echo Done.
echo.

echo [2/3] Running PyInstaller...
pyinstaller build.spec --clean --noconfirm
if %ERRORLEVEL% neq 0 (
    echo.
    echo ERROR: PyInstaller failed. See output above.
    pause
    exit /b 1
)
echo.

echo [3/3] Build complete!
echo Output: dist\UE Data Converter.exe
echo.

if exist "dist\UE Data Converter.exe" (
    for %%F in ("dist\UE Data Converter.exe") do (
        echo File size: %%~zF bytes
    )
)

echo.
echo Press any key to exit...
pause >nul
