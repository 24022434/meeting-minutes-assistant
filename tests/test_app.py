import os
import unittest


os.environ.update(
    {
        "APP_ENV": "test",
        "LOG_LEVEL": "CRITICAL",
        "REQUEST_TIMEOUT_SECONDS": "1",
        "DATABASE_URL": "sqlite://",
        "AI_API_URL": "https://ai.invalid/v1",
        "AI_API_KEY": "test-key",
        "AI_MODEL": "test-model",
        "INTEGRATION_API_URL": "https://integration.invalid/v1",
        "INTEGRATION_API_TOKEN": "test-token",
        "REDIS_URL": "redis://redis:6379/0",
        "MINIO_ENDPOINT": "minio:9000",
        "MINIO_ACCESS_KEY": "test",
        "MINIO_SECRET_KEY": "test",
        "MINIO_BUCKET": "test",
        "MILVUS_URI": "http://milvus:19530",
        "MILVUS_COLLECTION": "test",
        "RABBITMQ_URL": "amqp://guest:guest@rabbitmq:5672/",
    }
)

from fastapi.testclient import TestClient

from src.database import engine
from src.integration_client import IntegrationTimeoutError
from src.main import app, get_ai_client, get_integration_client
from src.models import AIAnalysis, ActionItem, Base


class FakeAIClient:
    def __init__(self) -> None:
        self.calls = 0

    def analyze_transcript(self, transcript: str) -> AIAnalysis:
        self.calls += 1
        return AIAnalysis(
            summary="Nhóm thống nhất phát hành bản thử nghiệm vào thứ Sáu.",
            decisions=["Phát hành bản thử nghiệm vào thứ Sáu."],
            action_items=[
                ActionItem(description="Hoàn thiện giao diện", assignee="An"),
                ActionItem(description="Chạy kiểm thử tích hợp", assignee="Bình"),
            ],
        )


class FakeIntegrationClient:
    def __init__(self, *, timeout_on_fetch: bool = False) -> None:
        self.timeout_on_fetch = timeout_on_fetch
        self.fetch_calls = 0
        self.task_calls = 0

    def fetch_meeting(self, source_id: str) -> dict:
        self.fetch_calls += 1
        if self.timeout_on_fetch:
            raise IntegrationTimeoutError("API hệ thống đã quá thời gian phản hồi")
        return {
            "source_id": source_id,
            "title": "Họp sprint",
            "transcript": "An hoàn thiện giao diện. Bình chạy kiểm thử. Cả nhóm chốt phát hành thứ Sáu.",
            "participants": ["An", "Bình"],
            "meeting_date": "2026-08-08",
        }

    def create_action_item(self, source_id: str, item: ActionItem) -> dict:
        self.task_calls += 1
        return {"id": self.task_calls, "source_id": source_id}


class ApplicationTests(unittest.TestCase):
    def setUp(self) -> None:
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.ai = FakeAIClient()
        self.integration = FakeIntegrationClient()
        app.dependency_overrides[get_ai_client] = lambda: self.ai
        app.dependency_overrides[get_integration_client] = lambda: self.integration
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()

    def test_successful_processing_and_saved_result(self) -> None:
        response = self.client.post("/api/process", json={"source_id": "meeting-001"})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["sync_status"], "synced")
        self.assertEqual(len(payload["action_items"]), 2)
        self.assertTrue(all(item["sync_status"] == "synced" for item in payload["action_items"]))

        stored = self.client.get("/api/results/meeting-001")
        self.assertEqual(stored.status_code, 200)
        self.assertEqual(stored.json()["summary"], payload["summary"])

    def test_invalid_source_id_is_rejected(self) -> None:
        response = self.client.post("/api/process", json={"source_id": "   "})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.integration.fetch_calls, 0)
        self.assertEqual(self.ai.calls, 0)

    def test_external_timeout_is_reported_and_saved(self) -> None:
        timeout_client = FakeIntegrationClient(timeout_on_fetch=True)
        app.dependency_overrides[get_integration_client] = lambda: timeout_client

        response = self.client.post("/api/process", json={"source_id": "meeting-timeout"})
        self.assertEqual(response.status_code, 504)
        self.assertIn("quá thời gian", response.json()["detail"])

        stored = self.client.get("/api/results/meeting-timeout")
        self.assertEqual(stored.status_code, 200)
        self.assertEqual(stored.json()["status"], "failed")
        self.assertEqual(stored.json()["sync_status"], "failed")

    def test_repeated_click_does_not_repeat_external_calls(self) -> None:
        first = self.client.post("/api/process", json={"source_id": "meeting-idempotent"})
        second = self.client.post("/api/process", json={"source_id": "meeting-idempotent"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(self.integration.fetch_calls, 1)
        self.assertEqual(self.ai.calls, 1)
        self.assertEqual(self.integration.task_calls, 2)


if __name__ == "__main__":
    unittest.main()
