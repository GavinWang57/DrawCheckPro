import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.document import file_sha256  # noqa: E402
from app.marks.model import KIND_RECT, STATUS_OK  # noqa: E402
from app.marks.store import load_marks, sidecar_path  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
  return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
  from PySide6.QtCore import QSettings
  QSettings.setDefaultFormat(QSettings.Format.IniFormat)
  QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "cfg"))
  from app.main_window import MainWindow
  w = MainWindow()
  w.resize(1200, 800)
  w.show()
  yield w
  w.ctl.set_dirty(False)
  w.close()


def _pump(qapp, n=20):
  for _ in range(n):
    qapp.processEvents()


def test_open_mark_save_reopen(window, qapp, drawing_pdf, tmp_path):
  sha = file_sha256(drawing_pdf)
  window.open_pdf(str(drawing_pdf))
  _pump(qapp)
  view = window.view
  assert view.page_item is not None

  view._create_mark(KIND_RECT, "pending", QRectF(20, 30, 80, 15))
  ids = view.selected_ids()
  assert len(ids) == 1
  window.set_selected_status(STATUS_OK)
  assert window.marks_panel.table.rowCount() == 1

  view.zoom_by(4)
  _pump(qapp, 50)
  assert view.cache.used > 0

  window.enhance_panel.toggle_dark()
  _pump(qapp, 20)
  view.grab().save(str(tmp_path / "shot.png"))

  assert window.save_marks()
  res = load_marks(drawing_pdf, sha)
  assert len(res.marks) == 1 and res.marks[0].status == STATUS_OK
  assert file_sha256(drawing_pdf) == sha
  assert sidecar_path(drawing_pdf).exists()

  window.open_pdf(str(drawing_pdf))
  _pump(qapp)
  assert len(view.items_by_id) == 1
  item = next(iter(view.items_by_id.values()))
  r = item.display_rect()
  assert abs(r.left() - 20) < 0.01 and abs(r.width() - 80) < 0.01


def test_rotated_page_mark_coords(window, qapp, tmp_path):
  from tests.conftest import make_drawing_pdf
  p = tmp_path / "rot.pdf"
  make_drawing_pdf(p, rotate=90)
  window.open_pdf(str(p))
  _pump(qapp)
  view = window.view
  disp = QRectF(10, 50, 40, 20)
  view._create_mark(KIND_RECT, "pending", disp)
  m = window.ctl.marks()[0]
  back = view.mark_display_rect(m)
  assert abs(back.left() - 10) < 0.01 and abs(back.top() - 50) < 0.01
  assert abs(back.width() - 40) < 0.01 and abs(back.height() - 20) < 0.01
  assert m.rect != [10, 50, 50, 70]


def _balloon_pdf(path):
  import pymupdf as fitz
  doc = fitz.open()
  page = doc.new_page(width=420, height=297)
  page.insert_text((100, 100), "30 ±0.1", fontsize=10)
  page.insert_text((200, 150), "Ø20 h6", fontsize=10)
  page.insert_text((300, 280), "DWG NO.", fontsize=6)
  page.insert_text((340, 282), "D-77", fontsize=12)
  doc.save(path)


