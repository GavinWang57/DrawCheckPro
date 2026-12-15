"""ISO 286-1/-2 配合公差：IT 等級與基本偏差，換算上下偏差（mm）。

涵蓋公稱尺寸 0 < D ≤ 500 mm、IT3~IT13；常用字母：
  軸 c d e f g h js k m n p r s，孔 C D E F G H JS K M N P R S。
表內數值單位為 µm。
"""
from __future__ import annotations

import re
from bisect import bisect_left
from decimal import Decimal

# 主尺寸區間上限（mm），區間為「大於前一個值、小於等於此值」
MAIN_STEPS = (3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500)
# 細分區間（c、r、s 等字母的基本偏差需要）
SUB_STEPS = (3, 6, 10, 14, 18, 24, 30, 40, 50, 65, 80, 100, 120, 140, 160, 180, 200, 225, 250,
             280, 315, 355, 400, 450, 500)

IT = {
  3: (2, 2.5, 2.5, 3, 4, 4, 5, 6, 8, 10, 12, 13, 15),
  4: (3, 4, 4, 5, 6, 7, 8, 10, 12, 14, 16, 18, 20),
  5: (4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27),
  6: (6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40),
  7: (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63),
  8: (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97),
  9: (25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155),
  10: (40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250),
  11: (60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400),
  12: (100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630),
  13: (140, 180, 220, 270, 330, 390, 460, 540, 630, 720, 810, 890, 970),
}

# 軸的上偏差 es（a~h），依主區間
_ES_MAIN = {
  "d": (-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230),
  "e": (-14, -20, -25, -32, -40, -50, -60, -72, -85, -100, -110, -125, -135),
  "f": (-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68),
  "g": (-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20),
  "h": (0,) * 13,
}
# c 依細分區間
_ES_SUB = {
  "c": (-60, -70, -80, -95, -95, -110, -110, -120, -130, -140, -150, -170, -180, -200, -210,
        -230, -240, -260, -280, -300, -330, -360, -400, -440, -480),
}
# 軸的下偏差 ei（k~s）
_EI_MAIN = {
  "k": (0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5),  # IT4~IT7；其餘等級為 0
  "m": (2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23),
  "n": (4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40),
  "p": (6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68),
}
_EI_SUB = {
  "r": (10, 15, 19, 23, 23, 28, 28, 34, 34, 41, 43, 51, 54, 63, 65, 68, 77, 80, 84, 94, 98, 108,
        114, 126, 132),
  "s": (14, 19, 23, 28, 28, 35, 35, 43, 43, 53, 59, 71, 79, 92, 100, 108, 122, 130, 140, 158, 170,
        190, 208, 232, 252),
}

SHAFT_LETTERS = ("c", "d", "e", "f", "g", "h", "js", "k", "m", "n", "p", "r", "s")
HOLE_LETTERS = tuple(x.upper() for x in SHAFT_LETTERS)

_FIT_RE = re.compile(r"^(JS|js|[CDEFGHKMNPRScdefghkmnprs])(\d{1,2})$")


def _index(steps: tuple, size: float) -> int:
  if not 0 < size <= steps[-1]:
    raise ValueError(f"公稱尺寸超出範圍（0 < D ≤ {steps[-1]}）：{size}")
  return bisect_left(steps, size)


def it_um(grade: int, size: float) -> float:
  if grade not in IT:
    raise ValueError(f"不支援的公差等級 IT{grade}")
  return IT[grade][_index(MAIN_STEPS, size)]


def _shaft_fd(letter: str, size: float, grade: int) -> tuple[str, float]:
  """回傳 ('es' 或 'ei', 值 µm)。"""
  if letter in _ES_MAIN:
    return "es", _ES_MAIN[letter][_index(MAIN_STEPS, size)]
  if letter in _ES_SUB:
    return "es", _ES_SUB[letter][_index(SUB_STEPS, size)]
  if letter == "k":
    if size <= 3 or not 4 <= grade <= 7:
      return "ei", 0
    return "ei", _EI_MAIN["k"][_index(MAIN_STEPS, size)]
  if letter in _EI_MAIN:
    return "ei", _EI_MAIN[letter][_index(MAIN_STEPS, size)]
  if letter in _EI_SUB:
    return "ei", _EI_SUB[letter][_index(SUB_STEPS, size)]
  raise ValueError(f"不支援的基本偏差 {letter}")


def _delta(grade: int, size: float) -> float:
  """孔 K~ZC 的 Δ = ITn − IT(n−1)，D ≤ 3 時為 0。"""
  if size <= 3 or not 3 <= grade <= 8:
    return 0
  return it_um(grade, size) - it_um(grade - 1, size)


def _js_half(grade: int, size: float) -> float:
  it = it_um(grade, size)
  # ISO 286-1：IT7~IT11 的 IT 值為奇數時，取較小的偶數再除以 2
  if 7 <= grade <= 11 and int(it) == it and int(it) % 2:
    it -= 1
  return it / 2


def deviations_um(size: float, code: str) -> tuple[float, float]:
  """(上偏差, 下偏差) µm。code 例：H7、h6、JS7、k6、P9。"""
  m = _FIT_RE.match(code.strip())
  if not m:
    raise ValueError(f"無法辨識的配合代號：{code}")
  letter, grade = m.group(1), int(m.group(2))
  it = it_um(grade, size)
  if letter in ("js", "JS"):
    half = _js_half(grade, size)
    return half, -half
  if letter.islower():
    kind, fd = _shaft_fd(letter, size, grade)
    return (fd, fd - it) if kind == "es" else (fd + it, fd)
  low = letter.lower()
  kind, fd = _shaft_fd(low, size, grade)
  if kind == "es":  # A~H：EI = −es
    ei = -fd
    return ei + it, ei
  if low == "k":
    if grade <= 8:
      es = -_shaft_fd("k", size, 6)[1] + _delta(grade, size)
    else:
      es = 0
  elif low == "m":
    es = -fd + _delta(grade, size) if grade <= 8 else -fd
  elif low == "n":
    if grade <= 8:
      es = -fd + _delta(grade, size)
    else:
      es = -fd if size <= 3 else 0
  else:  # P~S
    es = -fd + _delta(grade, size) if grade <= 7 else -fd
  return es, es - it


def _mm(um: float) -> Decimal:
  return (Decimal(str(um)) / 1000).normalize() if um else Decimal("0")


def limits(size: float | str | Decimal, code: str) -> tuple[Decimal, Decimal]:
  """(上偏差, 下偏差) mm，例：limits(20, 'h6') → (0, -0.013)。"""
  up, lo = deviations_um(float(size), code)
  return _mm(up), _mm(lo)


def is_fit_code(code: str) -> bool:
  return bool(_FIT_RE.match(code.strip()))
