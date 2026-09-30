"""Data model for parsed document blocks."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class BlockType(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    IMAGE = "image"
    MATH = "math"
    CODE = "code"
    RAW = "raw"


@dataclass
class Block:
    """Represents an atomic structural unit in the document."""

    type: BlockType
    text: str
    attrs: dict[str, Any] = field(default_factory=dict)
    translatable: bool = True
    translated: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.type, str) and not isinstance(self.type, BlockType):
            self.type = BlockType(self.type)
