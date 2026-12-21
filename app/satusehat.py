"""FHIR R4 mapping previews and process-local SATUSEHAT simulation state."""
import re
from datetime import datetime
from threading import RLock


SIMULATION_OUTCOMES = {
    "pending": "Menunggu",
    "success": "Berhasil",
    "failure": "Gagal",
}

UCUM_UNITS = {
    "mmhg": ("mmHg", "mm[Hg]"),
    "cel": ("Cel", "Cel"),
    "°c": ("Cel", "Cel"),
    "kg": ("kg", "kg"),
    "cm": ("cm", "cm"),
}


class SatusehatSimulationState:
    def __init__(self):
        self._lock = RLock()
        self._outcome = "success"
        self._statuses = {}
        self._history = []

    def configure(self, outcome):
        if outcome not in SIMULATION_OUTCOMES:
            raise ValueError("Hasil simulasi tidak valid.")
        with self._lock:
            self._outcome = outcome

    def outcome(self):
        with self._lock:
            return self._outcome

    def status(self, item_key):
        with self._lock:
            return self._statuses.get(item_key, "Belum Disinkronkan")

    def history(self, role=None):
        with self._lock:
            events = list(reversed(self._history))
        if role and role != "admin":
            events = [event for event in events if event["role"] == role]
        return events

    def simulate(self, item_key, role, item_label, resource_types, actor):
        with self._lock:
            outcome = self._outcome
            timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
            self._append_event(
                item_key, role, item_label, resource_types, actor,
                "Menunggu", timestamp,
            )
            if outcome != "pending":
                self._append_event(
                    item_key, role, item_label, resource_types, actor,
                    SIMULATION_OUTCOMES[outcome], timestamp,
                )
            final_status = SIMULATION_OUTCOMES[outcome]
            self._statuses[item_key] = final_status
            return final_status

    def _append_event(
        self, item_key, role, item_label, resource_types, actor, status, timestamp
    ):
        self._history.append({
            "item_key": item_key,
            "role": role,
            "item_label": item_label,
            "resource_types": list(resource_types),
            "actor": actor,
            "status": status,
            "timestamp": timestamp,
            "message": "Simulasi alur; tidak ada data yang dikirim ke SATUSEHAT.",
        })
        del self._history[:-100]


def _patient_ref(patient_id):
    return {"reference": f"Patient/P-{patient_id}"}


def _encounter_ref(visit_id):
    return {"reference": f"Encounter/E-{visit_id}"}


def _encounter_status(status):
    normalized = str(status or "").strip().casefold()
    if normalized in {"finished", "selesai"}:
        return "finished"
    if normalized in {"initial_exam", "triage", "triase"}:
        return "triaged"
    if normalized in {"planned", "antre", "menunggu"}:
        return "planned"
    if normalized in {"cancelled", "dibatalkan"}:
        return "cancelled"
    return "in-progress"


def patient_resource(patient):
    resource = {
        "resourceType": "Patient",
        "id": f"P-{patient['id']}",
        "identifier": [{
            "system": "https://siraja-rme.local/identifier/no-rm",
            "value": str(patient["no_rm"]),
        }],
        "name": [{"text": str(patient["nama"])}],
    }
    if patient.get("tanggal_lahir"):
        resource["birthDate"] = str(patient["tanggal_lahir"])
    gender = str(patient.get("jenis_kelamin") or "").strip().casefold()
    if gender in {"laki-laki", "laki laki", "male", "l"}:
        resource["gender"] = "male"
    elif gender in {"perempuan", "female", "p"}:
        resource["gender"] = "female"
    elif gender in {"other", "lainnya"}:
        resource["gender"] = "other"
    elif gender in {"unknown", "tidak diketahui"}:
        resource["gender"] = "unknown"
    return resource


def allergy_resource(patient):
    allergy_type = str(patient.get("allergy_type") or "").strip().casefold()
    if allergy_type not in {"drug", "food", "other", "none"}:
        return None

    resource = {
        "resourceType": "AllergyIntolerance",
        "id": f"ALG-{patient['id']}",
        "patient": _patient_ref(patient["id"]),
        "code": {
            "text": (
                str(patient.get("allergy_details") or "").strip()
                if allergy_type != "none"
                else "Tidak ada alergi (sesuai data rekam medis)"
            )
        },
    }
    category = {
        "drug": "medication",
        "food": "food",
    }.get(allergy_type)
    if category:
        resource["category"] = [category]
    return resource


