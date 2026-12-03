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
