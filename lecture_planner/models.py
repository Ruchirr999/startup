"""Version 1 contracts. IDs are local to a run; persistent UUIDs are assigned on export."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

class Span(Record):
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)

    @model_validator(mode='after')
    def ordered(self):
        if self.end_seconds <= self.start_seconds:
            raise ValueError('Span end must be after start')
        return self

class Evidence(Record):
    id: str
    topic_id: str
    kind: Literal['definition', 'explanation', 'equation', 'derivation', 'example', 'diagram', 'comparison', 'caveat']
    statement: str = Field(min_length=1)
    modality: Literal['audio', 'visual', 'both', 'imported']
    spans: list[Span]
    concepts: list[str]
    latex: str | None
    symbols: list[str]
    uncertainty: str | None

class Topic(Record):
    id: str
    title: str
    span: Span | None

class Gap(Record):
    span: Span | None
    reason: str

class LectureEvidence(Record):
    title: str
    language: str
    duration_seconds: float = Field(ge=0)
    topics: list[Topic] = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)
    unexamined_or_unclear: list[Gap]

    @model_validator(mode="after")
    def check_duration(self):
        if self.duration_seconds==0 and any(e.modality!="imported" for e in self.evidence):
            raise ValueError("Video duration must be positive")
        return self

class DiagramElement(Record):
    id: str
    kind: Literal['node', 'label', 'axis', 'curve', 'region']
    label: str
    description: str

class DiagramConnection(Record):
    source_element_id: str
    target_element_id: str
    label: str
    directed: bool

class Diagram(Record):
    id: str
    kind: Literal['flow', 'schematic', 'graph', 'comparison', 'other']
    purpose: str
    origin: Literal['lecture_reconstruction', 'supplementary']
    evidence_ids: list[str] = Field(min_length=1)
    elements: list[DiagramElement]
    connections: list[DiagramConnection]
    constraints: list[str]
    unresolved_details: list[str]

class ContentElement(Record):
    latex: str | None = None
    body_markdown: str | None = None
    id: str
    kind: Literal['explanation', 'equation', 'derivation', 'example', 'diagram', 'comparison', 'caveat']
    objective: str
    key_points: list[str] = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    diagram_id: str | None

class NoteBlock(Record):
    id: str
    order: int = Field(ge=1)
    title: str
    learning_objective: str
    topic_ids: list[str] = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    prerequisite_block_ids: list[str]
    elements: list[ContentElement] = Field(min_length=1)

class Exclusion(Record):
    evidence_id: str
    reason: str

class BlockPlan(Record):
    blocks: list[NoteBlock] = Field(min_length=1)
    diagrams: list[Diagram]
    excluded_evidence: list[Exclusion]
    uncertainties: list[str]

class AuditIssue(Record):
    severity: Literal['blocking', 'warning']
    description: str
    span: Span | None
    block_ids: list[str]

class Audit(Record):
    issues: list[AuditIssue]
    coverage_assessment: str

class RecoveryDecision(Record):
    issue_id: str
    disposition: Literal['resolved', 'unresolved']
    reason: str = Field(min_length=1)

class RecoveryAudit(Record):
    decisions: list[RecoveryDecision]
    audit: Audit
