"""把標記畫進 PDF 副本（向量），並產生書籤與連結；也可輸出 PNG。原始 PDF 不會被修改。"""
from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np
import pymupdf as fitz

from app.document import DrawingDocument
from app.marks.model import (BALLOON_COLOR, BALLOON_TEXT_FILL, KIND_BALLOON, KIND_ELLIPSE,
                             KIND_LABELS, KIND_STAMP, KIND_TEXT, Mark, STATUS_COLORS,
                             STATUS_LABELS, STATUS_NG, STATUS_NONE, STATUS_OK, STATUS_PENDING,
                             parse_color, text_style)
from app.marks.symbols import SYMBOL_FONT_FILE

FALLBACK_FONT = "china-t"  # PyMuPDF 內建；缺少 Ø 等符號，英數為全形寬度，只在找不到系統字型時使用
_FONTS_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
SYSTEM_FONTS = {False: ("msjh", _FONTS_DIR / "msjh.ttc"), True: ("msjhbd", _FONTS_DIR / "msjhbd.ttc")}
SYMBOL_FONT = ("seguisym", _FONTS_DIR / SYMBOL_FONT_FILE)  # 補正黑體缺少的幾何公差等符號
LABEL_FONT_PT = 6.0
STITCH_GAP_PX = 24
MAX_STITCH_PIXELS = 400_000_000  # 約 1.2GB RGB；超過就拒絕，避免記憶體爆掉


def _hex_rgb(hex_color: str) -> tuple[float, float, float]:
  return parse_color(hex_color)[0]


def _draw_stamp(page: fitz.Page, r: fitz.Rect, status: str):
  col = _hex_rgb(STATUS_COLORS[status])
  w = r.width
  c = fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
  shape = page.new_shape()
  shape.draw_circle(c, w * 0.46)
  shape.finish(color=col, fill=col, fill_opacity=0.16, width=w * 0.07)
  x, y = r.x0, r.y0

  def pt(fx, fy):
    return fitz.Point(x + w * fx, y + r.height * fy)

  if status == STATUS_OK:
    shape.draw_polyline([pt(0.24, 0.52), pt(0.43, 0.70), pt(0.76, 0.32)])
  elif status == STATUS_NG:
    shape.draw_line(pt(0.30, 0.30), pt(0.70, 0.70))
    shape.draw_line(pt(0.70, 0.30), pt(0.30, 0.70))
  elif status != STATUS_NONE:
    shape.draw_bezier(pt(0.34, 0.36), pt(0.34, 0.18), pt(0.68, 0.18), pt(0.66, 0.38))
    shape.draw_bezier(pt(0.66, 0.38), pt(0.64, 0.50), pt(0.50, 0.50), pt(0.50, 0.62))
  if status != STATUS_NONE:
    shape.finish(color=col, width=w * 0.10, lineCap=1, lineJoin=1, closePath=False)
  if status == STATUS_PENDING:
    shape.draw_circle(pt(0.50, 0.77), w * 0.035)
    shape.finish(color=col, fill=col)
  shape.commit()


def _draw_box(page: fitz.Page, r: fitz.Rect, status: str, ellipse: bool):
  col = _hex_rgb(STATUS_COLORS[status])
  if ellipse:
    page.draw_oval(r, color=col, fill=col, fill_opacity=0.11, width=1.2)
  else:
    page.draw_rect(r, color=col, fill=col, fill_opacity=0.11, width=1.2)


def _draw_text(page: fitz.Page, r: fitz.Rect, m: Mark):
  s = text_style(m.style)
  fill, fill_a = parse_color(s["fill_color"])
  border, border_a = parse_color(s["border_color"])
  bw = s["border_width"]
  if fill_a > 0 or bw > 0:
    page.draw_rect(r, color=border if bw > 0 else None, fill=fill if fill_a > 0 else None,
                   fill_opacity=fill_a, stroke_opacity=border_a, width=bw if bw > 0 else 0)
  _draw_text_lines(page, r, m.text, s)
  if m.status != STATUS_NONE:
    _draw_status_badge(page, r, s["font_size"], m.status)
  if m.link:
    _add_link(page, r, m.link)


