"""在 openpyxl 工作表中複製一列並往下插入，同步平移合併儲存格、條件格式、資料驗證、
列印範圍、圖片與列高。openpyxl 內建的 insert_rows 不會處理這些。

限制：範本中「插入位置上方」的公式若參照到被往下推的儲存格（例：SUM(B17:B36)），參照不會自動更新。
"""
from __future__ import annotations

from copy import copy

from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange


def is_formula(value) -> bool:
  return isinstance(value, str) and value.startswith("=")


def _adjust(r: CellRange, src_row: int, count: int) -> CellRange:
  """src_row 之後插入 count 列時，範圍的新位置。包含 src_row 的範圍往下延伸。"""
  r = CellRange(r.coord)
  if r.min_row > src_row:
    r.shift(row_shift=count)
  elif r.max_row >= src_row:
    r.expand(down=count)
  return r


def _adjust_multi(multi, src_row: int, count: int) -> str:
  return " ".join(_adjust(CellRange(str(r)), src_row, count).coord for r in multi.ranges)


def insert_copied_rows(ws, src_row: int, count: int):
  """在 src_row 下方插入 count 列，每列複製 src_row 的格式、公式（相對參照會換算）與合併。"""
  if count <= 0:
    return
  at = src_row + 1
  max_col = max(ws.max_column, 1)
  merges = [CellRange(str(r)) for r in ws.merged_cells.ranges]
  for r in merges:
    ws.unmerge_cells(r.coord)

  if ws.max_row >= at:
    last = get_column_letter(max_col)
    ws.move_range(f"A{at}:{last}{ws.max_row}", rows=count, translate=True)
    heights = {r: d.height for r, d in ws.row_dimensions.items() if r >= at}
    for r in heights:
      ws.row_dimensions[r].height = None
    for r, h in heights.items():
      ws.row_dimensions[r + count].height = h

  src_height = ws.row_dimensions[src_row].height
  for i in range(1, count + 1):
    row = src_row + i
    ws.row_dimensions[row].height = src_height
    for col in range(1, max_col + 1):
      src = ws.cell(src_row, col)
      dst = ws.cell(row, col)
      v = src.value
      dst.value = Translator(v, src.coordinate).translate_formula(dst.coordinate) \
        if is_formula(v) else v
      if src.has_style:
        dst._style = copy(src._style)

  for r in merges:
    if r.min_row == r.max_row == src_row:
      ws.merge_cells(r.coord)
      for i in range(1, count + 1):
        ws.merge_cells(start_row=src_row + i, start_column=r.min_col,
                       end_row=src_row + i, end_column=r.max_col)
    else:
      ws.merge_cells(_adjust(r, src_row, count).coord)

  old_cf = ws.conditional_formatting
  new_cf = ConditionalFormattingList()
  for cf in old_cf:
    sqref = _adjust_multi(cf.sqref, src_row, count)
    for rule in cf.rules:
      new_cf.add(sqref, rule)
  ws.conditional_formatting = new_cf

  for dv in ws.data_validations.dataValidation:
    dv.sqref = MultiCellRange(_adjust_multi(dv.sqref, src_row, count))

  _adjust_print_area(ws, src_row, count)
  for img in getattr(ws, "_images", []):
    _shift_anchor(img.anchor, src_row, count)


def _adjust_print_area(ws, src_row: int, count: int):
  area = ws.print_area
  if not area:
    return
  parts = []
  for piece in (area if isinstance(area, (list, tuple)) else str(area).split(",")):
    ref = str(piece).split("!")[-1].replace("$", "")
    if ":" not in ref:
      ref = f"{ref}:{ref}"
    parts.append(_adjust(CellRange(ref), src_row, count).coord)
  ws.print_area = parts if len(parts) > 1 else parts[0]


def _shift_anchor(anchor, src_row: int, count: int):
  # 錨點的列為 0 起算；src_row（1 起算）之後的列 → 索引 >= src_row
  for marker in (getattr(anchor, "_from", None), getattr(anchor, "to", None)):
    if marker is not None and marker.row >= src_row:
      marker.row += count


def clear_value(ws, coord: str):
  """清除儲存格的值（保留格式）；合併範圍中的非左上角儲存格略過。"""
  cell = ws[coord]
  if type(cell).__name__ != "MergedCell":
    cell.value = None

