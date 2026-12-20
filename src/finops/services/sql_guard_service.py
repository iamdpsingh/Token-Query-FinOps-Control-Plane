"""SQL Cost Guard orchestration service: AST rules, scan dry-run, cost caps, and ledger."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from finops.domain.errors import SqlPolicyBlockedError
from finops.domain.models import (
    LedgerEvent,
    LedgerEventType,
    SqlAnalysisResult,
    SqlExecutionResult,
    SqlVerdict,
    SqlViolation,
    SqlViolationSeverity,
    TenantPolicy,
    micro_usd_to_usd_str,
)
from finops.domain.sql_guard import SqlTableCatalog, analyze_sql_ast, default_sql_catalog
from finops.domain.sql_rewriter import suggest_safe_rewrite
from finops.ports.interfaces import EventLedgerPublisher, WarehouseClient
from finops.telemetry.metrics import FinOpsMetrics

_NON_ESTIMABLE_RULES = frozenset({"FORBIDDEN_DML_DDL", "MULTI_STATEMENT_SQL"})


class SqlGuardService:
    """Validates SQL AST, estimates warehouse scan cost, enforces caps, and emits ledger events."""

    def __init__(
        self,
        *,
        warehouse: WarehouseClient,
        ledger_publisher: EventLedgerPublisher,
        metrics: FinOpsMetrics,
        catalog: SqlTableCatalog | None = None,
    ) -> None:
        self._warehouse = warehouse
        self._ledger = ledger_publisher
        self._metrics = metrics
        self._catalog = catalog if catalog is not None else default_sql_catalog()

    async def analyze(
        self,
        *,
        policy: TenantPolicy,
        sql: str,
        dialect: str,
        request_id: str,
        feature_tag: str = "default",
        publish_ledger: bool = True,
    ) -> SqlAnalysisResult:
        ast_result = analyze_sql_ast(sql, dialect=dialect, catalog=self._catalog)
        violations = list(ast_result.violations)
        non_estimable = any(v.rule_id in _NON_ESTIMABLE_RULES for v in violations)

        if non_estimable:
            estimated_bytes = 0
            billable_bytes = 0
            estimated_micro_usd = 0
        else:
            estimate = await self._warehouse.estimate_query(sql=sql, dialect=dialect)
            estimated_bytes = estimate.estimated_bytes
            billable_bytes = estimate.billable_bytes
            estimated_micro_usd = estimate.estimated_micro_usd
            if estimated_micro_usd > policy.max_sql_query_micro_usd:
                violations.append(
                    SqlViolation(
                        rule_id="COST_CAP_EXCEEDED",
                        severity=SqlViolationSeverity.BLOCK,
                        table=(
                            estimate.referenced_tables[0] if estimate.referenced_tables else None
                        ),
                        column=None,
                        message=(
                            f"Estimated scan cost ${micro_usd_to_usd_str(estimated_micro_usd)} "
                            f"exceeds tenant limit "
                            f"${micro_usd_to_usd_str(policy.max_sql_query_micro_usd)}."
                        ),
                    )
                )

        final_violations = tuple(violations)
        if any(v.severity is SqlViolationSeverity.BLOCK for v in final_violations):
            verdict = SqlVerdict.BLOCKED
        elif final_violations:
            verdict = SqlVerdict.WARN
        else:
            verdict = SqlVerdict.ALLOWED

        ast_violations_for_rewrite = tuple(
            v for v in final_violations if v.rule_id != "COST_CAP_EXCEEDED"
        )
        suggested_rewrite: str | None = None
        savings_pct = 0.0
        if ast_violations_for_rewrite:
            suggested_rewrite, savings_pct = suggest_safe_rewrite(
                sql,
                dialect=dialect,
                violations=ast_violations_for_rewrite,
                catalog=self._catalog,
            )

        analysis = SqlAnalysisResult(
            request_id=request_id,
            verdict=verdict,
            dialect=dialect,
            estimated_bytes=estimated_bytes,
            billable_bytes=billable_bytes,
            estimated_micro_usd=estimated_micro_usd,
            max_allowed_micro_usd=policy.max_sql_query_micro_usd,
            violations=final_violations,
            suggested_rewrite=suggested_rewrite,
            estimated_rewrite_savings_pct=savings_pct,
        )

        if publish_ledger:
            await self._record_event(
                analysis=analysis,
                tenant_id=policy.tenant_id,
                feature_tag=feature_tag,
                actual_micro_usd=0,
            )
        return analysis

    async def execute(
        self,
        *,
        policy: TenantPolicy,
        sql: str,
        dialect: str,
        request_id: str,
        max_rows: int = 1000,
        feature_tag: str = "default",
    ) -> tuple[SqlAnalysisResult, SqlExecutionResult]:
        analysis = await self.analyze(
            policy=policy,
            sql=sql,
            dialect=dialect,
            request_id=request_id,
            feature_tag=feature_tag,
            publish_ledger=False,
        )
        if analysis.verdict is SqlVerdict.BLOCKED:
            await self._record_event(
                analysis=analysis,
                tenant_id=policy.tenant_id,
                feature_tag=feature_tag,
                actual_micro_usd=0,
            )
            raise SqlPolicyBlockedError(
                "SQL query blocked by FinOps policy guard.",
                details={
                    "request_id": request_id,
                    "verdict": analysis.verdict.value,
                    "estimated_usd": micro_usd_to_usd_str(analysis.estimated_micro_usd),
                    "max_allowed_usd": micro_usd_to_usd_str(analysis.max_allowed_micro_usd),
                    "violations": [
                        {
                            "rule_id": v.rule_id,
                            "severity": v.severity.value,
                            "table": v.table,
                            "column": v.column,
                            "message": v.message,
                        }
                        for v in analysis.violations
                    ],
                    "suggested_rewrite": analysis.suggested_rewrite,
                },
            )

        execution = await self._warehouse.execute_readonly(
            sql=sql,
            dialect=dialect,
            max_rows=max_rows,
        )
        await self._record_event(
            analysis=analysis,
            tenant_id=policy.tenant_id,
            feature_tag=feature_tag,
            actual_micro_usd=execution.actual_micro_usd,
        )
        return analysis, execution

    async def _record_event(
        self,
        *,
        analysis: SqlAnalysisResult,
        tenant_id: str,
        feature_tag: str,
        actual_micro_usd: int,
    ) -> None:
        primary_rule = analysis.violations[0].rule_id if analysis.violations else "NONE"
        saved_micro_usd = (
            analysis.estimated_micro_usd if analysis.verdict is SqlVerdict.BLOCKED else 0
        )
        self._metrics.record_sql_decision(
            dialect=analysis.dialect,
            verdict=analysis.verdict.value,
            primary_rule=primary_rule,
            saved_micro_usd=saved_micro_usd,
        )
        event = LedgerEvent(
            event_id=str(uuid.uuid4()),
            event_type=LedgerEventType.SQL_QUERY,
            event_ts=datetime.now(tz=UTC),
            request_id=analysis.request_id,
            tenant_id=tenant_id,
            feature_tag=feature_tag,
            payload={
                "dialect": analysis.dialect,
                "verdict": analysis.verdict.value,
                "primary_rule": primary_rule,
                "estimated_bytes": analysis.estimated_bytes,
                "billable_bytes": analysis.billable_bytes,
                "estimated_micro_usd": analysis.estimated_micro_usd,
                "actual_micro_usd": actual_micro_usd,
            },
        )
        await self._ledger.publish(event)
