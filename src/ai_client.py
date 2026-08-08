from __future__ import annotations

import json

import httpx
from pydantic import ValidationError

from src.config import settings
from src.models import AIAnalysis


class AIClientError(RuntimeError):
    pass


class AIAuthenticationError(AIClientError):
    pass


class AITimeoutError(AIClientError):
    pass


class AIInvalidResponseError(AIClientError):
    pass


class AIClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ai_api_url).rstrip("/")
        self.api_key = api_key or settings.ai_api_key
        self.model = model or settings.ai_model
        self.timeout = timeout or settings.request_timeout_seconds

    def analyze_transcript(self, transcript: str) -> AIAnalysis:
        normalized_transcript = transcript.strip()
        if not normalized_transcript:
            raise AIInvalidResponseError("Transcript nhận được đang trống")

        payload = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Bạn là trợ lý xử lý biên bản cuộc họp. Trả về duy nhất một JSON object "
                        "theo cấu trúc: {\"summary\": string, \"decisions\": [string], "
                        "\"action_items\": [{\"description\": string, \"assignee\": string}]}. "
                        "Không thêm markdown. Không tự bịa người phụ trách; nếu transcript không nêu rõ, "
                        "dùng giá trị \"Chưa xác định\". Nội dung phải bằng tiếng Việt."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Hãy phân tích transcript sau:\n\n{normalized_transcript}",
                },
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions", headers=headers, json=payload
                )
        except httpx.TimeoutException as exc:
            raise AITimeoutError("AI API đã quá thời gian phản hồi") from exc
        except httpx.RequestError as exc:
            raise AIClientError("Không thể kết nối tới AI API") from exc

        if response.status_code in {401, 403}:
            raise AIAuthenticationError("AI API từ chối thông tin xác thực")
        if response.status_code >= 400:
            raise AIClientError(f"AI API trả về HTTP {response.status_code}")

        try:
            response_body = response.json()
            content = response_body["choices"][0]["message"]["content"]
            parsed = json.loads(self._strip_code_fence(content))
            return AIAnalysis.model_validate(parsed)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValidationError) as exc:
            raise AIInvalidResponseError(
                "AI API trả về dữ liệu không đúng cấu trúc yêu cầu"
            ) from exc

    @staticmethod
    def _strip_code_fence(content: str) -> str:
        value = content.strip()
        if value.startswith("```"):
            lines = value.splitlines()
            if lines:
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            value = "\n".join(lines).strip()
        return value
