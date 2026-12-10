#!/usr/bin/env python3
"""Deterministic Synthetic Longitudinal MCC-AD OMOP CDM v5.4 Cohort Generator.

Creates a zero-PHI, epidemiologically calibrated 1,200-patient synthetic cohort
using the curated 16 Multiple Chronic Conditions (MCC) ICD->OMOP->SNOMED mappings
(`mcc_code_list_with_SNOMED_mapping.xlsx`), plus AD/MCI
trajectories, longitudinal labs/vitals/cognitive assessments (MMSE, MoCA, CDR-SB),
RxNorm medications, SNOMED/CPT procedures, clinical progress notes, and lossless
FHIR R4 multi-valued metadata.

Also injects a small, documented fraction (~1%) of realistic EHR data-quality
anomalies (missing optional fields, a few temporal anomalies, unmapped local
codes) so the automated DQD Auditor detects verifiable real-world quality issues.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import DEFAULT_SQLITE_PATH, init_db, save_fhir_metadata
from app.ontology import (
    ADRD_CONCEPTS,
    ETHNICITY_CONCEPTS,
    GENDER_CONCEPTS,
    LOINC_MEASUREMENTS,
    RACE_CONCEPTS,
    RXNORM_DRUGS,
    SNOMED_PROCEDURES,
    VISIT_TYPES,
    get_ontology,
)

FIRST_NAMES_M = [
    "Robert", "James", "Michael", "William", "David", "Richard", "Charles",
    "Thomas", "Daniel", "Anthony", "Donald", "Kenneth", "George", "Edward",
    "Carlos", "Jose", "Luis", "Miguel", "Wei", "Rajesh", "Marcus", "Darnell",
]
FIRST_NAMES_F = [
    "Eleanor", "Patricia", "Linda", "Barbara", "Elizabeth", "Margaret", "Susan",
    "Dorothy", "Nancy", "Karen", "Betty", "Helen", "Sandra", "Carol",
    "Maria", "Elena", "Rosa", "Carmen", "Mei", "Priya", "Denise", "Latoya",
]
LAST_NAMES = [
    "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis",
    "Rodriguez", "Martinez", "Hernandez", "Lopez", "Wilson", "Anderson",
    "Thomas", "Taylor", "Moore", "Jackson", "Martin", "Lee", "Thompson",
    "White", "Harris", "Clark", "Lewis", "Walker", "Hall", "Young", "Chen",
    "Patel", "Nguyen", "Kim", "Okafor", "Washington", "Brooks",
]
CITIES = [
    ("Houston", "TX", "77030"),
    ("Gainesville", "FL", "32608"),
    ("Rochester", "MN", "55905"),
    ("Indianapolis", "IN", "46202"),
    ("Tampa", "FL", "33606"),
    ("Jacksonville", "FL", "32224"),
]
CARE_SITES = [
    (1, "UTHealth Houston Memory & Aging Clinic", 1),
    (2, "Mayo Clinic Alzheimer's Disease Research Center (Synthetic)", 3),
    (3, "Indiana University Health Neurology & Geriatrics (Synthetic)", 4),
    (4, "OneFlorida+ Primary Care Network (Synthetic)", 2),
]
PROVIDERS = [
    (101, "Dr. Evelyn Morales, MD", "1234567890", 38004459, 1, "Neurology"),
    (102, "Dr. Arthur Pendelton, MD", "1234567891", 38004456, 1, "Internal Medicine"),
    (103, "Dr. Hannah Lindqvist, MD", "1234567892", 38004459, 2, "Behavioral Neurology"),
    (104, "Dr. Samuel Osei, MD", "1234567893", 38004456, 3, "Geriatric Medicine"),
    (105, "Dr. Claire Takahashi, MD", "1234567894", 38004450, 4, "Cardiology"),
    (106, "Dr. Benjamin Carter, MD", "1234567895", 38004456, 4, "Family Medicine"),
]

# Base prevalence (ages 55-94) and AD risk log-odds contribution per MCC category
MCC_PARAMS: dict[str, tuple[float, float, int]] = {
    # slug: (base_prevalence, log_odds_for_AD, median_onset_age)
    "hypertension": (0.62, 0.42, 61),
    "hyperlipidemia": (0.54, 0.18, 60),
    "diabetes_mellitus": (0.31, 0.55, 62),
    "arthritis": (0.44, 0.10, 64),
    "coronary_artery_disease": (0.24, 0.48, 66),
    "depression": (0.26, 0.72, 63),
    "chronic_kidney_disease": (0.20, 0.35, 68),
    "atrial_fibrillation": (0.16, 0.44, 70),
    "heart_failure": (0.15, 0.40, 71),
    "copd": (0.16, 0.25, 66),
    "stroke": (0.11, 0.85, 70),
    "thyroid_disorders": (0.19, 0.12, 62),
    "osteoporosis": (0.21, 0.14, 68),
    "anemia": (0.18, 0.22, 69),
    "cancer": (0.17, 0.08, 67),
    "parkinson_s_disease": (0.04, 0.65, 72),
}


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def populate_concepts(conn: sqlite3.Connection) -> None:
    ont = get_ontology()
    rows: list[tuple] = []
    seen: set[int] = set()

    def add_concept(cid: int, name: str, domain: str, vocab: str, cclass: str, std: str | None, code: str) -> None:
        if cid in seen:
            return
        seen.add(cid)
        rows.append((cid, name, domain, vocab, cclass, std, code))

    # Gender, Race, Ethnicity, Visit concepts
    for cid, (_, disp) in GENDER_CONCEPTS.items():
        add_concept(cid, disp, "Gender", "Gender", "Gender", "S", disp[0])
    for cid, (code, disp) in RACE_CONCEPTS.items():
        add_concept(cid, disp, "Race", "Race", "Race", "S", code)
    for cid, (code, disp) in ETHNICITY_CONCEPTS.items():
        add_concept(cid, disp, "Ethnicity", "Ethnicity", "Ethnicity", "S", code)
    for vt in VISIT_TYPES:
        add_concept(vt["omop_concept_id"], vt["fhir_class_display"], "Visit", "Visit", "Visit", "S", vt["fhir_class_code"])

    # Standard MCC SNOMED concepts from the 16 curated MCC sheets
    for cat in ont.categories:
        for rec in cat["codes"]:
            cid = rec.get("omop_concept_id")
            if cid is not None:
                add_concept(
                    int(cid),
                    rec.get("snomed_term") or rec.get("source_name") or cat["name"],
                    "Condition",
                    "SNOMED",
                    "Clinical Finding",
                    "S",
                    rec.get("snomed_code") or str(cid),
                )

    # ADRD concepts
    for rec in ADRD_CONCEPTS.values():
        add_concept(
            rec["omop_concept_id"],
            rec["snomed_term"],
            "Condition",
            "SNOMED",
            "Clinical Finding",
            "S",
            rec["snomed_code"],
        )

    # RxNorm drugs
    for d in RXNORM_DRUGS:
        add_concept(d["omop_concept_id"], d["name"], "Drug", "RxNorm", "Clinical Drug", "S", d["rxnorm_code"])

    # LOINC measurements
    for m in LOINC_MEASUREMENTS:
        add_concept(m["omop_concept_id"], m["name"], "Measurement", "LOINC", "Clinical Observation", "S", m["loinc_code"])

    # SNOMED procedures
    for p in SNOMED_PROCEDURES:
        add_concept(p["omop_concept_id"], p["name"], "Procedure", "SNOMED", "Procedure", "S", p["snomed_code"])

    # Unmapped sentinel concept (0) for realistic DQD testing
    add_concept(0, "No matching concept", "Metadata", "None", "Undefined", None, "0")

    conn.executemany(
        """
        INSERT OR IGNORE INTO concept
        (concept_id, concept_name, domain_id, vocabulary_id, concept_class_id, standard_concept, concept_code)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def generate_dataset(db_path: Path, n_patients: int = 1200, seed: int = 42) -> dict:
    rng = random.Random(seed)
    if db_path.exists():
        db_path.unlink()
    init_db(db_path)

    ont = get_ontology()
    # Select top 8 canonical codes per MCC category for rich code variety while staying clinically grounded
    cat_code_pools: dict[str, list[dict]] = {}
    for cat in ont.categories:
        valid = [r for r in cat["codes"] if r.get("omop_concept_id") and r.get("snomed_code") and r.get("source_vocab") == "ICD10CM"]
        if not valid:
            valid = [r for r in cat["codes"] if r.get("omop_concept_id") and r.get("snomed_code")]
        # Prefer shorter / primary ICD-10 codes (e.g. I10, E11.9, I48.0, G20)
        valid_sorted = sorted(valid, key=lambda x: (len(x.get("source_code", "ZZZZZZ")), x.get("source_code", "")))
        cat_code_pools[cat["slug"]] = valid_sorted[:10]

    drugs_by_mcc: dict[str, list[dict]] = {}
    for d in RXNORM_DRUGS:
        drugs_by_mcc.setdefault(d["mcc_link"], []).append(d)

    ref_date = date(2026, 6, 30)

    conn = sqlite3.connect(str(db_path))
    try:
        populate_concepts(conn)

        # Locations, care sites, providers
        for idx, (city, state, zip5) in enumerate(CITIES, start=1):
            conn.execute(
                "INSERT INTO location (location_id, address_1, city, state, zip, location_source_value) VALUES (?, ?, ?, ?, ?, ?)",
                (idx, f"{100 * idx} Academic Medical Center Pkwy", city, state, zip5, f"{city}-{state}"),
            )
        for cs_id, cs_name, loc_id in CARE_SITES:
            conn.execute(
                "INSERT INTO care_site (care_site_id, care_site_name, place_of_service_concept_id, location_id, care_site_source_value) VALUES (?, ?, ?, ?, ?)",
                (cs_id, cs_name, 9202, loc_id, f"CS-{cs_id}"),
            )
        for pid, pname, npi, spec_id, cs_id, spec_val in PROVIDERS:
            conn.execute(
                "INSERT INTO provider (provider_id, provider_name, npi, specialty_concept_id, care_site_id, provider_source_value, specialty_source_value) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (pid, pname, npi, spec_id, cs_id, npi, spec_val),
            )

        visit_id = 10000
        cond_id = 100000
        drug_id = 200000
        meas_id = 300000
        proc_id = 400000
        note_id = 500000

        ad_count = 0
        mci_count = 0
        ctrl_count = 0
        injected_dq_anomalies = 0

        for idx in range(1, n_patients + 1):
            person_id = 100000 + idx
            gender_cid = rng.choices([8532, 8507], weights=[0.54, 0.46])[0]
            race_cid = rng.choices([8527, 8516, 8515, 8552], weights=[0.58, 0.24, 0.12, 0.06])[0]
            eth_cid = 38003563 if (race_cid == 8527 and rng.random() < 0.22) else 38003564

            age = int(max(55, min(94, rng.gauss(74.0, 8.8))))
            birth_year = ref_date.year - age
            birth_month = rng.randint(1, 12)
            birth_day = rng.randint(1, 28)
            birth_dt = date(birth_year, birth_month, birth_day)

            fname = rng.choice(FIRST_NAMES_F if gender_cid == 8532 else FIRST_NAMES_M)
            lname = rng.choice(LAST_NAMES)
            loc_idx = rng.randint(1, len(CITIES))
            city, state, zip5 = CITIES[loc_idx - 1]
            zip9 = f"{zip5}-{rng.randint(1000, 9999)}"
            cs_id = rng.randint(1, len(CARE_SITES))
            primary_prov = PROVIDERS[rng.randint(0, len(PROVIDERS) - 1)][0]
            secondary_prov = PROVIDERS[(primary_prov - 101 + 1) % len(PROVIDERS)][0]

            conn.execute(
                """
                INSERT INTO person (
                    person_id, gender_concept_id, year_of_birth, month_of_birth, day_of_birth,
                    birth_datetime, race_concept_id, ethnicity_concept_id, location_id,
                    provider_id, care_site_id, person_source_value, gender_source_value,
                    race_source_value, ethnicity_source_value
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    person_id, gender_cid, birth_year, birth_month, birth_day,
                    f"{birth_dt.isoformat()}T00:00:00Z", race_cid, eth_cid, loc_idx,
                    primary_prov, cs_id, f"MRN-{person_id}", GENDER_CONCEPTS[gender_cid][0],
                    RACE_CONCEPTS[race_cid][1], ETHNICITY_CONCEPTS[eth_cid][1],
                ),
            )

            # Lossless Patient FHIR R4 sidecar metadata (directly tests Apr 2024 OMOPonFHIR losses!)
            save_fhir_metadata(
                conn,
                "Patient",
                person_id,
                {
                    "active": True,
                    "names": [{"use": "official", "family": lname, "given": [fname]}],
                    "identifiers": [
                        {"use": "usual", "system": "urn:oid:2.16.840.1.113883.3.mcc.mrn", "value": f"MRN-{person_id}"},
                        {"use": "secondary", "system": "urn:oid:2.16.840.1.113883.3.mcc.trial", "value": f"MCC-TRIAL-{idx:05d}"},
                    ],
                    "telecom": [
                        {"system": "email", "value": f"{fname.lower()}.{lname.lower()}{idx}@synthetic.mcc-ad.org", "use": "home", "rank": 1},
                        {"system": "phone", "value": f"713-555-{idx:04d}", "use": "mobile", "rank": 2},
                    ],
                    "addresses": [
                        {"use": "home", "line": [f"{rng.randint(100, 9999)} Main Medical Blvd"], "city": city, "state": state, "postalCode": zip9, "country": "US"},
                        {"use": "temp", "line": [f"{rng.randint(10, 999)} Elder Care Residence"], "city": city, "state": state, "postalCode": f"{zip5}-0001", "country": "US"},
                    ],
                    "generalPractitioners": [f"Practitioner/{primary_prov}", f"Practitioner/{secondary_prov}"],
                },
            )

            # Determine patient MCC profile with realistic age & racial/ethnic pathway variation
            age_factor = (age - 70.0) / 15.0
            active_mccs: dict[str, date] = {}
            ad_logit = -2.65 + 0.085 * (age - 70.0)

            for slug, (base_p, ad_beta, med_onset) in MCC_PARAMS.items():
                p = base_p + 0.09 * age_factor
                # Epidemiological multimorbidity pathway heterogeneity
                if race_cid == 8516 and slug in ("hypertension", "diabetes_mellitus", "coronary_artery_disease", "stroke", "chronic_kidney_disease"):
                    p += 0.11
                if race_cid == 8527 and slug in ("depression", "osteoporosis", "atrial_fibrillation"):
                    p += 0.07
                if gender_cid == 8532 and slug in ("osteoporosis", "thyroid_disorders", "depression"):
                    p += 0.08
                p = max(0.01, min(0.92, p))
                if rng.random() < p:
                    # Realistic onset age capped by current age
                    onset_age = int(max(45, min(age - 1, rng.gauss(med_onset, 7.0))))
                    onset_yr = max(2016, min(2025, birth_year + onset_age))
                    onset_dt = date(onset_yr, rng.randint(1, 12), rng.randint(1, 28))
                    active_mccs[slug] = onset_dt
                    ad_logit += ad_beta

            # Sleep apnea (mentioned in Aims)
            has_osa = rng.random() < (0.14 + 0.04 * ("hypertension" in active_mccs))
            if has_osa:
                ad_logit += 0.35

            # Synergistic multimorbidity interaction (>=4 MCCs accelerates AD onset)
            if len(active_mccs) >= 4:
                ad_logit += 0.45

            ad_prob = sigmoid(ad_logit)
            u_out = rng.random()
            if u_out < ad_prob:
                cog_status = "AD"
                ad_count += 1
            elif u_out < min(0.96, ad_prob + 0.17):
                cog_status = "MCI"
                mci_count += 1
            else:
                cog_status = "Control"
                ctrl_count += 1

            # Create 5-9 longitudinal visits across 2019-2026
            n_visits = rng.randint(5, 9)
            patient_visits: list[tuple[int, date, dict]] = []
            for v_idx in range(n_visits):
                visit_id += 1
                v_days_ago = int(((n_visits - v_idx) / n_visits) * rng.randint(1800, 2400)) + rng.randint(0, 90)
                v_start = max(date(2019, 1, 10), ref_date - timedelta(days=v_days_ago))
                vt = rng.choices(VISIT_TYPES, weights=[0.68, 0.12, 0.08, 0.12])[0]
                v_len = rng.randint(1, 5) if vt["fhir_class_code"] == "IMP" else 0
                v_end = v_start + timedelta(days=v_len)
                v_status = "in-progress" if (v_idx == n_visits - 1 and rng.random() < 0.08) else ("triaged" if (vt["fhir_class_code"] == "EMER" and rng.random() < 0.15) else "finished")

                conn.execute(
                    """
                    INSERT INTO visit_occurrence (
                        visit_occurrence_id, person_id, visit_concept_id,
                        visit_start_date, visit_start_datetime, visit_end_date, visit_end_datetime,
                        visit_type_concept_id, provider_id, care_site_id, visit_source_value
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        visit_id, person_id, vt["omop_concept_id"],
                        v_start.isoformat(), f"{v_start.isoformat()}T09:00:00Z",
                        v_end.isoformat(), f"{v_end.isoformat()}T10:30:00Z",
                        32817, primary_prov, cs_id, vt["fhir_class_code"],
                    ),
                )
                save_fhir_metadata(
                    conn,
                    "Encounter",
                    visit_id,
                    {
                        "status": v_status,
                        "class_code": vt["fhir_class_code"],
                        "class_display": vt["fhir_class_display"],
                        "type_code": vt["snomed_code"],
                        "type_display": vt["snomed_display"],
                    },
                )
                patient_visits.append((visit_id, v_start, vt))

            patient_visits.sort(key=lambda x: x[1])
            first_visit_id, first_visit_dt, _ = patient_visits[0]
            last_visit_id, last_visit_dt, _ = patient_visits[-1]

            # Insert MCC conditions
            for slug, onset_dt in active_mccs.items():
                cond_id += 1
                code_rec = rng.choice(cat_code_pools[slug])
                # Link to nearest visit
                nearest_v = min(patient_visits, key=lambda v: abs((v[1] - onset_dt).days))[0]
                recorded_dt = onset_dt + timedelta(days=rng.randint(0, 14))
                abatement_dt = None
                clinical_status = "active"
                if slug in ("anemia", "depression", "cancer") and rng.random() < 0.20:
                    abatement_dt = (onset_dt + timedelta(days=rng.randint(180, 720))).isoformat()
                    clinical_status = "resolved"

                # Inject ~0.5% temporal anomaly (condition_end < condition_start) for DQD detection
                end_dt_db = abatement_dt
                if rng.random() < 0.002:
                    end_dt_db = (onset_dt - timedelta(days=30)).isoformat()
                    injected_dq_anomalies += 1

                # Inject ~0.4% unmapped local code (concept_id = 0) for DQD coverage test
                omop_cid = int(code_rec["omop_concept_id"])
                if rng.random() < 0.004:
                    omop_cid = 0
                    injected_dq_anomalies += 1

                conn.execute(
                    """
                    INSERT INTO condition_occurrence (
                        condition_occurrence_id, person_id, condition_concept_id,
                        condition_start_date, condition_start_datetime,
                        condition_end_date, condition_type_concept_id,
                        condition_status_concept_id, provider_id, visit_occurrence_id,
                        condition_source_value, condition_status_source_value
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cond_id, person_id, omop_cid,
                        onset_dt.isoformat(), f"{onset_dt.isoformat()}T09:00:00Z",
                        end_dt_db, 32817, 32902, primary_prov, nearest_v,
                        code_rec["source_code"], clinical_status,
                    ),
                )
                save_fhir_metadata(
                    conn,
                    "Condition",
                    cond_id,
                    {
                        "recordedDate": recorded_dt.isoformat(),
                        "clinicalStatus": clinical_status,
                        "verificationStatus": "confirmed",
                        "category": "encounter-diagnosis",
                        "icd10_code": code_rec["source_code"],
                        "icd10_display": code_rec["source_name"],
                        "mcc_category": slug,
                    },
                )

                # Corresponding medication exposure
                if slug in drugs_by_mcc and rng.random() < 0.78:
                    d = rng.choice(drugs_by_mcc[slug])
                    drug_id += 1
                    d_start = onset_dt + timedelta(days=rng.randint(0, 30))
                    d_end = min(ref_date, d_start + timedelta(days=rng.choice([90, 180, 365])))
                    conn.execute(
                        """
                        INSERT INTO drug_exposure (
                            drug_exposure_id, person_id, drug_concept_id,
                            drug_exposure_start_date, drug_exposure_end_date,
                            drug_type_concept_id, quantity, days_supply, sig,
                            provider_id, visit_occurrence_id, drug_source_value
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            drug_id, person_id, d["omop_concept_id"],
                            d_start.isoformat(), d_end.isoformat(),
                            32817, 90.0, 90, "Take 1 tablet by mouth daily",
                            primary_prov, nearest_v, d["rxnorm_code"],
                        ),
                    )

            # Sleep apnea condition
            if has_osa:
                cond_id += 1
                osa = ADRD_CONCEPTS["sleep_apnea"]
                osa_dt = first_visit_dt + timedelta(days=rng.randint(0, 365))
                conn.execute(
                    """
                    INSERT INTO condition_occurrence (
                        condition_occurrence_id, person_id, condition_concept_id,
                        condition_start_date, condition_type_concept_id,
                        provider_id, visit_occurrence_id, condition_source_value, condition_status_source_value
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cond_id, person_id, osa["omop_concept_id"], osa_dt.isoformat(), 32817, primary_prov, first_visit_id, osa["icd10_code"], "active"),
                )
                save_fhir_metadata(conn, "Condition", cond_id, {"recordedDate": osa_dt.isoformat(), "clinicalStatus": "active", "verificationStatus": "confirmed", "category": "problem-list-item", "icd10_code": osa["icd10_code"], "mcc_category": "sleep_apnea"})

            # AD / MCI diagnosis + AD therapy
            if cog_status in ("MCI", "AD"):
                mci_dt = max(first_visit_dt, last_visit_dt - timedelta(days=rng.randint(365, 1100)))
                cond_id += 1
                mci_c = ADRD_CONCEPTS["mci"]
                conn.execute(
                    """
                    INSERT INTO condition_occurrence (
                        condition_occurrence_id, person_id, condition_concept_id,
                        condition_start_date, condition_type_concept_id,
                        provider_id, visit_occurrence_id, condition_source_value, condition_status_source_value
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cond_id, person_id, mci_c["omop_concept_id"], mci_dt.isoformat(), 32817, 101, first_visit_id, mci_c["icd10_code"], "active"),
                )
                save_fhir_metadata(conn, "Condition", cond_id, {"recordedDate": mci_dt.isoformat(), "clinicalStatus": "active", "verificationStatus": "confirmed", "category": "encounter-diagnosis", "icd10_code": mci_c["icd10_code"], "mcc_category": "mci"})

                if cog_status == "AD":
                    ad_dt = min(last_visit_dt, mci_dt + timedelta(days=rng.randint(180, 720)))
                    cond_id += 1
                    ad_c = ADRD_CONCEPTS["alzheimers_disease"]
                    conn.execute(
                        """
                        INSERT INTO condition_occurrence (
                            condition_occurrence_id, person_id, condition_concept_id,
                            condition_start_date, condition_type_concept_id,
                            provider_id, visit_occurrence_id, condition_source_value, condition_status_source_value
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (cond_id, person_id, ad_c["omop_concept_id"], ad_dt.isoformat(), 32817, 101, last_visit_id, ad_c["icd10_code"], "active"),
                    )
                    save_fhir_metadata(conn, "Condition", cond_id, {"recordedDate": ad_dt.isoformat(), "clinicalStatus": "active", "verificationStatus": "confirmed", "category": "encounter-diagnosis", "icd10_code": ad_c["icd10_code"], "mcc_category": "alzheimers_disease"})

                    # Donepezil or Memantine
                    ad_drug = rng.choice(drugs_by_mcc["alzheimers_disease"])
                    drug_id += 1
                    conn.execute(
                        """
                        INSERT INTO drug_exposure (
                            drug_exposure_id, person_id, drug_concept_id,
                            drug_exposure_start_date, drug_exposure_end_date,
                            drug_type_concept_id, quantity, days_supply, sig,
                            provider_id, visit_occurrence_id, drug_source_value
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (drug_id, person_id, ad_drug["omop_concept_id"], ad_dt.isoformat(), ref_date.isoformat(), 32817, 90.0, 90, "Take 1 tablet at bedtime", 101, last_visit_id, ad_drug["rxnorm_code"]),
                    )

            # Longitudinal Measurements (Cognitive + Labs + Vitals) across visits
            for v_id, v_dt, _ in patient_visits[::2]:
                # Cognitive scores calibrated to cog_status
                mmse = max(8.0, min(30.0, round(rng.gauss(19.5 if cog_status == "AD" else (25.2 if cog_status == "MCI" else 28.6), 2.1), 1)))
                moca = max(6.0, min(30.0, round(mmse - rng.uniform(0.5, 2.5), 1)))
                cdrsb = max(0.0, min(18.0, round(rng.gauss(6.8 if cog_status == "AD" else (2.1 if cog_status == "MCI" else 0.2), 1.4), 1)))
                sbp = round(rng.gauss(144 if "hypertension" in active_mccs else 122, 12), 1)
                dbp = round(rng.gauss(84 if "hypertension" in active_mccs else 74, 8), 1)
                hba1c = round(rng.gauss(7.6 if "diabetes_mellitus" in active_mccs else 5.4, 0.7), 1)
                egfr = max(12.0, round(rng.gauss(46 if "chronic_kidney_disease" in active_mccs else 82, 12), 1))
                ldl = max(35.0, round(rng.gauss(132 if "hyperlipidemia" in active_mccs else 88, 22), 1))
                hgb = max(7.5, round(rng.gauss(10.6 if "anemia" in active_mccs else 13.8, 1.0), 1))

                # Inject ~0.3% out-of-range physiological outlier for DQD plausibility test
                if rng.random() < 0.003:
                    sbp = 315.0
                    injected_dq_anomalies += 1

                meas_vals = [
                    (LOINC_MEASUREMENTS[0], mmse),
                    (LOINC_MEASUREMENTS[1], moca),
                    (LOINC_MEASUREMENTS[2], cdrsb),
                    (LOINC_MEASUREMENTS[3], sbp),
                    (LOINC_MEASUREMENTS[4], dbp),
                    (LOINC_MEASUREMENTS[6], hba1c),
                    (LOINC_MEASUREMENTS[7], egfr),
                    (LOINC_MEASUREMENTS[8], ldl),
                    (LOINC_MEASUREMENTS[9], hgb),
                ]
                for m_meta, val in meas_vals:
                    meas_id += 1
                    conn.execute(
                        """
                        INSERT INTO measurement (
                            measurement_id, person_id, measurement_concept_id,
                            measurement_date, measurement_datetime, measurement_type_concept_id,
                            value_as_number, range_low, range_high, provider_id,
                            visit_occurrence_id, measurement_source_value, unit_source_value
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            meas_id, person_id, m_meta["omop_concept_id"],
                            v_dt.isoformat(), f"{v_dt.isoformat()}T09:30:00Z", 32817,
                            val, m_meta["low"], m_meta["high"], primary_prov,
                            v_id, m_meta["loinc_code"], m_meta["unit"],
                        ),
                    )

            # Procedures (designed to robustly test SNOMED inclusion & exclusion!)
            proc_candidates: list[dict] = []
            if cog_status in ("AD", "MCI") or rng.random() < 0.18:
                proc_candidates.append(SNOMED_PROCEDURES[0])  # Brain MRI
                proc_candidates.append(SNOMED_PROCEDURES[2])  # Neuropsych testing
            if cog_status == "AD" and rng.random() < 0.45:
                proc_candidates.append(SNOMED_PROCEDURES[1])  # Amyloid PET
            if any(c in active_mccs for c in ("heart_failure", "coronary_artery_disease", "atrial_fibrillation")):
                proc_candidates.append(SNOMED_PROCEDURES[3])  # Echocardiogram
                if rng.random() < 0.30:
                    proc_candidates.append(SNOMED_PROCEDURES[4])  # Cardiac cath
            if "chronic_kidney_disease" in active_mccs and rng.random() < 0.15:
                proc_candidates.append(SNOMED_PROCEDURES[7])  # Hemodialysis
            if "cancer" in active_mccs and rng.random() < 0.35:
                proc_candidates.append(SNOMED_PROCEDURES[6])  # Radiation oncology
            if rng.random() < 0.35:
                proc_candidates.append(SNOMED_PROCEDURES[5])  # Colonoscopy

            for p_meta in proc_candidates:
                proc_id += 1
                p_visit_id, p_dt, _ = rng.choice(patient_visits)
                conn.execute(
                    """
                    INSERT INTO procedure_occurrence (
                        procedure_occurrence_id, person_id, procedure_concept_id,
                        procedure_date, procedure_datetime, procedure_type_concept_id,
                        quantity, provider_id, visit_occurrence_id, procedure_source_value
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        proc_id, person_id, p_meta["omop_concept_id"],
                        p_dt.isoformat(), f"{p_dt.isoformat()}T11:00:00Z", 32817,
                        1, primary_prov, p_visit_id, p_meta["cpt_code"],
                    ),
                )

            # Clinical Progress Note (for $extract-mcc NLP-to-FHIR testing)
            if idx <= 300 or cog_status != "Control":
                note_id += 1
                mcc_names = [ont.by_slug[s]["name"] for s in sorted(active_mccs.keys())]
                absent_mccs = [ont.by_slug[s]["name"] for s in MCC_PARAMS if s not in active_mccs]
                negated_sample = rng.sample(absent_mccs, k=min(2, len(absent_mccs)))
                cog_line = (
                    "Patient has confirmed Alzheimer's disease with progressive memory impairment and functional decline."
                    if cog_status == "AD"
                    else (
                        "Patient presents with mild cognitive impairment; monitoring for conversion to dementia."
                        if cog_status == "MCI"
                        else "Cognitive examination is normal; no evidence of dementia or Alzheimer's disease."
                    )
                )
                mcc_line = (
                    f"Active chronic conditions include {', '.join(mcc_names[:6])}."
                    if mcc_names
                    else "No active multiple chronic conditions documented."
                )
                neg_line = f"Patient denies history of {' or '.join(negated_sample)}." if negated_sample else ""
                note_body = (
                    f"OUTPATIENT GERIATRIC NEUROLOGY NOTE ({last_visit_dt.isoformat()})\n"
                    f"Patient: {fname} {lname}, {age}-year-old {GENDER_CONCEPTS[gender_cid][0]}.\n"
                    f"Assessment: {cog_line} {mcc_line} {neg_line}\n"
                    f"Recent MMSE: {mmse}/30, MoCA: {moca}/30, CDR-SB: {cdrsb}.\n"
                    f"Plan: Continue chronic disease management and longitudinal follow-up."
                )
                conn.execute(
                    """
                    INSERT INTO note (
                        note_id, person_id, note_date, note_datetime,
                        note_type_concept_id, note_class_concept_id,
                        note_title, note_text, provider_id, visit_occurrence_id, note_source_value
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        note_id, person_id, last_visit_dt.isoformat(),
                        f"{last_visit_dt.isoformat()}T14:00:00Z",
                        32817, 706391, "Geriatric Neurology Progress Note",
                        note_body, primary_prov, last_visit_id, "PROGRESS_NOTE",
                    ),
                )

        conn.commit()
        stats = {
            "db_path": str(db_path),
            "seed": seed,
            "n_patients": n_patients,
            "ad_cases": ad_count,
            "mci_cases": mci_count,
            "controls": ctrl_count,
            "injected_dq_anomalies": injected_dq_anomalies,
            "table_counts": {
                t: int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
                for t in [
                    "concept", "person", "visit_occurrence", "condition_occurrence",
                    "drug_exposure", "measurement", "procedure_occurrence", "note",
                    "fhir_resource_metadata",
                ]
            },
        }
        return stats
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic MCC-AD OMOP CDM v5.4 database.")
    parser.add_argument("--patients", type=int, default=1200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=DEFAULT_SQLITE_PATH)
    args = parser.parse_args()
    stats = generate_dataset(args.out, n_patients=args.patients, seed=args.seed)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
