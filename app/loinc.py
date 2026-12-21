import re
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


_LOINC_CODE_PATTERN = re.compile(r"[0-9]+-[0-9]+")
_LOINC_TITLE_PATTERN = re.compile(r"^LOINC\s*-\s*LOINC\s+([0-9]+-[0-9]+)\s+(.+)$")


LAB_TEST_CATALOG = (
    ("718-7", "Hemoglobin [Mass/volume] in Blood", "Hematologi", "Darah utuh", "Hematology analyzer", "g/dL", "12.0-16.0 g/dL"),
    ("789-8", "Erythrocytes [#/volume] in Blood", "Hematologi", "Darah utuh", "Hematology analyzer", "10^6/uL", "4.0-5.5 10^6/uL"),
    ("787-2", "Leukocytes [#/volume] in Blood", "Hematologi", "Darah utuh", "Hematology analyzer", "10^3/uL", "4.0-11.0 10^3/uL"),
    ("4544-3", "Hematocrit [Volume Fraction] of Blood", "Hematologi", "Darah utuh", "Hematology analyzer", "%", "36-46%"),
    ("785-6", "MCH [Entitic mass] by Automated count", "Hematologi", "Darah utuh", "Hematology analyzer", "pg", "27-33 pg"),
    ("2160-0", "Creatinine [Mass/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "mg/dL", "0.7-1.3 mg/dL"),
    ("2345-7", "Glucose [Mass/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "mg/dL", "70-99 mg/dL"),
    ("2093-3", "Cholesterol [Mass/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "mg/dL", "<200 mg/dL"),
    ("2571-8", "Triglyceride [Mass/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "mg/dL", "<150 mg/dL"),
    ("1920-8", "Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "U/L", "10-40 U/L"),
    ("1742-6", "Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "U/L", "7-56 U/L"),
    ("1975-2", "Bilirubin.total [Mass/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "mg/dL", "0.1-1.2 mg/dL"),
    ("2951-2", "Sodium [Moles/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Ion-selective electrode", "mmol/L", "135-145 mmol/L"),
    ("2823-3", "Potassium [Moles/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Ion-selective electrode", "mmol/L", "3.5-5.1 mmol/L"),
    ("6298-0", "Calcium [Mass/volume] in Blood", "Kimia Klinik", "Darah utuh", "Ion-selective electrode", "mg/dL", "8.5-10.5 mg/dL"),
    ("94500-6", "SARS-CoV-2 RNA [Presence] in Respiratory specimen by NAA with probe detection", "Mikrobiologi", "Respiratory specimen", "NAA with probe detection", "Qualitative", "Negative"),
    ("5778-6", "Color of Urine", "Urinalisis", "Urine", "Dipstick and microscopy", "Qualitative", "Negative"),
    ("3094-0", "Urea nitrogen [Mass/volume] in Serum or Plasma", "Kimia Klinik", "Serum", "Spectrophotometry", "mg/dL", "7-20 mg/dL"),
)


class LoincVerificationError(ValueError):
    pass


class _LoincPageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self.headings = []
        self._active_element = None
        self._current_heading = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._active_element = "title"
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._active_element = "heading"
            self._current_heading = []

    def handle_endtag(self, tag):
        if tag == "title" and self._active_element == "title":
            self._active_element = None
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            if self._active_element == "heading":
                heading = " ".join("".join(self._current_heading).split())
                if heading:
                    self.headings.append(heading)
            self._active_element = None

    def handle_data(self, data):
        if self._active_element == "title":
            self.title_parts.append(data)
        elif self._active_element == "heading":
            self._current_heading.append(data)


def verify_loinc_code(code):
    code = str(code or "").strip()
    if not _LOINC_CODE_PATTERN.fullmatch(code):
        raise LoincVerificationError("Format kode LOINC tidak valid.")

    url = f"https://loinc.org/{code}/"
    request = Request(
        url,
        headers={"User-Agent": "SiRaJa-RME/1.0 (LOINC code verification)"},
    )
    try:
        with urlopen(request, timeout=5) as response:
            if (
                response.status != 200
                or urlparse(response.geturl()).hostname != "loinc.org"
            ):
                raise LoincVerificationError(
                    "Katalog resmi LOINC tidak dapat memverifikasi kode tersebut."
                )
            content = response.read(1_000_001)
    except HTTPError as error:
        if error.code == 404:
            raise LoincVerificationError(
                f"Kode LOINC {code} tidak ditemukan pada katalog resmi."
            ) from error
        raise LoincVerificationError(
            "Katalog resmi LOINC gagal diakses; kode tidak disimpan."
        ) from error
    except (TimeoutError, URLError, OSError) as error:
        raise LoincVerificationError(
            "Katalog resmi LOINC gagal diakses; kode tidak disimpan."
        ) from error

    if len(content) > 1_000_000:
        raise LoincVerificationError(
            "Respons katalog resmi LOINC terlalu besar untuk diverifikasi."
        )

    parser = _LoincPageParser()
    parser.feed(content.decode("utf-8", errors="replace"))

    title_match = _LOINC_TITLE_PATTERN.fullmatch(
        " ".join("".join(parser.title_parts).split())
    )
    if not title_match or title_match.group(1) != code:
        raise LoincVerificationError(
            f"Kode LOINC {code} tidak ditemukan pada katalog resmi."
        )

    if "active" not in {heading.casefold() for heading in parser.headings}:
        raise LoincVerificationError(
            f"Kode LOINC {code} tidak berstatus aktif pada katalog resmi."
        )

    return title_match.group(2).strip()