def _draw_status_badge(page: fitz.Page, r: fitz.Rect, font_size: float, status: str):
  """與畫面相同：圓心落在文字框右下角（顯示方向）。"""
  disp = (r * page.rotation_matrix).normalize()
  d = max(font_size * 1.05, 3.0)
  x0, y0 = disp.x1 - d * 0.6, disp.y1 - d * 0.6
  derot = page.derotation_matrix

  def pt(fx, fy):
    return fitz.Point(x0 + d * fx, y0 + d * fy) * derot

  white = (1, 1, 1)
  col = _hex_rgb(STATUS_COLORS[status])
  shape = page.new_shape()
  shape.draw_circle(pt(0.5, 0.5), d / 2)
  shape.finish(color=white, fill=col, width=d * 0.08)
  if status == STATUS_OK:
    shape.draw_polyline([pt(0.24, 0.52), pt(0.43, 0.70), pt(0.76, 0.32)])
  elif status == STATUS_NG:
    shape.draw_line(pt(0.30, 0.30), pt(0.70, 0.70))
    shape.draw_line(pt(0.70, 0.30), pt(0.30, 0.70))
  else:
    shape.draw_bezier(pt(0.34, 0.36), pt(0.34, 0.18), pt(0.68, 0.18), pt(0.66, 0.38))
    shape.draw_bezier(pt(0.66, 0.38), pt(0.64, 0.50), pt(0.50, 0.50), pt(0.50, 0.62))
  shape.finish(color=white, width=d * 0.13, lineCap=1, lineJoin=1, closePath=False)
  if status not in (STATUS_OK, STATUS_NG):
    shape.draw_circle(pt(0.50, 0.77), d * 0.05)
    shape.finish(color=white, fill=white)
  shape.commit()


_font_cache: dict[str, fitz.Font] = {}


def _font_for(bold: bool) -> tuple[str, str | None, fitz.Font]:
  """(資源名稱, 字型檔路徑, 量測用 Font)。優先用微軟正黑體（與畫面一致），找不到時用內建字型。"""
  name, path = SYSTEM_FONTS[bold]
  if not path.exists():
    name, path = SYSTEM_FONTS[False]
  if path.exists():
    key, fontfile = str(path), str(path)
  else:
    name, key, fontfile = FALLBACK_FONT, FALLBACK_FONT, None
  if key not in _font_cache:
    _font_cache[key] = fitz.Font(fontfile=fontfile) if fontfile else fitz.Font(FALLBACK_FONT)
  return name, fontfile, _font_cache[key]


FontSpec = tuple[str, str | None, fitz.Font]


def _symbol_font() -> FontSpec | None:
  name, path = SYMBOL_FONT
  if not path.exists():
    return None
  key = str(path)
  if key not in _font_cache:
    _font_cache[key] = fitz.Font(fontfile=key)
  return name, key, _font_cache[key]


def text_runs(line: str, bold: bool) -> list[tuple[str, FontSpec]]:
  """把一行切成連續的字段，主字型缺字的部分改用符號字型。"""
  main = _font_for(bold)
  symbol = _symbol_font()
  runs: list[tuple[str, FontSpec]] = []
  for ch in line:
    spec = main
    if symbol and not main[2].has_glyph(ord(ch)) and symbol[2].has_glyph(ord(ch)):
      spec = symbol
    if runs and runs[-1][1] is spec:
      runs[-1] = (runs[-1][0] + ch, spec)
    else:
      runs.append((ch, spec))
  return runs


def _runs_length(runs: list[tuple[str, FontSpec]], size: float) -> float:
  return sum(spec[2].text_length(t, size) for t, spec in runs)


ITALIC_SHEAR = 0.2  # 正值＝往右傾的一般斜體（已用實際輸出驗證方向）


