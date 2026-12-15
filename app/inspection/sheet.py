"""檢驗表資料：表頭欄位＋依球號排序的檢驗項目＋圖示。輸出格式（xlsx / PDF）共用這份資料。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.inspection.tolerance import (SRC_LABELS, TYPE_DIM, TYPE_GDT, TYPE_LABELS, TYPE_ROUGH,
                                      dec, decimals, display_spec, limits)
from app.marks.model import Mark, parse_seq, seq_key

HEADER_FIELDS: list[tuple[str, str]] = [
  ("company", "公司"), ("part_name", "品名"), ("dwg_no", "圖號"), ("rev", "版本"),
  ("material", "材質"), ("finish", "表面處理"), ("customer", "客戶"), ("order", "工單／批號"),
  ("date", "檢驗日期"), ("inspector", "檢驗員"),
]
HEADER_LABELS = dict(HEADER_FIELDS)
HEADER_ALIASES = {
  "公司": "company", "品名": "part_name", "圖名": "part_name", "圖號": "dwg_no", "版本": "rev",
  "版次": "rev", "材質": "material", "材料": "material", "表面處理": "finish", "客戶": "customer",
  "工單": "order", "批號": "order", "工單／批號": "order", "工單/批號": "order", "檢驗日期": "date",
  "日期": "date", "檢驗員": "inspector", "檔名": "file", "頁數": "pages", "項目數": "count",
}

ITEM_FIELDS: list[tuple[str, str]] = [
  ("seq", "項次"), ("page", "頁"), ("type", "類型"), ("spec", "規格"), ("qty", "數量"),
  ("nominal", "尺寸"), ("upper", "上公差"), ("lower", "下公差"), ("hi", "上限"), ("lo", "下限"),
  ("source", "公差來源"), ("tool", "量具"), ("note", "備註"),
]
ITEM_LABELS = dict(ITEM_FIELDS)
ITEM_ALIASES = {
  "項次": "seq", "球號": "seq", "編號": "seq", "頁": "page", "頁碼": "page", "類型": "type",
  "規格": "spec", "數量": "qty", "尺寸": "nominal", "基本尺寸": "nominal", "公稱尺寸": "nominal",
  "上公差": "upper", "下公差": "lower", "上限": "hi", "上限值": "hi", "下限": "lo", "下限值": "lo",
  "公差來源": "source", "量具": "tool", "備註": "note",
}
_MEASURE_RE = re.compile(r"^(?:量測值?|實測值?|X)\s*(\d+)?$")
MAX_MEASURE = 10


def item_field(name: str) -> str | None:
  """佔位符或欄位名稱 → 項目欄位代號；量測欄回傳 'measure:N'。"""
  name = name.strip()
  if name in ITEM_ALIASES:
    return ITEM_ALIASES[name]
  if name in ITEM_LABELS:
    return name
  m = _MEASURE_RE.match(name)
  if m:
    return f"measure:{int(m.group(1) or 1)}"
  return None


def header_field(name: str) -> str | None:
  name = name.strip()
  if name in HEADER_ALIASES:
    return HEADER_ALIASES[name]
  return name if name in HEADER_LABELS or name in ("file", "pages", "count") else None


@dataclass
class SheetItem:
  seq: int | str
  page: int
  type: str
  spec: str
  qty: int
  nominal: Decimal | None
  upper: Decimal | None
  lower: Decimal | None
  hi: Decimal | None
  lo: Decimal | None
  source: str
  tool: str
  note: str
  decimals: int = 3

  def value(self, name: str):
    """寫入表格用的值：數值欄為 Decimal，其他為字串或整數；量測欄為 None（留白）。"""
    if name.startswith("measure:"):
      return None
    if name == "type":
      return TYPE_LABELS.get(self.type, self.type)
    if name == "page":
      return self.page + 1
    return getattr(self, name)

  def number_format(self) -> str:
    return "0" if self.decimals <= 0 else "0." + "0" * self.decimals


@dataclass
class Figure:
  page: int
  png: bytes
  width: int
  height: int


@dataclass
class InspectionSheet:
  header: dict[str, str]
  items: list[SheetItem]
  figures: list[Figure] = field(default_factory=list)
  measure_count: int = 1
  title: str = "檢驗記錄表"
  file_name: str = ""
  page_count: int = 1

  def header_value(self, key: str) -> str:
    if key == "file":
      return self.file_name
    if key == "pages":
      return str(self.page_count)
    if key == "count":
      return str(len(self.items))
    return self.header.get(key, "")


def to_item(m: Mark) -> SheetItem:
  d = m.insp
  t = d.get("type", TYPE_DIM)
  hi, lo = limits(d)
  nominal = dec(d.get("nominal")) if t not in (TYPE_GDT, TYPE_ROUGH) else None
  return SheetItem(
    seq=parse_seq(d.get("seq")), page=m.page, type=t, spec=display_spec(d),
    qty=int(d.get("qty") or 1), nominal=nominal, upper=dec(d.get("upper")),
    lower=dec(d.get("lower")), hi=hi, lo=lo, source=SRC_LABELS.get(d.get("tol_source", ""), ""),
    tool=d.get("tool", ""), note=d.get("note", ""),
    decimals=max(decimals(d.get("nominal"), d.get("upper"), d.get("lower")), 1 if t == TYPE_DIM else 0),
  )


def build_items(balloons: list[Mark]) -> list[SheetItem]:
  return sorted((to_item(m) for m in balloons), key=lambda it: (seq_key(it.seq), it.page))


def fill_tokens(text: str, lookup) -> str:
  """把 {名稱} 換成 lookup(名稱) 的值；查不到的保留原樣。"""
  def rep(m):
    v = lookup(m.group(1))
    return m.group(0) if v is None else str(v)
  return re.sub(r"\{([^{}]+)\}", rep, text)
