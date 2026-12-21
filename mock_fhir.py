from flask import Flask, jsonify, request

app = Flask(__name__)
TOKEN = "token-praktikum-123"
patients = {}

@app.post("/oauth2/v1/accesstoken")
def token():
    if request.args.get("grant_type") != "client_credentials":
        return jsonify(resourceType="OperationOutcome", issue=[
            {"severity": "error", "code": "invalid", "diagnostics": "grant_type harus client_credentials"}
        ]), 400
    if request.form.get("client_id") != "praktikum-id" or request.form.get("client_secret") != "praktikum-rahasia":
        return jsonify(resourceType="OperationOutcome", issue=[
            {"severity": "error", "code": "security", "diagnostics": "client_id atau client_secret salah"}
        ]), 401
    return jsonify(access_token=TOKEN, token_type="Bearer", expires_in="3599")

@app.post("/fhir-r4/v1/Patient")
def create_patient():
    if request.headers.get("Authorization") != f"Bearer {TOKEN}":
        return jsonify(resourceType="OperationOutcome", issue=[
            {"severity": "error", "code": "security", "diagnostics": "token tidak valid"}
        ]), 401
    body = request.get_json(silent=True) or {}
    if body.get("resourceType") != "Patient":
        return jsonify(resourceType="OperationOutcome", issue=[
            {"severity": "error", "code": "invalid", "diagnostics": "resourceType harus Patient"}
        ]), 400
    patient_id = f"PAT-{len(patients) + 1:04d}"
    body["id"] = patient_id
    patients[patient_id] = body
    return jsonify(body), 201

@app.get("/fhir-r4/v1/Patient/<patient_id>")
def get_patient(patient_id):
    if request.headers.get("Authorization") != f"Bearer {TOKEN}":
        return jsonify(resourceType="OperationOutcome", issue=[
            {"severity": "error", "code": "security", "diagnostics": "token tidak valid"}
        ]), 401
    patient = patients.get(patient_id)
    if not patient:
        return jsonify(resourceType="OperationOutcome", issue=[
            {"severity": "error", "code": "not-found", "diagnostics": "Patient tidak ditemukan"}
        ]), 404
    return jsonify(patient)

if __name__ == "__main__":
    app.run(port=5001)
