import pymupdf as fitz
import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import PatternFill

from app.inspection import pdf_sheet, xlsx_builtin, xlsx_template
from app.inspection.export import (TEMPLATE_MAPPING, TEMPLATE_PLACEHOLDER, ExportOptions, export)
from app.inspection.sheet import Figure, InspectionSheet, build_items
from app.inspection.tolerance import parse
from app.marks.model import KIND_BALLOON, Mark

SPECS = ["30 ±0.1", "Ø20 h6 0 -0.013", "8 P9 -0.015 -0.051", "Ra 0.8", "0.02 A-B"]


def _figure() -> Figure:
  pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 200, 100), False)
  pix.clear_with(200)
  return Figure(0, pix.tobytes("png"), 200, 100)


def _sheet(n=5, measure_count=3, figure=True) -> InspectionSheet:
  marks = [Mark(page=0, kind=KIND_BALLOON, rect=[0, 0, 10, 10],
                insp={**parse(SPECS[i % len(SPECS)]).to_insp(), "seq": i + 1}) for i in range(n)]
  return InspectionSheet(header={"dwg_no": "DWG-001", "part_name": "傳動軸", "rev": "A"},
                         items=build_items(marks), figures=[_figure()] if figure else [],
                         measure_count=measure_count, file_name="DWG-001.pdf")


def test_builtin_xlsx(tmp_path):
  path = tmp_path / "b.xlsx"
  xlsx_builtin.write(_sheet(measure_count=4), path)
  ws = load_workbook(path).active
  values = [[c.value for c in row] for row in ws.iter_rows()]
  head = next(r for r in values if r[0] == "項次")
  assert [h for h in head if h and h.startswith("量測")] == ["量測 1", "量測 2", "量測 3", "量測 4"]
  start = values.index(head) + 2
  first = ws[start]
  assert first[0].value == 1 and first[5].value == 30.0
  assert str(first[8].value).startswith("=IF(")  # 上限為公式
  assert any("DWG-001" == c.value for row in ws.iter_rows() for c in row)
  assert len(ws._images) == 1


def test_builtin_pdf_paginates(tmp_path):
  path = tmp_path / "b.pdf"
  pdf_sheet.write(_sheet(n=60), path)
  doc = fitz.open(path)
  assert doc.page_count >= 2
  text = "".join(p.get_text() for p in doc)
  assert "DWG-001" in text and "19.987" in text and "項次" in doc[1].get_text()


def _placeholder_template(path):
  wb = Workbook()
  ws = wb.active
  ws["A1"] = "圖號：{{圖號}}　版本：{{版本}}"
  for col, token in zip("ABCEFG", ["{{項次}}", "{{尺寸}}", "{{上公差}}", "{{下公差}}", "{{上限}}",
                                    "{{量測1}}"]):
    ws[f"{col}3"] = token
  ws.merge_cells("C3:D3")
  ws.conditional_formatting.add("G3:G3", FormulaRule(formula=["$G3>$F3"],
                                                     fill=PatternFill("solid", fgColor="FF0000")))
  ws["A4"] = "簽名"
  ws["A5"] = "{{圖示}}"
  ws.merge_cells("A5:G10")
  wb.save(path)


def test_placeholder_template_inserts_rows(tmp_path):
  tpl = tmp_path / "t.xlsx"
  _placeholder_template(tpl)
  info = xlsx_template.scan_placeholders(tpl)
  assert (info.item_row, info.measure_count, info.has_figure) == (3, 1, True)
  out = tmp_path / "o.xlsx"
  xlsx_template.fill_placeholders(tpl, _sheet(), out)
  ws = load_workbook(out).active
  assert ws["A1"].value == "圖號：DWG-001　版本：A"
  assert [ws[f"A{r}"].value for r in range(3, 8)] == [1, 2, 3, 4, 5]
  assert ws["B3"].value == 30.0 and ws["C3"].value == 0.1
  assert ws["G3"].value is None
  assert ws["A8"].value == "簽名"
  merged = {str(r) for r in ws.merged_cells.ranges}
  assert {"C3:D3", "C7:D7", "A9:G14"} <= merged
  cf = [str(r.sqref) for r in ws.conditional_formatting]
  assert cf == ["G3:G7"]
  assert len(ws._images) == 1 and ws._images[0].anchor._from.row >= 8


