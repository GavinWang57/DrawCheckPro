"""自訂範本的對應設定：表頭欄位放哪個儲存格、明細從第幾列開始、各欄放什麼、圖示放哪裡。"""
from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from app.inspection import xlsx_template
from app.inspection.sheet import HEADER_FIELDS, ITEM_FIELDS

TOKEN_HELP = "可用欄位：" + "、".join(f"{{{label}}}" for _k, label in HEADER_FIELDS)


class MappingDialog(QDialog):
  def __init__(self, template: str, mapping: dict | None, parent=None):
    super().__init__(parent)
    self.template = template
    self.setWindowTitle(f"範本對應設定 - {Path(template).name}")
    self.setMinimumWidth(620)

    self.sheet = QComboBox()
    try:
      self.sheet.addItems(load_workbook(template, read_only=True).sheetnames)
    except Exception as ex:
      QMessageBox.warning(self, "範本對應設定", f"無法開啟範本：\n{ex}")
    guess = QPushButton("自動偵測")
    guess.setToolTip("依範本中的欄位標題（項次、尺寸、上公差、下公差、量測值、圖示…）猜測對應")
    guess.clicked.connect(self._guess)
    top = QHBoxLayout()
    top.addWidget(QLabel("工作表"))
    top.addWidget(self.sheet, 1)
    top.addWidget(guess)

    head = QGroupBox("表頭（儲存格 → 內容，大括號內為欄位）")
    self.header = QTableWidget(0, 2)
    self.header.setHorizontalHeaderLabels(["儲存格", "內容"])
    self.header.verticalHeader().setVisible(False)
    self.header.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    self.header.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    self.header.setMinimumHeight(110)
    add = QPushButton("新增")
    add.clicked.connect(lambda: self._add_header_row("", ""))
    remove = QPushButton("刪除")
    remove.clicked.connect(self._remove_header_rows)
    tokens = QLabel(TOKEN_HELP)
    tokens.setObjectName("Muted")
    tokens.setWordWrap(True)
    hb = QHBoxLayout()
    hb.addWidget(tokens, 1)
    hb.addWidget(add)
    hb.addWidget(remove)
    hl = QVBoxLayout(head)
    hl.addWidget(self.header)
    hl.addLayout(hb)

    items = QGroupBox("明細")
    self.first = QSpinBox()
    self.first.setRange(1, 100000)
    self.last = QSpinBox()
    self.last.setRange(1, 100000)
    rows = QHBoxLayout()
    rows.addWidget(QLabel("第"))
    rows.addWidget(self.first)
    rows.addWidget(QLabel("列 到 第"))
    rows.addWidget(self.last)
    rows.addWidget(QLabel("列（項目較多時複製最後一列往下插入）"))
    rows.addStretch(1)
    self.columns: dict[str, QLineEdit] = {}
    grid = QGridLayout()
    for i, (key, label) in enumerate(ITEM_FIELDS):
      edit = QLineEdit()
      edit.setPlaceholderText("欄，例 B")
      edit.setMaximumWidth(70)
      self.columns[key] = edit
      grid.addWidget(QLabel(label), i // 4, (i % 4) * 2)
      grid.addWidget(edit, i // 4, (i % 4) * 2 + 1)
    self.measures = QLineEdit()
    self.measures.setPlaceholderText("量測值欄，多欄用逗號分隔，例 M,N,O")
    il = QFormLayout(items)
    il.addRow(rows)
    il.addRow(grid)
    il.addRow("量測值欄", self.measures)
    il.addRow(QLabel("範本中已有公式的欄（例：上限＝尺寸＋上公差）不需對應，會保留原公式。"))

    self.figure = QLineEdit()
    self.figure.setPlaceholderText("例 A4:S14，留白則不放圖示")

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                               | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(self._accept)
    buttons.rejected.connect(self.reject)

    lay = QVBoxLayout(self)
    lay.addLayout(top)
    lay.addWidget(head)
    lay.addWidget(items)
    form = QFormLayout()
    form.addRow("圖示範圍", self.figure)
    lay.addLayout(form)
    lay.addWidget(buttons)

    if mapping:
      self._load(mapping)
    else:
      self._guess(quiet=True)

  def _add_header_row(self, cell: str, fmt: str):
    r = self.header.rowCount()
    self.header.insertRow(r)
    self.header.setItem(r, 0, QTableWidgetItem(cell))
    self.header.setItem(r, 1, QTableWidgetItem(fmt))

  def _remove_header_rows(self):
    for r in sorted({i.row() for i in self.header.selectedIndexes()}, reverse=True):
      self.header.removeRow(r)

  def _guess(self, quiet: bool = False):
    try:
      self._load(xlsx_template.guess_mapping(self.template))
    except xlsx_template.TemplateError as ex:
      if not quiet:
        QMessageBox.information(self, "自動偵測", str(ex))

  def _load(self, m: dict):
    i = self.sheet.findText(m.get("sheet", ""))
    if i >= 0:
      self.sheet.setCurrentIndex(i)
    self.header.setRowCount(0)
    for cell, fmt in (m.get("header") or {}).items():
      self._add_header_row(cell, fmt)
    items = m.get("items") or {}
    self.first.setValue(items.get("first_row") or 1)
    self.last.setValue(items.get("last_row") or items.get("first_row") or 1)
    cols = items.get("columns") or {}
    for key, edit in self.columns.items():
      edit.setText(cols.get(key, ""))
    self.measures.setText(",".join(items.get("measure_columns") or []))
    self.figure.setText(m.get("figure") or "")

  def mapping(self) -> dict:
    header = {}
    for r in range(self.header.rowCount()):
      cell = (self.header.item(r, 0).text() if self.header.item(r, 0) else "").strip().upper()
      fmt = self.header.item(r, 1).text() if self.header.item(r, 1) else ""
      if cell:
        header[cell] = fmt
    return {
      "sheet": self.sheet.currentText(),
      "header": header,
      "items": {
        "first_row": self.first.value(), "last_row": self.last.value(),
        "columns": {k: e.text().strip().upper() for k, e in self.columns.items() if e.text().strip()},
        "measure_columns": [c.strip().upper() for c in self.measures.text().replace("，", ",")
                            .split(",") if c.strip()],
      },
      "figure": self.figure.text().strip().upper() or None,
    }

  def _accept(self):
    m = self.mapping()
    errs = xlsx_template.validate_mapping(m)
    if not m["items"]["columns"] and not m["items"]["measure_columns"]:
      errs.append("請至少指定一個明細欄位")
    if errs:
      QMessageBox.warning(self, "範本對應設定", "\n".join(errs))
      return
    try:
      xlsx_template.save_mapping(self.template, m)
    except OSError as ex:
      QMessageBox.critical(self, "範本對應設定", f"無法儲存對應設定：\n{ex}")
      return
    self.accept()
