"""主視窗的檢驗表動作：球標重新編號、圖示範圍、範本對應、輸出檢驗表。以 mixin 掛到 MainWindow。"""
from __future__ import annotations

from pathlib import Path
from statistics import median

import pymupdf as fitz
from PySide6.QtCore import QRectF, QTimer
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from app.inspection import titleblock, xlsx_template
from app.inspection.export import build_sheet, export
from app.inspection.export_dialog import EDIT_MAPPING, PICK_FIGURE, InspectionExportDialog
from app.inspection.figure import FIGURE_CUSTOM, auto_rect
from app.inspection.mapping_dialog import MappingDialog
from app.output_actions import _Busy
from app.ui import theme
from app.viewer.page_view import ACTION_FIGURE

ROW_BAND = 3.0  # 重新編號時，垂直距離在球標直徑 3 倍內視為同一列


class InspectionActionsMixin:
  # 以下屬性由 MainWindow 提供：doc, ctl, view, qs, msg(), inspection, inspection_panel

  def _inspection_ready(self) -> bool:
    if not self.doc:
      self.msg("請先開啟圖面", 3000)
      return False
    return True

  def _set_inspection(self, key: str, value):
    if self.inspection.get(key) != value:
      self.inspection[key] = value
      self.ctl.set_dirty(True)

  # ---- 檢驗項目 ----
  def show_inspection_panel(self):
    self.right_side.set_collapsed(False)
    self.right_tabs.setCurrentWidget(self.inspection_panel)

  def on_balloon_created(self, mid: str):
    if self.right_tabs.currentWidget() is not self.inspection_panel:
      self.right_tabs.setCurrentWidget(self.inspection_panel)
    self.inspection_panel.select_ids([mid])

  def renumber_balloons(self):
    if not self._inspection_ready():
      return
    balloons = self.ctl.balloons()
    if not balloons:
      self.msg("沒有球標", 3000)
      return
    centers = {}
    for m in balloons:
      r = fitz.Rect(m.rect) * self.doc.rotation_matrix(m.page)
      centers[m.id] = (m.page, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    band = median(abs(m.rect[2] - m.rect[0]) for m in balloons) * ROW_BAND
    order = sorted(balloons, key=lambda m: (centers[m.id][0], round(centers[m.id][2] / band),
                                            centers[m.id][1]))
    self.ctl.renumber_balloons([m.id for m in order])
    self.msg(f"已重新編號 {len(order)} 個球標", 4000)

  def ask_balloon_text(self, mid: str):
    """PDF 文字與 OCR 都取不到時，請使用者自行輸入規格。"""
    m = self.ctl.get(mid)
    if not m:
      return
    text, ok = QInputDialog.getText(
      self, "輸入尺寸與公差",
      f"球號 {m.insp.get('seq', '')}：這個位置抓不到文字，OCR 也無法辨識。\n"
      "請輸入尺寸與公差（例：Ø20 h6 0 -0.013、30 ±0.1、⌖ Ø0.2 A B）：")
    if ok and text.strip():
      self.view.set_balloon_text(mid, text.strip())
    self.inspection_panel.select_ids([mid])

  def reextract_balloon(self, mid: str):
    self.view.reextract_balloon(mid)
    self.inspection_panel.select_ids([mid])

  # ---- 圖示範圍 ----
  def pick_figure_range(self, reopen_export: bool = False):
    if not self._inspection_ready():
      return
    self._reopen_export = reopen_export
    pno = self.view.pno
    saved = (self.inspection.get("figure_rect") or {}).get(str(pno))
    rect = fitz.Rect(saved) if saved else auto_rect(self.doc, self.ctl.balloons(), pno)
    self.msg("調整框線後按「設為檢驗表圖示範圍」（Enter）；Esc 取消", 8000)
    self.view.start_region_pick(QRectF(rect.x0, rect.y0, rect.width, rect.height)
                                if rect else None)

  def on_snapshot(self, rect: QRectF, action: str):
    if action != ACTION_FIGURE:
      super().on_snapshot(rect, action)
      return
    rects = dict(self.inspection.get("figure_rect") or {})
    rects[str(self.view.pno)] = [round(v, 2) for v in (rect.left(), rect.top(), rect.right(),
                                                       rect.bottom())]
    self._set_inspection("figure_rect", rects)
    settings = dict(self.inspection.get("export") or {})
    settings["figure_mode"] = FIGURE_CUSTOM
    self._set_inspection("export", settings)
    self.msg(f"已設定第 {self.view.pno + 1} 頁的檢驗表圖示範圍", 5000)
    self.end_snapshot_tool()

  def end_snapshot_tool(self):
    super().end_snapshot_tool()
    if getattr(self, "_reopen_export", False):
      self._reopen_export = False
      QTimer.singleShot(0, self.export_inspection)

  # ---- 範本對應 ----
  def edit_template_mapping(self, template: str = ""):
    if not template:
      start = str((self.inspection.get("export") or {}).get("template", ""))
      template, _ = QFileDialog.getOpenFileName(self, "選擇檢驗表範本", start, "Excel (*.xlsx)")
      if not template:
        return
    if not Path(template).exists():
      QMessageBox.warning(self, "範本對應設定", f"找不到範本：\n{template}")
      return
    dlg = MappingDialog(template, xlsx_template.load_mapping(template), self)
    theme.dark_title_bar(dlg)
    if dlg.exec():
      self.msg(f"已儲存對應設定：{xlsx_template.mapping_path(template).name}", 5000)

  # ---- 輸出 ----
  def _inspection_header(self) -> dict:
    saved = dict(self.inspection.get("header") or {})
    extracted = titleblock.extract(self.doc.base, self.doc.path)
    return {**extracted, **{k: v for k, v in saved.items() if v}}

  def _default_out_base(self, settings: dict) -> Path:
    saved = settings.get("out_base")
    if saved and Path(saved).parent.is_dir():
      return Path(saved)
    return self.doc.path.with_name(f"{self.doc.path.stem}_檢驗表")

  def export_inspection(self):
    if not self._inspection_ready():
      return
    balloons = self.ctl.balloons()
    if not balloons:
      QMessageBox.information(self, "輸出檢驗表",
                              "還沒有檢驗項目。\n請用「球標」工具（B）框選或點選圖面上的尺寸。")
      return
    settings = dict(self.inspection.get("export") or {})
    rects = self.inspection.get("figure_rect") or {}
    dlg = InspectionExportDialog(self._inspection_header(), settings,
                                 self._default_out_base(settings), bool(rects), self)
    theme.dark_title_bar(dlg)
    code = dlg.exec()
    if code == QDialog.DialogCode.Rejected:
      return
    self._set_inspection("header", dlg.header())
    self._set_inspection("export", dlg.settings())
    if code == PICK_FIGURE:
      self.pick_figure_range(reopen_export=True)
      return
    if code == EDIT_MAPPING:
      self.edit_template_mapping(dlg.template.text().strip())
      QTimer.singleShot(0, self.export_inspection)
      return
    opts = dlg.options(rects)
    try:
      with _Busy():
        sheet = build_sheet(self.doc, balloons, dlg.header(), opts)
        notes = export(sheet, opts)
    except (OSError, RuntimeError, ValueError, KeyError, xlsx_template.TemplateError) as ex:
      QMessageBox.critical(self, "輸出檢驗表失敗",
                           f"{ex}\n\n（檔案是否正在 Excel 中開啟？）" if isinstance(ex, OSError)
                           else str(ex))
      return
    names = "、".join(Path(p).name for p in (opts.xlsx_path, opts.pdf_path) if p)
    self.msg(f"已輸出檢驗表：{names}", 8000)
    if notes:
      QMessageBox.information(self, "輸出檢驗表", "\n".join(notes))
