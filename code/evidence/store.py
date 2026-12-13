"""Read-only SQLite and CSV evidence retrieval with strict as_of cutoff enforcement."""

from __future__ import annotations

import csv
import re
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Optional

from models import (
    ABTestRecord,
    AdLimitRecord,
    AdRecord,
    CaseEvidence,
    DeliveryRecord,
    ExcludedRecord,
    MarketingRequest,
    OutcomeReport,
    ScopeRecord,
    SecondaryReport,
    VideoSegmentRecord,
)

CAMPAIGN_ID_RE = re.compile(r"\bcampaign_\d+\b")


def _parse_date(val: Any) -> Optional[date]:
    if val is None or str(val).strip() == "":
        return None
    return date.fromisoformat(str(val).strip()[:10])


def _parse_decimal(val: Any) -> Optional[Decimal]:
    if val is None or str(val).strip() == "":
        return None
    return Decimal(str(val).strip())


def load_requests(csv_path: Path | str) -> list[MarketingRequest]:
    """Load marketing requests from CSV into validated MarketingRequest models."""
    requests: list[MarketingRequest] = []
    with open(csv_path, mode="r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            requests.append(
                MarketingRequest(
                    case_id=row["case_id"].strip(),
                    campaign_id=row["campaign_id"].strip(),
                    question=row["question"].strip(),
                    as_of=date.fromisoformat(row["as_of"].strip()),
                    decision_deadline=date.fromisoformat(row["decision_deadline"].strip()),
                    budget_usd=Decimal(row["budget_usd"].strip()),
                    objective=row["objective"].strip(),  # type: ignore[arg-type]
                    success_event=row["success_event"].strip(),
                    outcome_value_usd=_parse_decimal(row.get("outcome_value_usd")),
                    incentive_cost_usd=_parse_decimal(row.get("incentive_cost_usd")),
                    secondary_metric=row["secondary_metric"].strip(),
                    secondary_operator=row["secondary_operator"].strip(),  # type: ignore[arg-type]
                    secondary_limit_pct=Decimal(row["secondary_limit_pct"].strip()),
                )
            )
    return requests


