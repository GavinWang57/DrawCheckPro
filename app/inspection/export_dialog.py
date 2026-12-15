"""檢驗表輸出對話框：表頭資料、格式（內建／自訂範本）、量測欄數、圖示、輸出檔案。"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QSpinBox,
                               QVBoxLayout)

from app.inspection import xlsx_template
from app.inspection.export import (TEMPLATE_BUILTIN, TEMPLATE_MAPPING, TEMPLATE_PLACEHOLDER,
                                   ExportOptions)
from app.inspection.figure import FIGURE_AUTO, FIGURE_CUSTOM, FIGURE_NONE
from app.inspection.sheet import HEADER_FIELDS, MAX_MEASURE

PICK_FIGURE = 2   # exec() 回傳值：使用者要回到圖面框選圖示範圍
EDIT_MAPPING = 3  # exec() 回傳值：開啟範本對應設定


class InspectionExportDialog(QDialog):
  def __init__(self, header: dict, settings: dict, base_path: Path, has_custom_figure: bool,
               parent=None):
    super().__init__(parent)
    self.setWindowTitle("輸出檢驗表")
    self.setMinimumWidth(560)
    self._mapping: dict | None = None
    self._kind = TEMPLATE_BUILTIN

    self.fields: dict[str, QLineEdit] = {}
    head = QGroupBox("表頭資料（已從標題欄擷取，可修改）")
    grid = QGridLayout(head)
    for i, (key, label) in enumerate(HEADER_FIELDS):
      edit = QLineEdit(header.get(key, ""))
      if key == "date" and not edit.text():
        edit.setText(date.today().isoformat())
      self.fields[key] = edit
      grid.addWidget(QLabel(label), i // 2, (i % 2) * 2)
      grid.addWidget(edit, i // 2, (i % 2) * 2 + 1)

    fmt = QGroupBox("格式")
    self.builtin = QRadioButton("內建格式")
    self.custom = QRadioButton("自訂 Excel 範本")
    group = QButtonGroup(self)
    group.addButton(self.builtin)
    group.addButton(self.custom)
    self.template = QLineEdit(settings.get("template", ""))
    self.template.setPlaceholderText("選擇 .xlsx 範本")
    browse = QPushButton("瀏覽…")
    browse.clicked.connect(self._browse_template)
    self.map_btn = QPushButton("對應設定…")
    self.map_btn.setToolTip("範本沒有 {{…}} 佔位符時，指定表頭、明細列與圖示放在哪些儲存格")
    self.map_btn.clicked.connect(lambda: self.done(EDIT_MAPPING))
    row = QHBoxLayout()
    row.addWidget(self.template, 1)
    row.addWidget(browse)
    row.addWidget(self.map_btn)
    self.template_info = QLabel()
    self.template_info.setObjectName("Muted")
    self.template_info.setWordWrap(True)
    self.measures = QSpinBox()
    self.measures.setRange(1, MAX_MEASURE)
    self.measures.setValue(int(settings.get("measure_count", 3)))
    self.measures.setSuffix(" 欄")
    fl = QFormLayout(fmt)
    fl.addRow(self.builtin)
    fl.addRow(self.custom)
    fl.addRow(row)
    fl.addRow(self.template_info)
    fl.addRow("量測值欄數", self.measures)

    fig = QGroupBox("圖示（有球標的圖面範圍）")
    self.figure = QComboBox()
    self.figure.addItem("自動框住所有球標", FIGURE_AUTO)
    self.figure.addItem("自訂範圍", FIGURE_CUSTOM)
    self.figure.addItem("不放圖示", FIGURE_NONE)
    pick = QPushButton("框選範圍…")
    pick.setToolTip("回到圖面框選圖示範圍（每頁各自保存）")
    pick.clicked.connect(lambda: self.done(PICK_FIGURE))
    self.figure.model().item(1).setEnabled(has_custom_figure)
    mode = settings.get("figure_mode", FIGURE_AUTO)
    if mode == FIGURE_CUSTOM and not has_custom_figure:
      mode = FIGURE_AUTO
    self.figure.setCurrentIndex(max(self.figure.findData(mode), 0))
    fr = QHBoxLayout(fig)
    fr.addWidget(self.figure, 1)
    fr.addWidget(pick)

    out = QGroupBox("輸出")
    self.out_xlsx = QCheckBox("Excel（.xlsx）")
    self.out_pdf = QCheckBox("PDF")
    self.out_xlsx.setChecked(settings.get("xlsx", True))
    self.out_pdf.setChecked(settings.get("pdf", True))
    self.out_path = QLineEdit(str(base_path))
    out_browse = QPushButton("瀏覽…")
    out_browse.clicked.connect(self._browse_output)
    ol = QGridLayout(out)
    ol.addWidget(self.out_xlsx, 0, 0)
    ol.addWidget(self.out_pdf, 0, 1)
    ol.addWidget(QLabel("檔名（不含副檔名）"), 1, 0)
    ol.addWidget(self.out_path, 1, 1)
    ol.addWidget(out_browse, 1, 2)

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("輸出")
    buttons.accepted.connect(self._accept)
    buttons.rejected.connect(self.reject)

    lay = QVBoxLayout(self)
    for w in (head, fmt, fig, out):
      lay.addWidget(w)
    lay.addWidget(buttons)

    (self.custom if settings.get("template_kind", TEMPLATE_BUILTIN) != TEMPLATE_BUILTIN
     else self.builtin).setChecked(True)
    self.builtin.toggled.connect(self._update_template)
    self.template.editingFinished.connect(self._update_template)
    self._update_template()

  # ---- 範本 ----
  def _browse_template(self):
    start = self.template.text() or str(Path(self.out_path.text()).parent)
    path, _ = QFileDialog.getOpenFileName(self, "選擇檢驗表範本", start, "Excel (*.xlsx)")
    if path:
      self.template.setText(path)
      self.custom.setChecked(True)
      self._update_template()

  def _update_template(self):
    custom = self.custom.isChecked()
    for w in (self.template, self.map_btn):
      w.setEnabled(custom)
    self._kind, self._mapping = TEMPLATE_BUILTIN, None
    self.measures.setEnabled(not custom)
    if not custom:
      self.template_info.setText("表頭、圖示、明細（上下限以公式計算）與簽核欄。")
      return
    path = self.template.text().strip()
    if not path or not Path(path).exists():
      self.template_info.setText("請選擇範本檔。")
      return
    try:
      info = xlsx_template.scan_placeholders(path)
    except xlsx_template.TemplateError as ex:
      self.template_info.setText(str(ex))
      return
    if info:
      self._kind = TEMPLATE_PLACEHOLDER
      self.measures.setValue(max(info.measure_count, 1))
      self.template_info.setText(
        f"使用範本中的 {{{{…}}}} 佔位符（工作表「{info.sheet}」"
        f"{'，含圖示' if info.has_figure else ''}，量測 {info.measure_count} 欄）。")
      return
    self._mapping = xlsx_template.load_mapping(path)
    if self._mapping:
      self._kind = TEMPLATE_MAPPING
      items = self._mapping.get("items", {})
      self.measures.setValue(max(xlsx_template.measure_count_of(self._mapping), 1))
      self.template_info.setText(
        f"使用對應設定：明細第 {items.get('first_row')}～{items.get('last_row')} 列"
        f"（不夠時自動往下插入）、圖示 {self._mapping.get('figure') or '不放'}。")
    else:
      self.template_info.setText("範本沒有佔位符，也還沒有對應設定，請按「對應設定…」。")

  # ---- 輸出 ----
  def _browse_output(self):
    path, _ = QFileDialog.getSaveFileName(self, "輸出檢驗表", self.out_path.text(),
                                          "Excel / PDF (*.xlsx *.pdf)")
    if path:
      p = Path(path)
      self.out_path.setText(str(p.with_suffix("") if p.suffix.lower() in (".xlsx", ".pdf") else p))

  def _accept(self):
    if not (self.out_xlsx.isChecked() or self.out_pdf.isChecked()):
      QMessageBox.warning(self, "輸出檢驗表", "請至少勾選一種輸出格式。")
      return
    if not self.out_path.text().strip():
      QMessageBox.warning(self, "輸出檢驗表", "請指定輸出檔名。")
      return
    if self.custom.isChecked() and self._kind == TEMPLATE_BUILTIN:
      QMessageBox.warning(self, "輸出檢驗表", self.template_info.text())
      return
    targets = [p for p in self._targets() if p.exists()]
    if targets:
      names = "\n".join(p.name for p in targets)
      ans = QMessageBox.question(self, "輸出檢驗表", f"以下檔案已存在，要覆蓋嗎？\n{names}")
      if ans != QMessageBox.StandardButton.Yes:
        return
    self.accept()

  def _targets(self) -> list[Path]:
    base = Path(self.out_path.text().strip())
    out = []
    if self.out_xlsx.isChecked():
      out.append(base.with_name(base.name + ".xlsx"))
    if self.out_pdf.isChecked():
      out.append(base.with_name(base.name + ".pdf"))
    return out

  # ---- 結果 ----
  def header(self) -> dict:
    return {k: e.text().strip() for k, e in self.fields.items()}

  def options(self, figure_rects: dict) -> ExportOptions:
    base = Path(self.out_path.text().strip())
    return ExportOptions(
      template_kind=self._kind, template_path=self.template.text().strip(),
      mapping=self._mapping, measure_count=self.measures.value(),
      figure_mode=self.figure.currentData(), figure_rects=figure_rects,
      xlsx_path=str(base.with_name(base.name + ".xlsx")) if self.out_xlsx.isChecked() else "",
      pdf_path=str(base.with_name(base.name + ".pdf")) if self.out_pdf.isChecked() else "")

  def settings(self) -> dict:
    """存回標記檔，下次開啟沿用。"""
    return {"template_kind": TEMPLATE_BUILTIN if self.builtin.isChecked() else self._kind,
            "template": self.template.text().strip(), "measure_count": self.measures.value(),
            "figure_mode": self.figure.currentData(), "xlsx": self.out_xlsx.isChecked(),
            "pdf": self.out_pdf.isChecked(), "out_base": self.out_path.text().strip()}
