from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


def nonblank(text: str):
    if not text.strip():
        raise ValueError("名称不得为空")
    return text


Title = Annotated[
    str, Field(min_length=1, max_length=256, pattern=r"^[^\x00\r\n]+$"), AfterValidator(nonblank)
]
Notes = Annotated[str, Field(max_length=200_000, pattern=r"^[^\x00]*$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class NewBook(Input):
    title: Title


class Operation(Input):
    operation_id: UUID


class CatalogChange(Operation):
    catalog_version: int = Field(ge=0)


class NewVolume(CatalogChange):
    title: Title


class NewChapter(NewVolume):
    volume_id: UUID | None = None


class OrderedVolume(Input):
    id: UUID
    title: Title


class OrderedChapter(Input):
    id: UUID
    volume_id: UUID | None


class Reorder(CatalogChange):
    volumes: list[OrderedVolume]
    chapters: list[OrderedChapter]


StandardText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]+$"),
]
StandardName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=280, pattern=r"^[^\x00\r\n]+$"
    ),
]


class StandardPerson(Input):
    kind: Literal["author", "memory"]
    id: UUID
    name: StandardName
    label: StandardName


class Standard(Input):
    dimension: StandardName
    question: StandardText
    positive_signs: StandardText
    negative_signs: StandardText
    anchors: dict[Literal["6", "8", "10"], StandardText]

    @model_validator(mode="after")
    def anchors_complete(self):
        if len(self.anchors) != 3:
            raise ValueError("请分别填写 6、8、10 分的评分依据")
        return self


class SavedStandard(Standard):
    person: StandardPerson | None = None
    version: int = Field(default=1, ge=1, strict=True)

    def key(self):
        return (
            (self.person.kind, self.person.id, self.dimension) if self.person else (self.dimension,)
        )


class Profile(Input):
    goal: Notes = ""
    outline: Notes = ""
    genre: Notes = ""
    platform: Notes = ""
    audience: Notes = ""
    characters: Notes = ""
    criteria: Notes = ""
    standards: list[SavedStandard] | None = Field(
        default=None, max_length=240, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def unique_standards(self):
        items = self.standards or []
        if len({s.key() for s in items}) != len(items):
            raise ValueError("同一作用对象的标准名称不能重复")
        identities = {}
        for item in items:
            p = item.person
            if p and identities.setdefault((p.kind, p.id), p) != p:
                raise ValueError("同一人物标识对应了不同人物")
        return self


class UpdateProfile(Operation):
    base_version: int = Field(ge=0)
    profile: Profile


class Mark(Input):
    type: Literal["bold", "italic"]
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)


class Paragraph(Input):
    id: UUID
    text: str = Field(max_length=1_000_000, pattern=r"^[^\x00\r\n]*$")
    marks: list[Mark] = Field(default_factory=list)
    indent: int = Field(0, ge=0, le=8, strict=True)

    @model_validator(mode="after")
    def check_marks(self):
        if any(not m.start < m.end <= len(self.text) for m in self.marks):
            raise ValueError("强调标记超出段落范围")
        return self


class Edit(Operation):
    base_version: int = Field(gt=0)


class Save(Edit):
    title: Title
    paragraphs: list[Paragraph] = Field(min_length=1, max_length=100_000)

    @model_validator(mode="after")
    def check_ids(self):
        if len({p.id for p in self.paragraphs}) != len(self.paragraphs):
            raise ValueError("段号重复")
        return self


class Restore(Edit):
    version: int = Field(gt=0)
