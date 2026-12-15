"""把圖示 PNG 依比例縮放、置中放進工作表的某個儲存格範圍。"""
from __future__ import annotations

from io import BytesIO

from openpyxl.drawing.image import Image
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.worksheet.cell_range import CellRange

from app.inspection.sheet import Figure

DEFAULT_COL_WIDTH = 8.43
DEFAULT_ROW_PT = 15.0
PAD_PX = 4


def _col_dim(ws, col: int):
  # openpyxl 讀檔時會把相同寬度的連續欄合併成一筆（min..max），不能只用欄名查
  dim = ws.column_dimensions.get(get_column_letter(col))
  if dim is not None:
    return dim
  for d in ws.column_dimensions.values():
    if d.min and d.max and d.min <= col <= d.max:
      return d
  return None


def col_px(ws, col: int) -> float:
  dim = _col_dim(ws, col)
  if dim is not None and dim.hidden:
    return 0
  if dim is not None and dim.width:
    w = dim.width
  else:
    w = ws.sheet_format.defaultColWidth or (ws.sheet_format.baseColWidth or 8) + 0.71
  return w * 7 + 5


def row_px(ws, row: int) -> float:
  dim = ws.row_dimensions.get(row)
  h = dim.height if dim is not None and dim.height else (ws.sheet_format.defaultRowHeight
                                                         or DEFAULT_ROW_PT)
  return h * 96 / 72


def _locate(sizes: list[float], offset: float) -> tuple[int, float]:
  for i, s in enumerate(sizes):
    if offset < s or i == len(sizes) - 1:
      return i, max(offset, 0)
    offset -= s
  return 0, 0


def place_image(ws, fig: Figure, cell_range: str):
  r = CellRange(cell_range)
  cols = [col_px(ws, c) for c in range(r.min_col, r.max_col + 1)]
  rows = [row_px(ws, x) for x in range(r.min_row, r.max_row + 1)]
  W, H = sum(cols), sum(rows)
  scale = min((W - 2 * PAD_PX) / fig.width, (H - 2 * PAD_PX) / fig.height)
  w, h = max(fig.width * scale, 1), max(fig.height * scale, 1)
  ci, cx = _locate(cols, (W - w) / 2)
  ri, ry = _locate(rows, (H - h) / 2)
  img = Image(BytesIO(fig.png))
  img.width, img.height = w, h
  marker = AnchorMarker(col=r.min_col - 1 + ci, colOff=pixels_to_EMU(cx),
                        row=r.min_row - 1 + ri, rowOff=pixels_to_EMU(ry))
  img.anchor = OneCellAnchor(_from=marker, ext=XDRPositiveSize2D(pixels_to_EMU(w), pixels_to_EMU(h)))
  ws.add_image(img)
