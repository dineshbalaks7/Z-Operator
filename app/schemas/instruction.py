"""Non-executing cleanup of dictated instructions."""
import re
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, model_validator, field_validator
from app.core.text import normalize_email_spacing


class EnquiryDraft(BaseModel):
    """Unconfirmed extraction. Invalid or missing values remain visible for correction."""
    model_config = ConfigDict(str_strip_whitespace=True)
    customer: str | None = Field(default=None, max_length=160)
    email: str | None = Field(default=None, max_length=254)
    subject: str | None = Field(default=None, max_length=1000)
    status: str | None = Field(default=None, max_length=80)


class ReviewedEnquiry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    customer: str = Field(min_length=1, max_length=160)
    email: str = Field(min_length=1, max_length=254)
    subject: str = Field(min_length=1, max_length=1000)
    status: Literal['Pending', 'Open', 'Resolved']

    @field_validator('email')
    @classmethod
    def validate_email(cls, value):
        value = normalize_email_spacing(value)
        if not re.fullmatch(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', value):
            raise ValueError('Enter a valid email address.')
        return value


class InstructionCleanupRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    transcript: str = Field(min_length=1, max_length=6000)
    language: str | None = Field(default=None, max_length=35)
    target_url: str | None = Field(default=None, max_length=1024)


class InstructionCleanupResponse(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    cleaned_instruction: str = Field(min_length=1, max_length=2000)
    needs_clarification: bool
    clarification_question: str | None = Field(default=None, max_length=500)
    missing_fields: list[str] = Field(default_factory=list, max_length=20)
    enquiry_fields: EnquiryDraft | None = Field(default=None,
        description='Extract customer, email, subject and status for a single new CRM enquiry; null for other instructions. Use null for missing or ambiguous field values.')
    defaulted_fields: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def consistent_clarification(self):
        if self.needs_clarification and not self.clarification_question:
            raise ValueError('Ask a concise clarification question when information is missing or ambiguous.')
        if self.missing_fields and not self.needs_clarification:
            raise ValueError('Missing fields require clarification.')
        return self