def encounter_resource(visit):
    resource = {
        "resourceType": "Encounter",
        "id": f"E-{visit['id']}",
        "status": _encounter_status(visit.get("status")),
        "class": {
            "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
            "code": "AMB",
            "display": "ambulatory",
        },
        "subject": _patient_ref(visit["pasien_id"]),
        "period": {"start": str(visit["tanggal"])},
    }
    if visit.get("keluhan"):
        resource["reasonCode"] = [{"text": str(visit["keluhan"])}]
    if visit.get("doctor_name"):
        resource["participant"] = [{
            "individual": {"display": str(visit["doctor_name"])}
        }]
    return resource


def condition_resource(diagnosis, visit):
    return {
        "resourceType": "Condition",
        "id": f"C-{diagnosis['id']}",
        "code": {"coding": [{
            "system": "http://hl7.org/fhir/sid/icd-10",
            "code": str(diagnosis["kode_icd"]),
            "display": str(diagnosis["nama_diagnosis"]),
        }]},
        "subject": _patient_ref(visit["pasien_id"]),
        "encounter": _encounter_ref(visit["id"]),
    }


def _observation(
    observation_id, visit, code, display, value, unit=None, category=None
):
    resource = {
        "resourceType": "Observation",
        "id": observation_id,
        "status": "final",
        "code": code,
        "subject": _patient_ref(visit["pasien_id"]),
        "encounter": _encounter_ref(visit["id"]),
        "effectiveDateTime": str(
            visit.get("exam_date") or visit.get("tanggal")
        ),
    }
    if category:
        resource["category"] = [{
            "coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                "code": category,
            }]
        }]
    if unit:
        unit_display, unit_code = UCUM_UNITS.get(
            str(unit).strip().casefold(), (str(unit), None)
        )
        quantity = {"value": value, "unit": unit_display}
        if unit_code:
            quantity["system"] = "http://unitsofmeasure.org"
            quantity["code"] = unit_code
        resource["valueQuantity"] = quantity
    else:
        resource["valueString"] = str(value)
    return resource


def examination_observation_resource(observation, visit):
    code = str(observation.get("loinc_code") or "").strip()
    display = str(observation.get("nama_pemeriksaan") or "").strip()
    value = observation.get("nilai")
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = str(value)
    return _observation(
        f"OBS-{observation['id']}",
        visit,
        (
            {"coding": [{
                "system": "http://loinc.org",
                "code": code,
                "display": display,
            }]}
            if code
            else {"text": display}
        ),
        display,
        value,
        observation.get("satuan"),
        "vital-signs",
    )


def triage_observation_resources(visit):
    details = visit.get("triage_details") or {}
    resources = []
    vital_fields = (
        ("temperature", "Suhu", "8310-5", "Suhu tubuh", "Cel"),
        ("weight", "Berat", "29463-7", "Berat badan", "kg"),
        ("height", "Tinggi", "8302-2", "Tinggi badan", "cm"),
    )
    for field, _, code, display, unit in vital_fields:
        value = details.get(field)
        if value:
            match = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
            parsed = float(match.group(0).replace(",", ".")) if match else str(value)
            resources.append(_observation(
                f"OBS-TRIAGE-{visit['id']}-{code}",
                visit,
                {"coding": [{
                    "system": "http://loinc.org",
                    "code": code,
                    "display": display,
                }]},
                display,
                parsed,
                unit,
                "vital-signs",
            ))

    blood_pressure = details.get("blood_pressure")
    if blood_pressure:
        match = re.search(
            r"(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)",
            str(blood_pressure),
        )
        if match:
            for value, code, display in (
                (match.group(1), "8480-6", "Tekanan darah sistolik"),
                (match.group(2), "8462-4", "Tekanan darah diastolik"),
            ):
                resources.append(_observation(
                    f"OBS-TRIAGE-{visit['id']}-{code}",
                    visit,
                    {"coding": [{
                        "system": "http://loinc.org",
                        "code": code,
                        "display": display,
                    }]},
                    display,
                    float(value.replace(",", ".")),
                    "mmHg",
                    "vital-signs",
                ))
        else:
            resources.append(_observation(
                f"OBS-TRIAGE-{visit['id']}-BP",
                visit,
                {"text": "Tekanan darah"},
                "Tekanan darah",
                blood_pressure,
                category="vital-signs",
            ))

    for field, display in (
        ("physical_exam", "Pemeriksaan fisik"),
        ("smoking", "Status merokok"),
    ):
        value = details.get(field)
        if value:
            resources.append(_observation(
                f"OBS-TRIAGE-{visit['id']}-{field}",
                visit,
                {"text": display},
                display,
                value,
            ))
    return resources


