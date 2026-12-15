"""檢驗表圖示：圖面上有球標的範圍（自動框住所有球標，或使用者自訂範圍）。

範圍以「顯示座標」（已套用頁面旋轉，與畫面一致）保存。
"""
from __future__ import annotations

import numpy as np
import pymupdf as fitz

from app.document import DrawingDocument
from app.inspection.sheet import Figure
from app.marks import pdf_export
from app.marks.model import Mark

FIGURE_AUTO = "auto"
FIGURE_CUSTOM = "custom"
FIGURE_NONE = "none"
FIGURE_DPI = 200
MAX_FIGURE_PX = 3600
AUTO_PAD_RATIO = 0.06
AUTO_PAD_MIN = 24.0


def auto_rect(drawing: DrawingDocument, balloons: list[Mark], pno: int) -> fitz.Rect | None:
  """框住該頁所有球標、引線端點與尺寸文字，外加邊距（顯示座標）。"""
  mat = drawing.rotation_matrix(pno)
  r = None
  for m in balloons:
    if m.page != pno:
      continue
    parts = [fitz.Rect(m.rect)]
    if m.insp.get("src"):
      parts.append(fitz.Rect(m.insp["src"]))
    a = m.insp.get("anchor")
    if a and len(a) == 2:
      parts.append(fitz.Rect(a[0], a[1], a[0], a[1]))
    for p in parts:
      d = (p * mat).normalize()
      r = d if r is None else r | d
  if r is None:
    return None
  page = fitz.Rect(drawing.base[pno].rect)
  pad = max(max(r.width, r.height) * AUTO_PAD_RATIO, AUTO_PAD_MIN)
  r = fitz.Rect(r.x0 - pad, r.y0 - pad, r.x1 + pad, r.y1 + pad) & page
  return r if not r.is_empty else page


def figure_rects(drawing: DrawingDocument, balloons: list[Mark], mode: str,
                 custom: dict | None = None) -> dict[int, fitz.Rect]:
  if mode == FIGURE_NONE:
    return {}
  out = {}
  for pno in sorted({m.page for m in balloons}):
    saved = (custom or {}).get(str(pno)) if mode == FIGURE_CUSTOM else None
    rect = fitz.Rect(saved) if saved else auto_rect(drawing, balloons, pno)
    if rect is not None and not rect.is_empty:
      out[pno] = rect
  return out


def render_figures(drawing: DrawingDocument, balloons: list[Mark], rects: dict[int, fitz.Rect],
                   dpi: int = FIGURE_DPI) -> list[Figure]:
  """只畫球標（不含其他核對標記），依範圍渲染成 PNG。"""
  if not rects:
    return []
  doc = drawing.fresh_copy(False)
  try:
    out = []
    for pno, rect in sorted(rects.items()):
      page = doc[pno]
      pdf_export.draw_marks(page, [m for m in balloons if m.page == pno])
      scale = min(dpi / 72, MAX_FIGURE_PX / max(rect.width, rect.height, 1))
      pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=rect, alpha=False)
      out.append(Figure(pno, pix.tobytes("png"), pix.width, pix.height))
    return out
  finally:
    doc.close()


def combined(figures: list[Figure], gap: int = 24) -> Figure | None:
  """多頁的圖示上下合併成一張（範本只有一個圖示區時使用）。"""
  if not figures:
    return None
  if len(figures) == 1:
    return figures[0]
  imgs = []
  for f in figures:
    pix = fitz.Pixmap(f.png)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * pix.n]
    imgs.append(a.reshape(pix.height, pix.width, pix.n)[:, :, :3].copy())
  img = pdf_export.stitch_vertical(imgs, gap)
  img = np.ascontiguousarray(img)
  pix = fitz.Pixmap(fitz.csRGB, img.shape[1], img.shape[0], img.tobytes(), False)
  return Figure(figures[0].page, pix.tobytes("png"), pix.width, pix.height)
