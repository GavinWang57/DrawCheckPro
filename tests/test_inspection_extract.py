import pymupdf as fitz

from app.inspection.extract import document_general_class, text_at_point, text_in_rect
from app.inspection.titleblock import extract, from_filename


def _drawing(path, rotate=0):
  doc = fitz.open()
  page = doc.new_page(width=600, height=420)
  page.insert_text((100, 100), "32", fontsize=10)
  page.insert_text((113, 94), "+0.2", fontsize=6)
  page.insert_text((113, 101), "0", fontsize=6)
  page.insert_text((200, 100), "Ø20 h6", fontsize=10)
  page.insert_text((300, 200), "50 ±0.1", fontsize=10, rotate=90)
  page.insert_text((40, 300), "GENERAL TOLERANCE ISO 2768-mK", fontsize=7)
  # 標題欄：標籤小字，值大字
  page.insert_text((380, 350), "PART NAME", fontsize=6)
  page.insert_text((430, 352), "DRIVE SHAFT", fontsize=10)
  page.insert_text((380, 370), "DWG NO.", fontsize=6)
  page.insert_text((430, 373), "D-1001", fontsize=12)
  page.insert_text((540, 370), "REV", fontsize=6)
  page.insert_text((560, 373), "B", fontsize=12)
  page.insert_text((380, 390), "MATERIAL", fontsize=6)
  page.insert_text((430, 392), "S45C", fontsize=10)
  if rotate:
    page.set_rotation(rotate)
  doc.save(path)
  return fitz.open(path)


def test_stacked_tolerance_box(tmp_path):
  doc = _drawing(tmp_path / "a.pdf")
  assert text_in_rect(doc[0], fitz.Rect(95, 85, 140, 105)) == "32 +0.2 0"


def test_click_picks_cluster(tmp_path):
  doc = _drawing(tmp_path / "a.pdf")
  text, rect = text_at_point(doc[0], fitz.Point(104, 97))
  assert text == "32 +0.2 0"
  assert rect.contains(fitz.Point(104, 97))
  assert text_at_point(doc[0], fitz.Point(205, 97))[0] == "Ø20 h6"
  assert text_at_point(doc[0], fitz.Point(500, 50)) is None


def test_rotated_text(tmp_path):
  doc = _drawing(tmp_path / "a.pdf")
  text, _rect = text_at_point(doc[0], fitz.Point(297, 185))
  assert text == "50 ±0.1"


def test_rotated_page_uses_unrotated_coordinates(tmp_path):
  doc = _drawing(tmp_path / "r.pdf", rotate=90)
  assert text_in_rect(doc[0], fitz.Rect(95, 85, 140, 105)) == "32 +0.2 0"


def test_general_class(tmp_path):
  assert document_general_class(_drawing(tmp_path / "a.pdf")) == "m"


def test_title_block(tmp_path):
  doc = _drawing(tmp_path / "a.pdf")
  info = extract(doc, tmp_path / "a.pdf")
  assert info["part_name"] == "DRIVE SHAFT"
  assert info["dwg_no"] == "D-1001"
  assert info["rev"] == "B"
  assert info["material"] == "S45C"


def test_title_from_filename():
  assert from_filename("DWG-2026-001_RevA_傳動軸.pdf") == {
    "dwg_no": "DWG-2026-001", "rev": "A", "part_name": "傳動軸"}