def _draw_text_lines(page: fitz.Page, r: fitz.Rect, text: str, s: dict):
  """逐行寫入文字並自行畫底線 / 雙底線 / 刪除線。

  先在「顯示座標」（使用者看到的方向）排版，再換算回未旋轉座標；insert_text 以
  rotate=頁面旋轉 讓文字在旋轉頁面上也正著顯示。斜體以 morph 在顯示方向傾斜。
  """
  bold = bool(s["bold"])
  font = _font_for(bold)[2]
  text_rgb, text_a = parse_color(s["text_color"])
  disp = (r * page.rotation_matrix).normalize()
  derot = page.derotation_matrix
  rot_l = fitz.Matrix(page.rotation_matrix)
  rot_l.e = rot_l.f = 0
  derot_l = fitz.Matrix(derot)
  derot_l.e = derot_l.f = 0
  italic = bool(s.get("italic"))
  shear = rot_l * fitz.Matrix(1, 0, ITALIC_SHEAR, 1, 0, 0) * derot_l

  pad = s["font_size"] * 0.35 + s["border_width"]
  lines = [text_runs(line, bold) for line in text.split("\n")]
  size = s["font_size"]
  widest = max((_runs_length(runs, size) for runs in lines), default=0)
  if italic:
    widest += size * 0.15
  room = disp.width - 2 * pad
  if widest > room > 0:
    size *= room / widest  # 字寬和畫面量測略有差異時縮小，避免超出框線
  line_h = size * (font.ascender - font.descender)
  thick = max(size * 0.06, 0.3)

  for i, runs in enumerate(lines):
    base = fitz.Point(disp.x0 + pad, disp.y0 + pad + font.ascender * size + i * line_h)
    line_origin = base * derot
    x = base.x
    for run, (fontname, fontfile, run_font) in runs:
      origin = fitz.Point(x, base.y) * derot
      page.insert_text(origin, run, fontsize=size, fontname=fontname, fontfile=fontfile,
                       color=text_rgb, fill_opacity=text_a, rotate=page.rotation,
                       morph=(line_origin, shear) if italic else None, overlay=True)
      x += run_font.text_length(run, size)
    width = x - base.x
    if width <= 0:
      continue
    offsets = []
    if s.get("underline") in ("single", "double"):
      offsets.append(size * 0.12)
    if s.get("underline") == "double":
      offsets.append(size * 0.12 + thick * 2.2)
    if s.get("strike"):
      offsets.append(-size * 0.3)
    for dy in offsets:
      a, b = fitz.Point(base.x, base.y + dy), fitz.Point(base.x + width, base.y + dy)
      page.draw_line(a * derot, b * derot, color=text_rgb, stroke_opacity=text_a, width=thick)


def _add_link(page: fitz.Page, r: fitz.Rect, link: str):
  # insert_link 的 from 使用未旋轉座標（已用 PDF 內實際的 /Rect 驗證）
  if link.lower().startswith(("http://", "https://", "mailto:", "file:")):
    page.insert_link({"kind": fitz.LINK_URI, "from": r, "uri": link})
  else:
    page.insert_link({"kind": fitz.LINK_LAUNCH, "from": r, "file": link})


def _draw_label(page: fitz.Page, r: fitz.Rect, m: Mark):
  col = _hex_rgb(STATUS_COLORS[m.status])
  disp = (r * page.rotation_matrix).normalize()
  if m.kind == KIND_STAMP:
    anchor = fitz.Point(disp.x1 + 1, disp.y0 + LABEL_FONT_PT)
  else:
    anchor = fitz.Point(disp.x0, disp.y0 - 1.5)
  p = anchor * page.derotation_matrix
  page.insert_text(p, f"#{m.no}", fontsize=LABEL_FONT_PT, fontname="helv", color=col,
                   rotate=page.rotation, overlay=True)


