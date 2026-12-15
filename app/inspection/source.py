"""球標位置的尺寸文字：先取 PDF 文字，取不到再用 OCR，都沒有就交給使用者輸入。

座標皆為未旋轉的頁面座標。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pymupdf as fitz

from app.inspection import extract, ocr

SOURCE_PDF = "pdf"
SOURCE_OCR = "ocr"
SOURCE_NONE = ""
SOURCE_MANUAL = "manual"
SOURCE_LABELS = {SOURCE_PDF: "PDF 文字", SOURCE_OCR: "OCR", SOURCE_MANUAL: "手動輸入",
                 SOURCE_NONE: "—"}
OCR_WARNING = "OCR 辨識結果，請確認（Ø、± 與中文字容易辨識錯誤）"
NO_TEXT_WARNING = "沒有擷取到文字，請手動輸入規格"
NO_OCR_WARNING = "找不到 OCR 引擎（Tesseract），請手動輸入規格"
KEEP_ON_REPARSE = ("seq", "anchor", "src", "tool", "note")  # 重新解析規格時保留的欄位


@dataclass
class SourceText:
  text: str
  rect: fitz.Rect                 # 文字範圍；單擊又找不到字時是點
  source: str                     # SOURCE_*
  warnings: list[str] = field(default_factory=list)


def _ocr(page: fitz.Page, rect: fitz.Rect | None, point: fitz.Point | None) -> SourceText | None:
  if not ocr.available():
    return None
  res = ocr.ocr_rect(page, rect) if rect is not None else ocr.ocr_at_point(page, point)
  if res is None:
    return None
  return SourceText(res.text, rect if rect is not None else res.rect, SOURCE_OCR,
                    [OCR_WARNING, *res.notes])


def find_text(page: fitz.Page, rect=None, point=None, click_tolerance: float = 2.0) -> SourceText:
  """rect：框選範圍；point：單擊位置（兩者擇一）。"""
  if rect is not None:
    r = fitz.Rect(rect).normalize()
    text = extract.text_in_rect(page, r)
    if text:
      return SourceText(text, r, SOURCE_PDF)
    found = _ocr(page, r, None)
    if found:
      return found
    empty = SourceText("", r, SOURCE_NONE)
  else:
    p = fitz.Point(point)
    hit = extract.text_at_point(page, p, tolerance=click_tolerance)
    if hit:
      return SourceText(hit[0], hit[1], SOURCE_PDF)
    found = _ocr(page, None, p)
    if found:
      return found
    empty = SourceText("", fitz.Rect(p, p), SOURCE_NONE)
  empty.warnings.append(NO_TEXT_WARNING if ocr.available() else NO_OCR_WARNING)
  return empty
