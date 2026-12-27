"""
Score Snapshot Pydantic Schemas — Continuous scoring models.
"""
from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ScoreSnapshotResponse(BaseModel):
    """Point-in-time governance score snapshot."""
    id: str
    org_id: str
    snapshot_trigger: str
    overall_score: float
    ghi_score: float
    ghi_grade: str
    domain_scores: Dict[str, Any]
    framework_coverage: Optional[Dict[str, Any]] = None
    evidence_freshness_score: Optional[float] = None
    confidence_score: Optional[float] = None
    telemetry_weight: float = 0.0
    stale_penalty_applied: float = 0.0
    triggered_by: Optional[str] = None
    created_at: Optional[datetime] = None
    model_config = {"from_attributes": True}


class ScoreTimelineResponse(BaseModel):
    """Chronological score history."""
    snapshots: List[ScoreSnapshotResponse]


class ContinuousScoreResponse(BaseModel):
    """Live continuous governance score with full calculation breakdown.

    Null score, grade and freshness mean that there is no completed assessment, so no score yet.
    """
    current_score: Optional[float] = Field(..., description="Current composite governance readiness score; null when there is no score yet")
    ghi_score: Optional[float] = Field(..., description="Governance Health Index; null when there is no score yet")
    ghi_grade: Optional[str] = Field(..., description="Letter grade (A+, A, B, etc.); null when there is no score yet")
    confidence: float = Field(..., description="Data completeness confidence (0.0-1.0)")
    evidence_freshness: Optional[float] = Field(..., description="Evidence freshness score; null when there is no score yet")
    telemetry_bonus: float = Field(..., description="Points added from live telemetry")
    stale_penalty: float = Field(..., description="Points deducted for stale evidence (0-10, floored at static baseline)")
    domain_scores: Dict[str, Any] = Field(default_factory=dict)
    framework_coverage: Dict[str, Any] = Field(default_factory=dict)
    last_assessment_age_days: Optional[int] = 0
    active_connectors: int = 0
    score_components: Dict[str, Any] = Field(default_factory=dict, description="Detailed calculation breakdown")


class ScoreDriftResponse(BaseModel):
    """Score drift detection between consecutive snapshots.

    ``current_score`` and ``delta`` are null when there is no score yet.
    """
    current_score: Optional[float]
    previous_score: Optional[float]
    delta: Optional[float]
    drift_detected: bool
    drift_severity: Optional[str] = None
    contributing_factors: List[str] = Field(default_factory=list)
