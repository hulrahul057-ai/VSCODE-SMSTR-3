import pytest

from app.services import validate_nik, validate_no_rm, validate_soap, validate_tanggal_lahir


@pytest.mark.parametrize("no_rm", ["RM0000001", "RM9999999"])
def test_no_rm_valid(no_rm):
    assert validate_no_rm(no_rm)


@pytest.mark.parametrize("no_rm", ["RM123", "00000001", "RMABCDEFG"])
def test_no_rm_invalid(no_rm):
    assert not validate_no_rm(no_rm)


def test_nik_valid():
    assert validate_nik("3174010101000001")


@pytest.mark.parametrize("nik", [
    "123456789012345X",
    "999912",
    "3174010101AB0001",
    "٣١٧٤٠١٠١٠١٠٠٠٠٠١",
])
def test_nik_invalid(nik):
    assert not validate_nik(nik)


@pytest.mark.parametrize("nilai", ["70", "120", "250", "120,5"])
def test_sistolik_valid(nilai):
    assert validate_soap(nilai) is None


@pytest.mark.parametrize("nilai", ["69", "251", "abc", "nan"])
def test_sistolik_invalid(nilai):
    assert validate_soap(nilai) is not None


def test_tanggal_lahir_future_ditolak():
    assert validate_tanggal_lahir("2999-01-01") is not None