def draw_balloon(page: fitz.Page, m: Mark):
  """球標：白底圓圈＋球號，引線從圓周指向尺寸。先在顯示方向計算，再換回未旋轉座標。"""
  col = _hex_rgb(BALLOON_COLOR)
  rot, derot = page.rotation_matrix, page.derotation_matrix
  disp = (fitz.Rect(m.rect) * rot).normalize()
  c = fitz.Point((disp.x0 + disp.x1) / 2, (disp.y0 + disp.y1) / 2)
  rad = disp.width / 2
  shape = page.new_shape()
  anchor = m.insp.get("anchor")
  if anchor and len(anchor) == 2:
    a = fitz.Point(anchor) * rot
    v = a - c
    dist = abs(v)
    if dist > rad:
      start = c + v * (rad / dist)
      shape.draw_line(start * derot, a * derot)
      shape.finish(color=col, width=max(rad * 0.1, 0.3))
      shape.draw_circle(a * derot, max(rad * 0.12, 0.5))
      shape.finish(color=col, fill=col, width=0)
  shape.draw_circle(c * derot, rad * 0.94)
  shape.finish(color=col, fill=(1, 1, 1), width=max(rad * 0.12, 0.3))
  shape.commit()
  text = str(m.insp.get("seq", ""))
  if not text:
    return
  size = rad * 1.15
  if text.isascii():
    _font_cache.setdefault("hebo", fitz.Font("hebo"))
    runs = [(text, ("hebo", None, _font_cache["hebo"]))]
  else:
    runs = text_runs(text, True)  # 中文球號改用系統字型
  width = _runs_length(runs, size)
  if width > rad * BALLOON_TEXT_FILL:
    size *= rad * BALLOON_TEXT_FILL / width
    width = _runs_length(runs, size)
  x = c.x - width / 2
  for run, (fontname, fontfile, font) in runs:
    page.insert_text(fitz.Point(x, c.y + size * 0.36) * derot, run, fontsize=size,
                     fontname=fontname, fontfile=fontfile, color=col, rotate=page.rotation,
                     overlay=True)
    x += font.text_length(run, size)


def draw_marks(page: fitz.Page, marks: list[Mark]):
  for m in sorted(marks, key=lambda m: m.no):
    r = fitz.Rect(m.rect)
    if m.kind == KIND_BALLOON:
      draw_balloon(page, m)
      continue
    if m.kind == KIND_STAMP:
      _draw_stamp(page, r, m.status)
    elif m.kind == KIND_TEXT:
      _draw_text(page, r, m)
    else:
      _draw_box(page, r, m.status, ellipse=m.kind == KIND_ELLIPSE)
    _draw_label(page, r, m)


def bookmark_title(m: Mark) -> str:
  status = "" if m.status == STATUS_NONE else f" {STATUS_LABELS[m.status]}"
  title = f"#{m.no}{status} {KIND_LABELS.get(m.kind, '')}"
  s = m.summary()
  return f"{title}：{s[:60]}" if s else title


BOOKMARK_VIEW_PX = (900, 650)  # 假設的閱讀器可視範圍，用來決定書籤的放大倍率
BOOKMARK_MIN_PT = 120
BOOKMARK_MAX_ZOOM = 8.0


def bookmark_dest(disp: fitz.Rect, out_page: int) -> dict:
  """跳到標記並放大：以標記為中心、約 4 倍標記大小的範圍填滿畫面（座標為顯示方向）。"""
  w = max(disp.width * 4, BOOKMARK_MIN_PT)
  h = max(disp.height * 4, BOOKMARK_MIN_PT)
  zoom = min(BOOKMARK_VIEW_PX[0] / w, BOOKMARK_VIEW_PX[1] / h)
  zoom = min(max(zoom, 1.0), BOOKMARK_MAX_ZOOM)
  vw, vh = BOOKMARK_VIEW_PX[0] / zoom, BOOKMARK_VIEW_PX[1] / zoom
  cx, cy = (disp.x0 + disp.x1) / 2, (disp.y0 + disp.y1) / 2
  return {"kind": fitz.LINK_GOTO, "page": out_page,
          "to": fitz.Point(max(cx - vw / 2, 0), max(cy - vh / 2, 0)), "zoom": zoom}


