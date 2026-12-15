import pymupdf as fitz
import pytest

from app.inspection import ocr, source
from app.inspection.tolerance import dec, parse

needs_tesseract = pytest.mark.skipif(not ocr.available(), reason="沒有安裝 Tesseract")


def _image_only(path, draw, rotate=0):
  """模擬 CAD 用線條畫字：先正常排字，再整頁轉成影像，PDF 裡就沒有可擷取的文字。"""
  src = fitz.open()
  page = src.new_page(width=300, height=200)
  draw(page)
  pix = page.get_pixmap(dpi=600, colorspace=fitz.csGRAY)
  doc = fitz.open()
  out = doc.new_page(width=300, height=200)
  out.insert_image(out.rect, pixmap=pix)
  if rotate:
    out.set_rotation(rotate)
  doc.save(path)
  return fitz.open(path)[0]


def _dimension(page):
  page.insert_text((60, 100), "30 ±0.1", fontsize=10)
  page.draw_line((40, 104), (160, 104), width=0.5)   # 尺寸線
  page.draw_line((40, 80), (40, 120), width=0.5)     # 延伸線


def test_fix_plus_minus():
  assert ocr.fix_plus_minus("30 +0.1") == ("30 ±0.1", True)
  assert ocr.fix_plus_minus("Ø30 +0.02") == ("Ø30 ±0.02", True)
  assert ocr.fix_plus_minus("32 +0.2 0") == ("32 +0.2 0", False)
  assert ocr.fix_plus_minus("Ø25 k6 +0.015 +0.002")[1] is False


def test_pdf_text_has_priority(tmp_path):
  doc = fitz.open()
  page = doc.new_page(width=300, height=200)
  _dimension(page)
  found = source.find_text(page, point=(70, 97))
  assert (found.text, found.source, found.warnings) == ("30 ±0.1", source.SOURCE_PDF, [])


def test_no_engine_asks_for_input(tmp_path, monkeypatch):
  page = _image_only(tmp_path / "a.pdf", _dimension)
  monkeypatch.setattr(ocr, "available", lambda: False)
  found = source.find_text(page, point=(70, 97))
  assert found.source == source.SOURCE_NONE and found.warnings == [source.NO_OCR_WARNING]


@needs_tesseract
def test_ocr_click_on_line_drawn_dimension(tmp_path):
  page = _image_only(tmp_path / "a.pdf", _dimension)
  found = source.find_text(page, point=(70, 97))
  assert found.source == source.SOURCE_OCR and source.OCR_WARNING in found.warnings
  spec = parse(found.text)
  assert (dec(spec.nominal), dec(spec.upper), dec(spec.lower)) == (30, dec("0.1"), dec("-0.1"))
  assert found.rect.contains(fitz.Point(70, 97))
  assert found.rect.width < 80  # 只取這個尺寸，不含整條尺寸線


@needs_tesseract
def test_ocr_box_with_stacked_tolerance(tmp_path):
  def draw(page):
    page.insert_text((60, 100), "32", fontsize=12)
    page.insert_text((75, 92), "+0.2", fontsize=7)
    page.insert_text((75, 101), "0", fontsize=7)
  page = _image_only(tmp_path / "a.pdf", draw)
  found = source.find_text(page, rect=(55, 80, 110, 106))
  assert found.text == "32 +0.2 0"


@needs_tesseract
def test_ocr_vertical_text(tmp_path):
  def draw(page):
    page.insert_text((150, 150), "120 ±0.2", fontsize=10, rotate=90)
  page = _image_only(tmp_path / "a.pdf", draw)
  found = source.find_text(page, point=(146, 130))
  assert found.text == "120 ±0.2"


@needs_tesseract
def test_blank_area_finds_nothing(tmp_path):
  page = _image_only(tmp_path / "a.pdf", _dimension)
  found = source.find_text(page, point=(250, 30))
  assert found.source == source.SOURCE_NONE and found.warnings == [source.NO_TEXT_WARNING]
