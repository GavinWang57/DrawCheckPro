"""解析圖面上的尺寸規格文字，換算公差與上下限。

數值一律以字串保存（避免浮點誤差），計算時轉成 Decimal。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation

from app.inspection import iso286
from app.marks.symbols import GEOMETRIC

TYPE_DIM = "dim"
TYPE_GDT = "gdt"
TYPE_ROUGH = "rough"
TYPE_NOTE = "note"
TYPES = (TYPE_DIM, TYPE_GDT, TYPE_ROUGH, TYPE_NOTE)
TYPE_LABELS = {TYPE_DIM: "尺寸", TYPE_GDT: "幾何公差", TYPE_ROUGH: "粗糙度", TYPE_NOTE: "註記"}

SRC_EXPLICIT = "explicit"
SRC_FIT = "fit"
SRC_GENERAL = "general"
SRC_BASIC = "basic"
SRC_MANUAL = "manual"
SRC_LABELS = {SRC_EXPLICIT: "標註", SRC_FIT: "配合公差", SRC_GENERAL: "一般公差",
              SRC_BASIC: "理論正確尺寸", SRC_MANUAL: "手動", "": ""}

GDT_SYMBOLS = {sym: name for sym, name in GEOMETRIC}
GENERAL_CLASSES = ("f", "m", "c", "v")

# ISO 2768-1 線性尺寸：區間上限（mm）與各等級的 ± 值（None＝該等級不適用）
_LINEAR_STEPS = (3, 6, 30, 120, 400, 1000, 2000, 4000)
_LINEAR = {
  "f": ("0.05", "0.05", "0.1", "0.15", "0.2", "0.3", "0.5", None),
  "m": ("0.1", "0.1", "0.2", "0.3", "0.5", "0.8", "1.2", "2"),
  "c": ("0.2", "0.3", "0.5", "0.8", "1.2", "2", "3", "4"),
  "v": (None, "0.5", "1", "1.5", "2.5", "4", "6", "8"),
}
# 外半徑與倒角高度
_RADIUS_STEPS = (3, 6, float("inf"))
_RADIUS = {"f": ("0.2", "0.5", "1"), "m": ("0.2", "0.5", "1"),
           "c": ("0.4", "1", "2"), "v": ("0.4", "1", "2")}
# 角度（以短邊 10 mm 以下的欄位為準，實際長度不明時需人工確認）
_ANGLE = {"f": "1", "m": "1", "c": "1.5", "v": "3"}

_TRANS = str.maketrans({
  "⌀": "Ø", "ø": "Ø", "φ": "Ø", "ϕ": "Ø", "Φ": "Ø", "－": "-", "−": "-", "–": "-", "＋": "+",
  "（": "(", "）": ")", "：": ":", "　": " ", "Ｘ": "X", "ｘ": "x",
})
_DIM_RE = re.compile(
  r"(?:(?P<qty>\d+)\s*(?:-|[xX×])\s*(?=[ØRSCM]))?"
  r"(?P<prefix>SØ|SR|Ø|R(?![azqAZQ]\b)|C|M)?\s*"
  r"(?P<num>\d+(?:\.\d+)?)(?P<deg>°)?")
_FIT_RE = re.compile(r"^\s*(JS|js|[A-Za-z])(\d{1,2})(?![\d.])")
_TOL_RE = re.compile(r"([+-])?\s*(\d*\.\d+|\d+)\s*(°)?")
_ROUGH_RE = re.compile(r"^R([azq])\s*(\d*\.?\d+)", re.IGNORECASE)
_FCF_RE = re.compile(
  r"^(?P<sym>[" + "".join(GDT_SYMBOLS) + r"])?\s*(?P<dia>Ø)?\s*(?P<tol>\d*\.?\d+)\s*"
  r"(?:[ⓂⓁⓈⓅⓕⒻⒺⓉⓊ]\s*)?"
  r"(?P<datums>(?:[A-Z](?:\s*-\s*[A-Z])?(?![A-Za-z])(?:\s*[ⓂⓁⓈ])?\s*)*)$")
_GENERAL_RE = re.compile(r"2768\s*-?\s*([fmcvFMCV])")


@dataclass
class Spec:
  raw: str = ""
  type: str = TYPE_DIM
  prefix: str = ""
  qty: int = 1
  nominal: str = ""
  upper: str = ""
  lower: str = ""
  fit: str = ""
  unit: str = "mm"
  gdt: str = ""
  datum: str = ""
  tol_source: str = ""
  warnings: list[str] = field(default_factory=list)

  def to_insp(self) -> dict:
    return asdict(self)


# ---- 數值工具 ----
def dec(value) -> Decimal | None:
  if value is None or value == "":
    return None
  try:
    return Decimal(str(value).replace(",", ".").replace("+", "").strip())
  except InvalidOperation:
    return None


def fmt_num(d: Decimal | None) -> str:
  if d is None:
    return ""
  s = format(d.normalize(), "f")
  return "0" if s in ("-0", "0") else s


def fmt_tol(d: Decimal | None) -> str:
  """公差顯示：正值加 +，零為 0。"""
  if d is None:
    return ""
  s = fmt_num(d)
  return s if s == "0" or s.startswith("-") else f"+{s}"


def decimals(*values) -> int:
  out = 0
  for v in values:
    d = dec(v)
    if d is not None:
      out = max(out, -d.normalize().as_tuple().exponent)
  return out


def _normalize(raw: str) -> str:
  s = raw.translate(_TRANS)
  s = re.sub(r"\+\s*/\s*-", "±", s)
  s = re.sub(r"(\d+)\s*°\s*(\d+)\s*'", lambda m: f"{int(m[1]) + Decimal(m[2]) / 60:.4f}°", s)
  return re.sub(r"\s+", " ", s).strip()


# ---- 一般公差 ----
def general_class(text: str) -> str | None:
  """從圖面文字找出 ISO 2768 等級（例：ISO 2768-mK → m）。"""
  m = _GENERAL_RE.search(text or "")
  return m.group(1).lower() if m else None


def general_tolerance(nominal: Decimal, cls: str, prefix: str = "",
                      unit: str = "mm") -> Decimal | None:
  if cls not in GENERAL_CLASSES:
    return None
  if unit == "deg":
    return Decimal(_ANGLE[cls])
  if prefix in ("R", "C"):
    for step, v in zip(_RADIUS_STEPS, _RADIUS[cls]):
      if nominal <= step:
        return Decimal(v)
  if nominal < Decimal("0.5"):
    return None
  for step, v in zip(_LINEAR_STEPS, _LINEAR[cls]):
    if nominal <= step:
      return Decimal(v) if v else None
  return None


# ---- 解析 ----
def _parse_gdt(s: str, spec: Spec) -> bool:
  sym = next((ch for ch in s if ch in GDT_SYMBOLS), "")
  m = _FCF_RE.match(s)
  if not m:
    if not sym:
      return False
    num = re.search(r"(Ø)?\s*(\d*\.?\d+)", s)
    spec.type, spec.gdt = TYPE_GDT, sym
    if num:
      spec.prefix, spec.upper = num.group(1) or "", fmt_num(dec(num.group(2)))
    return True
  datums = " ".join(re.sub(r"\s+", "", d) for d in re.findall(r"[A-Z](?:\s*-\s*[A-Z])?",
                                                               m.group("datums") or ""))
  if not (sym or datums):
    return False
  spec.type, spec.gdt, spec.datum = TYPE_GDT, sym or m.group("sym") or "", datums
  spec.prefix = m.group("dia") or ""
  spec.upper = fmt_num(dec(m.group("tol")))
  spec.tol_source = SRC_EXPLICIT
  if not spec.gdt:
    spec.warnings.append("請選擇幾何公差種類")
  return True


def _explicit_tolerance(rest: str) -> tuple[Decimal | None, Decimal | None] | None:
  rest = rest.strip()
  pm = re.search(r"±\s*(\d*\.?\d+)", rest)
  if pm:
    v = Decimal(pm.group(1))
    return v, -v
  if re.search(r"\bMAX\b", rest, re.IGNORECASE):
    return Decimal(0), None
  if re.search(r"\bMIN\b", rest, re.IGNORECASE):
    return None, Decimal(0)
  vals = []
  for sign, num, _deg in _TOL_RE.findall(rest):
    v = Decimal(num)
    if sign or v == 0:
      vals.append(-v if sign == "-" else v)
    if len(vals) == 2:
      break
  if len(vals) == 2:
    return max(vals), min(vals)
  if len(vals) == 1 and vals[0] != 0:
    return (vals[0], Decimal(0)) if vals[0] > 0 else (Decimal(0), vals[0])
  return None


def parse(raw: str, general: str | None = "m") -> Spec:
  """把規格文字解析成 Spec。general：ISO 2768 等級（f/m/c/v），None 表示不套用一般公差。"""
  s = _normalize(raw)
  spec = Spec(raw=raw.strip())
  if not s:
    spec.type = TYPE_NOTE
    return spec
  rm = _ROUGH_RE.match(s)
  if rm:
    spec.type, spec.prefix = TYPE_ROUGH, f"R{rm.group(1).lower()}"
    spec.upper, spec.tol_source = fmt_num(dec(rm.group(2))), SRC_EXPLICIT
    return spec
  if _parse_gdt(s, spec):
    return spec

  basic = s.startswith("[") and s.endswith("]")
  if basic:
    s = s[1:-1].strip()
  m = _DIM_RE.search(s)
  if not m:
    spec.type = TYPE_NOTE
    spec.warnings.append("無法辨識尺寸")
    return spec
  spec.qty = int(m.group("qty") or 1)
  spec.prefix = m.group("prefix") or ""
  spec.nominal = fmt_num(dec(m.group("num")))
  spec.unit = "deg" if m.group("deg") else "mm"
  rest = s[m.end():]
  if basic:
    spec.tol_source = SRC_BASIC
    return spec
  if spec.prefix == "M":
    spec.warnings.append("螺紋：請確認檢驗方式")
    return spec

  fm = _FIT_RE.match(rest)
  if fm and iso286.is_fit_code(fm.group(1) + fm.group(2)):
    spec.fit = fm.group(1) + fm.group(2)
    rest = rest[fm.end():]
  nominal = dec(spec.nominal)
  explicit = _explicit_tolerance(rest)
  fit_dev = None
  if spec.fit:
    try:
      fit_dev = iso286.limits(nominal, spec.fit)
    except ValueError as ex:
      spec.warnings.append(str(ex))

  if explicit:
    spec.upper, spec.lower = fmt_tol(explicit[0]), fmt_tol(explicit[1])
    spec.tol_source = SRC_EXPLICIT
    if fit_dev and tuple(fit_dev) != explicit:
      spec.warnings.append(f"{spec.fit} 換算為 {fmt_tol(fit_dev[0])} / {fmt_tol(fit_dev[1])}，"
                           "與標註不同")
  elif fit_dev:
    spec.upper, spec.lower = fmt_tol(fit_dev[0]), fmt_tol(fit_dev[1])
    spec.tol_source = SRC_FIT
  elif general:
    t = general_tolerance(nominal, general, spec.prefix, spec.unit)
    if t is not None:
      spec.upper, spec.lower = fmt_tol(t), fmt_tol(-t)
      spec.tol_source = SRC_GENERAL
      if spec.unit == "deg":
        spec.warnings.append("角度一般公差依短邊長度而定，請確認")
  if not spec.tol_source:
    spec.warnings.append("沒有公差")
  return spec


def limits(insp: dict) -> tuple[Decimal | None, Decimal | None]:
  """(上限, 下限)。幾何公差與粗糙度只有上限（公差值）。"""
  t = insp.get("type", TYPE_DIM)
  up, lo = dec(insp.get("upper")), dec(insp.get("lower"))
  if t in (TYPE_GDT, TYPE_ROUGH):
    return up, None
  nominal = dec(insp.get("nominal"))
  if nominal is None:
    return None, None
  return (nominal + up if up is not None else None,
          nominal + lo if lo is not None else None)


def display_spec(insp: dict) -> str:
  """檢驗表的「規格」欄：例 Ø20 h6 (0/-0.013)、⌖ Ø0.2 | A | B。"""
  t = insp.get("type", TYPE_DIM)
  if t == TYPE_GDT:
    parts = [insp.get("gdt", ""), f"{insp.get('prefix', '')}{insp.get('upper', '')}"]
    if insp.get("datum"):
      parts.append(insp["datum"])
    return " ".join(p for p in parts if p)
  if t == TYPE_ROUGH:
    return f"{insp.get('prefix') or 'Ra'} {insp.get('upper', '')}".strip()
  if t == TYPE_NOTE or not insp.get("nominal"):
    return insp.get("raw", "")
  qty = int(insp.get("qty") or 1)
  unit = "°" if insp.get("unit") == "deg" else ""
  s = f"{qty}-" if qty > 1 else ""
  s += f"{insp.get('prefix', '')}{insp['nominal']}{unit}"
  if insp.get("fit"):
    s += f" {insp['fit']}"
  up, lo = insp.get("upper", ""), insp.get("lower", "")
  if insp.get("tol_source") == SRC_BASIC:
    return f"[{s}]"
  if up and lo and dec(up) == -dec(lo):
    s += f" ±{fmt_num(dec(up))}{unit}"
  elif up or lo:
    s += f" ({up or '—'} / {lo or '—'})"
  return s
