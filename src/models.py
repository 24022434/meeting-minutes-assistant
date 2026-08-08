from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class MeetingRecord(Base):
    __tablename__ = "meeting_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    input_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    decisions: Mapped[list[str]] = mapped_column(JSON, default=list)
    action_items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="processing", index=True)
    sync_status: Mapped[str] = mapped_column(String(30), default="pending")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    processing_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ProcessRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=120)

    @field_validator("source_id")
    @classmethod
    def normalize_source_id(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Mã cuộc họp không được để trống")
        if any(character.isspace() for character in normalized):
            raise ValueError("Mã cuộc họp không được chứa khoảng trắng")
        return normalized


class ActionItem(BaseModel):
    description: str = Field(min_length=1, max_length=1000)
    assignee: str = Field(min_length=1, max_length=200)

    @field_validator("description", "assignee")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Trường văn bản không được để trống")
        return normalized


class AIAnalysis(BaseModel):
    summary: str = Field(min_length=1, max_length=8000)
    decisions: list[str] = Field(default_factory=list)
    action_items: list[ActionItem] = Field(default_factory=list)

    @field_validator("summary")
    @classmethod
    def normalize_summary(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Tóm tắt không được để trống")
        return normalized

    @field_validator("decisions")
    @classmethod
    def normalize_decisions(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for value in values:
            normalized = " ".join(str(value).split())
            key = normalized.casefold()
            if normalized and key not in seen:
                result.append(normalized)
                seen.add(key)
        return result


class MeetingResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_id: str
    summary: str | None
    decisions: list[str]
    action_items: list[dict[str, Any]]
    status: str
    sync_status: str
    error: str | None
    processing_time_ms: int | None
    created_at: datetime
    updated_at: datetime
