"""以 Tesseract 辨識 CAD 用線條繪製的尺寸（PDF 中沒有文字可擷取時使用）。

直接呼叫 tesseract.exe（stdin 送 PNG、stdout 收 TSV），不需要額外的 Python 套件。
尋找順序：環境變數 DCP_TESSERACT → 隨程式打包的 tesseract\\ → PATH → 常見安裝位置。
座標皆為未旋轉的頁面座標（與 extract 模組相同）。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pymupdf as fitz

from app.inspection.tolerance import (SRC_EXPLICIT, SRC_FIT, TYPE_DIM, TYPE_GDT, TYPE_ROUGH,
                                      parse)

OCR_DPI = 300
OCR_DPIS = (200, 300)  # Tesseract 對字高很敏感，兩種解析度都試，取較好的結果
MAX_PX = 4000
PAD_PX = 24
CLICK_WINDOW = 60.0   # 單擊時找文字塊的範圍（pt，以游標為中心的正方形邊長的一半）
CLICK_HIT = 6.0       # 游標距離字多近（pt）算點到
MIN_CONF = 10.0       # 低於此信心值的字捨棄
TALL_RATIO = 1.3      # 文字塊高度超過寬度這個倍數，視為直書
VERTICAL_BIAS = 8.0   # 直書尺寸依 ISO 慣例由下往上讀，該方向略加分
PARSE_BONUS = 50.0
TOL_BONUS = 20.0      # 讀到公差的結果比只讀到尺寸的完整
SMALL_RATIO = 0.8     # 字高小於主字 80% 視為公差小字（與 extract 相同）
MIN_COMPONENT_PX = 6
PLAUSIBLE = set("0123456789.,+-±Ø°'\"()[]/xX:=ABCDEFGHJKLMNPRSTUVYZabcdefghjkmnprstuvz")
TIMEOUT_S = 30
LANG = "eng"
# Tesseract 英文模型常把 Ø 讀成 @、± 讀成 £
_FIXES = str.maketrans({"ø": "Ø", "Φ": "Ø", "φ": "Ø", "@": "Ø", "£": "±", "×": "x", "_": None,
                        "|": None, "—": "-", "–": "-"})


@dataclass
class OcrResult:
  text: str
  rect: fitz.Rect     # 辨識到的文字範圍（未旋轉頁面座標）
  confidence: float   # 0～100
  notes: list[str]    # 自動修正的說明，提醒使用者確認


_NUMERIC = re.compile(r"[Ø±+\-]?\d+(?:\.\d+)?")
_SINGLE_PLUS = re.compile(r"^(?P<head>.*\d)\s*\+\s*(?P<tol>\d*\.\d+)$")


def fix_plus_minus(text: str) -> tuple[str, bool]:
  """只有一個「+公差」時多半是 ± 被讀成 +（單邊公差圖面會寫成 +0.1/0）。"""
  m = _SINGLE_PLUS.match(text.strip())
  if not m or re.search(r"[+\-±]\s*\d*\.\d", m.group("head")):
    return text, False
  return f"{m.group('head')} ±{m.group('tol')}", True


# ---- 找 Tesseract ----
def _candidates() -> list[Path]:
  out = []
  if os.environ.get("DCP_TESSERACT"):
    out.append(Path(os.environ["DCP_TESSERACT"]))
  base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
  out.append(base / "tesseract" / "tesseract.exe")
  found = shutil.which("tesseract")
  if found:
    out.append(Path(found))
  for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
               os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
               os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
    out.append(Path(root) / "Tesseract-OCR" / "tesseract.exe")
  return out


@lru_cache(maxsize=1)
def tesseract() -> tuple[Path, Path] | None:
  """(tesseract.exe, tessdata 資料夾)；找不到或缺少語言資料時回傳 None。"""
  for exe in _candidates():
    data = exe.parent / "tessdata"
    if exe.is_file() and (data / f"{LANG}.traineddata").is_file():
      return exe, data
  return None


def available() -> bool:
  return tesseract() is not None


# ---- 影像 ----
def _attached(keep: np.ndarray, removed: np.ndarray) -> np.ndarray:
  """keep 中與 removed 相連的部分（箭頭、表面符號的斜線等接在線條上的東西）。"""
  near = np.zeros_like(removed)
  near[1:, :] |= removed[:-1, :]
  near[:-1, :] |= removed[1:, :]
  near[:, 1:] |= removed[:, :-1]
  near[:, :-1] |= removed[:, 1:]
  out = np.zeros_like(keep)
  h, w = keep.shape
  stack = [tuple(x) for x in np.argwhere(keep & near)]
  for r, c in stack:
    out[r, c] = True
  while stack:
    r, c = stack.pop()
    for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
      if 0 <= nr < h and 0 <= nc < w and keep[nr, nc] and not out[nr, nc]:
        out[nr, nc] = True
        stack.append((nr, nc))
  return out


def _text_ink(img: np.ndarray, zoom: float) -> tuple[np.ndarray, np.ndarray]:
  """(字的筆畫, 要擦掉的線條與接在線上的箭頭)。"""
  ink = img < 160
  keep = _remove_long_runs(ink, round(LINE_PT * zoom))
  removed = ink & ~keep
  junk = _attached(keep, removed)
  return keep & ~junk, removed | junk


def _render(page: fitz.Page, rect: fitz.Rect, dpi: float = OCR_DPI
            ) -> tuple[np.ndarray, fitz.Rect, float]:
  """把範圍（未旋轉座標）依畫面方向渲染成灰階影像，擦掉線條與箭頭；回傳 (影像, 顯示座標範圍, 縮放)。"""
  disp = (fitz.Rect(rect) * page.rotation_matrix).normalize() & page.rect
  zoom = min(dpi / 72, MAX_PX / max(disp.width, disp.height, 1))
  pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=disp, colorspace=fitz.csGRAY,
                        alpha=False)
  img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width].copy()
  img[_text_ink(img, zoom)[1]] = 255
  return img, disp, zoom


def _png(img: np.ndarray) -> bytes:
  img = np.ascontiguousarray(img)
  pix = fitz.Pixmap(fitz.csGRAY, img.shape[1], img.shape[0], img.tobytes(), False)
  return pix.tobytes("png")


# ---- 呼叫 Tesseract ----
def _run(png: bytes, psm: int = 7) -> list[tuple[str, float]]:
  """回傳 [(字, 信心值)]，依閱讀順序。"""
  found = tesseract()
  if not found:
    return []
  exe, data = found
  cmd = [str(exe), "stdin", "stdout", "--tessdata-dir", str(data), "-l", LANG, "--psm", str(psm),
         "-c", "load_system_dawg=0", "-c", "load_freq_dawg=0", "tsv"]
  try:
    res = subprocess.run(cmd, input=png, capture_output=True, timeout=TIMEOUT_S,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
  except (OSError, subprocess.TimeoutExpired):
    return []
  if res.returncode != 0:
    return []
  words = []
  for line in res.stdout.decode("utf-8", "replace").splitlines()[1:]:
    cols = line.split("\t")
    if len(cols) < 12 or cols[0] != "5":
      continue
    try:
      conf = float(cols[10])
    except ValueError:
      continue
    text = cols[11].strip().translate(_FIXES)
    # 數字前接 Ø 時 Tesseract 常給 0 信心值，但數字本身多半正確
    if text and (conf >= MIN_CONF or _NUMERIC.fullmatch(text)):
      words.append((text, max(conf, MIN_CONF)))
  return words


def _components(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
  """連通區範圍 (r0, c0, r1, c1)，忽略雜點。"""
  seen = np.zeros_like(mask)
  out = []
  for seed in map(tuple, np.argwhere(mask)):
    if seen[seed]:
      continue
    box = _component(mask, seed, seen)
    if (box[2] - box[0]) * (box[3] - box[1]) >= MIN_COMPONENT_PX:
      out.append(box)
  return out


def _segments(img: np.ndarray) -> list[np.ndarray]:
  """轉正的文字影像切成：主字一段；右側較小的公差字若分上下兩行，各一段。"""
  comps = _components(img < 160)
  if not comps:
    return []
  main = max(r1 - r0 for r0, _c0, r1, _c1 in comps)
  big = [c for c in comps if c[2] - c[0] >= main * SMALL_RATIO]
  big_end = max(c[3] for c in big)
  small = [c for c in comps if c[2] - c[0] < main * SMALL_RATIO and c[1] >= big_end - 1]
  tall_small = [c for c in small if c[2] - c[0] >= main * 0.3]  # 不含負號、小數點
  if len(tall_small) < 2:
    return [img]
  centers = sorted((c[0] + c[2]) / 2 for c in tall_small)
  gaps = [(b - a, (a + b) / 2) for a, b in zip(centers, centers[1:])]
  gap, split = max(gaps)
  small_h = max(c[2] - c[0] for c in tall_small)
  if gap < small_h * 0.6:
    return [img]  # 公差只有一行
  tol_start = min(c[1] for c in small)
  return [img[:, :tol_start], img[:round(split), tol_start:], img[round(split):, tol_start:]]


def _recognize(img: np.ndarray) -> tuple[str, float]:
  """(文字, 平均信心值)；主字與上下公差分開辨識後依序組合。"""
  texts, confs = [], []
  for seg in _segments(img):
    if not (seg < 160).any():
      continue
    words = _run(_png(np.pad(seg, PAD_PX, constant_values=255)))
    texts.append(" ".join(t for t, _c in words))
    confs.extend(c for _t, c in words)
  text = " ".join(t for t in texts if t).strip()
  return text, (sum(confs) / len(confs) if confs else 0.0)


def _orientations(page: fitz.Page, rect: fitz.Rect) -> tuple[int, ...]:
  """依文字塊在畫面上的長寬決定要試的方向（np.rot90 的 k）：直書的尺寸多半由下往上讀。"""
  d = (fitz.Rect(rect) * page.rotation_matrix).normalize()
  if d.height > d.width * TALL_RATIO:
    return 3, 1
  if d.width > d.height * TALL_RATIO:
    return (0,)
  return 0, 3, 1


def _score(text: str, conf: float) -> float:
  """選方向與解析度：讀得出尺寸／公差的優先，其次看信心值與不合理字元的比例。"""
  chars = [ch for ch in text if not ch.isspace()]
  if not chars:
    return 0.0
  odd = sum(ch not in PLAUSIBLE for ch in chars) / len(chars)
  spec = parse(text, None)
  readable = (spec.type == TYPE_DIM and spec.nominal) or \
             (spec.type in (TYPE_GDT, TYPE_ROUGH) and spec.upper)
  explicit = spec.tol_source in (SRC_EXPLICIT, SRC_FIT)
  return conf * (1 - odd) + (PARSE_BONUS if readable else 0) + (TOL_BONUS if explicit else 0)


def ocr_rect(page: fitz.Page, rect) -> OcrResult | None:
  """範圍內的文字；試幾個方向與解析度，取最像尺寸的結果。"""
  if not available():
    return None
  rect = fitz.Rect(rect)
  best = ("", 0.0, -1.0)
  for dpi in OCR_DPIS:
    img = _render(page, rect, dpi)[0]
    for k in _orientations(page, rect):
      text, conf = _recognize(np.rot90(img, k))
      score = _score(text, conf) + (VERTICAL_BIAS if k == 3 and text else 0)
      if score > best[2]:
        best = (text, conf, score)
  text, conf, _score_ = best
  if not text:
    return None
  notes = []
  text, fixed = fix_plus_minus(text)
  if fixed:
    notes.append("OCR 把「±」讀成「+」的可能性高，已改為 ±，請確認")
  return OcrResult(text, rect, min(conf, 100.0), notes)


# ---- 單擊：先找出游標下的文字塊，再只辨識該範圍 ----
DETECT_DPI = 150
LINE_PT = 9.0      # 比這長的直線（尺寸線、延伸線、外框）先移除
JOIN_PT = 4.5      # 字與字的間距在此範圍內視為同一個尺寸
CROP_PAD_PT = 1.5


def _remove_long_runs(mask: np.ndarray, length: int) -> np.ndarray:
  """移除水平、垂直方向連續超過 length 的筆畫（線條），保留字。"""
  out = mask.copy()
  for axis in (0, 1):
    m = mask if axis == 1 else mask.T
    o = out if axis == 1 else out.T
    for i in range(m.shape[0]):
      row = m[i]
      if row.sum() < length:
        continue
      d = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
      starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
      for a, b in zip(starts, ends):
        if b - a >= length:
          o[i, a:b] = False
  return out


def _dilate(mask: np.ndarray, r: int) -> np.ndarray:
  out = mask.copy()
  for _ in range(r):
    grown = out.copy()
    grown[1:, :] |= out[:-1, :]
    grown[:-1, :] |= out[1:, :]
    grown[:, 1:] |= out[:, :-1]
    grown[:, :-1] |= out[:, 1:]
    out = grown
  return out


def _component(mask: np.ndarray, seed: tuple[int, int],
               seen: np.ndarray | None = None) -> tuple[int, int, int, int] | None:
  """seed 所在連通區的範圍 (r0, c0, r1, c1)。"""
  if not mask[seed]:
    return None
  h, w = mask.shape
  if seen is None:
    seen = np.zeros_like(mask)
  stack = [seed]
  seen[seed] = True
  r0 = r1 = seed[0]
  c0 = c1 = seed[1]
  while stack:
    r, c = stack.pop()
    r0, r1, c0, c1 = min(r0, r), max(r1, r), min(c0, c), max(c1, c)
    for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
      if 0 <= nr < h and 0 <= nc < w and mask[nr, nc] and not seen[nr, nc]:
        seen[nr, nc] = True
        stack.append((nr, nc))
  return r0, c0, r1 + 1, c1 + 1


def text_block_at(page: fitz.Page, point) -> fitz.Rect | None:
  """游標附近的文字塊範圍（未旋轉頁面座標）；附近沒有字時回傳 None。"""
  p = fitz.Point(point)
  win = fitz.Rect(p.x - CLICK_WINDOW, p.y - CLICK_WINDOW, p.x + CLICK_WINDOW, p.y + CLICK_WINDOW)
  disp = (win * page.rotation_matrix).normalize() & page.rect
  zoom = DETECT_DPI / 72
  pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=disp, colorspace=fitz.csGRAY,
                        alpha=False)
  img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
  blob = _dilate(_text_ink(img, zoom)[0], max(round(JOIN_PT * zoom / 2), 1))
  dp = p * page.rotation_matrix
  cr, cc = round((dp.y - disp.y0) * zoom), round((dp.x - disp.x0) * zoom)
  hit = round(CLICK_HIT * zoom)
  rows, cols = np.nonzero(blob[max(cr - hit, 0):cr + hit + 1, max(cc - hit, 0):cc + hit + 1])
  if not len(rows):
    return None
  rows, cols = rows + max(cr - hit, 0), cols + max(cc - hit, 0)
  i = int(np.argmin((rows - cr) ** 2 + (cols - cc) ** 2))
  box = _component(blob, (int(rows[i]), int(cols[i])))
  if box is None:
    return None
  r0, c0, r1, c1 = box
  pad = CROP_PAD_PT
  d = fitz.Rect(disp.x0 + c0 / zoom - pad, disp.y0 + r0 / zoom - pad,
                disp.x0 + c1 / zoom + pad, disp.y0 + r1 / zoom + pad)
  return (d * page.derotation_matrix).normalize()


def ocr_at_point(page: fitz.Page, point) -> OcrResult | None:
  """單擊位置附近的尺寸：先找出游標下的文字塊，再辨識該範圍。"""
  if not available():
    return None
  block = text_block_at(page, point)
  return ocr_rect(page, block) if block is not None else None
