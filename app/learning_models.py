"""Intake contracts for instructional resources, separate from examination papers."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import Subject


class LearningDocumentMetadata(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    subject: Subject
    title: str = Field(default='', max_length=250)
    chapter: str = Field(default='', max_length=200)
    topic: str = Field(default='', max_length=200)
    subtopic: str = Field(default='', max_length=200)
    language: str = Field(default='Hindi/English', max_length=60)
    kind: Literal['textbook', 'study_notes', 'lecture', 'reference', 'worked_explanations'] = 'study_notes'
    source_verified: bool = False
    source_url: str = Field(default='', max_length=1000)
    columns: Literal['auto', '1', '2'] = 'auto'
    ocr: Literal['auto', 'always', 'never'] = 'auto'

    @field_validator('kind', mode='before')
    @classmethod
    def explanation_alias(cls, value):
        return 'worked_explanations' if value == 'pyq_explanations' else value

    @field_validator('source_url')
    @classmethod
    def source_link(cls, value):
        from urllib.parse import urlsplit
        if value:
            parsed = urlsplit(value)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('Use an HTTPS source URL without credentials.')
        return value
