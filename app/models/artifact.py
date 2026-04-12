from enum import Enum
from typing import Optional, Any
from pydantic import BaseModel


class ArtifactType(str, Enum):
    FEATURE = "FEATURE"
    ARCHITECTURE = "ARCHITECTURE"
    FLOW = "FLOW"
    REPO_SUMMARY = "REPO_SUMMARY"


class ProvenanceClass(str, Enum):
    PRIMARY_EVIDENCE = "PRIMARY_EVIDENCE"
    HUMAN_AUTHORED_DOC = "HUMAN_AUTHORED_DOC"
    DERIVED_FACT = "DERIVED_FACT"
    DERIVED_INTERPRETATION = "DERIVED_INTERPRETATION"
    HYPOTHESIS = "HYPOTHESIS"


PROVENANCE_CONFIDENCE_CEILINGS: dict[str, int] = {
    ProvenanceClass.PRIMARY_EVIDENCE: 100,
    ProvenanceClass.HUMAN_AUTHORED_DOC: 90,
    ProvenanceClass.DERIVED_FACT: 85,
    ProvenanceClass.DERIVED_INTERPRETATION: 75,
    ProvenanceClass.HYPOTHESIS: 50,
}


class EvidenceLink(BaseModel):
    source_type: str
    path: str
    symbol: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None


class Artifact(BaseModel):
    artifact_id: str
    artifact_type: ArtifactType
    title: str
    summary: str
    provenance_class: ProvenanceClass
    confidence: int
    evidence_links: list[EvidenceLink]
    tags: list[str] = []


class RepoSummaryArtifact(Artifact):
    artifact_type: ArtifactType = ArtifactType.REPO_SUMMARY
    main_capabilities: list[str] = []
    main_structural_areas: list[str] = []
    important_flows: list[str] = []
    key_terms: list[str] = []
    influential_documents: list[str] = []


class ArtifactPlan(BaseModel):
    """Output of the planner pass — one item per artifact to build."""
    artifact_type: ArtifactType
    concept: str


class ArtifactSummaryRow(BaseModel):
    """Lightweight row returned by list_repository_artifacts."""
    artifact_id: str
    artifact_type: ArtifactType
    title: str
    summary_short: str
    provenance_class: ProvenanceClass
    confidence: int
