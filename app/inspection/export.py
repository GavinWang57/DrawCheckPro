"""檢驗表輸出流程：組資料 → 內建格式或自訂範本 → xlsx 與／或 PDF。"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from app.document import DrawingDocument
from app.inspection import excel_pdf, pdf_sheet, xlsx_builtin, xlsx_template
from app.inspection.figure import figure_rects, render_figures
from app.inspection.sheet import InspectionSheet, build_items
from app.marks.model import Mark

TEMPLATE_BUILTIN = "builtin"
TEMPLATE_PLACEHOLDER = "placeholder"
TEMPLATE_MAPPING = "mapping"


@dataclass
class ExportOptions:
  template_kind: str = TEMPLATE_BUILTIN
  template_path: str = ""
  mapping: dict | None = None
  measure_count: int = 1
  figure_mode: str = "auto"
  figure_rects: dict = field(default_factory=dict)
  xlsx_path: str = ""
  pdf_path: str = ""


def build_sheet(drawing: DrawingDocument, balloons: list[Mark], header: dict,
                opts: ExportOptions) -> InspectionSheet:
  rects = figure_rects(drawing, balloons, opts.figure_mode, opts.figure_rects)
  return InspectionSheet(header=dict(header), items=build_items(balloons),
                         figures=render_figures(drawing, balloons, rects),
                         measure_count=opts.measure_count, file_name=drawing.path.name,
                         page_count=drawing.page_count)


def _write_xlsx(sheet: InspectionSheet, opts: ExportOptions, path: str):
  if opts.template_kind == TEMPLATE_PLACEHOLDER:
    xlsx_template.fill_placeholders(opts.template_path, sheet, path)
  elif opts.template_kind == TEMPLATE_MAPPING:
    xlsx_template.fill_mapping(opts.template_path, opts.mapping or {}, sheet, path)
  else:
    xlsx_builtin.write(sheet, path)


def _atomic(writer, path: str):
  """先寫到暫存檔再取代，避免輸出到一半失敗時留下壞檔。"""
  suffix = Path(path).suffix
  fd, tmp = tempfile.mkstemp(prefix=Path(path).stem, suffix=suffix, dir=Path(path).parent)
  os.close(fd)
  try:
    writer(tmp)
    os.replace(tmp, path)
  except BaseException:
    if os.path.exists(tmp):
      os.unlink(tmp)
    raise


def export(sheet: InspectionSheet, opts: ExportOptions) -> list[str]:
  """輸出檔案；回傳給使用者看的附註（例：沒有 Excel 時改用內建 PDF 版面）。"""
  notes: list[str] = []
  if opts.xlsx_path:
    _atomic(lambda p: _write_xlsx(sheet, opts, p), opts.xlsx_path)
  if not opts.pdf_path:
    return notes
  if opts.template_kind == TEMPLATE_BUILTIN:
    _atomic(lambda p: pdf_sheet.write(sheet, p), opts.pdf_path)
    return notes
  if not excel_pdf.excel_available():
    _atomic(lambda p: pdf_sheet.write(sheet, p), opts.pdf_path)
    notes.append("這台電腦沒有安裝 Excel，PDF 改用內建格式輸出。")
    return notes
  src = opts.xlsx_path
  tmp_dir = None
  if not src:
    tmp_dir = tempfile.TemporaryDirectory()
    src = str(Path(tmp_dir.name) / "inspection.xlsx")
    _write_xlsx(sheet, opts, src)
  try:
    _atomic(lambda p: excel_pdf.xlsx_to_pdf(src, p), opts.pdf_path)
  finally:
    if tmp_dir:
      tmp_dir.cleanup()
  return notes
