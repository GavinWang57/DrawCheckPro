"""用本機的 Microsoft Excel 把 xlsx 轉成 PDF（保留自訂範本的版面）。

透過 PowerShell 呼叫 Excel COM，不需要額外的 Python 套件；路徑以環境變數傳入，不拼接進指令。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

TIMEOUT_S = 180

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$xl = New-Object -ComObject Excel.Application
try {
  $xl.Visible = $false
  $xl.DisplayAlerts = $false
  $wb = $xl.Workbooks.Open($env:DCP_XLSX, 0, $true)
  try { $wb.ExportAsFixedFormat(0, $env:DCP_PDF) } finally { $wb.Close($false) }
} finally {
  $xl.Quit()
  [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($xl)
}
"""


def excel_available() -> bool:
  if sys.platform != "win32":
    return False
  try:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Excel.Application\CLSID"):
      return True
  except OSError:
    return False


def xlsx_to_pdf(xlsx: str | Path, pdf: str | Path):
  env = {**os.environ, "DCP_XLSX": str(Path(xlsx).resolve()), "DCP_PDF": str(Path(pdf).resolve())}
  flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
  try:
    res = subprocess.run(
      ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
       _SCRIPT],
      env=env, capture_output=True, text=True, timeout=TIMEOUT_S, creationflags=flags)
  except (OSError, subprocess.TimeoutExpired) as ex:
    raise RuntimeError(f"Excel 轉 PDF 失敗：{ex}") from ex
  if res.returncode != 0 or not Path(pdf).exists():
    raise RuntimeError(f"Excel 轉 PDF 失敗：{(res.stderr or res.stdout).strip()[:500]}")
