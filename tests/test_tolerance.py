from decimal import Decimal as D

from app.inspection.tolerance import (SRC_BASIC, SRC_EXPLICIT, SRC_FIT, SRC_GENERAL, TYPE_DIM,
                                      TYPE_GDT, TYPE_ROUGH, dec, display_spec, general_class,
                                      limits, parse)


def _tol(spec):
  return dec(spec.upper), dec(spec.lower)


def _lim(raw, general="m"):
  return limits(parse(raw, general).to_insp())


def test_symmetric():
  s = parse("30 ±0.1")
  assert (s.type, s.nominal, s.tol_source) == (TYPE_DIM, "30", SRC_EXPLICIT)
  assert _tol(s) == (D("0.1"), D("-0.1"))
  assert _lim("30 ±0.1") == (D("30.1"), D("29.9"))


def test_two_line_tolerance_and_zero():
  assert _lim("32 +0.2 0") == (D("32.2"), D("32"))
  assert _lim("26 0 -0.2") == (D("26"), D("25.8"))


def test_quantity_and_diameter():
  s = parse("2-Ø9 +0.2/0 貫穿")
  assert (s.qty, s.prefix, s.nominal) == (2, "Ø", "9")
  assert _tol(s) == (D("0.2"), D("0"))
  assert display_spec(s.to_insp()).startswith("2-Ø9")


def test_fit_code_with_and_without_numbers():
  s = parse("Ø50 H7")
  assert (s.fit, s.tol_source) == ("H7", SRC_FIT)
  assert _tol(s) == (D("0.025"), D("0"))
  s = parse("Ø20 h6 0 -0.013")
  assert (s.fit, s.tol_source) == ("h6", SRC_EXPLICIT)
  assert _tol(s) == (D("0"), D("-0.013"))
  assert not s.warnings
  assert parse("Ø25 h6 +0.1 0").warnings  # 標註與配合代號不符


def test_basic_dimension_has_no_limits():
  s = parse("[15]")
  assert (s.nominal, s.tol_source) == ("15", SRC_BASIC)
  assert limits(s.to_insp()) == (None, None)


def test_general_tolerance():
  s = parse("R6")
  assert (s.prefix, s.tol_source) == ("R", SRC_GENERAL)
  assert _tol(s) == (D("0.5"), D("-0.5"))
  assert _lim("100", "m") == (D("100.3"), D("99.7"))
  assert _lim("100", "f") == (D("100.15"), D("99.85"))
  assert general_class("一般公差 ISO 2768-mK") == "m"


def test_roughness_and_gdt():
  r = parse("Ra 0.8")
  assert (r.type, r.upper) == (TYPE_ROUGH, "0.8")
  g = parse("0.02 A-B")
  assert (g.type, g.upper, g.datum) == (TYPE_GDT, "0.02", "A-B")
  assert g.warnings  # 沒有符號，需要使用者選擇
  g = parse("⌖ Ø0.2 A B")
  assert (g.gdt, g.prefix, g.upper, g.datum) == ("⌖", "Ø", "0.2", "A B")
  assert limits(g.to_insp()) == (D("0.2"), None)


def test_max_is_not_read_as_datums():
  s = parse("10 MAX")
  assert s.type == TYPE_DIM
  assert limits(s.to_insp()) == (D("10"), None)
