from __future__ import annotations

import hashlib
from typing import Any

import httpx

from src.config import settings
from src.models import ActionItem


class IntegrationClientError(RuntimeError):
    pass


class IntegrationAuthenticationError(IntegrationClientError):
    pass


class IntegrationTimeoutError(IntegrationClientError):
    pass


class MeetingNotFoundError(IntegrationClientError):
    pass


class IntegrationInvalidResponseError(IntegrationClientError):
    pass


class IntegrationClient:
    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.base_url = (base_url or settings.integration_api_url).rstrip("/")
        self.token = token or settings.integration_api_token
        self.timeout = timeout or settings.request_timeout_seconds

    def fetch_meeting(self, source_id: str) -> dict[str, Any]:
        params = {
            "source_id": f"eq.{source_id}",
            "select": "source_id,title,transcript,participants,meeting_date",
            "limit": "1",
        }
        response = self._request("GET", "/meetings", params=params)

        try:
            data = response.json()
        except ValueError as exc:
            raise IntegrationInvalidResponseError(
                "Meeting API trả về dữ liệu không phải JSON"
            ) from exc

        if not isinstance(data, list) or not data:
            raise MeetingNotFoundError(f"Không tìm thấy cuộc họp '{source_id}'")
        meeting = data[0]
        if not isinstance(meeting, dict):
            raise IntegrationInvalidResponseError("Meeting API trả về bản ghi không hợp lệ")

        transcript = meeting.get("transcript")
        if not isinstance(transcript, str) or not transcript.strip():
            raise IntegrationInvalidResponseError("Bản ghi cuộc họp không có transcript hợp lệ")
        return meeting

    def create_action_item(self, source_id: str, item: ActionItem) -> dict[str, Any]:
        task_key = self._task_key(source_id, item)
        payload = {
            "source_id": source_id,
            "task_key": task_key,
            "description": item.description,
            "assignee": item.assignee,
            "status": "pending",
        }
        response = self._request(
            "POST",
            "/tasks",
            params={"on_conflict": "task_key"},
            json=payload,
            prefer="resolution=merge-duplicates,return=representation",
        )
        try:
            data = response.json()
        except ValueError:
            data = []

        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        if isinstance(data, dict):
            return data
        return {"task_key": task_key}

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        prefer: str | None = None,
    ) -> httpx.Response:
        headers = {
            "apikey": self.token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        # Legacy Supabase service-role keys are JWTs; newer secret keys use apikey only.
        if self.token.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {self.token}"
        if prefer:
            headers["Prefer"] = prefer

        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers=headers,
                    params=params,
                    json=json,
                )
        except httpx.TimeoutException as exc:
            raise IntegrationTimeoutError(
                "API hệ thống đã quá thời gian phản hồi"
            ) from exc
        except httpx.RequestError as exc:
            raise IntegrationClientError("Không thể kết nối tới API hệ thống") from exc

        if response.status_code in {401, 403}:
            raise IntegrationAuthenticationError(
                "API hệ thống từ chối thông tin xác thực"
            )
        if response.status_code >= 400:
            raise IntegrationClientError(
                f"API hệ thống trả về HTTP {response.status_code}"
            )
        return response

    @staticmethod
    def _task_key(source_id: str, item: ActionItem) -> str:
        raw = f"{source_id}|{item.description.casefold()}|{item.assignee.casefold()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]
