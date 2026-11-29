"""Plain data types shared by every stage."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Box:
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def w(self) -> int:
        return self.x2 - self.x1

    @property
    def h(self) -> int:
        return self.y2 - self.y1

    @property
    def cx(self) -> float:
        return (self.x1 + self.x2) / 2

    @property
    def cy(self) -> float:
        return (self.y1 + self.y2) / 2

    def union(self, o: Box) -> Box:
        return Box(min(self.x1, o.x1), min(self.y1, o.y1), max(self.x2, o.x2), max(self.y2, o.y2))

    def yoverlap(self, o: Box) -> float:
        """Vertical overlap as a share of the shorter box's height."""
        return max(0, min(self.y2, o.y2) - max(self.y1, o.y1)) / max(1, min(self.h, o.h))

    def contains(self, x: float, y: float) -> bool:
        return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2

    def iou(self, o: Box) -> float:
        ix = max(0, min(self.x2, o.x2) - max(self.x1, o.x1))
        iy = max(0, min(self.y2, o.y2) - max(self.y1, o.y1))
        inter = ix * iy
        return inter / max(1, self.w * self.h + o.w * o.h - inter)

    def as_list(self) -> list[int]:
        return [int(self.x1), int(self.y1), int(self.x2), int(self.y2)]

    @classmethod
    def of(cls, v) -> Box:
        return cls(*(int(round(x)) for x in v))


# What kind of answer a field wants. Drives the question, the normaliser and the script policy.
KINDS = ("proper_noun", "address", "description", "date", "phone", "pincode", "number", "email",
         "choice", "sensitive", "signature", "photo", "text")


@dataclass
class Option:
    text: str
    box: list[int] | None        # the tick box
    text_bbox: list[int]


@dataclass
class Field:
    id: str
    label: str                   # as printed on the form
    kind: str
    label_bbox: list[int]
    region_type: str             # line | comb | checkbox | cell | box | blank | none (area not found)
    regions: list[list[int]] = field(default_factory=list)
    options: list[Option] = field(default_factory=list)
    uppercase: bool = False      # "(in CAPITALS)"
    include: bool = True         # the helper can switch a field off before the interview
    label_en: str = ""           # English gloss of the label (indic-translate for non-English forms)

    @property
    def fillable(self) -> bool:
        return self.include and self.kind not in ("signature", "photo")


@dataclass
class FormSchema:
    width: int
    height: int
    form_language: str           # ISO code guessed from the OCR text ('en', 'hi', ...)
    text_height: int             # median printed text height, used to size answers
    fields: list[Field]
    ocr_attempt: str = ""        # which OCR attempt succeeded (clean / original / downscaled)
    ocr_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> FormSchema:
        fields = [Field(**{**f, "options": [Option(**o) for o in f.get("options", [])]}) for f in d["fields"]]
        return cls(**{**d, "fields": fields})

    def get(self, field_id: str) -> Field | None:
        return next((f for f in self.fields if f.id == field_id), None)
