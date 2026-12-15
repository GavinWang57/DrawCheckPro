from decimal import Decimal

import pytest

from app.inspection.iso286 import is_fit_code, limits


@pytest.mark.parametrize("size, code, upper, lower", [
  (20, "h6", "0", "-0.013"),
  (25, "k6", "0.015", "0.002"),
  (8, "P9", "-0.015", "-0.051"),
  (50, "H7", "0.025", "0"),
  (80, "h7", "0", "-0.030"),
  (40, "p6", "0.042", "0.026"),
  (25, "H7", "0.021", "0"),
  (6, "H7", "0.012", "0"),
  (25, "g6", "-0.007", "-0.020"),
  (25, "f7", "-0.020", "-0.041"),
  (25, "JS7", "0.010", "-0.010"),
  (25, "K7", "0.006", "-0.015"),
  (25, "N7", "-0.007", "-0.028"),
  (40, "G7", "0.034", "0.009"),
])
def test_limits(size, code, upper, lower):
  assert limits(Decimal(size), code) == (Decimal(upper), Decimal(lower))


def test_is_fit_code():
  assert is_fit_code("h6") and is_fit_code("JS7") and is_fit_code("P9")
  assert not is_fit_code("abc")
