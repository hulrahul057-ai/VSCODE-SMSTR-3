"""Client for the official SATUSEHAT FHIR R4 API."""
import os
import time
from urllib.parse import urlsplit

import requests


FHIR_PATH = "/fhir-r4/v1"
OFFICIAL_HOSTS = {
    "api-satusehat-stg.dto.kemkes.go.id",
    "api-satusehat.kemkes.go.id",
}
SYNCABLE_RESOURCE_TYPES = {
    "Patient",
    "Encounter",
    "Condition",
    "Observation",
    "AllergyIntolerance",
    "Practitioner",
}


class SatusehatError(RuntimeError):
    """A safe-to-display SATUSEHAT request error."""


class SatusehatConfigurationError(SatusehatError):
    """Required official SATUSEHAT configuration is missing or invalid."""


class SatusehatClient:
    def __init__(
        self,
        base_url=None,
        client_id=None,
        client_secret=None,
        session=None,
    ):
        self.base_url = (base_url or os.getenv("SATUSEHAT_FHIR_BASE_URL", "")).strip().rstrip("/")
        self.client_id = (client_id or os.getenv("SATUSEHAT_CLIENT_ID", "")).strip()
        self.client_secret = (
            client_secret or os.getenv("SATUSEHAT_CLIENT_SECRET", "")
        ).strip()
        self.session = session or requests
        self._access_token = None
        self._token_expires_at = 0

        parsed_url = urlsplit(self.base_url)
        if (
            parsed_url.scheme != "https"
            or parsed_url.hostname not in OFFICIAL_HOSTS
            or parsed_url.path.rstrip("/") != FHIR_PATH
            or parsed_url.username
            or parsed_url.password
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise SatusehatConfigurationError(
                "SATUSEHAT_FHIR_BASE_URL harus memakai endpoint FHIR R4 resmi "
                "Sandbox atau Production."
            )
        if not self.client_id or not self.client_secret:
            raise SatusehatConfigurationError(
                "SATUSEHAT_CLIENT_ID dan SATUSEHAT_CLIENT_SECRET belum dikonfigurasi."
            )
        self.token_url = (
            f"{parsed_url.scheme}://{parsed_url.netloc}/oauth2/v1/accesstoken"
        )

    def get_access_token(self):
        if self._access_token and time.time() < self._token_expires_at:
            return self._access_token

        try:
            response = self.session.post(
                self.token_url,
                params={"grant_type": "client_credentials"},
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=(5, 20),
            )
        except requests.RequestException as exc:
            raise SatusehatError(
                "Tidak dapat menghubungi layanan autentikasi SATUSEHAT."
            ) from exc

        if response.status_code != 200:
            raise SatusehatError(
                f"Autentikasi SATUSEHAT gagal (HTTP {response.status_code})."
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise SatusehatError(
                "Respons autentikasi SATUSEHAT bukan JSON yang valid."
            ) from exc
        if not isinstance(body, dict):
            raise SatusehatError(
                "Respons autentikasi SATUSEHAT tidak memuat objek token yang valid."
            )

        access_token = body.get("access_token")
        try:
            expires_in = int(body.get("expires_in", 0))
        except (TypeError, ValueError):
            expires_in = 0
        if (
            not isinstance(access_token, str)
            or not access_token
            or str(body.get("token_type", "")).casefold()
            not in {"bearer", "bearertoken"}
            or expires_in <= 0
        ):
            raise SatusehatError(
                "Respons autentikasi SATUSEHAT tidak memuat token yang valid."
            )

        self._access_token = access_token
        self._token_expires_at = time.time() + max(0, expires_in - 30)
        return access_token

    def create_resource(self, resource):
        if not isinstance(resource, dict):
            raise SatusehatError("Resource FHIR harus berupa objek JSON.")
        resource_type = resource.get("resourceType")
        if (
            not isinstance(resource_type, str)
            or resource_type not in SYNCABLE_RESOURCE_TYPES
        ):
            raise SatusehatError("Jenis resource FHIR tidak didukung untuk sinkronisasi.")

        try:
            response = self.session.post(
                f"{self.base_url}/{resource_type}",
                json=resource,
                headers={
                    "Authorization": f"Bearer {self.get_access_token()}",
                    "Content-Type": "application/json",
                    "Accept": "application/fhir+json, application/json",
                },
                timeout=(5, 30),
            )
        except requests.RequestException as exc:
            raise SatusehatError(
                f"Pengiriman {resource_type} ke SATUSEHAT gagal karena koneksi."
            ) from exc

        if response.status_code not in {200, 201}:
            raise SatusehatError(
                f"SATUSEHAT menolak {resource_type} (HTTP {response.status_code})."
            )
        try:
            created = response.json()
        except ValueError as exc:
            raise SatusehatError(
                f"Respons pengiriman {resource_type} bukan JSON yang valid."
            ) from exc
        if (
            not isinstance(created, dict)
            or created.get("resourceType") != resource_type
            or not created.get("id")
        ):
            raise SatusehatError(
                f"SATUSEHAT tidak mengonfirmasi ID resource {resource_type}."
            )
        return created["id"]


def get_access_token():
    """Compatibility wrapper for callers that only need an access token."""
    return SatusehatClient().get_access_token()
