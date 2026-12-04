# -*- coding: utf-8 -*-
"""Paridade da CONTA da economia do lead: Python × contrato TS (bit a bit).

A fixture `frontend/lib/utils/__tests__/fixtures/lead_economics_compute_cases.json`
é GERADA por `frontend/scripts/generate-lead-economics-compute-fixture.ts`, que roda
`normalizeLeadEconomics` + `getRowLeadEconomics` + `aggregateRowsLeadEconomics` do
frontend: os `expected` são o que a tela calcula. O teste irmão
(`lib/utils/__tests__/leadEconomicsCompute.test.ts`) confere que a fixture é a saída
atual do gerador. Igualdade EXATA de float: as duas contas fazem as mesmas operações
na mesma ordem, e o JSON do JS devolve o double exato.
"""
import json
from pathlib import Path

from app.services.lead_economics import (
    aggregate_rows_lead_economics,
    get_row_lead_economics,
    lead_margin_status,
    normalize_lead_economics,
)

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "frontend" / "lib" / "utils" / "__tests__" / "fixtures" / "lead_economics_compute_cases.json"
)
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _result(r):
    """Mesma forma do `serializeResult` do gerador."""
    return {
        "leadsScored": r["leads_scored"],
        "revenuePerLead": r["revenue_per_lead"],
        "contributionPerLead": r["contribution_per_lead"],
        "cplCeiling": r["cpl_ceiling"],
        "cplActual": r["cpl_actual"],
        "margin": r["margin"],
        "targetMargin": r["target_margin"],
        "lowSample": r["low_sample"],
        "bands": [
            {
                "index": b["index"], "min": b["min"], "max": b["max"], "product": b["product"]["id"],
                "conversion": b["conversion"], "leads": b["leads"], "share": b["share"],
                "revenuePerLead": b["revenue_per_lead"], "contributionPerLead": b["contribution_per_lead"],
                "ceilingPerLead": b["ceiling_per_lead"],
            }
            for b in r["bands"]
        ],
        "periods": None if r["periods"] is None else [
            {"index": p["index"], "start": p["start"], "result": _result(p["result"])} for p in r["periods"]
        ],
    }


def _summary(s):
    a = s["aggregate"]
    return {
        "aggregate": None if a is None else {
            "leadsScored": a["leads_scored"], "revenuePerLead": a["revenue_per_lead"],
            "contributionPerLead": a["contribution_per_lead"], "cplCeiling": a["cpl_ceiling"],
            "cplActual": a["cpl_actual"], "margin": a["margin"], "targetMargin": a["target_margin"],
            "lowSample": a["low_sample"],
        },
        "excludedMixed": s["excluded_mixed"],
        "excludedNoEconomics": s["excluded_no_economics"],
        "excludedNoPeriodSplit": s["excluded_no_period_split"],
        "rowsWithMargin": s["rows_with_margin"],
        "rowsBelowTarget": s["rows_below_target"],
    }


def _strict(value):
    """`True == 1` e `1 == 1.0` no Python: compara também o tipo de bool/None, e float pelo bit."""
    if isinstance(value, dict):
        return {k: _strict(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strict(v) for v in value]
    if isinstance(value, bool) or value is None:
        return (type(value).__name__, value)
    if isinstance(value, (int, float)):
        return ("num", float(value).hex())
    return value


def test_fixture_cobre_todos_os_desfechos():
    desfechos = {row.get("unavailable", "ok") for c in CASES for row in c["expected"]["rows"]}
    assert desfechos == {"ok", "no-economics", "mixed-economics", "no-scored-leads", "no-period-split", "period-split-stale"}
    assert len(CASES) >= 300


def test_conta_identica_ao_contrato():
    divergentes = []
    for case in CASES:
        by_pack = {k: normalize_lead_economics(v) for k, v in case["by_pack"].items()}
        rows = []
        for row in case["rows"]:
            outcome = get_row_lead_economics(row, by_pack)
            if "result" in outcome:
                r = outcome["result"]
                rows.append({"result": _result(r), "status": lead_margin_status(r["margin"], r["target_margin"])})
            else:
                rows.append({"unavailable": outcome["unavailable"]})
        got = {"rows": rows, "aggregate": _summary(aggregate_rows_lead_economics(case["rows"], by_pack))}
        if _strict(got) != _strict(case["expected"]):
            divergentes.append(case["name"])
    assert divergentes == [], f"{len(divergentes)} caso(s) divergem do contrato: {divergentes[:10]}"
