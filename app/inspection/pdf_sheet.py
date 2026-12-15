"""內建格式的檢驗表 PDF（PyMuPDF 繪製）：表頭、圖示、明細（自動分頁並重複標題列）、簽核欄。"""
from __future__ import annotations

import os
from pathlib import Path

import pymupdf as fitz

from app.inspection.figure import combined
from app.inspection.sheet import HEADER_FIELDS, InspectionSheet, SheetItem
from app.inspection.tolerance import fmt_tol
from app.marks.pdf_export import _runs_length, text_runs

MARGIN = 28
ROW_H = 17
HEAD_H = 20
FONT_PT = 8
MIN_FONT_PT = 5
LINE = (0.45, 0.45, 0.45)
HEAD_FILL = (0.86, 0.9, 0.95)
LABEL_FILL = (0.95, 0.95, 0.95)
FIGURE_MAX_H = {False: 300, True: 190}  # 直向 / 橫向
SIGNS = ("檢驗員", "審核", "核准", "日期")

# (欄位, 標題, 相對寬度)；寬度依頁寬等比例分配
BASE_COLUMNS = [("seq", "項次", 26), ("page", "頁", 20), ("type", "類型", 38), ("spec", "規格", 120),
                ("nominal", "尺寸", 42), ("upper", "上公差", 38), ("lower", "下公差", 38),
                ("hi", "上限", 44), ("lo", "下限", 44)]
TAIL_COLUMNS = [("tool", "量具", 46), ("note", "備註", 70)]


def _columns(measure_count: int):
  return BASE_COLUMNS + [(f"measure:{i}", f"量測 {i}", 40) for i in range(1, measure_count + 1)] \
    + TAIL_COLUMNS


def _text(page: fitz.Page, rect: fitz.Rect, text: str, size: float = FONT_PT, align: str = "c",
          bold: bool = False):
  """單行文字，太長時縮小字級（最小 MIN_FONT_PT），仍放不下就截斷。"""
  text = str(text or "").replace("\n", " ")
  if not text:
    return
  room = rect.width - 4
  runs = text_runs(text, bold)
  width = _runs_length(runs, size)
  if width > room:
    size = max(size * room / width, MIN_FONT_PT)
    while text and _runs_length(text_runs(text, bold), size) > room:
      text = text[:-2] + "…"
    runs = text_runs(text, bold)
    width = _runs_length(runs, size)
  x = rect.x0 + 2 if align == "l" else rect.x0 + (rect.width - width) / 2
  y = rect.y0 + rect.height / 2 + size * 0.35
  for run, (fontname, fontfile, font) in runs:
    page.insert_text((x, y), run, fontsize=size, fontname=fontname, fontfile=fontfile)
    x += font.text_length(run, size)


def _cell(page, rect, text="", fill=None, size=FONT_PT, align="c", bold=False):
  page.draw_rect(rect, color=LINE, fill=fill, width=0.5)
  _text(page, rect, text, size, align, bold)


def _value_text(item: SheetItem, key: str) -> str:
  if key.startswith("measure:"):
    return ""
  v = item.value(key)
  if key in ("upper", "lower"):
    return fmt_tol(v)
  if key in ("nominal", "hi", "lo"):
    return "" if v is None else f"{v:.{item.decimals}f}"
  return "" if v is None else str(v)


