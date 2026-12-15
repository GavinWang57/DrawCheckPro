"""編輯球標：修改球號文字（可用 3A、12-1 這類編號）。其他欄位在「檢驗項目」分頁修改。"""
from __future__ import annotations

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QVBoxLayout)

from app.inspection.tolerance import display_spec
from app.marks.model import Mark, parse_seq

MAX_SEQ_LEN = 12


class BalloonEditDialog(QDialog):
  def __init__(self, mark: Mark, used: set[str], parent=None):
    """used：其他球標已使用的球號（文字），重複時提示但不阻擋。"""
    super().__init__(parent)
    self.setWindowTitle("編輯球標")
    self.setMinimumWidth(340)
    self._used = used

    self.seq = QLineEdit(str(mark.insp.get("seq", "")))
    self.seq.setMaxLength(MAX_SEQ_LEN)
    self.seq.selectAll()
    spec = QLabel(display_spec(mark.insp) or mark.insp.get("raw", "") or "（沒有規格）")
    spec.setWordWrap(True)
    self.hint = QLabel()
    self.hint.setObjectName("Muted")
    self.hint.setWordWrap(True)

    form = QFormLayout()
    form.addRow("球號", self.seq)
    form.addRow("規格", spec)

    self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                    | QDialogButtonBox.StandardButton.Cancel)
    self.buttons.accepted.connect(self.accept)
    self.buttons.rejected.connect(self.reject)

    lay = QVBoxLayout(self)
    lay.addLayout(form)
    lay.addWidget(self.hint)
    lay.addWidget(QLabel("尺寸、公差、量具、備註請在右側「檢驗項目」分頁修改。"))
    lay.addWidget(self.buttons)

    self.seq.textChanged.connect(self._update_hint)
    self._update_hint()

  def _update_hint(self):
    text = self.seq.text().strip()
    ok = QDialogButtonBox.StandardButton.Ok
    self.buttons.button(ok).setEnabled(bool(text))
    if not text:
      self.hint.setText("球號不可空白。")
    elif text in self._used:
      self.hint.setText(f"球號「{text}」已有其他球標使用，檢驗表會出現重複的項次。")
    else:
      self.hint.setText("可輸入數字或文字（例：3A、12-1）。")

  def value(self) -> int | str:
    return parse_seq(self.seq.text())