def clinical_impression_resource(visit):
    if not visit.get("assessment"):
        return None
    return {
        "resourceType": "ClinicalImpression",
        "id": f"CI-{visit['id']}",
        "status": (
            "completed"
            if _encounter_status(visit.get("status")) == "finished"
            else "in-progress"
        ),
        "subject": _patient_ref(visit["pasien_id"]),
        "encounter": _encounter_ref(visit["id"]),
        "date": str(visit.get("exam_date") or visit["tanggal"]),
        "summary": str(visit["assessment"]),
    }


def nutrition_care_plan_resource(visit):
    if not visit.get("plan"):
        return None
    return {
        "resourceType": "CarePlan",
        "id": f"CP-GZI-{visit['id']}",
        "status": (
            "completed"
            if _encounter_status(visit.get("status")) == "finished"
            else "active"
        ),
        "intent": "plan",
        "category": [{"text": "Intervensi gizi"}],
        "subject": _patient_ref(visit["pasien_id"]),
        "encounter": _encounter_ref(visit["id"]),
        "period": {"start": str(visit["tanggal"])},
        "description": str(visit["plan"]),
    }


def laboratory_resources(order, visit):
    order_id = order["id"]
    service_request = {
        "resourceType": "ServiceRequest",
        "id": f"SR-{order_id}",
        "status": "completed" if order["status"] == "selesai" else "active",
        "intent": "order",
        "code": {"coding": [{
            "system": "http://loinc.org",
            "code": str(order["loinc_code"]),
            "display": str(order["nama_pemeriksaan"]),
        }]},
        "subject": _patient_ref(visit["pasien_id"]),
        "encounter": _encounter_ref(visit["id"]),
        "requester": {"display": str(order["requested_by"])},
        "authoredOn": str(order["requested_at"]),
    }
    resources = [service_request]
    specimen_id = order.get("specimen_id")
    if specimen_id is not None:
        specimen_ref = {"reference": f"Specimen/SP-{specimen_id}"}
        service_request["specimen"] = [specimen_ref]
        resources.append({
            "resourceType": "Specimen",
            "id": f"SP-{specimen_id}",
            "status": "available" if order["specimen_status"] == "tersedia" else "unavailable",
            "type": {"text": str(order["spesimen"])},
            "subject": _patient_ref(visit["pasien_id"]),
            "request": [{"reference": f"ServiceRequest/SR-{order_id}"}],
            "identifier": [{
                "system": "https://siraja-rme.local/specimen",
                "value": str(order["specimen_identifier"]),
            }],
        })
    if order["status"] != "selesai":
        return resources

    observation = {
        "resourceType": "Observation",
        "id": f"OBS-LAB-{order_id}",
        "status": "final",
        "category": [{"coding": [{
            "system": "http://terminology.hl7.org/CodeSystem/observation-category",
            "code": "laboratory",
        }]}],
        "code": service_request["code"],
        "subject": _patient_ref(visit["pasien_id"]),
        "encounter": _encounter_ref(visit["id"]),
        "basedOn": [{"reference": f"ServiceRequest/SR-{order_id}"}],
        "effectiveDateTime": str(order["performed_at"] or order["requested_at"]),
        "performer": [{"display": str(order["performed_by"])}],
    }
    if specimen_id is not None:
        observation["specimen"] = {"reference": f"Specimen/SP-{specimen_id}"}
    if order.get("result_numeric") is not None:
        value = float(order["result_numeric"])
        unit = str(order.get("unit") or "")
        unit_display, unit_code = UCUM_UNITS.get(
            unit.strip().casefold(), (unit, None)
        )
        quantity = {"value": value, "unit": unit_display}
        if unit_code:
            quantity["system"] = "http://unitsofmeasure.org"
            quantity["code"] = unit_code
        observation["valueQuantity"] = quantity
    elif order.get("result_text"):
        observation["valueString"] = str(order["result_text"])
    resources.extend([
        observation,
        {
            "resourceType": "DiagnosticReport",
            "id": f"DR-{order_id}",
            "status": "final",
            "code": service_request["code"],
            "subject": _patient_ref(visit["pasien_id"]),
            "encounter": _encounter_ref(visit["id"]),
            "basedOn": [{"reference": f"ServiceRequest/SR-{order_id}"}],
            "effectiveDateTime": str(order["performed_at"] or order["requested_at"]),
            "issued": str(order["performed_at"] or order["requested_at"]),
            "performer": [{"display": str(order["performed_by"])}],
            "result": [{"reference": f"Observation/OBS-LAB-{order_id}"}],
        },
    ])
    return resources
