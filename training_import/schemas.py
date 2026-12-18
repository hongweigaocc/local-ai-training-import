from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Attendee(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(default="", max_length=40)
    employee_no: str = Field(default="", max_length=40)
    company: str = Field(default="", max_length=80)
    position: str = Field(default="", max_length=80)

    @field_validator("name", "employee_no", "company", "position", mode="before")
    @classmethod
    def empty_or_string(cls, value):
        if value is None:
            return ""
        return str(value)


class TrainingRecord(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    subject: str = Field(default="", max_length=120)
    training_date: str = Field(default="", max_length=30)
    business_category: Literal["", "lean", "logistics"] = ""
    training_type: Literal["", "internal", "external"] = ""
    provider_or_lecturers: str = Field(default="", max_length=300)
    location: str = Field(default="", max_length=160)
    attendees: list[Attendee] = Field(default_factory=list, max_length=2000)
    note: str = Field(default="", max_length=500)

    @field_validator("subject", "provider_or_lecturers", "location", "note")
    @classmethod
    def no_control_characters(cls, value: str) -> str:
        return " ".join(value.replace("\x00", "").splitlines()).strip()

    @field_validator("subject", "training_date", "provider_or_lecturers", "location", "note", mode="before")
    @classmethod
    def none_to_empty(cls, value):
        return "" if value is None else str(value)

    @field_validator("business_category", mode="before")
    @classmethod
    def normalize_category(cls, value):
        if not isinstance(value, str):
            return value or ""
        return {"精益": "lean", "精益培训": "lean", "物流": "logistics", "物流培训": "logistics"}.get(value, value or "")

    @field_validator("training_type", mode="before")
    @classmethod
    def normalize_type(cls, value):
        if not isinstance(value, str):
            return value or ""
        return {"内训": "internal", "内部培训": "internal", "外训": "external", "外部培训": "external"}.get(value, value or "")

    @field_validator("attendees", mode="before")
    @classmethod
    def none_attendees(cls, value):
        return [] if value is None else value


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class DraftUpdate(BaseModel):
    record: TrainingRecord


class ImportInput(BaseModel):
    draft_id: str = Field(min_length=20, max_length=100)
    record: TrainingRecord
    confirmation: str = ""


class ValidationResult(BaseModel):
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checks: dict[str, bool] = Field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors
