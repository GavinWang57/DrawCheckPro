# 封裝成單一 exe：dist\DrawCheckPro.exe
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# OCR：只打包 tesseract.exe 需要的 DLL 與英文語言資料（需先安裝 Tesseract，或以 TESSERACT_DIR 指定位置）
.\.venv\Scripts\python tools\stage_tesseract.py build\ocr\tesseract
if ($LASTEXITCODE -ne 0) { throw "複製 Tesseract 失敗" }

# 用 python -m：venv 搬移過資料夾時 pyinstaller.exe 的啟動路徑會失效
.\.venv\Scripts\python -m PyInstaller `
  --noconfirm --clean `
  --onefile --windowed `
  --name DrawCheckPro `
  --icon app\resources\app.ico `
  --add-data "app\resources\app_icon.png;app\resources" `
  --add-data "build\ocr\tesseract;tesseract" `
  --exclude-module tkinter `
  --exclude-module pytest `
  --exclude-module PySide6.QtNetwork `
  --exclude-module PySide6.QtQml `
  --exclude-module PySide6.QtQuick `
  --exclude-module PySide6.QtPdf `
  --exclude-module PySide6.QtWebEngineCore `
  main.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失敗（exit $LASTEXITCODE）" }

Get-Item dist\DrawCheckPro.exe | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
