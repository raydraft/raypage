"""Validated request bodies."""
from __future__ import annotations
from typing import Annotated, Literal
from pydantic import BaseModel, Field, StrictInt, StrictBool


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)
    mfa_code: str | None = Field(default=None, max_length=100)

class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(min_length=10, max_length=256)

class RevokeSessionsIn(BaseModel):
    current_password: str = Field(max_length=256)

class PasswordResetRequestIn(BaseModel):
    email: str = Field(max_length=254)

class PasswordResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=10, max_length=256)

class WorkspaceIn(BaseModel):
    name: str = Field(max_length=500)

class TokenBudgetIn(BaseModel):
    monthly_limit: Annotated[StrictInt, Field(ge=0, le=10**12)] | None


class MemberRoleIn(BaseModel):
    role: Literal['owner', 'member', 'viewer']
    current_password: str = Field(max_length=256)
    confirmed: StrictBool

class InviteIn(BaseModel):
    role: Literal['member', 'viewer'] = 'member'
    email: str = Field(max_length=254)
    send_email: StrictBool = False
    address: Literal['public', 'local'] = 'public'
    require_mfa: StrictBool = False

class TokenIn(BaseModel):
    token: str = Field(max_length=200)

class AcceptIn(BaseModel):
    token: str = Field(max_length=200)
    password: str | None = Field(default=None, max_length=256)

class PermanentIn(BaseModel):
    confirm_title: str = Field(max_length=500)

class MoveDocumentsIn(BaseModel):
    target_workspace_id: str = Field(max_length=36)
    document_ids: list[Annotated[str, Field(max_length=36)]] = Field(min_length=1, max_length=200)

class OCRRefreshIn(BaseModel):
    request_id: str = Field(max_length=36)

class DeleteConversationIn(BaseModel):
    confirmed: StrictBool

class ScanGroupIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    pages: list[int] = Field(min_length=1, max_length=100)

class ScanPlanIn(BaseModel):
    groups: list[ScanGroupIn] = Field(min_length=1, max_length=100)
    excluded_pages: list[int] = Field(max_length=100)

class TitleSuggestionIn(BaseModel):
    pages: list[StrictInt] = Field(min_length=1, max_length=100)

class CaptureGroupIn(BaseModel):
    pages: list[StrictInt] = Field(min_length=1, max_length=100)

class CapturePlanIn(BaseModel):
    groups: list[CaptureGroupIn] = Field(min_length=1, max_length=100)
    excluded_pages: list[StrictInt] = Field(max_length=100)

class CaptureFieldsIn(BaseModel):
    designation: str = Field(min_length=1, max_length=200)
    sender: str = Field(default="", max_length=200)
    document_date: str = Field(default="", max_length=100)

class TemporaryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=16000)
    source_document_ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(default_factory=list, max_length=20)


class ChatIn(BaseModel):
    conversation_id: str | None = None
    question: str = Field(min_length=1, max_length=4000)
    include_history: bool = False
    save_chat: StrictBool = True
    history: list[TemporaryMessage] = Field(default_factory=list, max_length=6)

