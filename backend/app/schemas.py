from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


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


class Profile(Input):
    goal: Notes = ""
    outline: Notes = ""
    genre: Notes = ""
    platform: Notes = ""
    audience: Notes = ""
    characters: Notes = ""
    criteria: Notes = ""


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
