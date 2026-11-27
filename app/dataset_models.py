"""Validated intake and review contracts. Source content is always untrusted data."""
from typing import Literal
from pydantic import BaseModel, Field, model_validator
from .models import Subject, Component, HindiQuestionText


class PaperMetadata(BaseModel):
    exam_type: Literal['CTET', 'UPTET']
    year: int = Field(ge=2016, le=2026)
    paper: Literal['I', 'II']
    paper_id: str = Field(min_length=2, max_length=150)
    session: str = Field(min_length=1, max_length=100)
    booklet: str = Field(min_length=1, max_length=30)
    language: str = Field(min_length=1, max_length=60)
    language_i: str = Field(default='',max_length=40)
    language_ii: str = Field(default='',max_length=40)
    kind: Literal['question_paper', 'sample_paper', 'answer_key'] = 'question_paper'
    subject_option: str = Field(default='', max_length=80)
    source_url: str = Field(default='', max_length=1000)
    official: bool = False
    columns: Literal['auto', '1', '2'] = 'auto'
    ocr: Literal['auto', 'always', 'never'] = 'auto'
    text_language: Literal['auto', 'english', 'hindi'] = 'auto'
    first_page: int = Field(default=1, ge=1, le=300)
    last_page: int | None = Field(default=None, ge=1, le=300)
    first_question: int = Field(default=1, ge=1, le=999)
    last_question: int = Field(default=999, ge=1, le=999)
    option_style: Literal['auto', 'numeric'] = 'auto'
    subject: Subject | None = None
    component: Component | None = None

    @model_validator(mode='after')
    def check_ranges(self):
        if (self.last_page is not None and self.last_page < self.first_page) or self.last_question < self.first_question:
            raise ValueError('Page and question ranges must be in ascending order.')
        return self

    def identity(self):
        return {k: str(getattr(self, k)).strip().casefold() for k in (
            'exam_type', 'year', 'paper', 'paper_id', 'session', 'booklet', 'language', 'language_i', 'language_ii', 'subject_option')}


class QuestionReview(BaseModel):
    question: str = Field(min_length=3, max_length=10000)
    options: dict[str, str]
    correct_answer: Literal['A', 'B', 'C', 'D']
    explanation: str = Field(default='', max_length=10000)
    subject: Subject
    component: Component
    topic: str = Field(min_length=2, max_length=200)
    subtopic: str = Field(default='', max_length=200)
    difficulty: Literal['easy', 'medium', 'hard']
    passage: str = Field(default='', max_length=20000)
    passage_id: str = Field(default='', max_length=120)
    passage_type: Literal['', 'prose', 'poem'] = ''
    hindi: HindiQuestionText | None = None
    source_verified: bool = False
    answer_verified: bool = False
    answer_reference: str = Field(default='',max_length=1000)
    approve: bool = False


class DatasetSearch(BaseModel):
    query: str = Field(default='', max_length=400)
    subject: Subject | None = None
    topic: str | None = Field(default=None, max_length=200)
    difficulty: Literal['easy', 'medium', 'hard'] | None = None
    exam_type: Literal['CTET', 'UPTET'] | None = None
    method: Literal['lexical', 'semantic', 'hybrid'] = 'hybrid'
    limit: int = Field(default=12, ge=1, le=50)


class PageTranscription(BaseModel):
    text: str = Field(min_length=1,max_length=120000)
