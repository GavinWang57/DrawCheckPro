"""把本機安裝的 Tesseract 中、執行 OCR 需要的檔案複製到暫存資料夾，供 PyInstaller 打包。

只複製 tesseract.exe 實際載入的 DLL（安裝資料夾另有大量訓練工具）、英文語言資料與授權檔。
用法：python tools/stage_tesseract.py <輸出資料夾>
Tesseract 位置：環境變數 TESSERACT_DIR，預設 C:\\Program Files\\Tesseract-OCR。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pefile
from PyInstaller.depend import bindepend

LANGS = ("eng",)
CONFIGS = ("tsv",)
LICENSE_FILES = ("LICENSE", "AUTHORS", "README.md")


def dll_closure(root: Path) -> list[str]:
  local = {f.name.lower(): f.name for f in root.glob("*.dll")}
  need: set[str] = set()
  todo = ["tesseract.exe"]
  while todo:
    for name in bindepend.get_imports(str(root / todo.pop())):
      base = os.path.basename(name[0] if isinstance(name, tuple) else name).lower()
      if base in local and local[base] not in need:
        need.add(local[base])
        todo.append(local[base])
  return sorted(need)


def strip_debug(path: Path) -> None:
  """移除檔尾的 DWARF 除錯區段與 COFF 符號表（等同 mingw strip）。

  UB Mannheim 版的 DLL 保留了除錯資訊，libtesseract-5.dll 有 100 MB 以上是除錯資料；執行時不會載入。
  """
  pe = pefile.PE(str(path), fast_load=True)
  keep = len(pe.sections)
  while keep and pe.sections[keep - 1].Name.startswith(b"/") and \
      pe.sections[keep - 1].Characteristics & pefile.SECTION_CHARACTERISTICS["IMAGE_SCN_MEM_DISCARDABLE"]:
    keep -= 1
  if keep == len(pe.sections):
    pe.close()
    return
  last = pe.sections[keep - 1]
  end = last.PointerToRawData + last.SizeOfRawData
  if any(s.PointerToRawData < end and s.SizeOfRawData for s in pe.sections[keep:]):
    pe.close()
    return  # 除錯區段不在檔尾，不處理
  align = pe.OPTIONAL_HEADER.SectionAlignment
  for sec in pe.sections[keep:]:
    pe.set_bytes_at_offset(sec.get_file_offset(), b"\0" * sec.sizeof())
  pe.FILE_HEADER.NumberOfSections = keep
  pe.FILE_HEADER.PointerToSymbolTable = 0
  pe.FILE_HEADER.NumberOfSymbols = 0
  vend = last.VirtualAddress + max(last.Misc_VirtualSize, last.SizeOfRawData)
  pe.OPTIONAL_HEADER.SizeOfImage = (vend + align - 1) // align * align
  data = bytearray(pe.write()[:end])
  pe.close()
  pe = pefile.PE(data=bytes(data), fast_load=True)
  pe.OPTIONAL_HEADER.CheckSum = pe.generate_checksum()
  path.write_bytes(pe.write())


def stage(root: Path, out: Path) -> int:
  if not (root / "tesseract.exe").is_file():
    raise SystemExit(f"找不到 Tesseract：{root}（可用環境變數 TESSERACT_DIR 指定）")
  if out.exists():
    shutil.rmtree(out)
  (out / "tessdata").mkdir(parents=True)
  files = ["tesseract.exe", *dll_closure(root)]
  for name in files:
    shutil.copy2(root / name, out / name)
    strip_debug(out / name)
  for lang in LANGS:
    shutil.copy2(root / "tessdata" / f"{lang}.traineddata", out / "tessdata")
  (out / "tessdata" / "configs").mkdir()
  for name in CONFIGS:  # 指令最後的 "tsv" 會讀 tessdata\configs\tsv
    shutil.copy2(root / "tessdata" / "configs" / name, out / "tessdata" / "configs" / name)
  lic = out / "licenses"
  lic.mkdir()
  for name in LICENSE_FILES:
    if (root / "doc" / name).is_file():
      shutil.copy2(root / "doc" / name, lic / name)
  return sum(f.stat().st_size for f in out.rglob("*") if f.is_file())


if __name__ == "__main__":
  root = Path(os.environ.get("TESSERACT_DIR", r"C:\Program Files\Tesseract-OCR"))
  target = Path(sys.argv[1] if len(sys.argv) > 1 else "build/ocr/tesseract")
  size = stage(root, target)
  print(f"Tesseract 已複製到 {target}（{size / 2**20:.1f} MB）")
