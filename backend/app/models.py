"""Request/response schemas."""
import re

from pydantic import BaseModel, Field, field_validator

_UUID_OR_ID = re.compile(r"^[A-Za-z0-9._:@/-]{1,200}$")
_LABEL = re.compile(r"^[\w .,'()@&/+-]{1,120}$", re.UNICODE)


class EnrollUser(BaseModel):
    account_uuid: str = Field(..., description="Claude account UUID from telemetry.")
    label: str = Field("", description="Human label, e.g. employee name or alias.")
    team: str = Field("", description="Team / vertical, e.g. DigitalX.")
    email: str = Field("", description="Optional work email (stored, never exported).")

    @field_validator("account_uuid")
    @classmethod
    def _uuid(cls, v: str) -> str:
        if not _UUID_OR_ID.match(v):
            raise ValueError("account_uuid has invalid characters")
        return v

    @field_validator("label", "team")
    @classmethod
    def _label(cls, v: str) -> str:
        if v and not _LABEL.match(v):
            raise ValueError("value has invalid characters")
        return v


class AddResource(BaseModel):
    name: str = Field(..., description="Resource display name / hostname label.")
    ssh_alias: str = Field("", description="SSH config alias for authorized access.")
    owner: str = Field("", description="Owner label.")
    team: str = Field("", description="Team / vertical.")
    notes: str = Field("", description="Free-text notes (no secrets).")

    @field_validator("name", "ssh_alias", "owner", "team")
    @classmethod
    def _safe(cls, v: str) -> str:
        if v and not _LABEL.match(v):
            raise ValueError("value has invalid characters")
        return v


# --- Actual subscription quota (reported by the quota agent) ---
_KIND = re.compile(r"^[a-z0-9_.:-]{1,40}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}$")
_ORG = re.compile(r"^[A-Za-z0-9-]{0,64}$")
_MAX_EPOCH = 253402300799  # 9999-12-31


class QuotaLimit(BaseModel):
    kind: str
    group: str | None = None
    percent: float = Field(..., ge=0, le=100)
    resets_at: int | None = Field(None, ge=0, le=_MAX_EPOCH)
    severity: str | None = None
    is_active: bool = False
    scope: str | None = None

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if not _KIND.match(v):
            raise ValueError("invalid limit kind")
        return v

    @field_validator("group", "severity", "scope")
    @classmethod
    def _opt(cls, v: str | None) -> str | None:
        if v is not None and not _KIND.match(v):
            raise ValueError("invalid value")
        return v


class QuotaSubject(BaseModel):
    email: str
    org_id: str = ""
    org_name: str = Field("", max_length=120)
    subscription_type: str = Field("", max_length=40)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL.match(v):
            raise ValueError("invalid email")
        return v

    @field_validator("org_id")
    @classmethod
    def _org(cls, v: str) -> str:
        if not _ORG.match(v):
            raise ValueError("invalid org_id")
        return v


class ExtraUsage(BaseModel):
    is_enabled: bool = False
    utilization: float | None = Field(None, ge=0)


class QuotaObservation(BaseModel):
    schema_: int = Field(1, alias="schema")
    source: str = Field(..., pattern=r"^claude_code_usage_report$")
    observed_at: int = Field(..., ge=0, le=_MAX_EPOCH)
    subject: QuotaSubject
    limits: list[QuotaLimit] = Field(default_factory=list, max_length=20)
    extra_usage: ExtraUsage = Field(default_factory=ExtraUsage)

    model_config = {"populate_by_name": True}
