from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

NoteText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
]


class NoteCreate(BaseModel):
    note: NoteText

    model_config = ConfigDict(extra="forbid")


class StatusChangeRequest(BaseModel):
    # DRAFT and REPORTED are not valid targets: a report becomes REPORTED when
    # its photos are uploaded, and nothing moves back to either of them.
    status: Literal["ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED"]
    note: str | None = Field(default=None, max_length=2000)

    model_config = ConfigDict(extra="forbid")

    @field_validator("note")
    @classmethod
    def blank_note_is_no_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class IncidentUpdateResponse(BaseModel):
    id: int
    incident_id: int
    kind: str
    from_status: str | None
    to_status: str | None
    note: str | None
    author_id: int
    author_role: str
    author_designation: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
