import math
from datetime import date


def validate_no_rm(no_rm):
    return (
        isinstance(no_rm, str)
        and no_rm.startswith("RM")
        and len(no_rm) >= 9
        and no_rm[2:].isascii()
        and no_rm[2:].isdigit()
    )


def validate_nik(nik):
    return len(nik) == 16 and nik.isascii() and nik.isdigit()


def validate_bpjs(bpjs):
    return bpjs == "" or (len(bpjs) == 13 and bpjs.isascii() and bpjs.isdigit())


def validate_soap(tekanan):
    try:
        nilai = float(str(tekanan).replace(",", "."))
        if not math.isfinite(nilai):
            return "Tekanan darah sistolik harus berupa angka."
        if nilai < 70 or nilai > 250:
            return "Tekanan darah sistolik harus dalam rentang 70-250 mmHg."
        return None
    except (TypeError, ValueError):
        return "Tekanan darah sistolik harus berupa angka."


def validate_tanggal_lahir(text):
    try:
        lahir = date.fromisoformat(text)
    except (TypeError, ValueError):
        return "Format tanggal lahir harus YYYY-MM-DD."
    if lahir > date.today():
        return "Tanggal lahir tidak boleh di masa depan."
    return None


def validate_range(text, minimum, maximum, label):
    try:
        nilai = float(str(text).replace(",", "."))
    except (TypeError, ValueError):
        return f"{label} harus berupa angka."
    if not math.isfinite(nilai):
        return f"{label} harus berupa angka."
    if nilai < minimum or nilai > maximum:
        return f"{label} harus dalam rentang {minimum}-{maximum}."
    return None
