import pytest

from app.fhir import (
    SatusehatClient,
    SatusehatConfigurationError,
    SatusehatError,
)


OFFICIAL_SANDBOX = (
    "https://api-satusehat-stg.dto.kemkes.go.id/fhir-r4/v1"
)


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def test_satusehat_client_refuses_local_mock_endpoint():
    with pytest.raises(SatusehatConfigurationError, match="endpoint FHIR R4 resmi"):
        SatusehatClient(
            base_url="http://127.0.0.1:5001",
            client_id="configured-client",
            client_secret="configured-secret",
        )


def test_satusehat_client_requires_official_credentials(monkeypatch):
    monkeypatch.delenv("SATUSEHAT_CLIENT_ID", raising=False)
    monkeypatch.delenv("SATUSEHAT_CLIENT_SECRET", raising=False)

    with pytest.raises(SatusehatConfigurationError, match="belum dikonfigurasi"):
        SatusehatClient(base_url=OFFICIAL_SANDBOX)


def test_create_resource_authenticates_and_requires_server_resource_id():
    session = FakeSession([
        FakeResponse(200, {
            "access_token": "test-token",
            "token_type": "BearerToken",
            "expires_in": "3600",
        }),
        FakeResponse(201, {"resourceType": "Patient", "id": "P-test-1"}),
    ])
    client = SatusehatClient(
        base_url=OFFICIAL_SANDBOX,
        client_id="configured-client",
        client_secret="configured-secret",
        session=session,
    )

    external_id = client.create_resource({
        "resourceType": "Patient",
        "active": True,
    })

    assert external_id == "P-test-1"
    assert session.calls[0][0] == (
        "https://api-satusehat-stg.dto.kemkes.go.id/oauth2/v1/accesstoken"
    )
    assert session.calls[0][1]["params"] == {"grant_type": "client_credentials"}
    assert session.calls[1][0].endswith("/Patient")
    assert session.calls[1][1]["headers"]["Authorization"] == "Bearer test-token"


def test_success_http_status_without_resource_id_is_not_success():
    session = FakeSession([
        FakeResponse(200, {
            "access_token": "test-token",
            "token_type": "BearerToken",
            "expires_in": "3600",
        }),
        FakeResponse(201, {"resourceType": "Patient"}),
    ])
    client = SatusehatClient(
        base_url=OFFICIAL_SANDBOX,
        client_id="configured-client",
        client_secret="configured-secret",
        session=session,
    )

    with pytest.raises(SatusehatError, match="tidak mengonfirmasi ID"):
        client.create_resource({"resourceType": "Patient"})
