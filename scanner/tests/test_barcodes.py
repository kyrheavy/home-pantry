import pytest

from app.barcodes import valid


@pytest.mark.parametrize("code,ok", [
    ("036000291452", True), ("4006381333931", True), ("96385074", True),
    ("04252614", True), ("036000291453", False), ("04252615", False),
    ("abc", False), ("", False), ("1" * 20, False), ("０36000291452", False),
    ("036000291452\n", False),
])
def test_check_digit(code, ok):
    assert valid(code) is ok
