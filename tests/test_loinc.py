from urllib.error import URLError

import pytest

from app.loinc import LoincVerificationError, verify_loinc_code


class FakeLoincResponse:
    status = 200

    def __init__(self, content):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def geturl(self):
        return "https://loinc.org/718-7/"

    def read(self, _limit):
        return self.content


def test_verifies_active_code_and_reads_official_name(monkeypatch):
    from app import loinc

    page = (
        b"<title>LOINC - LOINC 718-7 Hemoglobin [Mass/volume] in Blood</title>"
        b"<h1>718-7</h1><h1>Hemoglobin [Mass/volume] in Blood</h1>"
        b"<h2>Active</h2>"
    )
    monkeypatch.setattr(
        loinc,
        "urlopen",
        lambda request, timeout: (
            FakeLoincResponse(page)
            if request.full_url == "https://loinc.org/718-7/" and timeout == 5
            else pytest.fail("unexpected LOINC request")
        ),
    )

    assert verify_loinc_code("718-7") == "Hemoglobin [Mass/volume] in Blood"


def test_rejects_inactive_code(monkeypatch):
    from app import loinc

    page = (
        b"<title>LOINC - LOINC 718-7 Hemoglobin [Mass/volume] in Blood</title>"
        b"<h2>Deprecated</h2>"
    )
    monkeypatch.setattr(
        loinc, "urlopen", lambda *_args, **_kwargs: FakeLoincResponse(page)
    )

    with pytest.raises(LoincVerificationError, match="tidak berstatus aktif"):
        verify_loinc_code("718-7")


def test_fails_closed_when_official_catalog_is_unavailable(monkeypatch):
    from app import loinc

    def offline(*_args, **_kwargs):
        raise URLError("offline")

    monkeypatch.setattr(loinc, "urlopen", offline)

    with pytest.raises(LoincVerificationError, match="gagal diakses"):
        verify_loinc_code("718-7")


def test_rejects_invalid_code_before_network_call(monkeypatch):
    from app import loinc

    monkeypatch.setattr(
        loinc, "urlopen", lambda *_args, **_kwargs: pytest.fail("network must not be used")
    )

    with pytest.raises(LoincVerificationError, match="Format kode"):
        verify_loinc_code("NOT-LOINC")
