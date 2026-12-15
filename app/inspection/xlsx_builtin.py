"""內建格式的檢驗表 xlsx：表頭、圖示、明細（上下限為公式）、簽核欄。"""
from __future__ import annotations

import math
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.inspection.figure import combined
from app.inspection.sheet import HEADER_FIELDS, InspectionSheet, SheetItem
from app.inspection.tolerance import TYPE_DIM
from app.inspection.xlsx_image import col_px, place_image

FONT = "微軟正黑體"
THIN = Side(style="thin", color="808080")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="DCE6F1")
LABEL_FILL = PatternFill("solid", fgColor="F2F2F2")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
FIGURE_MAX_PX = 560
ROW_PT = 18

BASE_COLUMNS = [  # (欄位, 標題, 寬度)
  ("seq", "項次", 6), ("page", "頁", 5), ("type", "類型", 9), ("spec", "規格", 26),
  ("qty", "數量", 6), ("nominal", "尺寸", 10), ("upper", "上公差", 9), ("lower", "下公差", 9),
  ("hi", "上限", 10), ("lo", "下限", 10),
]
TAIL_COLUMNS = [("tool", "量具", 12), ("note", "備註", 22)]


def columns(measure_count: int) -> list[tuple[str, str, float]]:
  measures = [(f"measure:{i}", f"量測 {i}", 10) for i in range(1, measure_count + 1)]
  return BASE_COLUMNS + measures + TAIL_COLUMNS


def _num(v):
  return float(v) if v is not None else None


def _write_item(ws, row: int, item: SheetItem, cols, col_of):
  for c, (key, _t, _w) in enumerate(cols, 1):
    cell = ws.cell(row, c)
    cell.border = BORDER
    cell.font = Font(name=FONT, size=10)
    cell.alignment = LEFT if key in ("spec", "note", "tool") else CENTER
    if key in ("nominal", "upper", "lower"):
      cell.value = _num(getattr(item, key))
      cell.number_format = item.number_format()
    elif key in ("hi", "lo"):
      cell.number_format = item.number_format()
      if item.type == TYPE_DIM and item.nominal is not None:
        tol = col_of["upper" if key == "hi" else "lower"]
        nom = col_of["nominal"]
        cell.value = f'=IF(OR({nom}{row}="",{tol}{row}=""),"",{nom}{row}+{tol}{row})'
      else:
        cell.value = _num(getattr(item, key))
    elif key.startswith("measure:"):
      cell.number_format = item.number_format()
    else:
      cell.value = item.value(key)


def write(sheet: InspectionSheet, path: str | Path):
  cols = columns(sheet.measure_count)
  ncol = len(cols)
  last = get_column_letter(ncol)
  col_of = {key: get_column_letter(i) for i, (key, _t, _w) in enumerate(cols, 1)}
  wb = Workbook()
  ws = wb.active
  ws.title = "檢驗表"
  for i, (_k, _t, w) in enumerate(cols, 1):
    ws.column_dimensions[get_column_letter(i)].width = w

  company = sheet.header.get("company", "")
  ws.merge_cells(f"A1:{last}1")
  ws["A1"] = f"{company}　{sheet.title}" if company else sheet.title
  ws["A1"].font = Font(name=FONT, size=16, bold=True)
  ws["A1"].alignment = CENTER
  ws.row_dimensions[1].height = 30

  fields = [f for f in HEADER_FIELDS if f[0] != "company"] + [("file", "檔名")]
  half = math.ceil(len(fields) / 2)
  mid = max(ncol // 2, 4)
  blocks = [(1, 2, 3, mid), (mid + 1, mid + 2, mid + 3, ncol)]
  for i, (key, label) in enumerate(fields):
    row = 2 + i % half
    lab0, lab1, val0, val1 = blocks[i // half]
    ws.merge_cells(start_row=row, start_column=lab0, end_row=row, end_column=lab1)
    ws.merge_cells(start_row=row, start_column=val0, end_row=row, end_column=val1)
    lc, vc = ws.cell(row, lab0), ws.cell(row, val0)
    lc.value, vc.value = label, sheet.header_value(key)
    lc.font, vc.font = Font(name=FONT, size=10, bold=True), Font(name=FONT, size=10)
    lc.fill, lc.alignment, vc.alignment = LABEL_FILL, CENTER, LEFT
    for c in range(lab0, val1 + 1):
      ws.cell(row, c).border = BORDER
    ws.row_dimensions[row].height = ROW_PT
  row = 2 + half + 1

  fig = combined(sheet.figures)
  if fig is not None:
    width_px = sum(col_px(ws, c) for c in range(1, ncol + 1))
    h_px = min(fig.height * width_px / fig.width, FIGURE_MAX_PX)
    n_rows = max(math.ceil(h_px / (ROW_PT * 96 / 72)), 4)
    rng = f"A{row}:{last}{row + n_rows - 1}"
    for r in range(row, row + n_rows):
      ws.row_dimensions[r].height = ROW_PT
    ws.merge_cells(rng)
    place_image(ws, fig, rng)
    row += n_rows + 1

  head_row = row
  for c, (_k, title, _w) in enumerate(cols, 1):
    cell = ws.cell(head_row, c, title)
    cell.font = Font(name=FONT, size=10, bold=True)
    cell.fill, cell.alignment, cell.border = HEAD_FILL, CENTER, BORDER
  ws.row_dimensions[head_row].height = ROW_PT + 4
  for i, item in enumerate(sheet.items):
    r = head_row + 1 + i
    _write_item(ws, r, item, cols, col_of)
    ws.row_dimensions[r].height = ROW_PT
  row = head_row + len(sheet.items) + 2

  signs = ["檢驗員", "審核", "核准", "日期"]
  span = max(ncol // len(signs), 1)
  for i, label in enumerate(signs):
    c0 = 1 + i * span
    c1 = ncol if i == len(signs) - 1 else c0 + span - 1
    ws.merge_cells(start_row=row, start_column=c0, end_row=row + 1, end_column=c1)
    cell = ws.cell(row, c0, f"{label}：")
    cell.font = Font(name=FONT, size=10, bold=True)
    cell.alignment = Alignment(vertical="top")
    for rr in (row, row + 1):
      for c in range(c0, c1 + 1):
        ws.cell(rr, c).border = BORDER

  ws.freeze_panes = f"A{head_row + 1}"
  ws.print_title_rows = f"{head_row}:{head_row}"
  ws.page_setup.paperSize = ws.PAPERSIZE_A4
  ws.page_setup.orientation = "landscape" if sheet.measure_count > 3 else "portrait"
  ws.page_setup.fitToWidth = 1
  ws.page_setup.fitToHeight = 0
  ws.sheet_properties.pageSetUpPr.fitToPage = True
  ws.print_options.horizontalCentered = True
  ws.page_margins.left = ws.page_margins.right = 0.4
  wb.save(path)