def test_balloon_tool_panel_and_figure(window, qapp, tmp_path):
  from PySide6.QtCore import Qt
  from PySide6.QtTest import QTest
  from app.inspection.export import ExportOptions, build_sheet, export
  from app.inspection.panel import COL
  from app.inspection.tolerance import dec
  from app.viewer import page_view as pv
  p = tmp_path / "D-77_RevA_bracket.pdf"
  _balloon_pdf(p)
  window.open_pdf(str(p))
  _pump(qapp)
  view, ctl = window.view, window.ctl
  window.select_tool(pv.TOOL_BALLOON)
  for x, y in ((110, 97), (215, 147)):
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     view.mapFromScene(QPointF(x, y)))
    _pump(qapp, 5)
  balloons = ctl.balloons()
  assert [(m.insp["seq"], m.insp["raw"]) for m in balloons] == [(1, "30 ±0.1"),
                                                                 (2, "Ø20 h6")]
  assert (dec(balloons[1].insp["upper"]), dec(balloons[1].insp["lower"])) == (0, dec("-0.013"))
  panel = window.inspection_panel
  assert panel.table.rowCount() == 2 and window.marks_panel.table.rowCount() == 0

  # 在表格改公差 → 可復原
  panel.table.item(0, COL["upper"]).setText("+0.2")
  assert dec(ctl.balloons()[0].insp["upper"]) == dec("0.2")
  ctl.undo_stack.undo()
  assert dec(ctl.balloons()[0].insp["upper"]) == dec("0.1")

  # 拖曳框選：框住文字建立球標，再重新擷取
  a, b = view.mapFromScene(QPointF(95, 88)), view.mapFromScene(QPointF(150, 104))
  QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
  QTest.mouseMove(view.viewport(), b)
  QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)
  _pump(qapp, 5)
  third = ctl.balloons()[2]
  assert third.insp["raw"] == "30 ±0.1"
  ctl.update_marks([third.id], insp={**third.insp, "raw": "x", "tool": "卡尺"})
  view.reextract_balloon(third.id)
  assert ctl.get(third.id).insp["raw"] == "30 ±0.1" and ctl.get(third.id).insp["tool"] == "卡尺"

  # 拖曳引線端點：圓圈不動，端點移到新位置，可復原
  window.select_tool(pv.TOOL_SELECT)
  first = ctl.balloons()[1]
  item = view.items_by_id[first.id]
  old_anchor, old_rect = list(first.insp["anchor"]), list(first.rect)
  start = view.mapFromScene(item.anchor())
  end = view.mapFromScene(item.anchor() + QPointF(-30, 20))
  QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                   start)
  QTest.mouseMove(view.viewport(), end)
  QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     end)
  _pump(qapp, 5)
  moved = ctl.get(first.id)
  assert moved.rect == old_rect
  assert abs(moved.insp["anchor"][0] - (old_anchor[0] - 30)) < 1.5
  assert abs(moved.insp["anchor"][1] - (old_anchor[1] + 20)) < 1.5
  ctl.undo_stack.undo()
  assert ctl.get(first.id).insp["anchor"] == old_anchor

  # 在表格改球號：可用文字；重複時標黃色
  def row_of(mid):
    return next(r for r in range(panel.table.rowCount())
                if panel.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == mid)
  panel.table.item(row_of(first.id), COL["seq"]).setText("3A")
  assert ctl.get(first.id).insp["seq"] == "3A"
  panel.table.item(row_of(first.id), COL["seq"]).setText("1")
  assert ctl.get(first.id).insp["seq"] == 1
  assert panel.table.item(row_of(first.id), COL["seq"]).toolTip().endswith("球號重複")

  # 圖示範圍：沿用截圖框線，Enter 確定後存進標記檔
  window.pick_figure_range()
  _pump(qapp, 5)
  assert view.snap_overlay.isVisible()
  QTest.keyClick(view.snap_overlay, Qt.Key.Key_Return)
  _pump(qapp, 5)
  assert "0" in window.inspection["figure_rect"]
  assert window.save_marks()
  assert load_marks(p, file_sha256(p)).inspection["figure_rect"]["0"]

  out = tmp_path / "insp.xlsx"
  opts = ExportOptions(figure_mode="custom", figure_rects=window.inspection["figure_rect"],
                       xlsx_path=str(out), pdf_path=str(tmp_path / "insp.pdf"))
  header = window._inspection_header()
  assert header["dwg_no"] == "D-77"
  export(build_sheet(window.doc, ctl.balloons(), header, opts), opts)
  assert out.exists() and (tmp_path / "insp.pdf").exists()


def test_balloon_edit_dialog(qapp):
  from app.inspection.balloon_dialog import BalloonEditDialog
  from app.marks.model import KIND_BALLOON, Mark
  m = Mark(page=0, kind=KIND_BALLOON, rect=[0, 0, 10, 10], insp={"seq": 5, "raw": "30 ±0.1"})
  dlg = BalloonEditDialog(m, {"7"})
  assert dlg.seq.text() == "5"
  dlg.seq.setText("7")
  assert "已有其他球標使用" in dlg.hint.text()
  dlg.seq.setText("")
  assert not dlg.buttons.button(dlg.buttons.StandardButton.Ok).isEnabled()
  dlg.seq.setText(" 5B ")
  assert dlg.value() == "5B"
  dlg.seq.setText("08")
  assert dlg.value() == 8


def test_balloon_ocr_then_manual_input(window, qapp, tmp_path, monkeypatch):
  from PySide6.QtCore import Qt
  from PySide6.QtTest import QTest
  from app.inspection import actions, ocr
  from app.inspection.source import SOURCE_MANUAL, SOURCE_OCR
  from app.viewer import page_view as pv
  from tests.test_ocr import _dimension, _image_only
  p = tmp_path / "drawn.pdf"
  _image_only(p, _dimension)
  asked = []
  monkeypatch.setattr(actions.QInputDialog, "getText",
                      lambda *a, **k: (asked.append(a[1]) or "12 ±0.05", True))
  window.open_pdf(str(p))
  _pump(qapp)
  view, ctl = window.view, window.ctl
  window.select_tool(pv.TOOL_BALLOON)

  def click(x, y):
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     view.mapFromScene(QPointF(x, y)))
    _pump(qapp, 10)

  if ocr.available():
    click(70, 97)
    b = ctl.balloons()[-1]
    assert b.insp["text_source"] == SOURCE_OCR and b.insp["warnings"]
    assert not asked

  click(250, 30)  # 空白處：PDF 與 OCR 都沒有 → 請使用者輸入
  b = ctl.balloons()[-1]
  assert asked and b.insp["raw"] == "12 ±0.05" and b.insp["text_source"] == SOURCE_MANUAL
  assert b.insp["seq"] == len(ctl.balloons())
