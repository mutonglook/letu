@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

echo ============================================
echo   乐图 LeTu - Windows x64 打包
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 没找到 python，请先安装 Python 3.10+ 并加入 PATH
    pause & exit /b 1
)

echo [1/3] 检查依赖...
python -m pip install -r requirements.txt -q
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络或 pip 源
    pause & exit /b 1
)

echo [2/3] 运行自测（格式引擎 / UI 冒烟）...
python tests\test_core.py
python tests\test_formats.py
python tests\test_dialogs.py
python tests\test_ui_smoke.py
python tests\test_bugfix_regressions.py
if errorlevel 1 (
    echo [警告] 自测未全部通过，仍继续打包，请留意运行时报错
)

echo [3/3] PyInstaller 打包...
python -m PyInstaller build\letu.spec --noconfirm --clean --distpath dist --workpath build\work
if errorlevel 1 (
    echo [错误] 打包失败
    pause & exit /b 1
)

echo.
echo 完成：dist\乐图\乐图.exe
echo 发布时把 dist\乐图 整个目录压缩成 zip 即可（无需安装，双击即用）。
pause
