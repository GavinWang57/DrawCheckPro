"""右側「檢驗項目」分頁：列出所有球標，可直接修改規格、尺寸、公差、量具、備註。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QPushButton, QStyledItemDelegate, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from app.inspection.source import KEEP_ON_REPARSE, SOURCE_LABELS, SOURCE_MANUAL
from app.inspection.tolerance import (SRC_MANUAL, TYPE_DIM, TYPE_GDT, TYPE_LABELS, TYPE_NOTE,
                                      TYPE_ROUGH, dec, fmt_num, fmt_tol, limits)
from app.marks.controller import MarkController
from app.marks.model import Mark, parse_seq
from app.marks.symbols import GEOMETRIC
from app.ui import icons

COLUMNS = [("seq", "球號"), ("page", "頁"), ("type", "類型"), ("raw", "圖面文字"), ("from", "來源"),
           ("nominal", "尺寸"), ("upper", "上公差"), ("lower", "下公差"), ("hi", "上限"),
           ("lo", "下限"), ("tool", "量具"), ("note", "備註")]
COL = {key: i for i, (key, _t) in enumerate(COLUMNS)}
EDITABLE = {"seq", "type", "raw", "nominal", "upper", "lower", "tool", "note"}
WARN_BG = QColor(255, 213, 79, 90)
GDT_NAMES = dict(GEOMETRIC)

# 類型選單：一般類型＋各幾何公差符號（選了符號就是幾何公差）
TYPE_CHOICES = [(TYPE_DIM, "", TYPE_LABELS[TYPE_DIM]), (TYPE_ROUGH, "", TYPE_LABELS[TYPE_ROUGH]),
                (TYPE_NOTE, "", TYPE_LABELS[TYPE_NOTE])] + \
               [(TYPE_GDT, sym, f"{sym} {name}") for sym, name in GEOMETRIC]


def type_text(insp: dict) -> str:
  t = insp.get("type", TYPE_DIM)
  if t == TYPE_GDT:
    sym = insp.get("gdt", "")
    return f"{sym} {GDT_NAMES.get(sym, '')}".strip() if sym else "幾何公差（未選）"
  return TYPE_LABELS.get(t, t)


def missing_fields(insp: dict) -> set[str]:
  """需要使用者確認的欄位（表格標黃色）。"""
  t = insp.get("type", TYPE_DIM)
  out = set()
  if insp.get("warnings"):
    out.add("raw")
  if t == TYPE_DIM:
    if not insp.get("nominal"):
      out.add("nominal")
    if insp.get("nominal") and (insp.get("upper", "") == "" or insp.get("lower", "") == ""):
      out |= {"upper", "lower"}
  elif t == TYPE_GDT:
    if not insp.get("gdt"):
      out.add("type")
    if not insp.get("upper"):
      out.add("upper")
  elif t == TYPE_ROUGH and not insp.get("upper"):
    out.add("upper")
  return out


class _TypeDelegate(QStyledItemDelegate):
  def createEditor(self, parent, _option, _index):
    box = QComboBox(parent)
    for t, sym, label in TYPE_CHOICES:
      box.addItem(label, (t, sym))
    return box

  def setEditorData(self, editor, index):
    insp = index.data(Qt.ItemDataRole.UserRole + 1) or {}
    key = (insp.get("type", TYPE_DIM), insp.get("gdt", "") if insp.get("type") == TYPE_GDT else "")
    i = editor.findData(key)
    editor.setCurrentIndex(max(i, 0))

  def setModelData(self, editor, model, index):
    model.setData(index, editor.currentData(), Qt.ItemDataRole.UserRole + 2)


class InspectionPanel(QWidget):
  markActivated = Signal(str)
  renumberRequested = Signal()
  exportRequested = Signal()
  reextractRequested = Signal(str)

  def __init__(self, ctl: MarkController, parse_spec, parent=None):
    """parse_spec(text) -> insp dict：依圖面的一般公差等級解析規格文字。"""
    super().__init__(parent)
    self.ctl = ctl
    self.parse_spec = parse_spec
    self._syncing = False

    renumber = QPushButton(icons.icon("renumber"), "重新編號")
    renumber.setToolTip("依頁次，由上而下、由左而右重新編排球號")
    renumber.clicked.connect(self.renumberRequested)
    export = QPushButton(icons.icon("inspection"), "輸出檢驗表")
    export.setToolTip("輸出檢驗表 xlsx / PDF（Ctrl+Shift+I）")
    export.clicked.connect(self.exportRequested)
    top = QHBoxLayout()
    top.addWidget(renumber)
    top.addStretch(1)
    top.addWidget(export)

    self.table = QTableWidget(0, len(COLUMNS))
    self.table.setHorizontalHeaderLabels([t for _k, t in COLUMNS])
    self.table.verticalHeader().setVisible(False)
    self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                               | QAbstractItemView.EditTrigger.EditKeyPressed
                               | QAbstractItemView.EditTrigger.AnyKeyPressed)
    self.table.setItemDelegateForColumn(COL["type"], _TypeDelegate(self.table))
    hh = self.table.horizontalHeader()
    hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    hh.setSectionResizeMode(COL["raw"], QHeaderView.ResizeMode.Stretch)

    self.summary = QLabel()
    self.summary.setObjectName("Muted")
    self.summary.setWordWrap(True)

    lay = QVBoxLayout(self)
    lay.setContentsMargins(6, 6, 6, 6)
    lay.addLayout(top)
    lay.addWidget(self.table, 1)
    lay.addWidget(self.summary)

    self.table.itemSelectionChanged.connect(self._on_row_selected)
    self.table.itemChanged.connect(self._on_item_changed)
    for sig in (ctl.added, ctl.changed, ctl.reset, ctl.removed):
      sig.connect(self.refresh)
    self.refresh()

  # ---- 顯示 ----
  def _cells(self, m: Mark) -> dict[str, str]:
    d = m.insp
    hi, lo = limits(d)
    t = d.get("type", TYPE_DIM)
    dim = t == TYPE_DIM
    return {
      "seq": str(d.get("seq", "")), "page": str(m.page + 1), "type": type_text(d),
      "raw": d.get("raw", ""), "from": SOURCE_LABELS.get(d.get("text_source", ""), ""),
      "nominal": d.get("nominal", "") if dim else "",
      "upper": fmt_tol(dec(d.get("upper"))) if dim else d.get("upper", ""),
      "lower": fmt_tol(dec(d.get("lower"))) if dim else "",
      "hi": fmt_num(hi) if hi is not None else "", "lo": fmt_num(lo) if lo is not None else "",
      "tool": d.get("tool", ""), "note": d.get("note", ""),
    }

  def refresh(self, *_):
    self._syncing = True
    selected = set(self.selected_ids())
    balloons = self.ctl.balloons()
    counts: dict[str, int] = {}
    for m in balloons:
      key = str(m.insp.get("seq", ""))
      counts[key] = counts.get(key, 0) + 1
    self.table.setRowCount(len(balloons))
    warn = 0
    for row, m in enumerate(balloons):
      cells = self._cells(m)
      missing = missing_fields(m.insp)
      warnings = list(m.insp.get("warnings") or [])
      if counts.get(str(m.insp.get("seq", "")), 0) > 1:
        missing.add("seq")
        warnings.append("球號重複")
      warn += bool(missing)
      tip = "\n".join(warnings)
      for key, col in COL.items():
        it = QTableWidgetItem(cells[key])
        it.setData(Qt.ItemDataRole.UserRole, m.id)
        it.setData(Qt.ItemDataRole.UserRole + 1, m.insp)
        flags = it.flags()
        if key not in EDITABLE or (key == "lower" and m.insp.get("type", TYPE_DIM) != TYPE_DIM):
          flags &= ~Qt.ItemFlag.ItemIsEditable
        it.setFlags(flags)
        if key in missing:
          it.setBackground(WARN_BG)
        if tip:
          it.setToolTip(tip)
        if key in ("seq", "page", "nominal", "upper", "lower", "hi", "lo"):
          it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, col, it)
      if m.id in selected:
        self.table.selectRow(row)
    text = f"共 {len(balloons)} 個檢驗項目"
    if warn:
      text += f"，{warn} 項需要確認（黃色）"
    self.summary.setText(text + "。雙擊儲存格可修改；改「圖面文字」會重新解析公差。")
    self._syncing = False

  # ---- 選取同步 ----
  def selected_ids(self) -> list[str]:
    rows = sorted({i.row() for i in self.table.selectedIndexes()})
    return [self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows
            if self.table.item(r, 0)]

  def select_ids(self, ids: list[str]):
    if self._syncing:
      return
    self._syncing = True
    self.table.clearSelection()
    wanted = set(ids)
    mode = self.table.selectionMode()
    self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
    for row in range(self.table.rowCount()):
      if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) in wanted:
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, 0))
    self.table.setSelectionMode(mode)
    self._syncing = False

  def _on_row_selected(self):
    if self._syncing:
      return
    ids = self.selected_ids()
    if len(ids) == 1:
      self.markActivated.emit(ids[0])

  # ---- 編輯 ----
  def _on_item_changed(self, it: QTableWidgetItem):
    if self._syncing:
      return
    mid = it.data(Qt.ItemDataRole.UserRole)
    m = self.ctl.get(mid)
    if not m:
      return
    key = COLUMNS[it.column()][0]
    new = self.edited_insp(m.insp, key, it.text(), it.data(Qt.ItemDataRole.UserRole + 2))
    if new is None:
      QMessageBox.warning(self, "檢驗項目", f"「{it.text()}」不是有效的數值")
      self.refresh()
      return
    if new != m.insp:
      self.ctl.update_marks([mid], "編輯檢驗項目", insp=new)
    else:
      self.refresh()

  def edited_insp(self, insp: dict, key: str, text: str, choice=None) -> dict | None:
    """修改一個欄位後的 insp；數值不正確時回傳 None。"""
    text = text.strip()
    d = dict(insp)
    if key == "raw":
      return {**self.parse_spec(text), **{k: insp[k] for k in KEEP_ON_REPARSE if k in insp}}
    if key in ("nominal", "upper", "lower") and d.get("text_source"):
      d["text_source"] = SOURCE_MANUAL
    if key == "type":
      if not choice:
        return d
      t, sym = choice
      d["type"] = t
      d["gdt"] = sym if t == TYPE_GDT else ""
      if t == TYPE_GDT and sym:
        d["warnings"] = [w for w in d.get("warnings", []) if "幾何公差種類" not in w]
      return d
    if key in ("tool", "note"):
      d[key] = text
      return d
    if key == "seq":
      if not text:
        return dict(insp)  # 球號不可空白，維持原值
      d["seq"] = parse_seq(text)
      return d
    if text and dec(text) is None:
      return None
    # 保留使用者輸入的小數位數（30.00 與 30 的量測精度不同）
    d[key] = text.replace("+", "").replace(",", ".").strip() if text else ""
    if key in ("upper", "lower"):
      d["tol_source"] = SRC_MANUAL
    d["warnings"] = []
    return d
