"""從 PDF 頁面擷取尺寸文字：框選範圍或單擊位置。座標皆為未旋轉的頁面座標（與 Mark.rect 相同）。"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import pymupdf as fitz

from app.inspection.tolerance import general_class

SMALL_RATIO = 0.8      # 字級小於主字級的 80% 視為公差小字
CLUSTER_GAP = 1.2      # 單擊時，沿閱讀方向相鄰的字距（× 字級）
CLUSTER_PERP = 0.9     # 單擊時，垂直方向的容許偏移（× 字級）


@dataclass
class Span:
  text: str
  size: float
  bbox: fitz.Rect
  dir: tuple[float, float]

  @property
  def center(self) -> fitz.Point:
    return fitz.Point((self.bbox.x0 + self.bbox.x1) / 2, (self.bbox.y0 + self.bbox.y1) / 2)

  def u(self) -> float:
    """沿閱讀方向的位置。"""
    c = self.center
    return c.x * self.dir[0] + c.y * self.dir[1]

  def h(self) -> float:
    """垂直閱讀方向的位置，往字的上方為正。"""
    c = self.center
    return c.x * self.dir[1] - c.y * self.dir[0]

  def u_range(self) -> tuple[float, float]:
    b = self.bbox
    vals = [x * self.dir[0] + y * self.dir[1] for x in (b.x0, b.x1) for y in (b.y0, b.y1)]
    return min(vals), max(vals)


def _round_dir(d) -> tuple[float, float]:
  return round(d[0], 2) + 0.0, round(d[1], 2) + 0.0


def page_spans(page: fitz.Page) -> list[Span]:
  out = []
  for block in page.get_text("dict")["blocks"]:
    for line in block.get("lines", []):
      for s in line["spans"]:
        text = s["text"].strip()
        if text:
          out.append(Span(text, s["size"], fitz.Rect(s["bbox"]), _round_dir(line["dir"])))
  return out


def compose(spans: list[Span]) -> str:
  """把同一尺寸的字段組成一行：主字依閱讀順序，公差小字依上、下排列。"""
  if not spans:
    return ""
  weight = Counter()
  for s in spans:
    weight[s.dir] += len(s.text)
  main_dir = weight.most_common(1)[0][0]
  sp = [s for s in spans if s.dir == main_dir]
  main_size = max(s.size for s in sp)
  big = [s for s in sp if s.size >= main_size * SMALL_RATIO]
  small = [s for s in sp if s.size < main_size * SMALL_RATIO]

  lines: list[list[Span]] = []
  for s in sorted(big, key=lambda s: -s.h()):
    if lines and abs(lines[-1][0].h() - s.h()) <= main_size * 0.5:
      lines[-1].append(s)
    else:
      lines.append([s])
  parts = [" ".join(x.text for x in sorted(line, key=Span.u)) for line in lines]

  if small:
    hs = [s.h() for s in small]
    if max(hs) - min(hs) > min(s.size for s in small) * 0.3:
      mid = (max(hs) + min(hs)) / 2
      upper = sorted((s for s in small if s.h() > mid), key=Span.u)
      lower = sorted((s for s in small if s.h() <= mid), key=Span.u)
      parts.append(" ".join(s.text for s in upper))
      parts.append(" ".join(s.text for s in lower))
    else:
      parts.append(" ".join(s.text for s in sorted(small, key=Span.u)))
  return " ".join(p for p in parts if p)


def spans_in_rect(spans: list[Span], rect: fitz.Rect) -> list[Span]:
  return [s for s in spans if rect.contains(s.center)]


def text_in_rect(page: fitz.Page, rect) -> str:
  return compose(spans_in_rect(page_spans(page), fitz.Rect(rect)))


def _near(a: Span, b: Span) -> bool:
  if a.dir != b.dir:
    return False
  size = max(a.size, b.size)
  if abs(a.h() - b.h()) > size * CLUSTER_PERP:
    return False
  a0, a1 = a.u_range()
  b0, b1 = b.u_range()
  gap = max(b0 - a1, a0 - b1, 0)
  return gap <= size * CLUSTER_GAP


def text_at_point(page: fitz.Page, point, tolerance: float = 2.0) -> tuple[str, fitz.Rect] | None:
  """單擊位置的尺寸文字（含緊鄰的公差小字）；回傳 (文字, 範圍)，沒有文字時回傳 None。"""
  p = fitz.Point(point)
  spans = page_spans(page)
  hit = None
  best = tolerance
  for s in spans:
    r = s.bbox
    dx = max(r.x0 - p.x, 0, p.x - r.x1)
    dy = max(r.y0 - p.y, 0, p.y - r.y1)
    d = (dx * dx + dy * dy) ** 0.5
    if d <= best:
      hit, best = s, d
  if hit is None:
    return None
  group = [hit]
  changed = True
  while changed:
    changed = False
    for s in spans:
      if s in group:
        continue
      if any(_near(g, s) for g in group):
        group.append(s)
        changed = True
  rect = fitz.Rect(group[0].bbox)
  for s in group[1:]:
    rect |= s.bbox
  return compose(group), rect


def document_general_class(doc: fitz.Document) -> str | None:
  """整份圖面的 ISO 2768 等級；找不到時回傳 None。"""
  for page in doc:
    cls = general_class(page.get_text())
    if cls:
      return cls
  return None