def build_toc(doc: fitz.Document, marks: list[Mark], page_map: dict[int, int]) -> list:
  """page_map：原始頁碼 → 輸出文件頁碼（0 起算）。"""
  toc = []
  for src in sorted(page_map):
    on_page = sorted((m for m in marks if m.page == src), key=lambda m: m.no)
    if not on_page:
      continue
    out = page_map[src]
    toc.append([1, f"第 {src + 1} 頁（{len(on_page)} 個標記）", out + 1])
    page = doc[out]
    for m in on_page:
      disp = (fitz.Rect(m.rect) * page.rotation_matrix).normalize()
      toc.append([2, bookmark_title(m), out + 1, bookmark_dest(disp, out)])
  return toc


def build_marked_document(drawing: DrawingDocument, marks: list[Mark], pages: list[int],
                          enhanced: bool) -> fitz.Document:
  doc = drawing.fresh_copy(enhanced)
  for pno in pages:
    draw_marks(doc[pno], [m for m in marks if m.page == pno])
  if len(pages) != doc.page_count:
    doc.select(pages)
  page_map = {src: i for i, src in enumerate(pages)}
  doc.set_toc(build_toc(doc, marks, page_map))
  return doc


def save_pdf(drawing: DrawingDocument, marks: list[Mark], pages: list[int], enhanced: bool,
             out_path: str | Path):
  if Path(out_path).resolve() == drawing.path.resolve():
    raise ValueError("不能覆蓋原始圖面，請換一個檔名。")
  doc = build_marked_document(drawing, marks, pages, enhanced)
  if any(m.kind == KIND_TEXT and m.page in pages for m in marks):
    try:
      doc.subset_fonts()  # 只保留用到的字，否則嵌入完整的中文字型會多出 20MB 以上
    except Exception:
      pass
  tmp = f"{out_path}.tmp"
  doc.save(tmp, garbage=3, deflate=True)
  doc.close()
  os.replace(tmp, out_path)


def _page_image(page: fitz.Page, dpi: int) -> np.ndarray:
  pix = page.get_pixmap(dpi=dpi, alpha=False, colorspace=fitz.csRGB)
  a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3]
  return a.reshape(pix.height, pix.width, 3)


def render_images(drawing: DrawingDocument, marks: list[Mark], pages: list[int], enhanced: bool,
                  dpi: int) -> list[np.ndarray]:
  doc = build_marked_document(drawing, marks, pages, enhanced)
  try:
    return [_page_image(p, dpi).copy() for p in doc]
  finally:
    doc.close()


def stitch_vertical(images: list[np.ndarray], gap: int = STITCH_GAP_PX) -> np.ndarray:
  w = max(i.shape[1] for i in images)
  h = sum(i.shape[0] for i in images) + gap * (len(images) - 1)
  if w * h > MAX_STITCH_PIXELS:
    raise ValueError(f"合併後的圖片太大（{w}×{h}），請降低解析度或改存成多個檔案。")
  out = np.full((h, w, 3), 255, np.uint8)
  y = 0
  for img in images:
    x = (w - img.shape[1]) // 2
    out[y:y + img.shape[0], x:x + img.shape[1]] = img
    y += img.shape[0] + gap
  return out


def save_png(img: np.ndarray, out_path: str | Path):
  img = np.ascontiguousarray(img)
  pix = fitz.Pixmap(fitz.csRGB, img.shape[1], img.shape[0], img.tobytes(), False)
  pix.set_dpi(150, 150)
  pix.save(str(out_path))


def estimate_pixels(drawing: DrawingDocument, pages: list[int], dpi: int) -> int:
  total = 0
  for p in pages:
    r = drawing.page_rect(p)
    total += math.ceil(r.width / 72 * dpi) * math.ceil(r.height / 72 * dpi)
  return total
