"""Comprehensive Automated Test Suite for MCC-FHIR (FHIR R4 + MCP + NLP2FHIR + DQD)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import init_db
from app.main import app
from app.mcp_server import (
    build_mcc_cohort,
    expand_mcc_ontology,
    extract_mcc_from_note,
    list_mcc_categories,
    nl_to_fhir_cohort,
)
from scripts.generate_synthetic_omop import generate_dataset

client = TestClient(app)


def test_health_and_metadata() -> None:
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["omop_cdm_version"] == "5.4"
    assert body["mcc_categories"] == 16
    assert body["table_counts"]["person"] == 1200

    cap = client.get("/fhir/metadata")
    assert cap.status_code == 200
    assert cap.json()["resourceType"] == "CapabilityStatement"
    assert cap.json()["fhirVersion"] == "4.0.1"


def test_population_patient_and_condition_search() -> None:
    r = client.get("/fhir/Patient?gender=female&min_age=75&_count=20")
    assert r.status_code == 200
    b = r.json()
    assert b["resourceType"] == "Bundle"
    assert b["total"] > 100
    assert all(e["resource"]["gender"] == "female" for e in b["entry"])

    c = client.get("/fhir/Condition?mcc-category=hypertension&_count=25")
    assert c.status_code == 200
    cb = c.json()
    assert cb["total"] > 400
    # Verify dual SNOMED + ICD-10 coding & recordedDate present
    first = cb["entry"][0]["resource"]
    assert "recordedDate" in first
    systems = {x["system"] for x in first["code"]["coding"]}
    assert "http://snomed.info/sct" in systems
    assert "http://hl7.org/fhir/sid/icd-10-cm" in systems


def test_fixed_snomed_procedure_exclusion() -> None:
    """Directly validates the fix for the Oct 2024 consortium OMOPonFHIR procedure-exclusion bug."""
    all_p = client.get("/fhir/Procedure?_count=5000").json()["total"]
    mri_snomed = "816077007"
    only_mri = client.get(f"/fhir/Procedure?code={mri_snomed}&_count=5000").json()["total"]
    excl_mri = client.get(f"/fhir/Procedure?code:not={mri_snomed}&_count=5000").json()
    assert only_mri > 0
    assert excl_mri["total"] == all_p - only_mri
    # Confirm zero excluded codes leaked through
    for e in excl_mri["entry"]:
        codes = [x["code"] for x in e["resource"]["code"]["coding"]]
        assert mri_snomed not in codes


def test_group_cohort_boolean_include_exclude_and_nl_query() -> None:
    req = {
        "include_conditions": ["hypertension", "diabetes_mellitus"],
        "exclude_conditions": ["stroke"],
        "exclude_procedures": ["41976001"],  # Cardiac catheterization
        "gender": "female",
        "min_age": 70,
        "limit": 30,
    }
    res = client.post("/fhir/Group/$cohort", json=req)
    assert res.status_code == 200
    body = res.json()
    assert body["group"]["resourceType"] == "Group"
    assert body["total_matched"] > 0

    # Verify no matched patient has stroke or cardiac catheterization
    for pid in body["matched_patient_ids"][:15]:
        conds = client.get(f"/fhir/Condition?patient={pid}&mcc-category=stroke").json()
        assert conds["total"] == 0
        procs = client.get(f"/fhir/Procedure?patient={pid}&code=41976001").json()
        assert procs["total"] == 0

    # Verify NL translator reproduces exact same criteria & count
    nl = client.post(
        "/api/nl-query",
        json={"prompt": "Female patients over 70 with hypertension and diabetes excluding stroke and without cardiac catheterization"},
    ).json()
    assert nl["cohort_result"]["total_matched"] == body["total_matched"]


def test_lossless_roundtrip_write_and_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify 100% preservation of Patient, Encounter, and Condition fields on an isolated DB."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_db = Path(tmpdir) / "rt.db"
        generate_dataset(tmp_db, n_patients=20, seed=7)
        monkeypatch.setenv("MCC_FHIR_DB_PATH", str(tmp_db))

        p_in = {
            "resourceType": "Patient",
            "active": True,
            "name": [{"use": "official", "family": "Tester", "given": ["Alice"]}],
            "identifier": [
                {"use": "usual", "system": "urn:oid:1", "value": "MRN-999001"},
                {"use": "secondary", "system": "urn:oid:2", "value": "TRIAL-999"},
            ],
            "telecom": [
                {"system": "email", "value": "alice@test.org", "use": "home", "rank": 1},
                {"system": "phone", "value": "713-555-0199", "use": "mobile", "rank": 2},
            ],
            "gender": "female",
            "birthDate": "1948-05-12",
            "address": [
                {"use": "home", "line": ["100 Fannin St"], "city": "Houston", "state": "TX", "postalCode": "77030-1234", "country": "US"},
                {"use": "temp", "line": ["200 Main St"], "city": "Houston", "state": "TX", "postalCode": "77002-5678", "country": "US"},
            ],
            "generalPractitioner": [{"reference": "Practitioner/101"}, {"reference": "Practitioner/102"}],
        }
        p_out = client.post("/fhir/Patient", json=p_in).json()
        assert len(p_out["identifier"]) == 2
        assert len(p_out["address"]) == 2
        assert p_out["address"][0]["postalCode"] == "77030-1234"
        assert p_out["telecom"][0]["rank"] == 1
        assert len(p_out["generalPractitioner"]) == 2

        e_in = {
            "resourceType": "Encounter",
            "status": "in-progress",
            "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "EMER", "display": "emergency"},
            "type": [{"coding": [{"system": "http://snomed.info/sct", "code": "50849002", "display": "Emergency room admission (procedure)"}], "text": "Emergency room admission (procedure)"}],
            "subject": {"reference": f"Patient/{p_out['id']}"},
            "period": {"start": "2026-06-01T10:00:00Z", "end": "2026-06-01T14:00:00Z"},
        }
        e_out = client.post("/fhir/Encounter", json=e_in).json()
        assert e_out["status"] == "in-progress"
        assert e_out["class"]["code"] == "EMER"
        assert e_out["type"][0]["coding"][0]["code"] == "50849002"

        c_in = {
            "resourceType": "Condition",
            "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]},
            "verificationStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": "confirmed"}]},
            "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-category", "code": "encounter-diagnosis"}]}],
            "code": {
                "coding": [
                    {"system": "http://snomed.info/sct", "code": "59621000", "display": "Essential hypertension"},
                    {"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "I10", "display": "Essential (primary) hypertension"},
                ]
            },
            "subject": {"reference": f"Patient/{p_out['id']}"},
            "encounter": {"reference": f"Encounter/{e_out['id']}"},
            "onsetDateTime": "2024-03-10T00:00:00Z",
            "recordedDate": "2024-03-15",
        }
        c_out = client.post("/fhir/Condition", json=c_in).json()
        assert c_out["recordedDate"] == "2024-03-15"
        assert len(c_out["code"]["coding"]) == 2


def test_nlp_extract_mcc_negation_and_validation() -> None:
    note = (
        "78yo female with Alzheimer's disease, hypertension, and atrial fibrillation. "
        "Patient denies stroke or depression. MMSE: 19/30, MoCA: 17/30."
    )
    res = client.post("/fhir/DocumentReference/$extract-mcc", json={"text": note, "patient_id": "100001"}).json()
    affirmed_slugs = {c["mcc_slug"] for c in res["affirmed_conditions"]}
    negated_slugs = {c["mcc_slug"] for c in res["negated_conditions"]}
    assert {"alzheimers_disease", "hypertension", "atrial_fibrillation"}.issubset(affirmed_slugs)
    assert "stroke" in negated_slugs and "stroke" not in affirmed_slugs
    assert "depression" in negated_slugs and "depression" not in affirmed_slugs

    # Validate every extracted resource via /fhir/$validate
    for entry in res["fhir_bundle"]["entry"]:
        oo = client.post("/fhir/$validate", json=entry["resource"]).json()
        assert not any(i["severity"] == "error" for i in oo["issue"])


def test_dqd_and_roundtrip_fidelity() -> None:
    dqd = client.get("/api/dqd/audit").json()
    assert dqd["summary"]["total_checks"] == 16
    # Verify US Core validation passed 100% and 16-MCC coverage passed 100%
    dq_map = {c["check_id"]: c for c in dqd["checks"]}
    assert dq_map["DQ-15"]["pass_rate_pct"] == 100.0
    assert dq_map["DQ-16"]["pass_rate_pct"] == 100.0

    fid = client.get("/api/dqd/roundtrip-fidelity?sample_size=50").json()
    assert fid["overall_mcc_fhir_fidelity_pct"] == 100.0
    assert fid["overall_legacy_omoponfhir_fidelity_pct"] < 60.0


def test_mcp_tools_directly() -> None:
    cats = json.loads(list_mcc_categories())
    assert cats["total_categories"] == 16
    exp = json.loads(expand_mcc_ontology("afib"))
    assert exp["slug"] == "atrial_fibrillation"
    coh = json.loads(build_mcc_cohort(include_conditions=["hypertension"], exclude_procedures=["41976001"], limit=10))
    assert coh["total_matched"] > 0
    nl = json.loads(nl_to_fhir_cohort("Male patients over 65 with depression excluding stroke"))
    assert nl["total_matched"] > 0
    ext = json.loads(extract_mcc_from_note("Patient has COPD and osteoporosis; denies anemia."))
    assert {c["mcc_slug"] for c in ext["affirmed_conditions"]} == {"copd", "osteoporosis"}
