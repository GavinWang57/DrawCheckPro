"""使用者自訂的 Excel 檢驗表範本。

兩種方式：
- 佔位符：範本儲存格寫 {{圖號}}、{{尺寸}}、{{量測1}}…，明細列依項目數自動往下複製；{{圖示}} 所在的
  （合併）儲存格放圖片。
- 對應設定：範本不改，另存 JSON 指定表頭儲存格、明細起始／結束列與各欄、圖示範圍。

範本本身不會被修改，結果存成新檔。範本中有公式的明細欄（例：上限＝尺寸＋上公差）不會被覆寫。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.cell_range import CellRange

from app.inspection.figure import combined
from app.inspection.sheet import (ITEM_LABELS, InspectionSheet, SheetItem, fill_tokens,
                                  header_field, item_field)
from app.inspection.xlsx_image import place_image
from app.inspection.xlsx_rows import clear_value, insert_copied_rows, is_formula

TOKEN_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
FIGURE_TOKENS = ("圖示", "圖面", "FIGURE")
MAPPING_SUFFIX = ".dcp-map.json"
MAPPING_VERSION = 1
NUMERIC_FIELDS = ("nominal", "upper", "lower", "hi", "lo")


class TemplateError(Exception):
  pass


# ---- 共用 ----
def _cell_value(item: SheetItem, key: str):
  v = item.value(key)
  if key in NUMERIC_FIELDS:
    return float(v) if v is not None else None
  return v


def _apply_number_format(cell, item: SheetItem, key: str):
  if key in NUMERIC_FIELDS or key.startswith("measure:"):
    if cell.number_format in ("General", "@"):
      cell.number_format = item.number_format()


def _merged_range_of(ws, coord: str) -> str:
  for r in ws.merged_cells.ranges:
    if coord in r:
      return r.coord
  return coord


def _load(path: str | Path):
  try:
    return load_workbook(path)
  except Exception as ex:
    raise TemplateError(f"無法開啟範本：{path}\n{ex}") from ex


# ---- 佔位符模式 ----
@dataclass
class PlaceholderInfo:
  sheet: str
  item_row: int | None
  measure_count: int
  has_figure: bool


def scan_placeholders(path: str | Path) -> PlaceholderInfo | None:
  wb = _load(path)
  for ws in wb.worksheets:
    found = False
    item_row = None
    measures = set()
    has_fig = False
    for row in ws.iter_rows():
      for cell in row:
        if not isinstance(cell.value, str):
          continue
        for name in TOKEN_RE.findall(cell.value):
          found = True
          key = item_field(name)
          if key:
            item_row = item_row or cell.row
            if key.startswith("measure:"):
              measures.add(key)
          elif name.strip().upper() in FIGURE_TOKENS:
            has_fig = True
    if found:
      return PlaceholderInfo(ws.title, item_row, len(measures), has_fig)
  return None


def _replace_tokens(text: str, lookup) -> tuple[object, bool]:
  """回傳 (新值, 是否整格只有一個佔位符)。整格只有一個佔位符時保留型別（數字仍是數字）。"""
  m = TOKEN_RE.fullmatch(text.strip())
  if m:
    return lookup(m.group(1)), True
  def rep(mm):
    v = lookup(mm.group(1))
    return "" if v is None else (f"{v:g}" if isinstance(v, float) else str(v))
  return TOKEN_RE.sub(rep, text), False


def fill_placeholders(template: str | Path, sheet: InspectionSheet, out: str | Path):
  wb = _load(template)
  info = None
  for ws in wb.worksheets:
    if any(isinstance(c.value, str) and TOKEN_RE.search(c.value)
           for row in ws.iter_rows() for c in row):
      info = ws
      break
  if info is None:
    raise TemplateError("範本中沒有 {{…}} 佔位符")
  ws = info
  item_row = None
  for row in ws.iter_rows():
    for cell in row:
      if isinstance(cell.value, str) and any(item_field(n) for n in TOKEN_RE.findall(cell.value)):
        item_row = cell.row
        break
    if item_row:
      break

  n = len(sheet.items)
  if item_row and n > 1:
    insert_copied_rows(ws, item_row, n - 1)

  figure_cell = None
  for row in ws.iter_rows():
    for cell in row:
      if not isinstance(cell.value, str) or not TOKEN_RE.search(cell.value):
        continue
      names = TOKEN_RE.findall(cell.value)
      if any(x.strip().upper() in FIGURE_TOKENS for x in names):
        figure_cell = cell.coordinate
        cell.value = None
        continue
      if item_row and item_row <= cell.row < item_row + max(n, 1):
        idx = cell.row - item_row
        if n == 0:
          cell.value = None
          continue
        item = sheet.items[idx]

        def lookup(name, item=item):
          key = item_field(name)
          return _cell_value(item, key) if key else None
        cell.value, single = _replace_tokens(cell.value, lookup)
        key = item_field(names[0]) if single else None
        if key:
          _apply_number_format(cell, item, key)
      else:
        def hlookup(name):
          key = header_field(name)
          return sheet.header_value(key) if key else None
        cell.value, _ = _replace_tokens(cell.value, hlookup)

  fig = combined(sheet.figures)
  if figure_cell and fig is not None:
    place_image(ws, fig, _merged_range_of(ws, figure_cell))
  wb.save(out)


# ---- 對應設定模式 ----
def mapping_path(template: str | Path) -> Path:
  p = Path(template)
  return p.with_name(p.name + MAPPING_SUFFIX)


def load_mapping(template: str | Path) -> dict | None:
  p = mapping_path(template)
  if not p.exists():
    return None
  try:
    return json.loads(p.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return None


def save_mapping(template: str | Path, mapping: dict) -> Path:
  p = mapping_path(template)
  p.write_text(json.dumps({**mapping, "version": MAPPING_VERSION}, ensure_ascii=False, indent=2),
               encoding="utf-8")
  return p


def validate_mapping(mapping: dict) -> list[str]:
  errs = []
  items = mapping.get("items") or {}
  first, last = items.get("first_row"), items.get("last_row")
  if not isinstance(first, int) or first < 1:
    errs.append("明細起始列必須是正整數")
  if last is not None and (not isinstance(last, int) or (isinstance(first, int) and last < first)):
    errs.append("明細結束列必須大於等於起始列")
  for key, col in (items.get("columns") or {}).items():
    if col and not re.fullmatch(r"[A-Za-z]{1,3}", col):
      errs.append(f"「{ITEM_LABELS.get(key, key)}」的欄位「{col}」不是有效的欄名（例：B）")
  for col in items.get("measure_columns") or []:
    if not re.fullmatch(r"[A-Za-z]{1,3}", col):
      errs.append(f"量測欄「{col}」不是有效的欄名")
  for coord in (mapping.get("header") or {}):
    if not re.fullmatch(r"[A-Za-z]{1,3}\d+", coord):
      errs.append(f"表頭儲存格「{coord}」不是有效的位置（例：B2）")
  fig = mapping.get("figure")
  if fig:
    try:
      CellRange(fig)
    except ValueError:
      errs.append(f"圖示範圍「{fig}」不正確（例：A4:S14）")
  return errs


def fill_mapping(template: str | Path, mapping: dict, sheet: InspectionSheet, out: str | Path):
  errs = validate_mapping(mapping)
  if errs:
    raise TemplateError("\n".join(errs))
  wb = _load(template)
  name = mapping.get("sheet")
  ws = wb[name] if name in wb.sheetnames else wb.worksheets[0]

  for coord, fmt in (mapping.get("header") or {}).items():
    def lookup(n):
      key = header_field(n)
      return sheet.header_value(key) if key else None
    text = fill_tokens(fmt, lookup)
    cell = ws[coord.upper()]
    if type(cell).__name__ != "MergedCell":
      cell.value = text

  items = mapping["items"]
  first = items["first_row"]
  last = items.get("last_row") or first
  columns = {k: v.upper() for k, v in (items.get("columns") or {}).items() if v}
  measures = [c.upper() for c in items.get("measure_columns") or []]
  n = len(sheet.items)
  available = last - first + 1
  if n > available:
    insert_copied_rows(ws, last, n - available)
    last += n - available

  for i in range(last - first + 1):
    row = first + i
    item = sheet.items[i] if i < n else None
    for key, col in list(columns.items()) + [(f"measure:{k}", c) for k, c in
                                             enumerate(measures, 1)]:
      cell = ws[f"{col}{row}"]
      if type(cell).__name__ == "MergedCell" or is_formula(cell.value):
        continue
      if item is None or key.startswith("measure:"):
        cell.value = None
        if item is not None:
          _apply_number_format(cell, item, key)
        continue
      cell.value = _cell_value(item, key)
      _apply_number_format(cell, item, key)

  fig = combined(sheet.figures)
  if mapping.get("figure"):
    rng = CellRange(mapping["figure"])
    clear_value(ws, f"{get_column_letter(rng.min_col)}{rng.min_row}")
    if fig is not None:
      place_image(ws, fig, rng.coord)
  wb.save(out)


# ---- 自動猜測對應 ----
_ITEM_HEAD = {
  "seq": ("項次", "項目", "球號", "編號", "NO", "NO."), "nominal": ("尺寸", "基本尺寸", "公稱尺寸"),
  "upper": ("上公差",), "lower": ("下公差",), "hi": ("上限", "上限值"), "lo": ("下限", "下限值"),
  "spec": ("規格", "圖面規格"), "type": ("類型",), "tool": ("量具", "檢具", "量測工具"),
  "note": ("備註",), "page": ("頁", "頁碼"), "qty": ("數量",), "source": ("公差來源",),
}
_MEASURE_HEAD = re.compile(r"^(量測值?|實測值?|測量值|X)\d*$")
_HEADER_HEAD = {
  "圖號": ("圖號", "品號", "料號", "工程名稱"), "品名": ("品名", "圖名", "零件名稱"),
  "版本": ("版本", "版次"), "材質": ("材質", "材料"), "客戶": ("客戶",), "工單": ("工單", "批號"),
  "檢驗日期": ("檢驗日期",), "檢驗員": ("檢驗員", "檢驗人員"),
}
_END_WORDS = ("簽名", "簽核", "核准", "註：", "註:", "備註：")


def _norm(s) -> str:
  return re.sub(r"\s+", "", str(s or ""))


def guess_mapping(template: str | Path) -> dict:
  """依範本的欄位標題猜測對應（例：項次、尺寸、上公差、下公差、上限、下限、量測值）。"""
  wb = _load(template)
  ws = wb.worksheets[0]
  merged = {r.min_row * 100000 + r.min_col: r for r in ws.merged_cells.ranges}

  def span_end_row(cell) -> int:
    r = merged.get(cell.row * 100000 + cell.column)
    return r.max_row if r else cell.row

  columns: dict[str, str] = {}
  measures: list[str] = []
  head_end = 0
  for row in ws.iter_rows():
    for cell in row:
      t = _norm(cell.value)
      if not t:
        continue
      for key, words in _ITEM_HEAD.items():
        if t in words and key not in columns:
          columns[key] = cell.column_letter
          head_end = max(head_end, span_end_row(cell))
      if _MEASURE_HEAD.match(t):
        measures.append(cell.column_letter)
        head_end = max(head_end, span_end_row(cell))
  if not columns:
    raise TemplateError("範本中找不到「項次」「尺寸」「上公差」等欄位標題，請手動設定對應。")
  first = head_end + 1
  last = ws.max_row
  for r in range(first, ws.max_row + 1):
    text = "".join(_norm(c.value) for c in ws[r] if isinstance(c.value, str))
    if any(w in text for w in _END_WORDS):
      last = r - 1
      break
  # 有公式的上下限欄保留原公式，不必對應
  for key in ("hi", "lo"):
    col = columns.get(key)
    if col and is_formula(ws[f"{col}{first}"].value):
      columns.pop(key)

  header = {}
  for row in ws.iter_rows(max_row=max(first - 1, 1)):
    for cell in row:
      if not isinstance(cell.value, str) or type(cell).__name__ == "MergedCell":
        continue
      text = cell.value.strip()
      label = re.split(r"[:：]", text, maxsplit=1)[0]
      if not re.search(r"[:：]", text):
        continue
      for token, words in _HEADER_HEAD.items():
        if _norm(label) in words:
          header[cell.coordinate] = f"{label}：{{{token}}}"
          break

  return {
    "sheet": ws.title,
    "header": header,
    "items": {"first_row": first, "last_row": last, "columns": columns,
              "measure_columns": measures[:1] if len(set(measures)) == 1 else measures},
    "figure": _guess_figure(ws, first),
  }


def _guess_figure(ws, first_item_row: int) -> str | None:
  """「圖示」標題正下方、明細之前的合併儲存格。"""
  ranges = list(ws.merged_cells.ranges)
  for row in ws.iter_rows(max_row=max(first_item_row - 1, 1)):
    for cell in row:
      t = _norm(cell.value)
      if not ("圖示" in t or "圖面" in t):
        continue
      own = next((r for r in ranges if cell.coordinate in r), None)
      label_end = own.max_row if own else cell.row
      for r in sorted(ranges, key=lambda r: r.min_col):
        if r.min_row == label_end + 1 and r.min_col <= cell.column <= r.max_col \
            and r.max_row < first_item_row:
          return r.coord
  return None


def measure_count_of(mapping: dict) -> int:
  return len((mapping.get("items") or {}).get("measure_columns") or [])

