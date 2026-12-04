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


# --- Phase 3: employee registration and enrollment ---
_NAME = re.compile(r"^[\w .,'()&/+-]{1,120}$", re.UNICODE)
_CODE = re.compile(r"^[A-Za-z0-9._/-]{1,40}$")
_HOST = re.compile(r"^[A-Za-z0-9._-]{1,253}$")
_UUID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
OS_CHOICES = ("windows", "macos", "linux")
SUBSCRIPTIONS = ("team", "enterprise", "max", "pro", "unknown")
CONSENT = ("pending", "granted", "withdrawn")


class EmployeeCreate(BaseModel):
    full_name: str
    email: str = Field(..., description="Work email of the employee's own Claude account.")
    employee_code: str = ""
    team: str = Field(..., description="Department or team.")
    subscription_type: str = "team"
    os: str = Field(..., description="windows | macos | linux")
    hostname: str = ""
    consent_status: str = "pending"
    account_uuid: str = ""
    create_invitation: bool = True

    @field_validator("full_name", "team")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not _NAME.match(v):
            raise ValueError("required; letters, digits and . , ' ( ) & / + - only")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL.match(v):
            raise ValueError("invalid email")
        return v

    @field_validator("employee_code")
    @classmethod
    def _code(cls, v: str) -> str:
        v = v.strip()
        if v and not _CODE.match(v):
            raise ValueError("invalid employee ID")
        return v

    @field_validator("hostname")
    @classmethod
    def _host(cls, v: str) -> str:
        v = v.strip()
        if v and not _HOST.match(v):
            raise ValueError("invalid hostname")
        return v

    @field_validator("account_uuid")
    @classmethod
    def _uuid(cls, v: str) -> str:
        v = v.strip()
        if v and not _UUID.match(v):
            raise ValueError("invalid account UUID")
        return v

    @field_validator("os")
    @classmethod
    def _os(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in OS_CHOICES:
            raise ValueError(f"one of {', '.join(OS_CHOICES)}")
        return v

    @field_validator("subscription_type")
    @classmethod
    def _sub(cls, v: str) -> str:
        v = v.strip().lower() or "team"
        if v not in SUBSCRIPTIONS:
            raise ValueError(f"one of {', '.join(SUBSCRIPTIONS)}")
        return v

    @field_validator("consent_status")
    @classmethod
    def _consent(cls, v: str) -> str:
        if v not in CONSENT:
            raise ValueError(f"one of {', '.join(CONSENT)}")
        return v


class EmployeeUpdate(BaseModel):
    full_name: str | None = None
    employee_code: str | None = None
    team: str | None = None
    subscription_type: str | None = None
    os: str | None = None
    hostname: str | None = None
    consent_status: str | None = None
    account_uuid: str | None = None

    @field_validator("full_name", "team")
    @classmethod
    def _name(cls, v):
        return None if v is None else EmployeeCreate._name(v)

    @field_validator("employee_code")
    @classmethod
    def _code(cls, v):
        return None if v is None else EmployeeCreate._code(v)

    @field_validator("hostname")
    @classmethod
    def _host(cls, v):
        return None if v is None else EmployeeCreate._host(v)

    @field_validator("account_uuid")
    @classmethod
    def _uuid(cls, v):
        return None if v is None else EmployeeCreate._uuid(v)

    @field_validator("os")
    @classmethod
    def _os(cls, v):
        return None if v is None else EmployeeCreate._os(v)

    @field_validator("subscription_type")
    @classmethod
    def _sub(cls, v):
        return None if v is None else EmployeeCreate._sub(v)

    @field_validator("consent_status")
    @classmethod
    def _consent(cls, v):
        return None if v is None else EmployeeCreate._consent(v)


class EnrollHost(BaseModel):
    hostname: str = ""
    os: str = ""

    @field_validator("hostname")
    @classmethod
    def _host(cls, v: str) -> str:
        v = (v or "").strip()[:253]
        return v if not v or _HOST.match(v) else ""

    @field_validator("os")
    @classmethod
    def _os(cls, v: str) -> str:
        v = (v or "").strip().lower()
        return v if v in OS_CHOICES else ""


class EnrollConsent(BaseModel):
    granted: bool
    disclosure_version: str = Field(..., max_length=40)


class EnrollExchange(BaseModel):
    token: str = Field(..., max_length=300)
    identity: QuotaSubject
    host: EnrollHost = Field(default_factory=EnrollHost)
    consent: EnrollConsent
    agent_version: str = Field("", max_length=40)


class AlertChannel(BaseModel):
    type: str = Field("none", pattern=r"^(none|ntfy|webhook)$")
    url: str = Field("", max_length=300)
    detail: str = Field("aggregate", pattern=r"^(aggregate|named)$")
    private_channel_confirmed: bool = False

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^https?://[A-Za-z0-9._:-]+(/[A-Za-z0-9._~%/-]*)?$", v):
            raise ValueError("must be an http(s) URL without query string")
        return v


class AlertConfig(BaseModel):
    enabled: bool = True
    five_hour_thresholds: list[float] = Field(default_factory=lambda: [80.0, 90.0, 100.0], max_length=5)
    weekly_thresholds: list[float] = Field(default_factory=lambda: [80.0, 90.0, 100.0], max_length=5)
    stale_minutes: int = Field(60, ge=15, le=10080)
    telemetry_grace_hours: int = Field(48, ge=1, le=720)
    cooldown_minutes: int = Field(360, ge=5, le=10080)
    channel: AlertChannel = Field(default_factory=AlertChannel)

    @field_validator("five_hour_thresholds", "weekly_thresholds")
    @classmethod
    def _thr(cls, v: list[float]) -> list[float]:
        if any(not (1 <= x <= 100) for x in v):
            raise ValueError("thresholds must be between 1 and 100")
        return sorted(set(float(x) for x in v))
