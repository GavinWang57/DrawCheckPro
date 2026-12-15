"""從圖面標題欄擷取圖號、品名、版本、材質、表面處理；找不到時從檔名推斷。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz

LABELS: dict[str, tuple[str, ...]] = {
  "part_name": ("品名", "圖名", "零件名稱", "名稱", "PART NAME", "PARTNAME", "TITLE"),
  "dwg_no": ("圖號", "圖面編號", "品號", "料號", "DWG NO", "DWG. NO", "DRAWING NO", "DRAWING NUMBER",
             "PART NO", "PART NUMBER"),
  "rev": ("版本", "版次", "REV", "REVISION"),
  "material": ("材質", "材料", "MATERIAL"),
  "finish": ("表面處理", "FINISH", "SURFACE TREATMENT", "TREATMENT"),
}
EXTRA_LABELS = ("比例", "SCALE", "單位", "UNIT", "日期", "DATE", "設計", "繪圖", "DRAWN", "審核",
                "CHECKED", "核准", "APPROVED", "頁次", "SHEET", "投影法", "PROJECTION", "重量",
                "WEIGHT", "數量", "QTY", "變更內容", "DESCRIPTION", "核准")
RIGHT_RANGE = 160   # 值在標籤右方的最大距離（pt）
BELOW_RANGE = 40    # 值在標籤下方的最大距離（pt）

_FILE_RE = re.compile(r"^(?P<dwg>[A-Za-z0-9][A-Za-z0-9.\-]*?)[_ ]Rev\.?(?P<rev>[A-Za-z0-9]+)"
                      r"(?:[_ ](?P<name>.+))?$", re.IGNORECASE)


@dataclass
class _Line:
  text: str
  size: float
  bbox: fitz.Rect


def _norm(s: str) -> str:
  return re.sub(r"[\s.:：/]", "", s).upper()


_ALL_LABELS = sorted({_norm(x) for v in LABELS.values() for x in v} | {_norm(x) for x in EXTRA_LABELS},
                     key=len, reverse=True)


def _strip_labels(text: str) -> str:
  s = _norm(text)
  changed = True
  while changed and s:
    changed = False
    for lab in _ALL_LABELS:
      if s.startswith(lab):
        s = s[len(lab):]
        changed = True
  return s


def _lines(page: fitz.Page) -> list[_Line]:
  out = []
  for block in page.get_text("dict")["blocks"]:
    for line in block.get("lines", []):
      if tuple(round(v, 2) for v in line["dir"]) != (1.0, 0.0):
        continue
      text = re.sub(r"\s+", " ", "".join(s["text"] for s in line["spans"])).strip()
      if text:
        out.append(_Line(text, max(s["size"] for s in line["spans"]), fitz.Rect(line["bbox"])))
  return out


def _inline_value(line: _Line, labels: tuple[str, ...]) -> str:
  """標籤與值在同一行：「圖號：DWG-001」，或 PDF 把「REV」「B」併成一行「REV B」。"""
  m = re.split(r"[:：]", line.text, maxsplit=1)
  if len(m) == 2 and m[1].strip() and any(_norm(m[0]).startswith(_norm(x)) for x in labels):
    return m[1].strip()
  for lab in sorted(labels, key=len, reverse=True):
    hit = re.match(rf"\s*{re.escape(lab)}\.?\s+(\S.*)$", line.text, re.IGNORECASE)
    if hit and _strip_labels(hit.group(1)):
      return hit.group(1).strip()
  return ""


def _score(label: _Line, cand: _Line) -> tuple | None:
  """越小越好：(值的字是否比標籤小, 距離)。標題欄的值通常比欄位標籤大。"""
  lb, cb = label.bbox, cand.bbox
  lcy, ccy = (lb.y0 + lb.y1) / 2, (cb.y0 + cb.y1) / 2
  right = (cb.x0 >= lb.x0 and cb.x0 - lb.x1 <= RIGHT_RANGE
           and abs(ccy - lcy) <= lb.height * 1.5)
  below = 0 < cb.y0 - lb.y0 <= BELOW_RANGE and lb.x0 - 20 <= cb.x0 <= lb.x0 + 200
  if not (right or below):
    return None
  # 標題欄的值多半與標籤同列或緊鄰下方，垂直距離比水平距離重要
  dist = abs(cb.x0 - lb.x0) * 0.3 + abs(ccy - lcy) * 3
  return (0 if cand.size > label.size * 1.15 else 1), dist


def _with_row(lines: list[_Line], is_label: list[bool], j: int) -> str:
  """把同一列、緊接在右邊的文字併進來（例：「傳動軸」「DRIVE SHAFT」）。"""
  base = lines[j]
  parts = [base]
  x_end = base.bbox.x1
  cy = (base.bbox.y0 + base.bbox.y1) / 2
  for k in sorted(range(len(lines)), key=lambda k: lines[k].bbox.x0):
    ln = lines[k]
    if k == j or is_label[k] or ln.bbox.x0 < x_end - 1:
      continue
    if abs((ln.bbox.y0 + ln.bbox.y1) / 2 - cy) <= base.size * 0.3 and \
        ln.bbox.x0 - x_end <= base.size * 2:
      parts.append(ln)
      x_end = ln.bbox.x1
  return " ".join(p.text for p in parts)


def extract_from_page(page: fitz.Page) -> dict[str, str]:
  lines = _lines(page)
  is_label = [not _strip_labels(ln.text) for ln in lines]
  out: dict[str, str] = {}
  for field, labels in LABELS.items():
    keys = {_norm(x) for x in labels}
    best = None
    for i, ln in enumerate(lines):
      n = _norm(ln.text)
      if not any(n.startswith(k) for k in keys):
        continue
      inline = _inline_value(ln, labels)
      if inline:
        score = (0, 0)
        if best is None or score < best[0]:
          best = (score, inline)
        continue
      if not is_label[i]:
        continue
      for j, cand in enumerate(lines):
        if is_label[j] or j == i:
          continue
        score = _score(ln, cand)
        if score is not None and (best is None or score < best[0]):
          best = (score, _with_row(lines, is_label, j))
    if best:
      out[field] = best[1]
  return out


def from_filename(path: str | Path) -> dict[str, str]:
  m = _FILE_RE.match(Path(path).stem)
  if not m:
    return {}
  out = {"dwg_no": m.group("dwg"), "rev": m.group("rev")}
  if m.group("name"):
    out["part_name"] = m.group("name").replace("_", " ")
  return out


def extract(doc: fitz.Document, path: str | Path = "") -> dict[str, str]:
  """依序看每一頁的標題欄，缺的欄位再由檔名補上。"""
  out: dict[str, str] = {}
  for page in doc:
    for k, v in extract_from_page(page).items():
      out.setdefault(k, v)
    if len(out) == len(LABELS):
      break
  for k, v in (from_filename(path) if path else {}).items():
    out.setdefault(k, v)
  return out
