"""MCC-FHIR Model Context Protocol (MCP) Server.

Exposes 10 grounded clinical research tools over MCP (stdio or SSE) backed by
the same OMOP CDM v5.4 + 16-MCC SNOMED ontology engine as the FHIR R4 REST API.
Prevents LLM terminology hallucinations by resolving all MCC concepts, SNOMED
inclusions/exclusions, clinical note standardization, and DQD checks deterministically.

Run:
    python -m app.mcp_server              # stdio transport (Claude / Cursor / Antigravity)
    python -m app.mcp_server --sse 8100   # HTTP SSE transport
"""

from __future__ import annotations

import argparse
import json
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServerClass
except ImportError:  # pragma: no cover - fallback for mcp<2
    from mcp.server.fastmcp import FastMCP as _MCPServerClass  # type: ignore

from app.cohort_engine import execute_cohort_query, parse_nl_cohort_query_with_llm
from app.db import get_conn, get_fhir_metadata, get_table_counts
from app.dqd_auditor import run_dqd_audit, run_roundtrip_fidelity_benchmark
from app.fhir_mapper import (
    condition_row_to_fhir,
    drug_row_to_fhir,
    measurement_row_to_fhir,
    person_row_to_fhir,
    procedure_row_to_fhir,
    validate_fhir_resource,
    visit_row_to_fhir,
)
from app.nlp_extractor import extract_mcc_from_text
from app.ontology import get_ontology

mcp = _MCPServerClass("mcc-fhir-omop-server")


@mcp.tool()
def list_mcc_categories() -> str:
    """List all 16 Multiple Chronic Condition (MCC) categories with SNOMED/OMOP counts."""
    return json.dumps(get_ontology().summary(), indent=2)


@mcp.tool()
def expand_mcc_ontology(query: str, limit: int = 25) -> str:
    """Resolve an MCC category name, alias (e.g. 'afib', 't2d'), or clinical term to SNOMED CT & OMOP IDs."""
    ont = get_ontology()
    cat = ont.resolve_category(query)
    if cat:
        return json.dumps(
            {
                "matched_category": cat["name"],
                "slug": cat["slug"],
                "unique_snomed_count": cat["unique_snomed_count"],
                "sample_mappings": cat["codes"][:limit],
            },
            indent=2,
        )
    return json.dumps({"query": query, "concept_matches": ont.search_concepts(query, limit=limit)}, indent=2)


@mcp.tool()
def get_warehouse_status() -> str:
    """Return OMOP CDM v5.4 table counts and FHIR R4 server health metadata."""
    with get_conn() as conn:
        counts = get_table_counts(conn)
    return json.dumps({"omop_cdm_version": "5.4", "fhir_version": "4.0.1", "table_counts": counts}, indent=2)


@mcp.tool()
def get_patient_timeline(patient_id: int) -> str:
    """Retrieve a patient's complete longitudinal FHIR R4 clinical summary (demographics, MCCs, meds, cognitive scores, procedures)."""
    with get_conn() as conn:
        prow = conn.execute("SELECT * FROM person WHERE person_id = ?", (patient_id,)).fetchone()
        if not prow:
            return json.dumps({"error": f"Patient/{patient_id} not found"})
        lrow = conn.execute("SELECT * FROM location WHERE location_id = ?", (prow["location_id"],)).fetchone() if prow["location_id"] else None
        concepts = {int(r["concept_id"]): r for r in conn.execute("SELECT * FROM concept").fetchall()}

        patient = person_row_to_fhir(prow, lrow, get_fhir_metadata(conn, "Patient", patient_id))
        encounters = [
            visit_row_to_fhir(r, get_fhir_metadata(conn, "Encounter", int(r["visit_occurrence_id"])))
            for r in conn.execute("SELECT * FROM visit_occurrence WHERE person_id = ? ORDER BY visit_start_date", (patient_id,)).fetchall()
        ]
        conditions = [
            condition_row_to_fhir(r, concepts.get(int(r["condition_concept_id"])), get_fhir_metadata(conn, "Condition", int(r["condition_occurrence_id"])))
            for r in conn.execute("SELECT * FROM condition_occurrence WHERE person_id = ? AND condition_concept_id != 0", (patient_id,)).fetchall()
        ]
        meds = [
            drug_row_to_fhir(r, concepts.get(int(r["drug_concept_id"])))
            for r in conn.execute("SELECT * FROM drug_exposure WHERE person_id = ?", (patient_id,)).fetchall()
        ]
        obs = [
            measurement_row_to_fhir(r, concepts.get(int(r["measurement_concept_id"])))
            for r in conn.execute("SELECT * FROM measurement WHERE person_id = ? ORDER BY measurement_date DESC LIMIT 20", (patient_id,)).fetchall()
        ]
        procs = [
            procedure_row_to_fhir(r, concepts.get(int(r["procedure_concept_id"])))
            for r in conn.execute("SELECT * FROM procedure_occurrence WHERE person_id = ?", (patient_id,)).fetchall()
        ]
    return json.dumps(
        {
            "patient": patient,
            "encounter_count": len(encounters),
            "conditions": conditions,
            "medications": meds,
            "recent_observations": obs,
            "procedures": procs,
        },
        indent=2,
    )