class DatasetStore:
    """Read-only interface to the kickoff SQLite databases and campaign briefs."""

    DB_FILES = (
        "case_scopes",
        "delivery_report",
        "ads",
        "ad_limits",
        "outcome_reports",
        "secondary_reports",
        "ab_tests",
        "video_segment_metrics",
    )

    def __init__(self, dataset_dir: Path | str = "dataset") -> None:
        self.dataset_dir = Path(dataset_dir).resolve()
        self._conns: dict[str, sqlite3.Connection] = {}
        self._briefs: dict[str, tuple[str, str]] = {}
        self._index_briefs()

    def _index_briefs(self) -> None:
        briefs_dir = self.dataset_dir / "campaign_briefs"
        if not briefs_dir.exists():
            return
        for path in sorted(briefs_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            match = CAMPAIGN_ID_RE.search(text)
            if match:
                self._briefs[match.group(0)] = (str(path.relative_to(self.dataset_dir.parent)), text)

    def _conn(self, name: str) -> sqlite3.Connection:
        if name not in self._conns:
            db_path = self.dataset_dir / f"{name}.sqlite"
            uri = f"{db_path.as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            conn.row_factory = sqlite3.Row
            self._conns[name] = conn
        return self._conns[name]

    def close(self) -> None:
        for conn in self._conns.values():
            conn.close()
        self._conns.clear()

    def __enter__(self) -> "DatasetStore":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _query(self, db: str, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        cur = self._conn(db).execute(sql, tuple(params))
        return [dict(row) for row in cur.fetchall()]

    def get_brief(self, campaign_id: str) -> tuple[Optional[str], Optional[str]]:
        return self._briefs.get(campaign_id, (None, None))

    def fetch_case_evidence(self, request: MarketingRequest) -> CaseEvidence:
        """Retrieve all records for a case, strictly enforcing request.as_of as cutoff.

        Any dated record published/delivered after request.as_of is excluded from
        active evidence and logged in excluded_records for trace transparency.
        """
        as_of = request.as_of
        brief_path, brief_text = self.get_brief(request.campaign_id)
        excluded: list[ExcludedRecord] = []

        # 1. Scopes for this case_id
        scope_rows = self._query(
            "case_scopes",
            "SELECT * FROM case_scopes WHERE case_id = ? ORDER BY scope_id",
            (request.case_id,),
        )
        scopes = [
            ScopeRecord(
                scope_id=r["scope_id"],
                case_id=r["case_id"],
                country=r["country"],
                region=r["region"],
                audience=r["audience"],
                platform=r["platform"],
                channel=r["channel"],
                device=r["device"],
                os=r["os"],
                language=r["language"],
                age_band=r["age_band"],
                eligible=bool(r["eligible"]),
                max_spend_usd=_parse_decimal(r["max_spend_usd"]),
            )
            for r in scope_rows
        ]
        scope_ids = [s.scope_id for s in scopes]

        if not scope_ids:
            return CaseEvidence(
                request=request,
                brief_path=brief_path,
                brief_text=brief_text,
                scopes=scopes,
            )

        scope_ph = ",".join("?" for _ in scope_ids)

        # 2. Deliveries for these scopes, enforcing delivery_date <= as_of
        delivery_rows = self._query(
            "delivery_report",
            f"SELECT * FROM delivery_report WHERE scope_id IN ({scope_ph}) ORDER BY delivery_id",
            scope_ids,
        )
        deliveries: list[DeliveryRecord] = []
        for r in delivery_rows:
            d_date = _parse_date(r["delivery_date"])
            assert d_date is not None
            if d_date > as_of:
                excluded.append(
                    ExcludedRecord(
                        record_id=r["delivery_id"],
                        table="delivery_report",
                        date_field="delivery_date",
                        record_date=d_date,
                        as_of=as_of,
                        reason="delivered_after_as_of",
                        detail=f"scope={r['scope_id']}, ad={r['ad_id']}",
                    )
                )
                continue
            deliveries.append(
                DeliveryRecord(
                    delivery_id=r["delivery_id"],
                    scope_id=r["scope_id"],
                    delivery_date=d_date,
                    impressions=int(r["impressions"]),
                    clicks=int(r["clicks"]),
                    interactions=int(r["interactions"]) if r["interactions"] is not None else None,
                    video_starts=int(r["video_starts"]) if r["video_starts"] is not None else None,
                    spend_usd=Decimal(str(r["spend_usd"])),
                    ad_id=r["ad_id"],
                )
            )

        delivery_ids = [d.delivery_id for d in deliveries]
        ad_ids = sorted({d.ad_id for d in deliveries})

        # 3. Ads metadata
        ads: dict[str, AdRecord] = {}
        if ad_ids:
            ad_ph = ",".join("?" for _ in ad_ids)
            for r in self._query(
                "ads",
                f"SELECT * FROM ads WHERE ad_id IN ({ad_ph}) ORDER BY ad_id",
                ad_ids,
            ):
                ads[r["ad_id"]] = AdRecord(
                    ad_id=r["ad_id"],
                    campaign_id=r["campaign_id"],
                    ad_copy=r["ad_copy"],
                    cta=r["cta"],
                    media_path=r["media_path"],
                    ad_source=r["ad_source"],
                    brand=r["brand"],
                )

        # 4. Ad limits for these scopes, enforcing reported_on <= as_of
        ad_limits: list[AdLimitRecord] = []
        limit_rows = self._query(
            "ad_limits",
            f"SELECT * FROM ad_limits WHERE scope_id IN ({scope_ph}) ORDER BY limit_id",
            scope_ids,
        )
        for r in limit_rows:
            rep_date = _parse_date(r["reported_on"])
            assert rep_date is not None
            if rep_date > as_of:
                excluded.append(
                    ExcludedRecord(
                        record_id=r["limit_id"],
                        table="ad_limits",
                        date_field="reported_on",
                        record_date=rep_date,
                        as_of=as_of,
                        reason="reported_after_as_of",
                        detail=f"scope={r['scope_id']}, ad={r['ad_id']}",
                    )
                )
                continue
            ad_limits.append(
                AdLimitRecord(
                    limit_id=r["limit_id"],
                    scope_id=r["scope_id"],
                    ad_id=r["ad_id"],
                    max_spend_usd=_parse_decimal(r["max_spend_usd"]),
                    remaining_capacity=(
                        int(r["remaining_capacity"])
                        if r["remaining_capacity"] is not None
                        else None
                    ),
                    effective_on=_parse_date(r["effective_on"]),
                    reported_on=rep_date,
                    reason=r["reason"],
                )
            )

        # 5. Outcome reports, secondary reports, A/B tests, video segments for deliveries
        outcome_reports: list[OutcomeReport] = []
        secondary_reports: list[SecondaryReport] = []
        ab_tests: list[ABTestRecord] = []
        video_segments: list[VideoSegmentRecord] = []

        if delivery_ids:
            del_ph = ",".join("?" for _ in delivery_ids)

            for r in self._query(
                "outcome_reports",
                f"SELECT * FROM outcome_reports WHERE delivery_id IN ({del_ph}) ORDER BY reported_on, report_id",
                delivery_ids,
            ):
                rep_date = _parse_date(r["reported_on"])
                assert rep_date is not None
                if rep_date > as_of:
                    excluded.append(
                        ExcludedRecord(
                            record_id=r["report_id"],
                            table="outcome_reports",
                            date_field="reported_on",
                            record_date=rep_date,
                            as_of=as_of,
                            reason="reported_after_as_of",
                            detail=f"delivery={r['delivery_id']}, event={r['event']}, count={r['count']}",
                        )
                    )
                    continue
                outcome_reports.append(
                    OutcomeReport(
                        report_id=r["report_id"],
                        delivery_id=r["delivery_id"],
                        event=r["event"],
                        stage=r["stage"],
                        count=int(r["count"]) if r["count"] is not None else None,
                        reported_on=rep_date,
                        settles_on=_parse_date(r["settles_on"]),
                        measurement_definition=r["measurement_definition"],
                    )
                )

            for r in self._query(
                "secondary_reports",
                f"SELECT * FROM secondary_reports WHERE delivery_id IN ({del_ph}) ORDER BY reported_on, report_id",
                delivery_ids,
            ):
                rep_date = _parse_date(r["reported_on"])
                assert rep_date is not None
                if rep_date > as_of:
                    excluded.append(
                        ExcludedRecord(
                            record_id=r["report_id"],
                            table="secondary_reports",
                            date_field="reported_on",
                            record_date=rep_date,
                            as_of=as_of,
                            reason="reported_after_as_of",
                            detail=f"delivery={r['delivery_id']}, metric={r['metric']}, num={r['numerator']}/{r['denominator']}",
                        )
                    )
                    continue
                secondary_reports.append(
                    SecondaryReport(
                        report_id=r["report_id"],
                        delivery_id=r["delivery_id"],
                        metric=r["metric"],
                        numerator=int(r["numerator"]) if r["numerator"] is not None else None,
                        denominator=int(r["denominator"]) if r["denominator"] is not None else None,
                        window_days=int(r["window_days"]) if r["window_days"] is not None else None,
                        reported_on=rep_date,
                        settles_on=_parse_date(r["settles_on"]),
                    )
                )

            # Follow ab_tests by delivery_id -> full comparison_id
            comp_rows = self._query(
                "ab_tests",
                f"SELECT DISTINCT comparison_id FROM ab_tests WHERE delivery_id IN ({del_ph})",
                delivery_ids,
            )
            comp_ids = [r["comparison_id"] for r in comp_rows]
            if comp_ids:
                comp_ph = ",".join("?" for _ in comp_ids)
                for r in self._query(
                    "ab_tests",
                    f"SELECT * FROM ab_tests WHERE comparison_id IN ({comp_ph}) ORDER BY comparison_id, arm_id",
                    comp_ids,
                ):
                    rep_date = _parse_date(r["reported_on"])
                    assert rep_date is not None
                    if rep_date > as_of:
                        excluded.append(
                            ExcludedRecord(
                                record_id=f"{r['comparison_id']}:{r['arm_id']}",
                                table="ab_tests",
                                date_field="reported_on",
                                record_date=rep_date,
                                as_of=as_of,
                                reason="reported_after_as_of",
                                detail=f"delivery={r['delivery_id']}",
                            )
                        )
                        continue
                    ab_tests.append(
                        ABTestRecord(
                            comparison_id=r["comparison_id"],
                            arm_id=r["arm_id"],
                            delivery_id=r["delivery_id"],
                            assignment_method=r["assignment_method"],
                            changed_element=r["changed_element"],
                            held_fixed=r["held_fixed"],
                            reported_on=rep_date,
                        )
                    )

            for r in self._query(
                "video_segment_metrics",
                f"SELECT * FROM video_segment_metrics WHERE delivery_id IN ({del_ph}) ORDER BY delivery_id, segment_start_ms",
                delivery_ids,
            ):
                rep_date = _parse_date(r["reported_on"])
                assert rep_date is not None
                if rep_date > as_of:
                    excluded.append(
                        ExcludedRecord(
                            record_id=r["segment_report_id"],
                            table="video_segment_metrics",
                            date_field="reported_on",
                            record_date=rep_date,
                            as_of=as_of,
                            reason="reported_after_as_of",
                            detail=f"delivery={r['delivery_id']}",
                        )
                    )
                    continue
                video_segments.append(
                    VideoSegmentRecord(
                        segment_report_id=r["segment_report_id"],
                        delivery_id=r["delivery_id"],
                        segment_start_ms=int(r["segment_start_ms"]),
                        segment_end_ms=int(r["segment_end_ms"]),
                        playbacks_at_start=(
                            int(r["playbacks_at_start"])
                            if r["playbacks_at_start"] is not None
                            else None
                        ),
                        playbacks_at_end=(
                            int(r["playbacks_at_end"])
                            if r["playbacks_at_end"] is not None
                            else None
                        ),
                        cta_clicks=int(r["cta_clicks"]) if r["cta_clicks"] is not None else None,
                        reported_on=rep_date,
                    )
                )

        return CaseEvidence(
            request=request,
            brief_path=brief_path,
            brief_text=brief_text,
            scopes=scopes,
            ads=ads,
            ad_limits=ad_limits,
            deliveries=deliveries,
            outcome_reports=outcome_reports,
            secondary_reports=secondary_reports,
            ab_tests=ab_tests,
            video_segments=video_segments,
            excluded_records=excluded,
        )

    def get_reference_record(
        self,
        as_of: date,
        delivery_id: Optional[str] = None,
        ad_id: Optional[str] = None,
        scope_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Look up an explicitly named peer or historical record, strictly filtered by as_of."""
        result: dict[str, Any] = {"as_of": as_of.isoformat()}
        if delivery_id:
            rows = self._query(
                "delivery_report",
                "SELECT * FROM delivery_report WHERE delivery_id = ? AND delivery_date <= ?",
                (delivery_id, as_of.isoformat()),
            )
            result["delivery"] = rows[0] if rows else None
            if rows:
                ad_id = ad_id or rows[0]["ad_id"]
                scope_id = scope_id or rows[0]["scope_id"]
                result["outcome_reports"] = self._query(
                    "outcome_reports",
                    "SELECT * FROM outcome_reports WHERE delivery_id = ? AND reported_on <= ? ORDER BY reported_on, report_id",
                    (delivery_id, as_of.isoformat()),
                )
                result["secondary_reports"] = self._query(
                    "secondary_reports",
                    "SELECT * FROM secondary_reports WHERE delivery_id = ? AND reported_on <= ? ORDER BY reported_on, report_id",
                    (delivery_id, as_of.isoformat()),
                )
        if ad_id:
            rows = self._query("ads", "SELECT * FROM ads WHERE ad_id = ?", (ad_id,))
            result["ad"] = rows[0] if rows else None
        if scope_id:
            rows = self._query("case_scopes", "SELECT * FROM case_scopes WHERE scope_id = ?", (scope_id,))
            result["scope"] = rows[0] if rows else None
        return result
