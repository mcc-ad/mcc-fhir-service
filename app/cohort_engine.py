"""Population-Level MCC-AD Cohort Builder & Natural-Language-to-FHIR Translator.

Solves two core FHIR-over-OMOP cohort discovery blockers:
1. Population-level cohort discovery over OMOP CDM v5.4 without vendor FHIR
   mandatory-patient-anchor failures (Cohort_Discovery_Epic_FHIR.md).
2. Exact SNOMED CT inclusion (+) and exclusion (- / `code:not`) filtering across
   BOTH Condition and Procedure domains—directly resolving the Oct 2024–Jan 2025
   consortium OMOPonFHIR procedure-interface exclusion defect.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.db import get_fhir_metadata_bulk
from app.fhir_mapper import make_bundle, person_row_to_fhir
from app.ontology import ADRD_CONCEPTS, SNOMED_PROCEDURES, get_ontology

REF_YEAR = 2026

PROC_SNOMED_TO_OMOP = {p["snomed_code"]: p["omop_concept_id"] for p in SNOMED_PROCEDURES}
PROC_NAME_PATTERNS = [
    (r"\b(brain\s+mri|mri\s+of\s+brain|mri)\b", "816077007", "Brain MRI"),
    (r"\b(amyloid\s+pet|pet\s+scan|pet)\b", "433112001", "Amyloid PET"),
    (r"\b(neuropsych|cognitive\s+testing)\b", "165197003", "Neuropsychological testing"),
    (r"\b(echocardiogra\w*|echo)\b", "40701008", "Echocardiography"),
    (r"\b(cardiac\s+catheterization|cardiac\s+cath)\b", "41976001", "Cardiac catheterization"),
    (r"\b(colonoscopy)\b", "73761001", "Colonoscopy"),
    (r"\b(radiation\s+oncology|radiation\s+therapy)\b", "108290001", "Radiation oncology"),
    (r"\b(hemodialysis|dialysis)\b", "302497006", "Hemodialysis"),
]


def _resolve_condition_omop_ids(items: list[str], conn: sqlite3.Connection) -> tuple[list[int], list[str]]:
    """Accept MCC slugs/names OR raw SNOMED CT codes and return OMOP concept_ids + SNOMED codes."""
    ont = get_ontology()
    omop_ids: set[int] = set()
    snomed_codes: set[str] = set()
    for raw in items:
        tok = raw.strip()
        if not tok:
            continue
        if tok.isdigit():
            snomed_codes.add(tok)
            if tok in ont.snomed_to_record:
                omop_ids.add(int(ont.snomed_to_record[tok]["omop_concept_id"]))
            else:
                row = conn.execute("SELECT concept_id FROM concept WHERE vocabulary_id='SNOMED' AND concept_code=?", (tok,)).fetchone()
                if row:
                    omop_ids.add(int(row["concept_id"]))
        else:
            ids = ont.get_omop_ids_for_category(tok)
            codes = ont.get_snomed_codes_for_category(tok)
            omop_ids.update(ids)
            snomed_codes.update(codes)
    return sorted(omop_ids), sorted(snomed_codes)


def _resolve_procedure_omop_ids(items: list[str], conn: sqlite3.Connection) -> tuple[list[int], list[str]]:
    omop_ids: set[int] = set()
    snomed_codes: set[str] = set()
    for raw in items:
        tok = raw.strip()
        if not tok:
            continue
        if tok in PROC_SNOMED_TO_OMOP:
            snomed_codes.add(tok)
            omop_ids.add(PROC_SNOMED_TO_OMOP[tok])
        elif tok.isdigit():
            snomed_codes.add(tok)
            row = conn.execute("SELECT concept_id FROM concept WHERE vocabulary_id='SNOMED' AND concept_code=?", (tok,)).fetchone()
            if row:
                omop_ids.add(int(row["concept_id"]))
        else:
            low = tok.lower()
            for p in SNOMED_PROCEDURES:
                if low in p["name"].lower():
                    snomed_codes.add(p["snomed_code"])
                    omop_ids.add(p["omop_concept_id"])
    return sorted(omop_ids), sorted(snomed_codes)


def execute_cohort_query(
    conn: sqlite3.Connection,
    include_conditions: list[str] | None = None,
    exclude_conditions: list[str] | None = None,
    include_procedures: list[str] | None = None,
    exclude_procedures: list[str] | None = None,
    gender: str | None = None,
    min_age: int | None = None,
    max_age: int | None = None,
    min_mcc_count: int | None = None,
    max_mmse: float | None = None,
    min_mmse: float | None = None,
    limit: int = 50,
    base_url: str = "http://localhost:8080/fhir",
) -> dict[str, Any]:
    """Execute boolean (+ include / - exclude) MCC-AD cohort query and return FHIR Group + Patient Bundle."""
    include_conditions = include_conditions or []
    exclude_conditions = exclude_conditions or []
    include_procedures = include_procedures or []
    exclude_procedures = exclude_procedures or []

    where_clauses: list[str] = ["1=1"]
    params: list[Any] = []
    fhir_query_parts: list[str] = []

    if gender and gender.lower() in ("male", "female"):
        gcid = 8532 if gender.lower() == "female" else 8507
        where_clauses.append("p.gender_concept_id = ?")
        params.append(gcid)
        fhir_query_parts.append(f"gender={gender.lower()}")

    if min_age is not None:
        max_byear = REF_YEAR - int(min_age)
        where_clauses.append("p.year_of_birth <= ?")
        params.append(max_byear)
        fhir_query_parts.append(f"birthdate=le{max_byear}-12-31")

    if max_age is not None:
        min_byear = REF_YEAR - int(max_age)
        where_clauses.append("p.year_of_birth >= ?")
        params.append(min_byear)
        fhir_query_parts.append(f"birthdate=ge{min_byear}-01-01")

    # Each included condition category/code requires EXISTS (AND semantics across criteria)
    for item in include_conditions:
        ids, codes = _resolve_condition_omop_ids([item], conn)
        if not ids:
            continue
        ph = ",".join("?" for _ in ids)
        where_clauses.append(
            f"EXISTS (SELECT 1 FROM condition_occurrence c WHERE c.person_id = p.person_id AND c.condition_concept_id IN ({ph}))"
        )
        params.extend(ids)
        fhir_query_parts.append(f"_has:Condition:subject:code={codes[0]}" + (f" (+{len(codes)-1})" if len(codes) > 1 else ""))

    # Each excluded condition uses NOT EXISTS (exact SNOMED exclusion!)
    for item in exclude_conditions:
        ids, codes = _resolve_condition_omop_ids([item], conn)
        if not ids:
            continue
        ph = ",".join("?" for _ in ids)
        where_clauses.append(
            f"NOT EXISTS (SELECT 1 FROM condition_occurrence c WHERE c.person_id = p.person_id AND c.condition_concept_id IN ({ph}))"
        )
        params.extend(ids)
        fhir_query_parts.append(f"_has:Condition:subject:code:not={codes[0]}")

    # Included procedures
    for item in include_procedures:
        ids, codes = _resolve_procedure_omop_ids([item], conn)
        if not ids:
            continue
        ph = ",".join("?" for _ in ids)
        where_clauses.append(
            f"EXISTS (SELECT 1 FROM procedure_occurrence pr WHERE pr.person_id = p.person_id AND pr.procedure_concept_id IN ({ph}))"
        )
        params.extend(ids)
        fhir_query_parts.append(f"_has:Procedure:subject:code={codes[0]}")

    # Excluded procedures (FIXES Oct 2024 OMOPonFHIR SNOMED procedure-exclusion defect!)
    for item in exclude_procedures:
        ids, codes = _resolve_procedure_omop_ids([item], conn)
        if not ids:
            continue
        ph = ",".join("?" for _ in ids)
        where_clauses.append(
            f"NOT EXISTS (SELECT 1 FROM procedure_occurrence pr WHERE pr.person_id = p.person_id AND pr.procedure_concept_id IN ({ph}))"
        )
        params.extend(ids)
        fhir_query_parts.append(f"_has:Procedure:subject:code:not={codes[0]}")

    if max_mmse is not None:
        where_clauses.append(
            "EXISTS (SELECT 1 FROM measurement m WHERE m.person_id = p.person_id AND m.measurement_concept_id = 3022217 AND m.value_as_number <= ?)"
        )
        params.append(float(max_mmse))
        fhir_query_parts.append(f"_has:Observation:subject:code-value-quantity=72107-6$le{max_mmse}")

    if min_mmse is not None:
        where_clauses.append(
            "EXISTS (SELECT 1 FROM measurement m WHERE m.person_id = p.person_id AND m.measurement_concept_id = 3022217 AND m.value_as_number >= ?)"
        )
        params.append(float(min_mmse))
        fhir_query_parts.append(f"_has:Observation:subject:code-value-quantity=72107-6$ge{min_mmse}")

    sql = f"SELECT p.* FROM person p WHERE {' AND '.join(where_clauses)} ORDER BY p.person_id"
    matched_rows = conn.execute(sql, params).fetchall()

    # Optional minimum distinct MCC count filter (uses the 16 curated MCC categories)
    if min_mcc_count is not None and min_mcc_count > 0:
        ont = get_ontology()
        filtered = []
        pids = [int(r["person_id"]) for r in matched_rows]
        if pids:
            ph = ",".join("?" for _ in pids)
            cond_rows = conn.execute(
                f"SELECT person_id, condition_concept_id FROM condition_occurrence WHERE person_id IN ({ph}) AND condition_concept_id != 0",
                pids,
            ).fetchall()
            pt_cats: dict[int, set[str]] = {}
            for cr in cond_rows:
                slug = ont.omop_to_category.get(int(cr["condition_concept_id"]))
                if slug and slug in ont.by_slug:
                    pt_cats.setdefault(int(cr["person_id"]), set()).add(slug)
            for r in matched_rows:
                if len(pt_cats.get(int(r["person_id"]), set())) >= int(min_mcc_count):
                    filtered.append(r)
        matched_rows = filtered
        fhir_query_parts.append(f"mcc-count=ge{min_mcc_count}")

    total_matched = len(matched_rows)
    page_rows = matched_rows[:limit]
    locs = {int(r["location_id"]): r for r in conn.execute("SELECT * FROM location").fetchall()}
    p_meta = get_fhir_metadata_bulk(conn, "Patient", [int(r["person_id"]) for r in page_rows])
    patient_resources = [
        person_row_to_fhir(r, locs.get(r["location_id"]), p_meta.get(int(r["person_id"])))
        for r in page_rows
    ]

    # Build FHIR R4 Group resource representing the cohort
    group_resource = {
        "resourceType": "Group",
        "id": f"mcc-cohort-{total_matched}",
        "type": "person",
        "actual": True,
        "name": "MCC-AD Dynamic Cohort",
        "quantity": total_matched,
        "characteristic": [
            {"code": {"text": "include_condition"}, "valueCodeableConcept": {"text": c}, "exclude": False}
            for c in include_conditions
        ]
        + [
            {"code": {"text": "exclude_condition"}, "valueCodeableConcept": {"text": c}, "exclude": True}
            for c in exclude_conditions
        ]
        + [
            {"code": {"text": "include_procedure"}, "valueCodeableConcept": {"text": p}, "exclude": False}
            for p in include_procedures
        ]
        + [
            {"code": {"text": "exclude_procedure"}, "valueCodeableConcept": {"text": p}, "exclude": True}
            for p in exclude_procedures
        ],
        "member": [{"entity": {"reference": f"Patient/{r['person_id']}"}} for r in page_rows],
    }

    # Compute rich clinical summary stats & per-patient preview badges for the Cohort Studio UI
    all_pids = [int(r["person_id"]) for r in matched_rows]
    page_pids = [int(r["person_id"]) for r in page_rows]
    ont = get_ontology()
    pt_mccs: dict[int, set[str]] = {pid: set() for pid in all_pids}
    pt_cog: dict[int, str] = {pid: "Control" for pid in all_pids}
    pt_mmse: dict[int, float | None] = {pid: None for pid in page_pids}

    if all_pids:
        ph_all = ",".join("?" for _ in all_pids)
        for cr in conn.execute(
            f"SELECT person_id, condition_concept_id FROM condition_occurrence WHERE person_id IN ({ph_all}) AND condition_concept_id != 0",
            all_pids,
        ).fetchall():
            pid = int(cr["person_id"])
            cid = int(cr["condition_concept_id"])
            if cid == 378419:
                pt_cog[pid] = "AD"
            elif cid == 439795 and pt_cog[pid] != "AD":
                pt_cog[pid] = "MCI"
            else:
                slug = ont.omop_to_category.get(cid)
                if slug and slug in ont.by_slug:
                    pt_mccs[pid].add(slug)

    if page_pids:
        ph_page = ",".join("?" for _ in page_pids)
        for mr in conn.execute(
            f"SELECT person_id, value_as_number FROM measurement WHERE person_id IN ({ph_page}) AND measurement_concept_id = 3022217 ORDER BY measurement_date ASC",
            page_pids,
        ).fetchall():
            pt_mmse[int(mr["person_id"])] = float(mr["value_as_number"])

    ages = [REF_YEAR - int(r["year_of_birth"]) for r in matched_rows]
    mcc_counts = [len(pt_mccs[pid]) for pid in all_pids]
    ad_n = sum(1 for v in pt_cog.values() if v == "AD")
    mci_n = sum(1 for v in pt_cog.values() if v == "MCI")
    ctrl_n = sum(1 for v in pt_cog.values() if v == "Control")
    female_n = sum(1 for r in matched_rows if int(r["gender_concept_id"]) == 8532)

    age_buckets = {"55-64": 0, "65-74": 0, "75-84": 0, "85+": 0}
    for a in ages:
        if a < 65:
            age_buckets["55-64"] += 1
        elif a < 75:
            age_buckets["65-74"] += 1
        elif a < 85:
            age_buckets["75-84"] += 1
        else:
            age_buckets["85+"] += 1

    mcc_buckets = {"0-1": 0, "2-3": 0, "4-5": 0, "6+": 0}
    for mc in mcc_counts:
        if mc <= 1:
            mcc_buckets["0-1"] += 1
        elif mc <= 3:
            mcc_buckets["2-3"] += 1
        elif mc <= 5:
            mcc_buckets["4-5"] += 1
        else:
            mcc_buckets["6+"] += 1

    patient_summaries = []
    for r, pres in zip(page_rows, patient_resources):
        pid = int(r["person_id"])
        nm = (pres.get("name") or [{}])[0]
        full_name = f"{' '.join(nm.get('given', []))} {nm.get('family', '')}".strip() or f"Patient {pid}"
        addr0 = (pres.get("address") or [{}])[0]
        patient_summaries.append(
            {
                "id": pid,
                "name": full_name,
                "gender": pres.get("gender", "unknown"),
                "age": REF_YEAR - int(r["year_of_birth"]),
                "birthDate": pres.get("birthDate", ""),
                "race": r["race_source_value"] or "Unknown",
                "city_state": f"{addr0.get('city', '')}, {addr0.get('state', '')}".strip(", "),
                "zip9": addr0.get("postalCode", ""),
                "cog_status": pt_cog.get(pid, "Control"),
                "mcc_count": len(pt_mccs.get(pid, set())),
                "top_mccs": [ont.by_slug[s]["name"] for s in sorted(pt_mccs.get(pid, set()))[:4]],
                "latest_mmse": pt_mmse.get(pid),
                "id_count": len(pres.get("identifier", [])),
                "addr_count": len(pres.get("address", [])),
            }
        )

    cohort_stats = {
        "total": total_matched,
        "ad_count": ad_n,
        "mci_count": mci_n,
        "control_count": ctrl_n,
        "female_pct": round(female_n / total_matched * 100.0, 1) if total_matched else 0.0,
        "mean_age": round(sum(ages) / len(ages), 1) if ages else 0.0,
        "mean_mcc": round(sum(mcc_counts) / len(mcc_counts), 2) if mcc_counts else 0.0,
        "age_buckets": age_buckets,
        "mcc_buckets": mcc_buckets,
    }

    return {
        "total_matched": total_matched,
        "returned": len(patient_resources),
        "equivalent_fhir_query": f"{base_url}/Patient?" + "&".join(fhir_query_parts) if fhir_query_parts else f"{base_url}/Patient",
        "group": group_resource,
        "patient_bundle": make_bundle(patient_resources, total=total_matched, base_url=base_url),
        "patient_summaries": patient_summaries,
        "cohort_stats": cohort_stats,
        "matched_patient_ids": all_pids,
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }


def parse_nl_cohort_query(prompt: str) -> dict[str, Any]:
    """Deterministic clinical natural-language query parser grounded in the 16 MCC ontology."""
    text = prompt.strip()
    low = text.lower()

    gender = None
    if re.search(r"\b(female|women|woman)\b", low):
        gender = "female"
    elif re.search(r"\b(male|men|man)\b", low):
        gender = "male"

    max_mmse = None
    min_mmse = None
    m_mmse_le = re.search(r"mmse\s*(?:<=|<|under|below)\s*(\d{1,2})", low)
    if m_mmse_le:
        max_mmse = float(m_mmse_le.group(1))
    m_mmse_ge = re.search(r"mmse\s*(?:>=|>|over|above)\s*(\d{1,2})", low)
    if m_mmse_ge:
        min_mmse = float(m_mmse_ge.group(1))

    # Strip MMSE expressions before parsing age thresholds so "MMSE <= 24" never matches max_age
    age_text = re.sub(r"mmse\s*(?:<=|>=|<|>|under|below|over|above)\s*\d{1,2}", "", low)

    min_age = None
    max_age = None
    m = re.search(r"(?:age[ds]?\s*|over\s+|older than\s+|>=?\s*)(\d{2})\s*(?:\+|years|\band older\b|\bto\b|\-)", age_text)
    if not m:
        m = re.search(r"(?:over|older than|above|>=)\s*(\d{2})\b", age_text)
    if m:
        min_age = int(m.group(1))
    m_range = re.search(r"\b(\d{2})\s*(?:to|-)\s*(\d{2})\b", age_text)
    if m_range:
        min_age = int(m_range.group(1))
        max_age = int(m_range.group(2))
    m_under = re.search(r"(?:under|younger than|below|<=)\s*(\d{2})\b", age_text)
    if m_under and max_age is None:
        max_age = int(m_under.group(1))

    min_mcc_count = None
    m_mcc = re.search(r"(?:at least|>=|with)\s*(\d+)\s*(?:or more\s+)?(?:mccs?|chronic conditions)", low)
    if m_mcc:
        min_mcc_count = int(m_mcc.group(1))

    # Split into inclusion vs exclusion clauses
    excl_split = re.split(r"\b(excluding|without|no history of|except|not having|but not)\b", low, maxsplit=1)
    inc_part = excl_split[0]
    exc_part = excl_split[2] if len(excl_split) > 2 else ""

    cond_patterns = [
        ("alzheimers_disease", r"\b(alzheimer'?s(?:\s+disease)?|\bad\b)\b"),
        ("mci", r"\b(mild cognitive impairment|\bmci\b)\b"),
        ("hypertension", r"\b(hypertension|\bhtn\b|high blood pressure)\b"),
        ("diabetes_mellitus", r"\b(diabetes(?:\s+mellitus)?|type 2 diabetes|t2dm?)\b"),
        ("coronary_artery_disease", r"\b(coronary artery disease|\bcad\b)\b"),
        ("heart_failure", r"\b(heart failure|\bchf\b)\b"),
        ("chronic_kidney_disease", r"\b(chronic kidney disease|\bckd\b)\b"),
        ("copd", r"\b(copd|chronic obstructive pulmonary disease)\b"),
        ("osteoporosis", r"\b(osteoporosis)\b"),
        ("depression", r"\b(depression|depressive disorder)\b"),
        ("stroke", r"\b(stroke|cerebrovascular accident|\bcva\b)\b"),
        ("atrial_fibrillation", r"\b(atrial fibrillation|\bafib\b)\b"),
        ("hyperlipidemia", r"\b(hyperlipidemia|high cholesterol)\b"),
        ("thyroid_disorders", r"\b(thyroid|hypothyroidism|hyperthyroidism)\b"),
        ("parkinson_s_disease", r"\b(parkinson'?s)\b"),
        ("arthritis", r"\b(arthritis|osteoarthritis|rheumatoid arthritis)\b"),
        ("cancer", r"\b(cancer|malignancy)\b"),
        ("anemia", r"\b(anemia)\b"),
    ]

    inc_conds: list[str] = []
    exc_conds: list[str] = []
    for slug, pat in cond_patterns:
        if re.search(pat, inc_part):
            inc_conds.append(slug)
        if exc_part and re.search(pat, exc_part):
            exc_conds.append(slug)

    inc_procs: list[str] = []
    exc_procs: list[str] = []
    for pat, snomed, _ in PROC_NAME_PATTERNS:
        if re.search(pat, inc_part):
            inc_procs.append(snomed)
        if exc_part and re.search(pat, exc_part):
            exc_procs.append(snomed)

    return {
        "original_prompt": prompt,
        "include_conditions": inc_conds,
        "exclude_conditions": exc_conds,
        "include_procedures": inc_procs,
        "exclude_procedures": exc_procs,
        "gender": gender,
        "min_age": min_age,
        "max_age": max_age,
        "min_mcc_count": min_mcc_count,
        "max_mmse": max_mmse,
        "min_mmse": min_mmse,
    }
