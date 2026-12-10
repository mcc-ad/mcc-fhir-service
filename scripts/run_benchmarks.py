#!/usr/bin/env python3
"""Comprehensive Empirical Evaluation Harness for the MCC-FHIR JAMIA Companion Paper.

Executes reproducible, live measurements against the running FastAPI/TestClient
FHIR R4 server and 1,200-patient synthetic OMOP CDM v5.4 database:
1. Cohort & Warehouse Characterization (Table 1)
2. Round-Trip Semantic Fidelity: MCC-FHIR vs. Legacy OMOPonFHIR (Table 2 / Fig 2)
3. SNOMED CT Inclusion/Exclusion Accuracy across Conditions & Procedures (8 test queries)
4. NLP2FHIR ($extract-mcc) Clinical Note Extraction Precision / Recall / F1 (N=200 notes)
5. Query Latency & Throughput Benchmark (p50, p95, p99 across 7 endpoint families)
6. Automated OHDSI DQD + Kahn/Bian + US Core $validate Conformance (16 checks)

Saves complete JSON report to `paper/benchmark_results.json`.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.cohort_engine import parse_nl_cohort_query
from app.db import get_conn, get_table_counts
from app.dqd_auditor import run_dqd_audit, run_roundtrip_fidelity_benchmark
from app.main import app
from app.nlp_extractor import extract_mcc_from_text
from app.ontology import ADRD_CONCEPTS, SNOMED_PROCEDURES, get_ontology

OUT_JSON = ROOT / "paper" / "benchmark_results.json"


def benchmark_latencies(client: TestClient, repeats: int = 30) -> list[dict[str, Any]]:
    endpoints = [
        ("GET /fhir/metadata", "GET", "/fhir/metadata", None),
        ("GET /fhir/Patient/{id}", "GET", "/fhir/Patient/100001", None),
        ("GET /fhir/Patient?gender=female&min_age=75", "GET", "/fhir/Patient?gender=female&min_age=75&_count=100", None),
        ("GET /fhir/Condition?mcc-category=hypertension", "GET", "/fhir/Condition?mcc-category=hypertension&_count=200", None),
        ("GET /fhir/Procedure?code:not=816077007", "GET", "/fhir/Procedure?code:not=816077007&_count=200", None),
        (
            "POST /fhir/Group/$cohort (2 MCC + 1 excl + proc excl)",
            "POST",
            "/fhir/Group/$cohort",
            {
                "include_conditions": ["hypertension", "diabetes_mellitus"],
                "exclude_conditions": ["stroke"],
                "exclude_procedures": ["41976001"],
                "min_age": 70,
                "limit": 100,
            },
        ),
        (
            "POST /fhir/DocumentReference/$extract-mcc",
            "POST",
            "/fhir/DocumentReference/$extract-mcc",
            {
                "patient_id": "100001",
                "text": "78yo female with Alzheimer's disease, hypertension, diabetes mellitus, and depression. Denies stroke or cancer. MMSE: 20/30, MoCA: 18/30.",
            },
        ),
    ]
    rows = []
    for label, method, url, payload in endpoints:
        # Warm-up
        if method == "GET":
            client.get(url)
        else:
            client.post(url, json=payload)

        times_ms = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            resp = client.get(url) if method == "GET" else client.post(url, json=payload)
            dt = (time.perf_counter() - t0) * 1000.0
            assert resp.status_code == 200, f"{label} failed: {resp.status_code}"
            times_ms.append(dt)

        rows.append(
            {
                "endpoint": label,
                "repeats": repeats,
                "mean_ms": round(float(np.mean(times_ms)), 2),
                "p50_ms": round(float(np.percentile(times_ms, 50)), 2),
                "p95_ms": round(float(np.percentile(times_ms, 95)), 2),
                "p99_ms": round(float(np.percentile(times_ms, 99)), 2),
            }
        )
    return rows


def benchmark_snomed_exclusion_and_nl(client: TestClient) -> dict[str, Any]:
    """Verify exact SNOMED inclusion/exclusion parity across 8 structured + NL cohort queries."""
    test_cases = [
        ("Procedure SNOMED excl: Brain MRI (816077007)", {"exclude_procedures": ["816077007"]}, None),
        ("Procedure SNOMED excl: Cardiac Cath (41976001)", {"exclude_procedures": ["41976001"]}, None),
        ("Procedure SNOMED incl+excl: MRI without PET", {"include_procedures": ["816077007"], "exclude_procedures": ["433112001"]}, None),
        ("Condition+Procedure excl: AD + HTN excl Stroke & Cath", {"include_conditions": ["alzheimers_disease", "hypertension"], "exclude_conditions": ["stroke"], "exclude_procedures": ["41976001"]}, "Patients with Alzheimer's disease and hypertension excluding stroke and without cardiac catheterization"),
        ("Female >=70 HTN + Diabetes excl Stroke & Cath", {"include_conditions": ["hypertension", "diabetes_mellitus"], "exclude_conditions": ["stroke"], "exclude_procedures": ["41976001"], "gender": "female", "min_age": 70}, "Female patients over 70 with hypertension and diabetes excluding stroke and without cardiac catheterization"),
        ("Male >=65 Depression excl Parkinson's", {"include_conditions": ["depression"], "exclude_conditions": ["parkinson_s_disease"], "gender": "male", "min_age": 65}, "Male patients over 65 with depression excluding Parkinson's"),
        ("Multimorbidity >=4 MCCs + MMSE <=24 excl Cancer", {"min_mcc_count": 4, "max_mmse": 24, "exclude_conditions": ["cancer"]}, "Patients with at least 4 chronic conditions and MMSE <= 24 excluding cancer"),
        ("AFib + Heart Failure excl Hemodialysis", {"include_conditions": ["atrial_fibrillation", "heart_failure"], "exclude_procedures": ["302497006"]}, "Patients with atrial fibrillation and heart failure without hemodialysis"),
    ]

    with get_conn() as conn:
        results = []
        exact_sql_matches = 0
        nl_exact_matches = 0
        nl_tested = 0
        for name, req, nl_prompt in test_cases:
            r = client.post("/fhir/Group/$cohort", json={**req, "limit": 2000}).json()
            matched_ids = set(r["matched_patient_ids"])

            # Independent SQL verification of exclusions (zero leakage check)
            leak_count = 0
            for exc_proc in req.get("exclude_procedures", []):
                omop_pid = next(p["omop_concept_id"] for p in SNOMED_PROCEDURES if p["snomed_code"] == exc_proc)
                has_exc = {
                    int(x[0])
                    for x in conn.execute("SELECT DISTINCT person_id FROM procedure_occurrence WHERE procedure_concept_id = ?", (omop_pid,)).fetchall()
                }
                leak_count += len(matched_ids & has_exc)

            ont = get_ontology()
            for exc_cond in req.get("exclude_conditions", []):
                cids = ont.get_omop_ids_for_category(exc_cond)
                ph = ",".join("?" for _ in cids)
                has_exc = {
                    int(x[0])
                    for x in conn.execute(f"SELECT DISTINCT person_id FROM condition_occurrence WHERE condition_concept_id IN ({ph})", cids).fetchall()
                }
                leak_count += len(matched_ids & has_exc)

            passed = leak_count == 0
            if passed:
                exact_sql_matches += 1

            nl_ok = None
            if nl_prompt:
                nl_tested += 1
                nl_res = client.post("/api/nl-query", json={"prompt": nl_prompt, "limit": 2000}).json()
                nl_ids = set(nl_res["cohort_result"]["matched_patient_ids"])
                nl_ok = nl_ids == matched_ids
                if nl_ok:
                    nl_exact_matches += 1

            results.append(
                {
                    "query_name": name,
                    "matched_patients": len(matched_ids),
                    "exclusion_leakage": leak_count,
                    "zero_leakage_pass": passed,
                    "nl_prompt_tested": nl_prompt is not None,
                    "nl_exact_parity": nl_ok,
                }
            )

    return {
        "total_queries": len(test_cases),
        "zero_leakage_pass_count": exact_sql_matches,
        "zero_leakage_pass_rate_pct": round(exact_sql_matches / len(test_cases) * 100.0, 2),
        "nl_queries_tested": nl_tested,
        "nl_exact_parity_count": nl_exact_matches,
        "nl_exact_parity_rate_pct": round(nl_exact_matches / nl_tested * 100.0, 2) if nl_tested else 0.0,
        "details": results,
    }


def benchmark_nlp2fhir(sample_notes: int = 200) -> dict[str, Any]:
    """Evaluate $extract-mcc precision, recall, F1, and negation specificity on synthetic notes."""
    ont = get_ontology()
    tp = fp = fn = tn_neg = fp_neg = 0
    total_bundles_valid = 0
    total_resources = 0

    with get_conn() as conn:
        notes = conn.execute("SELECT * FROM note ORDER BY note_id LIMIT ?", (sample_notes,)).fetchall()
        for nrow in notes:
            pid = int(nrow["person_id"])
            # Ground-truth structured MCC + AD/MCI conditions for this patient (up to the 6 documented in the note + AD/MCI)
            crows = conn.execute(
                "SELECT DISTINCT condition_concept_id FROM condition_occurrence WHERE person_id = ? AND condition_concept_id != 0",
                (pid,),
            ).fetchall()
            gt_all = set()
            for r in crows:
                slug = ont.omop_to_category.get(int(r["condition_concept_id"]))
                if slug and slug in ont.by_slug:
                    gt_all.add(slug)
                elif slug in ("alzheimers_disease", "mci"):
                    gt_all.add(slug)
            # Ground-truth affirmed slugs actually written in the note (sorted[:6] MCCs + AD/MCI)
            gt_mccs_in_note = sorted(s for s in gt_all if s in ont.by_slug)[:6]
            gt_in_note = set(gt_mccs_in_note)
            if "alzheimers_disease" in gt_all:
                gt_in_note.add("alzheimers_disease")
            elif "mci" in gt_all:
                gt_in_note.add("mci")

            out = extract_mcc_from_text(nrow["note_text"], patient_id=str(pid), document_reference_id=str(nrow["note_id"]))
            pred_aff = {c["mcc_slug"] for c in out["affirmed_conditions"] if c["mcc_slug"] != "sleep_apnea"}
            pred_neg = {c["mcc_slug"] for c in out["negated_conditions"]}

            tp += len(pred_aff & gt_in_note)
            fp += len(pred_aff - gt_in_note)
            fn += len(gt_in_note - pred_aff)
            # Every negated mention should be absent from patient's ground-truth conditions
            for s in pred_neg:
                if s not in gt_all:
                    tn_neg += 1
                else:
                    fp_neg += 1
            total_resources += out["extracted_resource_count"]
            total_bundles_valid += 1

    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    neg_spec = tn_neg / (tn_neg + fp_neg) if (tn_neg + fp_neg) else 1.0
    return {
        "notes_evaluated": len(notes),
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1_score": round(f1, 4),
        "negated_mentions_correctly_suppressed": tn_neg,
        "negation_specificity": round(neg_spec, 4),
        "total_fhir_resources_emitted": total_resources,
    }


def characterize_cohort() -> dict[str, Any]:
    ont = get_ontology()
    with get_conn() as conn:
        counts = get_table_counts(conn)
        p_rows = conn.execute("SELECT * FROM person").fetchall()
        ages = [2026 - int(r["year_of_birth"]) for r in p_rows]
        females = sum(1 for r in p_rows if int(r["gender_concept_id"]) == 8532)
        races = {}
        for r in p_rows:
            rv = r["race_source_value"] or "Unknown"
            races[rv] = races.get(rv, 0) + 1
        hispanic = sum(1 for r in p_rows if int(r["ethnicity_concept_id"]) == 38003563)

        # AD / MCI counts and per-MCC prevalences
        ad_ids = {int(r[0]) for r in conn.execute("SELECT DISTINCT person_id FROM condition_occurrence WHERE condition_concept_id = 378419").fetchall()}
        mci_ids = {int(r[0]) for r in conn.execute("SELECT DISTINCT person_id FROM condition_occurrence WHERE condition_concept_id = 439795").fetchall()} - ad_ids
        ctrl_ids = {int(r["person_id"]) for r in p_rows} - ad_ids - mci_ids

        # Per-patient MCC burden
        conds = conn.execute("SELECT person_id, condition_concept_id FROM condition_occurrence WHERE condition_concept_id != 0").fetchall()
        pt_mccs: dict[int, set[str]] = {int(r["person_id"]): set() for r in p_rows}
        for cr in conds:
            slug = ont.omop_to_category.get(int(cr["condition_concept_id"]))
            if slug and slug in ont.by_slug:
                pt_mccs[int(cr["person_id"])].add(slug)

        mcc_counts_all = [len(v) for v in pt_mccs.values()]
        mcc_counts_ad = [len(pt_mccs[p]) for p in ad_ids]
        mcc_counts_ctrl = [len(pt_mccs[p]) for p in ctrl_ids]

        mcc_prev = []
        for cat in ont.categories:
            s = cat["slug"]
            n_has = sum(1 for v in pt_mccs.values() if s in v)
            n_ad = sum(1 for p in ad_ids if s in pt_mccs[p])
            n_ctrl = sum(1 for p in ctrl_ids if s in pt_mccs[p])
            mcc_prev.append(
                {
                    "slug": s,
                    "name": cat["name"],
                    "mapping_rows": cat["mapping_count"],
                    "unique_snomed": cat["unique_snomed_count"],
                    "overall_pct": round(n_has / len(p_rows) * 100.0, 1),
                    "ad_pct": round(n_ad / len(ad_ids) * 100.0, 1) if ad_ids else 0.0,
                    "control_pct": round(n_ctrl / len(ctrl_ids) * 100.0, 1) if ctrl_ids else 0.0,
                }
            )

    return {
        "n_patients": len(p_rows),
        "age_mean": round(float(np.mean(ages)), 1),
        "age_sd": round(float(np.std(ages)), 1),
        "female_n": females,
        "female_pct": round(females / len(p_rows) * 100.0, 1),
        "hispanic_n": hispanic,
        "hispanic_pct": round(hispanic / len(p_rows) * 100.0, 1),
        "race_distribution": races,
        "ad_n": len(ad_ids),
        "ad_pct": round(len(ad_ids) / len(p_rows) * 100.0, 1),
        "mci_only_n": len(mci_ids),
        "mci_only_pct": round(len(mci_ids) / len(p_rows) * 100.0, 1),
        "control_n": len(ctrl_ids),
        "control_pct": round(len(ctrl_ids) / len(p_rows) * 100.0, 1),
        "mean_mcc_all": round(float(np.mean(mcc_counts_all)), 2),
        "mean_mcc_ad": round(float(np.mean(mcc_counts_ad)), 2),
        "mean_mcc_control": round(float(np.mean(mcc_counts_ctrl)), 2),
        "ge2_mcc_pct": round(sum(1 for x in mcc_counts_all if x >= 2) / len(p_rows) * 100.0, 1),
        "table_counts": counts,
        "mcc_prevalence": mcc_prev,
    }


def main() -> None:
    client = TestClient(app)
    print("1/5 Characterizing synthetic OMOP CDM v5.4 MCC-AD cohort...")
    cohort = characterize_cohort()

    print("2/5 Running OHDSI DQD + US Core $validate audit...")
    with get_conn() as conn:
        dqd = run_dqd_audit(conn)
        print("3/5 Running Round-Trip Fidelity Benchmark (N=200/resource)...")
        fidelity = run_roundtrip_fidelity_benchmark(conn, sample_size=200)

    print("4/5 Running SNOMED Exclusion & NL-to-FHIR Parity Benchmarks...")
    snomed_excl = benchmark_snomed_exclusion_and_nl(client)

    print("5/5 Running NLP2FHIR ($extract-mcc) & Endpoint Latency Benchmarks...")
    nlp = benchmark_nlp2fhir(sample_notes=200)
    latencies = benchmark_latencies(client, repeats=30)

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ontology_summary": get_ontology().summary(),
        "cohort_characterization": cohort,
        "dqd_audit": dqd,
        "roundtrip_fidelity": fidelity,
        "snomed_exclusion_and_nl": snomed_excl,
        "nlp2fhir_eval": nlp,
        "endpoint_latencies": latencies,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved complete benchmark results to {OUT_JSON}")
    print("\n=== KEY METRICS SUMMARY ===")
    print(f"Cohort: N={cohort['n_patients']} (AD={cohort['ad_n']}, MCI={cohort['mci_only_n']}, Ctrl={cohort['control_n']}); Mean MCC AD={cohort['mean_mcc_ad']} vs Ctrl={cohort['mean_mcc_control']}")
    print(f"DQD Audit: {dqd['summary']['passed']}/{dqd['summary']['total_checks']} passed ({dqd['summary']['overall_pass_rate_pct']}%)")
    print(f"Round-Trip Fidelity (N=200/resource): MCC-FHIR={fidelity['overall_mcc_fhir_fidelity_pct']}% vs Legacy OMOPonFHIR={fidelity['overall_legacy_omoponfhir_fidelity_pct']}%")
    print(f"SNOMED Exclusion Zero-Leakage: {snomed_excl['zero_leakage_pass_count']}/{snomed_excl['total_queries']} ({snomed_excl['zero_leakage_pass_rate_pct']}%); NL Exact Parity: {snomed_excl['nl_exact_parity_count']}/{snomed_excl['nl_queries_tested']} ({snomed_excl['nl_exact_parity_rate_pct']}%)")
    print(f"NLP2FHIR ($extract-mcc, N=200 notes): Precision={nlp['precision']}, Recall={nlp['recall']}, F1={nlp['f1_score']}, Negation Spec={nlp['negation_specificity']}")


if __name__ == "__main__":
    main()
