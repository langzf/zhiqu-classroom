"""Validated, non-executable lesson blocks shared by generation and editorial review."""
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=360)]


class Block(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Row(Block):
    count: int = Field(ge=2, le=10, strict=True)
    marked: int = Field(ge=1, le=10, strict=True)
    direction: Literal["left", "right"]

    @model_validator(mode="after")
    def in_range(self):
        if self.marked > self.count:
            raise ValueError("标记超出范围")
        return self


class Card(Block):
    label: str = Field(min_length=1, max_length=12)
    caption: str = Field(min_length=1, max_length=32)
    clue: str = Field(min_length=1, max_length=56)
    anchor: Literal["sky", "grass", "left", "center", "right"] | None = None
    count: int | None = Field(None, ge=1, le=10, strict=True)


class Board(Block):
    scene: Literal["campus", "cards", "counters"]
    cards: list[Card] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def consistent(self):
        for key in ("label", "clue"):
            if len({getattr(c, key) for c in self.cards}) != len(self.cards):
                raise ValueError("配对标签和线索不能重复")
        if self.scene == "campus" and len({c.anchor for c in self.cards}) != len(self.cards):
            raise ValueError("场景位置不能重叠")
        for card in self.cards:
            if self.scene == "campus" and len(card.label) > 3:
                raise ValueError("校园图示标签不能超过三个字")
            if (card.anchor is not None) != (self.scene == "campus"):
                raise ValueError("校园场景必须标明指向，其他场景不使用指向")
            if (card.count is not None) != (self.scene == "counters"):
                raise ValueError("计数场景须填写数量，其他场景不使用数量")
        return self


class Step(Block):
    title: str = Field(min_length=1, max_length=32)
    text: Line
    speech: Line
    board: Board | None = None
    row: Row | None = None


class Quiz(Block):
    question: Line
    options: list[Line] = Field(min_length=2, max_length=4)
    correct: int = Field(ge=0, strict=True)
    feedback: list[Line]
    row: Row | None = None

    @model_validator(mode="after")
    def valid_answer(self):
        size = len(self.options)
        if len(set(self.options)) != size or len(self.feedback) != size or self.correct >= size:
            raise ValueError("检查选项、答案与逐项反馈")
        if self.row:
            row = self.row
            position = row.marked if row.direction == "left" else row.count + 1 - row.marked
            direction = "左" if row.direction == "left" else "右"
            if (self.options[self.correct] != f"第{position}个" or f"从{direction}" not in self.question
                    or any(opt not in {f"第{i}个" for i in range(1, row.count + 1)} for opt in self.options)):
                raise ValueError("图示与问题方向或答案不一致")
        return self


class Lesson(Block):
    goal: Line
    steps: list[Step] = Field(min_length=2, max_length=5)
    quiz: Quiz
    summary: Line

    @model_validator(mode="after")
    def no_external_links(self):
        data = self.model_dump_json()
        if "://" in data or re.search(r"</?[a-zA-Z][^>]*>", data):
            raise ValueError("讲解不能包含外链或 HTML")
        return self


class Batch(Block):
    request_id: UUID
    point_ids: list[UUID] = Field(min_length=1, max_length=1500)
    regenerate: bool = False


class Edit(Block):
    expected_latest: UUID | None = None
    expected_published: UUID | None = None
    lesson: Lesson | None = None
    evidence: Line | None = None
    version: UUID | None = None


class Ask(Block):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,96}$")
    restart: bool = False
