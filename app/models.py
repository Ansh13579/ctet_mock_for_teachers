from typing import Literal
import re
from pydantic import BaseModel, Field, model_validator

Subject = Literal['cdp', 'hindi', 'sst', 'english', 'math', 'evs', 'science']
Component = Literal['development', 'inclusion', 'learning', 'content', 'pedagogy', 'comprehension']


class TestRequest(BaseModel):
    mode: Literal['subject', 'paper1', 'paper2_sst', 'paper2_science'] = 'subject'
    subject: Subject = 'cdp'
    count: Literal[10, 20, 30] = 10
    engine: Literal['bank', 'rag', 'saved', 'extracted'] = 'bank'
    force_new: bool = False
    # Subject tests may explicitly filter extracted questions. Only full mocks
    # replace this selection with the adaptive policy's difficulty.
    difficulty: Literal['easy', 'medium', 'hard'] | None = None
    exam_type: Literal['CTET', 'UPTET'] = 'CTET'

    @model_validator(mode='after')
    def full_exam_scope(self):
        if self.mode != 'subject' and self.exam_type == 'UPTET' and self.engine != 'extracted':
            raise ValueError('Full-length UPTET mocks use reviewed questions.')
        return self


class AnswerUpdate(BaseModel):
    question_id: str = Field(max_length=100)
    selected: int | None = Field(default=None, ge=0, le=3)
    flagged: bool = False


class SaveRequest(BaseModel):
    answers: list[AnswerUpdate] = Field(default_factory=list, max_length=150)


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=400)
    subject: Subject | None = None


class HindiQuestionText(BaseModel):
    stem: str = Field(min_length=3, max_length=10000)
    options: list[str] = Field(min_length=4, max_length=4)
    explanation: str = Field(default='', max_length=10000)
    passage: str = Field(default='', max_length=20000)

    @model_validator(mode='after')
    def check_translation(self):
        if not re.search(r'[\u0900-\u097f]', self.stem):
            raise ValueError('The translated question must contain Hindi text.')
        normalized = [option.strip().casefold() for option in self.options]
        if not all(normalized) or len(set(normalized)) != 4 or any(len(option) > 4000 for option in normalized):
            raise ValueError('Provide four distinct translated options in the original order.')
        return self


class GeneratedQuestion(BaseModel):
    stem: str
    options: list[str]
    answer: int
    explanation: str
    topic: str
    source_chunk_id: str
    evidence_quote: str
    hindi: HindiQuestionText | None = None

    @model_validator(mode='after')
    def check_question(self):
        if len(self.options) != 4 or any(not x.strip() for x in self.options) or len({x.strip().casefold() for x in self.options}) != 4:
            raise ValueError('Exactly four distinct nonempty options are required')
        if not 0 <= self.answer <= 3:
            raise ValueError('Answer must be an option index between 0 and 3')
        if len(self.stem.strip()) < 15 or len(self.explanation.strip()) < 25:
            raise ValueError('Question and explanation are too short')
        if len(self.evidence_quote.strip()) < 20:
            raise ValueError('A source quote is required')
        return self


class GeneratedBatch(BaseModel):
    passage: str
    questions: list[GeneratedQuestion]


class ReviewVerdict(BaseModel):
    approved: bool
    reason: str


class BatchReview(BaseModel):
    verdicts: list[ReviewVerdict]