@mcp.tool()
def build_mcc_cohort(
    include_conditions: list[str] | None = None,
    exclude_conditions: list[str] | None = None,
    include_procedures: list[str] | None = None,
    exclude_procedures: list[str] | None = None,
    gender: str | None = None,
    min_age: int | None = None,
    max_age: int | None = None,
    min_mcc_count: int | None = None,
    max_mmse: float | None = None,
    limit: int = 25,
) -> str:
    """Build an MCC-AD research cohort with boolean (+) inclusion and (-) SNOMED exclusion across Conditions and Procedures."""
    with get_conn() as conn:
        res = execute_cohort_query(
            conn,
            include_conditions=include_conditions,
            exclude_conditions=exclude_conditions,
            include_procedures=include_procedures,
            exclude_procedures=exclude_procedures,
            gender=gender,
            min_age=min_age,
            max_age=max_age,
            min_mcc_count=min_mcc_count,
            max_mmse=max_mmse,
            limit=limit,
        )
    # Trim full bundle entries slightly for concise MCP responses
    res["patient_bundle"]["entry"] = res["patient_bundle"]["entry"][:limit]
    return json.dumps(res, indent=2)


@mcp.tool()
def nl_to_fhir_cohort(prompt: str, limit: int = 20) -> str:
    """Translate a natural-language cohort question into grounded FHIR R4 criteria and execute it over OMOP v5.4."""
    parsed = parse_nl_cohort_query_with_llm(prompt)
    with get_conn() as conn:
        result = execute_cohort_query(
            conn,
            include_conditions=parsed["include_conditions"],
            exclude_conditions=parsed["exclude_conditions"],
            include_procedures=parsed["include_procedures"],
            exclude_procedures=parsed["exclude_procedures"],
            gender=parsed["gender"],
            min_age=parsed["min_age"],
            max_age=parsed["max_age"],
            min_mcc_count=parsed["min_mcc_count"],
            max_mmse=parsed["max_mmse"],
            min_mmse=parsed["min_mmse"],
            limit=limit,
        )
    return json.dumps(
        {
            "parsed_criteria": parsed,
            "total_matched": result["total_matched"],
            "equivalent_fhir_query": result["equivalent_fhir_query"],
            "sample_patient_ids": result["matched_patient_ids"][:limit],
        },
        indent=2,
    )


@mcp.tool()
def extract_mcc_from_note(note_text: str, patient_id: str = "100001") -> str:
    """Run zero-shot MCC ontology NER ($extract-mcc) with negation detection to convert a clinical note into a FHIR R4 Bundle."""
    return json.dumps(extract_mcc_from_text(note_text=note_text, patient_id=patient_id), indent=2)


@mcp.tool()
def validate_fhir_json(resource_json: str) -> str:
    """Validate a FHIR R4 JSON resource against US Core & HL7 Vulcan FHIR-to-OMOP IG v1.0.0 rules."""
    resource: dict[str, Any] = json.loads(resource_json)
    return json.dumps(validate_fhir_resource(resource), indent=2)


@mcp.tool()
def run_data_quality_audit() -> str:
    """Execute the 16-check OHDSI DQD + Kahn/Bian + US Core conformance audit."""
    with get_conn() as conn:
        return json.dumps(run_dqd_audit(conn), indent=2)


@mcp.tool()
def compare_roundtrip_fidelity(sample_size: int = 200) -> str:
    """Benchmark FHIR->OMOP->FHIR field preservation: MCC-FHIR vs. legacy OMOPonFHIR v5.4/R4."""
    with get_conn() as conn:
        return json.dumps(run_roundtrip_fidelity_benchmark(conn, sample_size=sample_size), indent=2)


def main() -> None:
    parser = argparse.ArgumentParser(description="MCC-FHIR MCP Server")
    parser.add_argument("--sse", type=int, default=None, help="Run SSE transport on given port instead of stdio")
    args = parser.parse_args()
    if args.sse:
        mcp.settings.port = args.sse
        mcp.run(transport="sse")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
