"""MCC-FHIR FastAPI Service: Dual-Protocol FHIR R4 + Ontology + DQD Workbench.

Exposes:
- HL7 FHIR R4 REST API (`/fhir/metadata`, `Patient`, `Encounter`, `Condition`,
  `MedicationRequest`, `Observation`, `Procedure` with `:not` SNOMED exclusion,
  `DocumentReference`, `$extract-mcc`, `Group/$cohort`, `$validate`)
- MCC 16-Category Ontology & Terminology API (`/api/ontology/*`)
- Automated OHDSI DQD & Round-Trip Fidelity API (`/api/dqd/*`)
- Natural-Language Cohort Query Translator (`/api/nl-query`)
- Interactive Web Workbench UI (`/`)
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import __version__
from app.cohort_engine import execute_cohort_query, parse_nl_cohort_query_with_llm
from app.db import get_conn, get_fhir_metadata, get_fhir_metadata_bulk, get_table_counts
from app.dqd_auditor import run_dqd_audit, run_roundtrip_fidelity_benchmark
from app.fhir_mapper import (
    US_CORE_PROFILES,
    VULCAN_IG_VERSION,
    condition_row_to_fhir,
    drug_row_to_fhir,
    ingest_condition,
    ingest_encounter,
    ingest_patient,
    make_bundle,
    measurement_row_to_fhir,
    note_row_to_fhir,
    person_row_to_fhir,
    procedure_row_to_fhir,
    validate_fhir_resource,
    visit_row_to_fhir,
)
from app.nlp_extractor import extract_from_document_reference, extract_mcc_from_text
from app.ontology import SNOMED_PROCEDURES, get_ontology

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title="MCC-FHIR: Dual-Protocol FHIR R4 + MCP Server over OMOP CDM v5.4",
    description=(
        "Zero-schema-mutation HL7 FHIR R4 REST & MCP interoperability service over OMOP CDM v5.4 "
        "aligned with US Core and HL7 Vulcan FHIR-to-OMOP IG v1.0.0."
    ),
    version=__version__,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1024)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _base_url(request: Request) -> str:
    url = str(request.base_url).rstrip("/")
    proto = request.headers.get("x-forwarded-proto")
    if proto == "https" and url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    return f"{url}/fhir"


class CohortQueryRequest(BaseModel):
    include_conditions: list[str] = Field(default_factory=list)
    exclude_conditions: list[str] = Field(default_factory=list)
    include_procedures: list[str] = Field(default_factory=list)
    exclude_procedures: list[str] = Field(default_factory=list)
    gender: str | None = None
    min_age: int | None = None
    max_age: int | None = None
    min_mcc_count: int | None = None
    max_mmse: float | None = None
    min_mmse: float | None = None
    limit: int = Field(default=50, ge=1, le=2000)


class ExtractNoteRequest(BaseModel):
    text: str | None = None
    patient_id: str = "100001"
    document_reference_id: str | None = None
    document_reference: dict[str, Any] | None = None


class NLQueryRequest(BaseModel):
    prompt: str
    limit: int = Field(default=50, ge=1, le=2000)
    use_llm: bool = True


# ---------------------------------------------------------------------------
# Web UI & Health
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_file = STATIC_DIR / "index.html"
    if html_file.exists():
        return HTMLResponse(html_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>MCC-FHIR R4 + MCP Server</h1><p>Visit <a href='/docs'>/docs</a> or <a href='/fhir/metadata'>/fhir/metadata</a>.</p>")


@app.get("/tutorial", response_class=HTMLResponse)
def tutorial() -> HTMLResponse:
    html_file = STATIC_DIR / "tutorial.html"
    if html_file.exists():
        return HTMLResponse(html_file.read_text(encoding="utf-8"))
    raise HTTPException(status_code=404, detail="Tutorial page not found")


@app.get("/health")
def health() -> dict[str, Any]:
    with get_conn() as conn:
        counts = get_table_counts(conn)
    ont = get_ontology()
    return {
        "status": "ok",
        "service": "MCC-FHIR",
        "version": __version__,
        "fhir_version": "4.0.1",
        "omop_cdm_version": "5.4",
        "vulcan_ig_version": VULCAN_IG_VERSION,
        "mcc_categories": ont.raw["total_categories"],
        "mcc_snomed_mappings": ont.raw["total_mappings"],
        "nl_llm_enabled": bool(os.getenv("OPENAI_API_KEY", "").strip()),
        "nl_llm_model": (os.getenv("OPENAI_MODEL", "gpt-6-luna").strip() or "gpt-6-luna") if os.getenv("OPENAI_API_KEY", "").strip() else None,
        "table_counts": counts,
    }


# ---------------------------------------------------------------------------
# HL7 FHIR R4 Endpoints
# ---------------------------------------------------------------------------

@app.get("/fhir/metadata")
def fhir_metadata(request: Request) -> JSONResponse:
    cap = {
        "resourceType": "CapabilityStatement",
        "id": "mcc-fhir-r4-omop54",
        "status": "active",
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "publisher": "MCC-FHIR Open Interoperability Consortium (UTHealth Houston, Mayo Clinic, Indiana University)",
        "kind": "instance",
        "software": {"name": "MCC-FHIR Dual-Protocol Facade", "version": __version__},
        "implementation": {
            "description": "Zero-schema-mutation FHIR R4 + MCP Server over OMOP CDM v5.4",
            "url": _base_url(request),
        },
        "fhirVersion": "4.0.1",
        "format": ["json", "application/fhir+json"],
        "implementationGuide": [
            "http://hl7.org/fhir/us/core/ImplementationGuide/hl7.fhir.us.core",
            f"http://hl7.org/fhir/uv/omop/ImplementationGuide/hl7.fhir.uv.omop|{VULCAN_IG_VERSION}",
        ],
        "rest": [
            {
                "mode": "server",
                "resource": [
                    {
                        "type": rtype,
                        "profile": prof,
                        "interaction": [{"code": "read"}, {"code": "search-type"}, {"code": "create"}],
                        "searchParam": [
                            {"name": "patient", "type": "reference"},
                            {"name": "code", "type": "token"},
                            {"name": "code:not", "type": "token"},
                            {"name": "mcc-category", "type": "token"},
                        ],
                    }
                    for rtype, prof in US_CORE_PROFILES.items()
                ],
                "operation": [
                    {"name": "validate", "definition": "http://hl7.org/fhir/OperationDefinition/Resource-validate"},
                    {"name": "cohort", "definition": "https://mcc-ad.github.io/fhir/OperationDefinition/Group-cohort"},
                    {"name": "extract-mcc", "definition": "https://mcc-ad.github.io/fhir/OperationDefinition/DocumentReference-extract-mcc"},
                ],
            }
        ],
    }
    return JSONResponse(cap, media_type="application/fhir+json")


@app.get("/fhir/Patient")
def search_patients(
    request: Request,
    gender: str | None = None,
    name: str | None = None,
    min_age: int | None = None,
    max_age: int | None = None,
    _count: int = Query(default=50, ge=1, le=2000),
    _offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    where = ["1=1"]
    params: list[Any] = []
    if gender and gender.lower() in ("male", "female"):
        where.append("gender_concept_id = ?")
        params.append(8532 if gender.lower() == "female" else 8507)
    if min_age is not None:
        where.append("year_of_birth <= ?")
        params.append(2026 - min_age)
    if max_age is not None:
        where.append("year_of_birth >= ?")
        params.append(2026 - max_age)

    with get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM person WHERE {' AND '.join(where)} ORDER BY person_id", params).fetchall()
        locs = {int(r["location_id"]): r for r in conn.execute("SELECT * FROM location").fetchall()}
        p_meta = get_fhir_metadata_bulk(conn, "Patient", [int(r["person_id"]) for r in rows])

    resources = [person_row_to_fhir(r, locs.get(r["location_id"]), p_meta.get(int(r["person_id"]))) for r in rows]
    if name:
        q = name.strip().lower()
        resources = [
            p for p in resources
            if any(q in f"{' '.join(n.get('given', []))} {n.get('family', '')}".lower() for n in p.get("name", []))
        ]
    total = len(resources)
    page = resources[_offset : _offset + _count]
    return JSONResponse(make_bundle(page, total=total, base_url=_base_url(request)), media_type="application/fhir+json")


@app.get("/fhir/Patient/{patient_id}")
def read_patient(patient_id: int) -> JSONResponse:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM person WHERE person_id = ?", (patient_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Patient/{patient_id} not found")
        lrow = conn.execute("SELECT * FROM location WHERE location_id = ?", (row["location_id"],)).fetchone() if row["location_id"] else None
        res = person_row_to_fhir(row, lrow, get_fhir_metadata(conn, "Patient", patient_id))
    return JSONResponse(res, media_type="application/fhir+json")


@app.post("/fhir/Patient", status_code=201)
def create_patient(resource: dict[str, Any]) -> JSONResponse:
    if resource.get("resourceType") != "Patient":
        raise HTTPException(status_code=400, detail="Expected resourceType='Patient'")
    with get_conn() as conn:
        created = ingest_patient(conn, resource)
    return JSONResponse(created, status_code=201, media_type="application/fhir+json")


@app.get("/fhir/Encounter")
def search_encounters(
    request: Request,
    patient: str | None = None,
    status: str | None = None,
    class_code: str | None = Query(default=None, alias="class"),
    _count: int = Query(default=50, ge=1, le=2000),
    _offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    where = ["1=1"]
    params: list[Any] = []
    if patient:
        pid = int(patient.split("/")[-1])
        where.append("person_id = ?")
        params.append(pid)
    if class_code:
        where.append("visit_source_value = ?")
        params.append(class_code.upper())

    with get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM visit_occurrence WHERE {' AND '.join(where)} ORDER BY visit_start_date DESC", params).fetchall()
        v_meta = get_fhir_metadata_bulk(conn, "Encounter", [int(r["visit_occurrence_id"]) for r in rows])

    resources = [visit_row_to_fhir(r, v_meta.get(int(r["visit_occurrence_id"]))) for r in rows]
    if status:
        resources = [e for e in resources if e.get("status") == status]
    total = len(resources)
    return JSONResponse(make_bundle(resources[_offset : _offset + _count], total=total, base_url=_base_url(request)), media_type="application/fhir+json")


@app.post("/fhir/Encounter", status_code=201)
def create_encounter(resource: dict[str, Any]) -> JSONResponse:
    if resource.get("resourceType") != "Encounter":
        raise HTTPException(status_code=400, detail="Expected resourceType='Encounter'")
    with get_conn() as conn:
        created = ingest_encounter(conn, resource)
    return JSONResponse(created, status_code=201, media_type="application/fhir+json")


@app.get("/fhir/Condition")
def search_conditions(
    request: Request,
    patient: str | None = None,
    code: str | None = None,
    code_not: str | None = Query(default=None, alias="code:not"),
    mcc_category: str | None = Query(default=None, alias="mcc-category"),
    mcc_category_not: str | None = Query(default=None, alias="mcc-category:not"),
    _count: int = Query(default=100, ge=1, le=10000),
    _offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    ont = get_ontology()
    where = ["c.condition_concept_id != 0"]
    params: list[Any] = []

    if patient:
        where.append("c.person_id = ?")
        params.append(int(patient.split("/")[-1]))

    if code:
        codes = [x.split("|")[-1].strip() for x in code.split(",") if x.strip()]
        ph = ",".join("?" for _ in codes)
        where.append(f"(con.concept_code IN ({ph}) OR c.condition_source_value IN ({ph}))")
        params.extend(codes)
        params.extend(codes)

    if code_not:
        codes = [x.split("|")[-1].strip() for x in code_not.split(",") if x.strip()]
        ph = ",".join("?" for _ in codes)
        where.append(f"con.concept_code NOT IN ({ph})")
        params.extend(codes)

    if mcc_category:
        ids = ont.get_omop_ids_for_category(mcc_category)
        if not ids:
            return JSONResponse(make_bundle([], total=0, base_url=_base_url(request)), media_type="application/fhir+json")
        ph = ",".join("?" for _ in ids)
        where.append(f"c.condition_concept_id IN ({ph})")
        params.extend(ids)

    if mcc_category_not:
        ids = ont.get_omop_ids_for_category(mcc_category_not)
        if ids:
            ph = ",".join("?" for _ in ids)
            where.append(f"c.condition_concept_id NOT IN ({ph})")
            params.extend(ids)

    sql = f"""
        SELECT c.*, con.concept_code AS _c_code, con.concept_name AS _c_name
        FROM condition_occurrence c
        LEFT JOIN concept con ON c.condition_concept_id = con.concept_id
        WHERE {' AND '.join(where)}
        ORDER BY c.condition_occurrence_id
    """
    with get_conn() as conn:
        all_rows = conn.execute(sql, params).fetchall()
        total = len(all_rows)
        page_rows = all_rows[_offset : _offset + _count]
        c_meta = get_fhir_metadata_bulk(conn, "Condition", [int(r["condition_occurrence_id"]) for r in page_rows])
        concepts = {int(r["concept_id"]): r for r in conn.execute("SELECT * FROM concept").fetchall()}

    resources = [
        condition_row_to_fhir(r, concepts.get(int(r["condition_concept_id"])), c_meta.get(int(r["condition_occurrence_id"])))
        for r in page_rows
    ]
    return JSONResponse(make_bundle(resources, total=total, base_url=_base_url(request)), media_type="application/fhir+json")


@app.post("/fhir/Condition", status_code=201)
def create_condition(resource: dict[str, Any]) -> JSONResponse:
    if resource.get("resourceType") != "Condition":
        raise HTTPException(status_code=400, detail="Expected resourceType='Condition'")
    with get_conn() as conn:
        created = ingest_condition(conn, resource)
    return JSONResponse(created, status_code=201, media_type="application/fhir+json")


@app.get("/fhir/MedicationRequest")
def search_medications(
    request: Request,
    patient: str | None = None,
    code: str | None = None,
    _count: int = Query(default=100, ge=1, le=5000),
    _offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    where = ["1=1"]
    params: list[Any] = []
    if patient:
        where.append("d.person_id = ?")
        params.append(int(patient.split("/")[-1]))
    if code:
        codes = [x.split("|")[-1].strip() for x in code.split(",") if x.strip()]
        ph = ",".join("?" for _ in codes)
        where.append(f"con.concept_code IN ({ph})")
        params.extend(codes)

    with get_conn() as conn:
        all_rows = conn.execute(
            f"SELECT d.* FROM drug_exposure d LEFT JOIN concept con ON d.drug_concept_id = con.concept_id WHERE {' AND '.join(where)} ORDER BY d.drug_exposure_id",
            params,
        ).fetchall()
        total = len(all_rows)
        page_rows = all_rows[_offset : _offset + _count]
        concepts = {int(r["concept_id"]): r for r in conn.execute("SELECT * FROM concept").fetchall()}
    resources = [drug_row_to_fhir(r, concepts.get(int(r["drug_concept_id"]))) for r in page_rows]
    return JSONResponse(make_bundle(resources, total=total, base_url=_base_url(request)), media_type="application/fhir+json")


@app.get("/fhir/Observation")
def search_observations(
    request: Request,
    patient: str | None = None,
    code: str | None = None,
    _count: int = Query(default=100, ge=1, le=50000),
    _offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    where = ["1=1"]
    params: list[Any] = []
    if patient:
        where.append("m.person_id = ?")
        params.append(int(patient.split("/")[-1]))
    if code:
        codes = [x.split("|")[-1].strip() for x in code.split(",") if x.strip()]
        ph = ",".join("?" for _ in codes)
        where.append(f"con.concept_code IN ({ph})")
        params.extend(codes)

    with get_conn() as conn:
        all_rows = conn.execute(
            f"SELECT m.* FROM measurement m LEFT JOIN concept con ON m.measurement_concept_id = con.concept_id WHERE {' AND '.join(where)} ORDER BY m.measurement_id",
            params,
        ).fetchall()
        total = len(all_rows)
        page_rows = all_rows[_offset : _offset + _count]
        concepts = {int(r["concept_id"]): r for r in conn.execute("SELECT * FROM concept").fetchall()}
    resources = [measurement_row_to_fhir(r, concepts.get(int(r["measurement_concept_id"]))) for r in page_rows]
    return JSONResponse(make_bundle(resources, total=total, base_url=_base_url(request)), media_type="application/fhir+json")


@app.get("/fhir/Procedure")
def search_procedures(
    request: Request,
    patient: str | None = None,
    code: str | None = None,
    code_not: str | None = Query(default=None, alias="code:not"),
    _count: int = Query(default=100, ge=1, le=5000),
    _offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    """Procedure search with working SNOMED CT `code:not` exclusion (fixes Oct 2024 consortium bug)."""
    where = ["1=1"]
    params: list[Any] = []
    if patient:
        where.append("pr.person_id = ?")
        params.append(int(patient.split("/")[-1]))
    if code:
        codes = [x.split("|")[-1].strip() for x in code.split(",") if x.strip()]
        ph = ",".join("?" for _ in codes)
        where.append(f"(con.concept_code IN ({ph}) OR pr.procedure_source_value IN ({ph}))")
        params.extend(codes)
        params.extend(codes)
    if code_not:
        codes = [x.split("|")[-1].strip() for x in code_not.split(",") if x.strip()]
        ph = ",".join("?" for _ in codes)
        where.append(f"con.concept_code NOT IN ({ph}) AND COALESCE(pr.procedure_source_value, '') NOT IN ({ph})")
        params.extend(codes)
        params.extend(codes)

    with get_conn() as conn:
        all_rows = conn.execute(
            f"SELECT pr.* FROM procedure_occurrence pr LEFT JOIN concept con ON pr.procedure_concept_id = con.concept_id WHERE {' AND '.join(where)} ORDER BY pr.procedure_occurrence_id",
            params,
        ).fetchall()
        total = len(all_rows)
        page_rows = all_rows[_offset : _offset + _count]
        concepts = {int(r["concept_id"]): r for r in conn.execute("SELECT * FROM concept").fetchall()}
    resources = [procedure_row_to_fhir(r, concepts.get(int(r["procedure_concept_id"]))) for r in page_rows]
    return JSONResponse(make_bundle(resources, total=total, base_url=_base_url(request)), media_type="application/fhir+json")


@app.get("/fhir/DocumentReference")
def search_documents(
    request: Request,
    patient: str | None = None,
    _count: int = Query(default=25, ge=1, le=1000),
    _offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    where = ["1=1"]
    params: list[Any] = []
    if patient:
        where.append("person_id = ?")
        params.append(int(patient.split("/")[-1]))
    with get_conn() as conn:
        all_rows = conn.execute(f"SELECT * FROM note WHERE {' AND '.join(where)} ORDER BY note_id", params).fetchall()
    total = len(all_rows)
    resources = [note_row_to_fhir(r) for r in all_rows[_offset : _offset + _count]]
    return JSONResponse(make_bundle(resources, total=total, base_url=_base_url(request)), media_type="application/fhir+json")


@app.post("/fhir/DocumentReference/$extract-mcc")
def extract_mcc_operation(payload: ExtractNoteRequest) -> JSONResponse:
    if payload.document_reference:
        res = extract_from_document_reference(payload.document_reference)
        return JSONResponse(res)
    if payload.text:
        res = extract_mcc_from_text(
            note_text=payload.text,
            patient_id=payload.patient_id,
            document_reference_id=payload.document_reference_id,
        )
        return JSONResponse(res)
    if payload.document_reference_id and payload.document_reference_id.isdigit():
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM note WHERE note_id = ?", (int(payload.document_reference_id),)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="DocumentReference not found")
            doc_ref = note_row_to_fhir(row)
        return JSONResponse(extract_from_document_reference(doc_ref))
    raise HTTPException(status_code=400, detail="Provide `text`, `document_reference`, or `document_reference_id`.")


@app.post("/fhir/Group/$cohort")
def group_cohort_operation(req: CohortQueryRequest, request: Request) -> JSONResponse:
    with get_conn() as conn:
        result = execute_cohort_query(
            conn,
            include_conditions=req.include_conditions,
            exclude_conditions=req.exclude_conditions,
            include_procedures=req.include_procedures,
            exclude_procedures=req.exclude_procedures,
            gender=req.gender,
            min_age=req.min_age,
            max_age=req.max_age,
            min_mcc_count=req.min_mcc_count,
            max_mmse=req.max_mmse,
            min_mmse=req.min_mmse,
            limit=req.limit,
            base_url=_base_url(request),
        )
    return JSONResponse(result)


@app.post("/fhir/$validate")
def validate_operation(resource: dict[str, Any]) -> JSONResponse:
    outcome = validate_fhir_resource(resource)
    return JSONResponse(outcome, media_type="application/fhir+json")


# ---------------------------------------------------------------------------
# Ontology, Natural-Language Cohort, and Automated DQD APIs
# ---------------------------------------------------------------------------

@app.get("/api/ontology/summary")
def api_ontology_summary() -> dict[str, Any]:
    ont = get_ontology()
    return {**ont.summary(), "procedures": SNOMED_PROCEDURES}


@app.get("/api/ontology/search")
def api_ontology_search(q: str = Query(..., min_length=1), limit: int = 25) -> dict[str, Any]:
    ont = get_ontology()
    return {"query": q, "results": ont.search_concepts(q, limit=limit)}


@app.post("/api/nl-query")
def api_nl_query(req: NLQueryRequest, request: Request) -> dict[str, Any]:
    parsed = parse_nl_cohort_query_with_llm(req.prompt, use_llm=req.use_llm)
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
            limit=req.limit,
            base_url=_base_url(request),
        )
    return {"parsed_criteria": parsed, "cohort_result": result}


@app.get("/api/dqd/audit")
def api_dqd_audit() -> dict[str, Any]:
    with get_conn() as conn:
        return run_dqd_audit(conn)


@app.get("/api/dqd/roundtrip-fidelity")
def api_roundtrip_fidelity(sample_size: int = Query(default=200, ge=10, le=500)) -> dict[str, Any]:
    with get_conn() as conn:
        return run_roundtrip_fidelity_benchmark(conn, sample_size=sample_size)


@app.get("/api/patient/{patient_id}/timeline")
def api_patient_timeline(patient_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        prow = conn.execute("SELECT * FROM person WHERE person_id = ?", (patient_id,)).fetchone()
        if not prow:
            raise HTTPException(status_code=404, detail=f"Patient/{patient_id} not found")
        lrow = conn.execute("SELECT * FROM location WHERE location_id = ?", (prow["location_id"],)).fetchone() if prow["location_id"] else None
        concepts = {int(r["concept_id"]): r for r in conn.execute("SELECT * FROM concept").fetchall()}
        patient = person_row_to_fhir(prow, lrow, get_fhir_metadata(conn, "Patient", patient_id))
        encounters = [
            visit_row_to_fhir(r, get_fhir_metadata(conn, "Encounter", int(r["visit_occurrence_id"])))
            for r in conn.execute("SELECT * FROM visit_occurrence WHERE person_id = ? ORDER BY visit_start_date DESC", (patient_id,)).fetchall()
        ]
        conditions = [
            condition_row_to_fhir(r, concepts.get(int(r["condition_concept_id"])), get_fhir_metadata(conn, "Condition", int(r["condition_occurrence_id"])))
            for r in conn.execute("SELECT * FROM condition_occurrence WHERE person_id = ? AND condition_concept_id != 0 ORDER BY condition_start_date", (patient_id,)).fetchall()
        ]
        meds = [
            drug_row_to_fhir(r, concepts.get(int(r["drug_concept_id"])))
            for r in conn.execute("SELECT * FROM drug_exposure WHERE person_id = ? ORDER BY drug_exposure_start_date DESC", (patient_id,)).fetchall()
        ]
        obs = [
            measurement_row_to_fhir(r, concepts.get(int(r["measurement_concept_id"])))
            for r in conn.execute("SELECT * FROM measurement WHERE person_id = ? ORDER BY measurement_date DESC LIMIT 25", (patient_id,)).fetchall()
        ]
        procs = [
            procedure_row_to_fhir(r, concepts.get(int(r["procedure_concept_id"])))
            for r in conn.execute("SELECT * FROM procedure_occurrence WHERE person_id = ? ORDER BY procedure_date DESC", (patient_id,)).fetchall()
        ]
        notes = [
            note_row_to_fhir(r)
            for r in conn.execute("SELECT * FROM note WHERE person_id = ? ORDER BY note_date DESC LIMIT 3", (patient_id,)).fetchall()
        ]
    return {
        "patient": patient,
        "encounters": encounters,
        "conditions": conditions,
        "medications": meds,
        "observations": obs,
        "procedures": procs,
        "notes": notes,
    }
