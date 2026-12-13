"""Pydantic data contracts for the Advertising Allocation Agent."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

MetricStatus = Literal[
    "confirmed",
    "pending",
    "unavailable",
    "partial_window",
    "projected",
]
ObjectiveType = Literal[
    "cost_per_outcome",
    "net_value",
    "max_confirmed_outcomes",
]
SecondaryOperator = Literal["<=", ">="]


class MarketingRequest(BaseModel):
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_usd: Decimal
    objective: ObjectiveType
    success_event: str
    outcome_value_usd: Optional[Decimal] = None
    incentive_cost_usd: Optional[Decimal] = None
    secondary_metric: str
    secondary_operator: SecondaryOperator
    secondary_limit_pct: Decimal


class ScopeRecord(BaseModel):
    scope_id: str
    case_id: str
    country: Optional[str] = None
    region: Optional[str] = None
    audience: Optional[str] = None
    platform: Optional[str] = None
    channel: Optional[str] = None
    device: Optional[str] = None
    os: Optional[str] = None
    language: Optional[str] = None
    age_band: Optional[str] = None
    eligible: bool
    max_spend_usd: Optional[Decimal] = None


class AdRecord(BaseModel):
    ad_id: str
    campaign_id: str
    ad_copy: Optional[str] = None
    cta: Optional[str] = None
    media_path: Optional[str] = None
    ad_source: str
    brand: Optional[str] = None


class AdLimitRecord(BaseModel):
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: Optional[Decimal] = None
    remaining_capacity: Optional[int] = None
    effective_on: Optional[date] = None
    reported_on: date
    reason: Optional[str] = None


class DeliveryRecord(BaseModel):
    delivery_id: str
    scope_id: str
    delivery_date: date
    impressions: int
    clicks: int
    interactions: Optional[int] = None
    video_starts: Optional[int] = None
    spend_usd: Decimal
    ad_id: str


class OutcomeReport(BaseModel):
    report_id: str
    delivery_id: str
    event: str
    stage: str
    count: Optional[int] = None
    reported_on: date
    settles_on: Optional[date] = None
    measurement_definition: Optional[str] = None


class SecondaryReport(BaseModel):
    report_id: str
    delivery_id: str
    metric: str
    numerator: Optional[int] = None
    denominator: Optional[int] = None
    window_days: Optional[int] = None
    reported_on: date
    settles_on: Optional[date] = None


class ABTestRecord(BaseModel):
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: Optional[str] = None
    changed_element: Optional[str] = None
    held_fixed: Optional[str] = None
    reported_on: date


class VideoSegmentRecord(BaseModel):
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: Optional[int] = None
    playbacks_at_end: Optional[int] = None
    cta_clicks: Optional[int] = None
    reported_on: date


class ExcludedRecord(BaseModel):
    record_id: str
    table: str
    date_field: str
    record_date: date
    as_of: date
    reason: str
    detail: Optional[str] = None


class CaseEvidence(BaseModel):
    request: MarketingRequest
    brief_path: Optional[str] = None
    brief_text: Optional[str] = None
    scopes: list[ScopeRecord] = Field(default_factory=list)
    ads: dict[str, AdRecord] = Field(default_factory=dict)
    ad_limits: list[AdLimitRecord] = Field(default_factory=list)
    deliveries: list[DeliveryRecord] = Field(default_factory=list)
    outcome_reports: list[OutcomeReport] = Field(default_factory=list)
    secondary_reports: list[SecondaryReport] = Field(default_factory=list)
    ab_tests: list[ABTestRecord] = Field(default_factory=list)
    video_segments: list[VideoSegmentRecord] = Field(default_factory=list)
    excluded_records: list[ExcludedRecord] = Field(default_factory=list)


class DeliveryAssessment(BaseModel):
    delivery_id: str
    ad_id: str
    scope_id: str
    delivery_date: date
    spend_usd: Decimal
    qualifying_outcomes: Optional[int] = None
    primary_status: MetricStatus
    primary_report_id: Optional[str] = None
    primary_settles_on: Optional[date] = None
    superseded_outcome_ids: list[str] = Field(default_factory=list)
    secondary_numerator: Optional[int] = None
    secondary_denominator: Optional[int] = None
    secondary_rate_pct: Optional[Decimal] = None
    secondary_status: MetricStatus
    secondary_report_id: Optional[str] = None
    secondary_settles_on: Optional[date] = None
    secondary_window_days: Optional[int] = None
    superseded_secondary_ids: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class Candidate(BaseModel):
    ad_id: str
    scope_id: str
    ad_source: str = "campaign"
    scope_eligible: bool
    scope_max_spend_usd: Optional[Decimal] = None
    ad_limit_max_spend_usd: Optional[Decimal] = None
    ad_limit_ids: list[str] = Field(default_factory=list)
    effective_cap_usd: Optional[Decimal] = None
    total_spend_usd: Decimal = Decimal("0")
    qualifying_outcomes: Optional[int] = None
    primary_metric_name: str
    primary_value: Optional[Decimal] = None
    primary_unit: str = "USD"
    primary_status: MetricStatus
    secondary_metric_name: str
    secondary_numerator: Optional[int] = None
    secondary_denominator: Optional[int] = None
    secondary_value_pct: Optional[Decimal] = None
    secondary_status: MetricStatus
    secondary_operator: SecondaryOperator
    secondary_limit_pct: Decimal
    meets_secondary_limit: Optional[bool] = None
    fundable: bool = False
    exclusion_reasons: list[str] = Field(default_factory=list)
    assessments: list[DeliveryAssessment] = Field(default_factory=list)


class AllocationItem(BaseModel):
    ad_variant_id: str
    scope: dict[str, str]
    allocation_usd: Decimal


class EvidenceRef(BaseModel):
    source_id: str
    detail: str


class PlanResult(BaseModel):
    case_id: str
    allocations: list[AllocationItem] = Field(default_factory=list)
    unallocated_budget_usd: Decimal
    decision_metrics: list[dict[str, Any]] = Field(default_factory=list)
    creative_recommendations: list[dict[str, Any]] = Field(default_factory=list)
    comparisons: list[dict[str, Any]] = Field(default_factory=list)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    rationale: str