class _Writer:
  def __init__(self, sheet: InspectionSheet):
    self.sheet = sheet
    self.landscape = sheet.measure_count > 3
    w, h = fitz.paper_size("a4")
    self.pw, self.ph = (h, w) if self.landscape else (w, h)
    self.doc = fitz.open()
    cols = _columns(sheet.measure_count)
    total = sum(c[2] for c in cols)
    usable = self.pw - 2 * MARGIN
    self.cols = [(k, t, w * usable / total) for k, t, w in cols]
    self.page = None
    self.y = 0.0

  def new_page(self):
    self.page = self.doc.new_page(width=self.pw, height=self.ph)
    self.y = MARGIN

  def title(self):
    company = self.sheet.header.get("company", "")
    title = f"{company}　{self.sheet.title}" if company else self.sheet.title
    _text(self.page, fitz.Rect(MARGIN, self.y, self.pw - MARGIN, self.y + 26), title, 15, bold=True)
    self.y += 32

  def header(self):
    fields = [f for f in HEADER_FIELDS if f[0] != "company"] + [("file", "檔名")]
    half = (len(fields) + 1) // 2
    col_w = (self.pw - 2 * MARGIN) / 2
    lab_w = 62
    for i, (key, label) in enumerate(fields):
      x0 = MARGIN + (i // half) * col_w
      y0 = self.y + (i % half) * ROW_H
      _cell(self.page, fitz.Rect(x0, y0, x0 + lab_w, y0 + ROW_H), label, LABEL_FILL, bold=True)
      _cell(self.page, fitz.Rect(x0 + lab_w, y0, x0 + col_w, y0 + ROW_H),
            self.sheet.header_value(key), align="l")
    self.y += half * ROW_H + 10

  def figure(self):
    fig = combined(self.sheet.figures)
    if fig is None:
      return
    max_w = self.pw - 2 * MARGIN
    scale = min(max_w / fig.width, FIGURE_MAX_H[self.landscape] / fig.height)
    w, h = fig.width * scale, fig.height * scale
    box = fitz.Rect(MARGIN, self.y, self.pw - MARGIN, self.y + h + 8)
    self.page.draw_rect(box, color=LINE, width=0.5)
    x0 = MARGIN + (max_w - w) / 2
    self.page.insert_image(fitz.Rect(x0, self.y + 4, x0 + w, self.y + 4 + h), stream=fig.png)
    self.y += h + 18

  def table_head(self):
    x = MARGIN
    for _k, title, w in self.cols:
      _cell(self.page, fitz.Rect(x, self.y, x + w, self.y + HEAD_H), title, HEAD_FILL, bold=True)
      x += w
    self.y += HEAD_H

  def item_row(self, item: SheetItem):
    x = MARGIN
    for key, _t, w in self.cols:
      align = "l" if key in ("spec", "note", "tool") else "c"
      _cell(self.page, fitz.Rect(x, self.y, x + w, self.y + ROW_H), _value_text(item, key),
            align=align)
      x += w
    self.y += ROW_H

  def signatures(self):
    w = (self.pw - 2 * MARGIN) / len(SIGNS)
    for i, label in enumerate(SIGNS):
      r = fitz.Rect(MARGIN + i * w, self.y, MARGIN + (i + 1) * w, self.y + 34)
      self.page.draw_rect(r, color=LINE, width=0.5)
      _text(self.page, fitz.Rect(r.x0 + 2, r.y0, r.x1, r.y0 + 14), f"{label}：", FONT_PT, "l",
            bold=True)
    self.y += 34

  def footer(self):
    n = self.doc.page_count
    for i, page in enumerate(self.doc):
      _text(page, fitz.Rect(MARGIN, self.ph - MARGIN + 6, self.pw - MARGIN, self.ph - MARGIN + 18),
            f"{self.sheet.header.get('dwg_no', '')}　{self.sheet.title}　第 {i + 1} / {n} 頁",
            7, "c")

  def build(self) -> fitz.Document:
    self.new_page()
    self.title()
    self.header()
    self.figure()
    bottom = self.ph - MARGIN - 10
    if self.y + HEAD_H + ROW_H > bottom:
      self.new_page()
    self.table_head()
    for item in self.sheet.items:
      if self.y + ROW_H > bottom:
        self.new_page()
        self.table_head()
      self.item_row(item)
    self.y += 12
    if self.y + 34 > bottom:
      self.new_page()
    self.signatures()
    self.footer()
    return self.doc


def write(sheet: InspectionSheet, path: str | Path):
  doc = _Writer(sheet).build()
  try:
    doc.subset_fonts()
  except Exception:
    pass  # 子集化失敗只影響檔案大小
  tmp = f"{path}.tmp"
  doc.save(tmp, garbage=3, deflate=True)
  doc.close()
  os.replace(tmp, path)