def _record_template(path, rows=3):
  """仿「日生產品管記錄表」：表頭、合併的圖示區、上下限公式、超限條件格式、簽名列。"""
  wb = Workbook()
  ws = wb.active
  ws.title = "記錄表"
  ws["A1"] = "工程名稱："
  ws["A2"] = "量測尺寸圖示"
  ws.merge_cells("A3:H6")
  for col, text in zip("ABCEGH", ["項次", "尺寸", "上公差", "下公差", "上限", "量測值"]):
    ws[f"{col}7"] = text
  ws["F7"] = "下限"
  first = 8
  for r in range(first, first + rows):
    ws[f"A{r}"] = r - first + 1
    ws[f"B{r}"] = 99
    ws[f"G{r}"] = f'=IF(B{r}="","",B{r}+C{r})'
    ws[f"F{r}"] = f'=IF(B{r}="","",B{r}+E{r})'
    ws.merge_cells(f"C{r}:D{r}")
  last = first + rows - 1
  ws.conditional_formatting.add(f"H{first}:H{last}", FormulaRule(
    formula=[f"AND(ISNUMBER($H{first}),$H{first}>$G{first})"],
    fill=PatternFill("solid", fgColor="FF0000")))
  ws[f"A{last + 1}"] = "簽名"
  ws.print_area = f"A1:H{last + 1}"
  wb.save(path)


def test_guess_and_fill_mapping(tmp_path):
  tpl = tmp_path / "rec.xlsx"
  _record_template(tpl)
  m = xlsx_template.guess_mapping(tpl)
  assert m["items"]["first_row"] == 8 and m["items"]["last_row"] == 10
  assert m["items"]["columns"] == {"seq": "A", "nominal": "B", "upper": "C", "lower": "E"}
  assert m["items"]["measure_columns"] == ["H"]
  assert m["figure"] == "A3:H6"
  assert m["header"] == {"A1": "工程名稱：{圖號}"}

  out = tmp_path / "o.xlsx"
  xlsx_template.fill_mapping(tpl, m, _sheet(n=5), out)
  ws = load_workbook(out).active
  assert ws["A1"].value == "工程名稱：DWG-001"
  assert [ws[f"A{r}"].value for r in range(8, 13)] == [1, 2, 3, 4, 5]
  assert ws["B10"].value == 8.0 and ws["B12"].value is None  # 第 5 項是幾何公差，範例值 99 要清掉
  assert ws["G12"].value == '=IF(B12="","",B12+C12)'
  assert ws["A13"].value == "簽名"
  assert "C12:D12" in {str(r) for r in ws.merged_cells.ranges}
  assert [str(r.sqref) for r in ws.conditional_formatting] == ["H8:H12"]
  assert ws.print_area.endswith("$H$13")
  assert len(ws._images) == 1


def test_mapping_clears_unused_sample_rows(tmp_path):
  tpl = tmp_path / "rec.xlsx"
  _record_template(tpl, rows=6)
  out = tmp_path / "o.xlsx"
  xlsx_template.fill_mapping(tpl, xlsx_template.guess_mapping(tpl), _sheet(n=2), out)
  ws = load_workbook(out).active
  assert ws["B9"].value is not None and ws["B10"].value is None and ws["A10"].value is None
  assert ws["G10"].value.startswith("=IF(")  # 公式保留


def test_mapping_validation():
  bad = {"items": {"first_row": 0, "columns": {"seq": "1A"}}, "figure": "A3-H6"}
  assert len(xlsx_template.validate_mapping(bad)) == 3


def test_export_template_pdf_falls_back_without_excel(tmp_path, monkeypatch):
  from app.inspection import excel_pdf
  monkeypatch.setattr(excel_pdf, "excel_available", lambda: False)
  tpl = tmp_path / "t.xlsx"
  _placeholder_template(tpl)
  opts = ExportOptions(template_kind=TEMPLATE_PLACEHOLDER, template_path=str(tpl),
                       xlsx_path=str(tmp_path / "o.xlsx"), pdf_path=str(tmp_path / "o.pdf"))
  notes = export(_sheet(), opts)
  assert notes and (tmp_path / "o.xlsx").exists() and (tmp_path / "o.pdf").exists()


def test_export_reports_bad_mapping(tmp_path):
  tpl = tmp_path / "rec.xlsx"
  _record_template(tpl)
  opts = ExportOptions(template_kind=TEMPLATE_MAPPING, template_path=str(tpl),
                       mapping={"items": {"first_row": 0}}, xlsx_path=str(tmp_path / "o.xlsx"))
  with pytest.raises(xlsx_template.TemplateError):
    export(_sheet(), opts)
  assert not (tmp_path / "o.xlsx").exists()
