# 乐图 3.0 · 一键打包（Windows / PowerShell）
#
#   powershell -ExecutionPolicy Bypass -File build\build.ps1
#   powershell -ExecutionPolicy Bypass -File build\build.ps1 -Clean
#
# 产物：dist\乐图_v3.0.0\乐图.exe（onedir，无控制台窗口）

param(
    [switch]$Clean,
    [switch]$SkipCheck
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "== 乐图 3.0 打包 ==" -ForegroundColor Cyan
Write-Host "root: $root"
Write-Host "python: $py"

if (-not $SkipCheck) {
    & $py -c "import PyInstaller, PySide6, PIL, pillow_heif; print('deps ok:', PyInstaller.__version__)"
    if ($LASTEXITCODE -ne 0) { throw "依赖不完整：先 pip install -r requirements.txt" }
}

if ($Clean) {
    Write-Host "-- 清理 build\_work 与 dist" -ForegroundColor Yellow
    foreach ($p in @("build\_work", "dist")) {
        if (Test-Path (Join-Path $root $p)) { Remove-Item -Recurse -Force (Join-Path $root $p) }
    }
}

Write-Host "-- PyInstaller 开始（onedir / noconsole）"
& $py -m PyInstaller "build\letu.spec" `
    --noconfirm `
    --distpath "dist" `
    --workpath "build\_work"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败（exit $LASTEXITCODE）" }

$exe = Join-Path $root "dist\乐图_v3.0.0\乐图.exe"
if (-not (Test-Path $exe)) { throw "没找到产物：$exe" }

$size = (Get-ChildItem -Recurse -File (Split-Path $exe) | Measure-Object -Property Length -Sum).Sum
$count = (Get-ChildItem -Recurse -File (Split-Path $exe) | Measure-Object).Count
Write-Host ""
Write-Host "== 完成 ==" -ForegroundColor Green
Write-Host ("exe : {0}" -f $exe)
Write-Host ("目录体积: {0:N1} MB / {1} 个文件" -f ($size / 1MB), $count)
Write-Host ("exe 单体: {0:N1} MB" -f ((Get-Item $exe).Length / 1MB))
