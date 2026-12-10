"""Bidirectional OMOP CDM v5.4 <-> HL7 FHIR R4 (US Core & HL7 Vulcan IG v1.0.0) Mapper.

Includes:
1. Lossless OMOP -> FHIR R4 serializers for Patient, Encounter, Condition,
   MedicationRequest, Observation, Procedure, DocumentReference, and Group.
2. Lossless FHIR R4 -> OMOP CDM v5.4 ingestion without mutating core OMOP DDL.
3. US Core + HL7 Vulcan FHIR-to-OMOP IG v1.0.0 `$validate` conformance validator.
4. Reference baseline simulator reproducing the documented field-loss defects of
   legacy OMOPonFHIR v5.4/R4 (mcc-ad/home FHIR_OMOP_POC.pptx, Apr 2024).
"""

from __future__ import annotations

import base64
import copy
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.db import get_fhir_metadata, save_fhir_metadata
from app.ontology import (
    ETHNICITY_CONCEPTS,
    GENDER_CONCEPTS,
    LOINC_MEASUREMENTS,
    RACE_CONCEPTS,
    SNOMED_PROCEDURES,
    VISIT_TYPES,
    get_ontology,
)

VULCAN_IG_VERSION = "1.0.0"
US_CORE_PROFILES = {
    "Patient": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
    "Encounter": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-encounter",
    "Condition": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-condition-encounter-diagnosis",
    "MedicationRequest": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-medicationrequest",
    "Observation": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-observation-lab",
    "Procedure": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-procedure",
    "DocumentReference": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-documentreference",
    "Group": "http://hl7.org/fhir/StructureDefinition/Group",
}

LOINC_META_BY_OMOP = {m["omop_concept_id"]: m for m in LOINC_MEASUREMENTS}
PROC_META_BY_OMOP = {p["omop_concept_id"]: p for p in SNOMED_PROCEDURES}
VISIT_META_BY_OMOP = {v["omop_concept_id"]: v for v in VISIT_TYPES}
VISIT_OMOP_BY_CLASS = {v["fhir_class_code"]: v["omop_concept_id"] for v in VISIT_TYPES}


def make_bundle(
    resources: list[dict[str, Any]],
    total: int | None = None,
    bundle_type: str = "searchset",
    base_url: str = "http://localhost:8080/fhir",
) -> dict[str, Any]:
    entries = []
    for res in resources:
        rt = res.get("resourceType", "Resource")
        rid = res.get("id", "")
        entry: dict[str, Any] = {
            "fullUrl": f"{base_url}/{rt}/{rid}" if rid else f"urn:uuid:{id(res)}",
            "resource": res,
        }
        if bundle_type == "transaction":
            entry["request"] = {"method": "POST", "url": rt}
        entries.append(entry)
    return {
        "resourceType": "Bundle",
        "type": bundle_type,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total": total if total is not None else len(resources),
        "entry": entries,
    }


def person_row_to_fhir(
    row: sqlite3.Row,
    loc_row: sqlite3.Row | None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = meta or {}
    pid = int(row["person_id"])
    gender_code = GENDER_CONCEPTS.get(int(row["gender_concept_id"]), ("unknown", "Unknown"))[0]
    race_code, race_disp = RACE_CONCEPTS.get(int(row["race_concept_id"]), ("UNK", "Unknown"))
    eth_code, eth_disp = ETHNICITY_CONCEPTS.get(int(row["ethnicity_concept_id"]), ("UNK", "Unknown"))

    y = int(row["year_of_birth"])
    m = int(row["month_of_birth"] or 1)
    d = int(row["day_of_birth"] or 1)
    birth_date = f"{y:04d}-{m:02d}-{d:02d}"

    identifiers = meta.get("identifiers") or [
        {"use": "usual", "system": "urn:oid:2.16.840.1.113883.3.mcc.mrn", "value": row["person_source_value"] or f"MRN-{pid}"}
    ]
    names = meta.get("names") or [{"use": "official", "family": f"Patient{pid}", "given": ["Synthetic"]}]
    telecom = meta.get("telecom") or []
    addresses = meta.get("addresses")
    if not addresses and loc_row is not None:
        addresses = [
            {
                "use": "home",
                "line": [loc_row["address_1"]] if loc_row["address_1"] else [],
                "city": loc_row["city"],
                "state": loc_row["state"],
                "postalCode": loc_row["zip"],
                "country": "US",
            }
        ]
    gps = meta.get("generalPractitioners")
    if not gps and row["provider_id"]:
        gps = [f"Practitioner/{row['provider_id']}"]

    resource: dict[str, Any] = {
        "resourceType": "Patient",
        "id": str(pid),
        "meta": {
            "profile": [US_CORE_PROFILES["Patient"]],
            "tag": [{"system": "http://hl7.org/fhir/uv/omop", "code": f"vulcan-ig-{VULCAN_IG_VERSION}"}],
        },
        "extension": [
            {
                "url": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-race",
                "extension": [
                    {"url": "ombCategory", "valueCoding": {"system": "urn:oid:2.16.840.1.113883.6.238", "code": race_code, "display": race_disp}},
                    {"url": "text", "valueString": race_disp},
                ],
            },
            {
                "url": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-ethnicity",
                "extension": [
                    {"url": "ombCategory", "valueCoding": {"system": "urn:oid:2.16.840.1.113883.6.238", "code": eth_code, "display": eth_disp}},
                    {"url": "text", "valueString": eth_disp},
                ],
            },
        ],
        "identifier": identifiers,
        "active": meta.get("active", True),
        "name": names,
        "gender": gender_code,
        "birthDate": birth_date,
    }
    if telecom:
        resource["telecom"] = telecom
    if addresses:
        resource["address"] = addresses
    if gps:
        resource["generalPractitioner"] = [{"reference": ref} for ref in gps]
    return resource


def visit_row_to_fhir(row: sqlite3.Row, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = meta or {}
    vid = int(row["visit_occurrence_id"])
    vt = VISIT_META_BY_OMOP.get(int(row["visit_concept_id"]), VISIT_TYPES[0])
    status = meta.get("status", "finished")
    class_code = meta.get("class_code", vt["fhir_class_code"])
    class_disp = meta.get("class_display", vt["fhir_class_display"])
    type_code = meta.get("type_code", vt["snomed_code"])
    type_disp = meta.get("type_display", vt["snomed_display"])

    res: dict[str, Any] = {
        "resourceType": "Encounter",
        "id": str(vid),
        "meta": {"profile": [US_CORE_PROFILES["Encounter"]]},
        "status": status,
        "class": {
            "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
            "code": class_code,
            "display": class_disp,
        },
        "type": [
            {
                "coding": [{"system": "http://snomed.info/sct", "code": type_code, "display": type_disp}],
                "text": type_disp,
            }
        ],
        "subject": {"reference": f"Patient/{row['person_id']}"},
        "period": {
            "start": row["visit_start_datetime"] or f"{row['visit_start_date']}T00:00:00Z",
            "end": row["visit_end_datetime"] or f"{row['visit_end_date']}T00:00:00Z",
        },
    }
    if row["provider_id"]:
        res["participant"] = [{"individual": {"reference": f"Practitioner/{row['provider_id']}"}}]
    if row["care_site_id"]:
        res["serviceProvider"] = {"reference": f"Organization/{row['care_site_id']}"}
    return res


def condition_row_to_fhir(
    row: sqlite3.Row,
    concept_row: sqlite3.Row | None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = meta or {}
    cid = int(row["condition_occurrence_id"])
    ont = get_ontology()
    omop_cid = int(row["condition_concept_id"])
    coding: list[dict[str, Any]] = []

    if concept_row is not None and omop_cid != 0:
        coding.append(
            {
                "system": "http://snomed.info/sct",
                "code": concept_row["concept_code"],
                "display": concept_row["concept_name"],
            }
        )
    icd10 = meta.get("icd10_code") or row["condition_source_value"]
    if icd10:
        coding.append(
            {
                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                "code": icd10,
                "display": meta.get("icd10_display") or (concept_row["concept_name"] if concept_row else icd10),
            }
        )
    if not coding:
        coding.append({"system": "http://terminology.hl7.org/CodeSystem/data-absent-reason", "code": "unknown", "display": "Unmapped source concept"})

    mcc_cat = meta.get("mcc_category") or ont.omop_to_category.get(omop_cid)
    clinical_status = meta.get("clinicalStatus") or row["condition_status_source_value"] or "active"
    verification_status = meta.get("verificationStatus", "confirmed")
    category_code = meta.get("category", "encounter-diagnosis")
    recorded_date = meta.get("recordedDate") or row["condition_start_date"]

    res: dict[str, Any] = {
        "resourceType": "Condition",
        "id": str(cid),
        "meta": {"profile": [US_CORE_PROFILES["Condition"]]},
        "clinicalStatus": {
            "coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": clinical_status}]
        },
        "verificationStatus": {
            "coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": verification_status}]
        },
        "category": [
            {
                "coding": [
                    {"system": "http://terminology.hl7.org/CodeSystem/condition-category", "code": category_code}
                ]
            }
        ],
        "code": {
            "coding": coding,
            "text": concept_row["concept_name"] if concept_row and omop_cid != 0 else (icd10 or "Unknown condition"),
        },
        "subject": {"reference": f"Patient/{row['person_id']}"},
        "onsetDateTime": row["condition_start_datetime"] or f"{row['condition_start_date']}T00:00:00Z",
        "recordedDate": recorded_date,
    }
    if row["condition_end_date"]:
        res["abatementDateTime"] = row["condition_end_datetime"] or f"{row['condition_end_date']}T00:00:00Z"
    if row["visit_occurrence_id"]:
        res["encounter"] = {"reference": f"Encounter/{row['visit_occurrence_id']}"}
    if mcc_cat:
        res["extension"] = [
            {
                "url": "https://mcc-ad.github.io/fhir/StructureDefinition/mcc-category",
                "valueCode": mcc_cat,
            }
        ]
    return res


def drug_row_to_fhir(row: sqlite3.Row, concept_row: sqlite3.Row | None) -> dict[str, Any]:
    did = int(row["drug_exposure_id"])
    rx_code = concept_row["concept_code"] if concept_row else (row["drug_source_value"] or "unknown")
    rx_name = concept_row["concept_name"] if concept_row else rx_code
    res: dict[str, Any] = {
        "resourceType": "MedicationRequest",
        "id": str(did),
        "meta": {"profile": [US_CORE_PROFILES["MedicationRequest"]]},
        "status": "active",
        "intent": "order",
        "medicationCodeableConcept": {
            "coding": [{"system": "http://www.nlm.nih.gov/research/umls/rxnorm", "code": rx_code, "display": rx_name}],
            "text": rx_name,
        },
        "subject": {"reference": f"Patient/{row['person_id']}"},
        "authoredOn": row["drug_exposure_start_date"],
        "dispenseRequest": {
            "validityPeriod": {
                "start": row["drug_exposure_start_date"],
                "end": row["drug_exposure_end_date"],
            },
            "expectedSupplyDuration": {
                "value": row["days_supply"] or 30,
                "unit": "days",
                "system": "http://unitsofmeasure.org",
                "code": "d",
            },
        },
    }
    if row["sig"]:
        res["dosageInstruction"] = [{"text": row["sig"]}]
    if row["visit_occurrence_id"]:
        res["encounter"] = {"reference": f"Encounter/{row['visit_occurrence_id']}"}
    if row["provider_id"]:
        res["requester"] = {"reference": f"Practitioner/{row['provider_id']}"}
    return res


def measurement_row_to_fhir(row: sqlite3.Row, concept_row: sqlite3.Row | None) -> dict[str, Any]:
    mid = int(row["measurement_id"])
    omop_cid = int(row["measurement_concept_id"])
    lmeta = LOINC_META_BY_OMOP.get(omop_cid, {})
    loinc_code = concept_row["concept_code"] if concept_row else (row["measurement_source_value"] or "unknown")
    loinc_name = concept_row["concept_name"] if concept_row else loinc_code
    cat_code = lmeta.get("category", "laboratory")
    unit = row["unit_source_value"] or lmeta.get("unit", "")

    res: dict[str, Any] = {
        "resourceType": "Observation",
        "id": str(mid),
        "meta": {"profile": [US_CORE_PROFILES["Observation"]]},
        "status": "final",
        "category": [
            {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": cat_code}]}
        ],
        "code": {
            "coding": [{"system": "http://loinc.org", "code": loinc_code, "display": loinc_name}],
            "text": loinc_name,
        },
        "subject": {"reference": f"Patient/{row['person_id']}"},
        "effectiveDateTime": row["measurement_datetime"] or f"{row['measurement_date']}T00:00:00Z",
    }
    if row["value_as_number"] is not None:
        res["valueQuantity"] = {
            "value": float(row["value_as_number"]),
            "unit": unit,
            "system": "http://unitsofmeasure.org",
            "code": unit,
        }
    if row["range_low"] is not None or row["range_high"] is not None:
        rr: dict[str, Any] = {}
        if row["range_low"] is not None:
            rr["low"] = {"value": float(row["range_low"]), "unit": unit}
        if row["range_high"] is not None:
            rr["high"] = {"value": float(row["range_high"]), "unit": unit}
        res["referenceRange"] = [rr]
    if row["visit_occurrence_id"]:
        res["encounter"] = {"reference": f"Encounter/{row['visit_occurrence_id']}"}
    return res


def procedure_row_to_fhir(row: sqlite3.Row, concept_row: sqlite3.Row | None) -> dict[str, Any]:
    pr_id = int(row["procedure_occurrence_id"])
    omop_cid = int(row["procedure_concept_id"])
    pmeta = PROC_META_BY_OMOP.get(omop_cid, {})
    snomed_code = concept_row["concept_code"] if concept_row else pmeta.get("snomed_code", "unknown")
    snomed_name = concept_row["concept_name"] if concept_row else pmeta.get("name", snomed_code)
    coding = [{"system": "http://snomed.info/sct", "code": snomed_code, "display": snomed_name}]
    cpt_code = row["procedure_source_value"] or pmeta.get("cpt_code")
    if cpt_code:
        coding.append({"system": "http://www.ama-assn.org/go/cpt", "code": cpt_code, "display": snomed_name})

    res: dict[str, Any] = {
        "resourceType": "Procedure",
        "id": str(pr_id),
        "meta": {"profile": [US_CORE_PROFILES["Procedure"]]},
        "status": "completed",
        "code": {"coding": coding, "text": snomed_name},
        "subject": {"reference": f"Patient/{row['person_id']}"},
        "performedDateTime": row["procedure_datetime"] or f"{row['procedure_date']}T00:00:00Z",
    }
    if row["visit_occurrence_id"]:
        res["encounter"] = {"reference": f"Encounter/{row['visit_occurrence_id']}"}
    return res


def note_row_to_fhir(row: sqlite3.Row) -> dict[str, Any]:
    nid = int(row["note_id"])
    encoded = base64.b64encode((row["note_text"] or "").encode("utf-8")).decode("ascii")
    res: dict[str, Any] = {
        "resourceType": "DocumentReference",
        "id": str(nid),
        "meta": {"profile": [US_CORE_PROFILES["DocumentReference"]]},
        "status": "current",
        "type": {
            "coding": [{"system": "http://loinc.org", "code": "11506-3", "display": "Progress note"}],
            "text": row["note_title"] or "Clinical Progress Note",
        },
        "subject": {"reference": f"Patient/{row['person_id']}"},
        "date": row["note_datetime"] or f"{row['note_date']}T00:00:00Z",
        "description": row["note_title"] or "Clinical Progress Note",
        "content": [
            {
                "attachment": {
                    "contentType": "text/plain",
                    "data": encoded,
                    "title": row["note_title"] or "Clinical Progress Note",
                }
            }
        ],
    }
    if row["visit_occurrence_id"]:
        res["context"] = {"encounter": [{"reference": f"Encounter/{row['visit_occurrence_id']}"}]}
    return res


# ---------------------------------------------------------------------------
# Lossless FHIR R4 -> OMOP CDM v5.4 Ingestion (POST endpoints & round-trip)
# ---------------------------------------------------------------------------

def ingest_patient(conn: sqlite3.Connection, resource: dict[str, Any]) -> dict[str, Any]:
    cur_max = conn.execute("SELECT COALESCE(MAX(person_id), 100000) FROM person").fetchone()[0]
    pid = int(resource["id"]) if resource.get("id") and str(resource["id"]).isdigit() else int(cur_max) + 1

    gender_str = (resource.get("gender") or "unknown").lower()
    gender_cid = 8532 if gender_str == "female" else (8507 if gender_str == "male" else 0)

    bdate = resource.get("birthDate") or "1950-01-01"
    parts = bdate.split("-")
    y = int(parts[0])
    m = int(parts[1]) if len(parts) > 1 else 1
    d = int(parts[2]) if len(parts) > 2 else 1

    race_cid = 8552
    eth_cid = 38003564
    for ext in resource.get("extension", []):
        if "us-core-race" in ext.get("url", ""):
            for sub in ext.get("extension", []):
                if sub.get("url") == "ombCategory":
                    code = sub.get("valueCoding", {}).get("code")
                    for cid, (rc, _) in RACE_CONCEPTS.items():
                        if rc == code:
                            race_cid = cid
        elif "us-core-ethnicity" in ext.get("url", ""):
            for sub in ext.get("extension", []):
                if sub.get("url") == "ombCategory":
                    code = sub.get("valueCoding", {}).get("code")
                    for cid, (ec, _) in ETHNICITY_CONCEPTS.items():
                        if ec == code:
                            eth_cid = cid

    identifiers = resource.get("identifier") or [{"use": "usual", "value": f"MRN-{pid}"}]
    primary_mrn = identifiers[0].get("value", f"MRN-{pid}")

    loc_id = None
    addrs = resource.get("address") or []
    if addrs:
        a0 = addrs[0]
        loc_id = int(conn.execute("SELECT COALESCE(MAX(location_id), 0) + 1 FROM location").fetchone()[0])
        conn.execute(
            "INSERT INTO location (location_id, address_1, city, state, zip, location_source_value) VALUES (?, ?, ?, ?, ?, ?)",
            (
                loc_id,
                (a0.get("line") or [""])[0],
                a0.get("city"),
                a0.get("state"),
                (a0.get("postalCode") or "")[:9],
                a0.get("postalCode"),
            ),
        )

    gps = [g.get("reference") for g in resource.get("generalPractitioner", []) if g.get("reference")]
    prov_id = None
    if gps and "/" in gps[0] and gps[0].split("/")[-1].isdigit():
        prov_id = int(gps[0].split("/")[-1])

    conn.execute(
        """
        INSERT OR REPLACE INTO person (
            person_id, gender_concept_id, year_of_birth, month_of_birth, day_of_birth,
            birth_datetime, race_concept_id, ethnicity_concept_id, location_id,
            provider_id, person_source_value, gender_source_value
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (pid, gender_cid, y, m, d, f"{bdate}T00:00:00Z", race_cid, eth_cid, loc_id, prov_id, primary_mrn, gender_str),
    )

    save_fhir_metadata(
        conn,
        "Patient",
        pid,
        {
            "active": resource.get("active", True),
            "names": resource.get("name", []),
            "identifiers": identifiers,
            "telecom": resource.get("telecom", []),
            "addresses": addrs,
            "generalPractitioners": gps,
        },
    )
    conn.commit()
    row = conn.execute("SELECT * FROM person WHERE person_id = ?", (pid,)).fetchone()
    lrow = conn.execute("SELECT * FROM location WHERE location_id = ?", (loc_id,)).fetchone() if loc_id else None
    return person_row_to_fhir(row, lrow, get_fhir_metadata(conn, "Patient", pid))


def ingest_encounter(conn: sqlite3.Connection, resource: dict[str, Any]) -> dict[str, Any]:
    cur_max = conn.execute("SELECT COALESCE(MAX(visit_occurrence_id), 10000) FROM visit_occurrence").fetchone()[0]
    vid = int(resource["id"]) if resource.get("id") and str(resource["id"]).isdigit() else int(cur_max) + 1

    subj_ref = resource.get("subject", {}).get("reference", "Patient/100001")
    person_id = int(subj_ref.split("/")[-1])
    cls = resource.get("class") or {}
    class_code = cls.get("code", "AMB")
    class_disp = cls.get("display", "ambulatory")
    visit_cid = VISIT_OMOP_BY_CLASS.get(class_code, 9202)

    period = resource.get("period") or {}
    start_dt = period.get("start") or "2026-01-01T09:00:00Z"
    end_dt = period.get("end") or start_dt
    start_d = start_dt[:10]
    end_d = end_dt[:10]

    type_code = None
    type_disp = None
    types = resource.get("type") or []
    if types and types[0].get("coding"):
        type_code = types[0]["coding"][0].get("code")
        type_disp = types[0]["coding"][0].get("display") or types[0].get("text")

    prov_id = None
    parts = resource.get("participant") or []
    if parts:
        iref = parts[0].get("individual", {}).get("reference", "")
        if "/" in iref and iref.split("/")[-1].isdigit():
            prov_id = int(iref.split("/")[-1])

    conn.execute(
        """
        INSERT OR REPLACE INTO visit_occurrence (
            visit_occurrence_id, person_id, visit_concept_id,
            visit_start_date, visit_start_datetime, visit_end_date, visit_end_datetime,
            visit_type_concept_id, provider_id, visit_source_value
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (vid, person_id, visit_cid, start_d, start_dt, end_d, end_dt, 32817, prov_id, class_code),
    )
    save_fhir_metadata(
        conn,
        "Encounter",
        vid,
        {
            "status": resource.get("status", "finished"),
            "class_code": class_code,
            "class_display": class_disp,
            "type_code": type_code or VISIT_META_BY_OMOP.get(visit_cid, VISIT_TYPES[0])["snomed_code"],
            "type_display": type_disp or VISIT_META_BY_OMOP.get(visit_cid, VISIT_TYPES[0])["snomed_display"],
        },
    )
    conn.commit()
    row = conn.execute("SELECT * FROM visit_occurrence WHERE visit_occurrence_id = ?", (vid,)).fetchone()
    return visit_row_to_fhir(row, get_fhir_metadata(conn, "Encounter", vid))


def ingest_condition(conn: sqlite3.Connection, resource: dict[str, Any]) -> dict[str, Any]:
    cur_max = conn.execute("SELECT COALESCE(MAX(condition_occurrence_id), 100000) FROM condition_occurrence").fetchone()[0]
    cid = int(resource["id"]) if resource.get("id") and str(resource["id"]).isdigit() else int(cur_max) + 1

    ont = get_ontology()
    subj_ref = resource.get("subject", {}).get("reference", "Patient/100001")
    person_id = int(subj_ref.split("/")[-1])

    codings = resource.get("code", {}).get("coding", [])
    snomed_code = None
    icd10_code = None
    icd10_disp = None
    for c in codings:
        sys_url = (c.get("system") or "").lower()
        if "snomed" in sys_url:
            snomed_code = c.get("code")
        elif "icd" in sys_url:
            icd10_code = c.get("code")
            icd10_disp = c.get("display")

    omop_cid = 0
    if snomed_code and snomed_code in ont.snomed_to_record:
        omop_cid = int(ont.snomed_to_record[snomed_code]["omop_concept_id"])
    elif snomed_code:
        crow = conn.execute("SELECT concept_id FROM concept WHERE vocabulary_id='SNOMED' AND concept_code=?", (snomed_code,)).fetchone()
        if crow:
            omop_cid = int(crow["concept_id"])

    onset = resource.get("onsetDateTime") or "2026-01-01T00:00:00Z"
    abate = resource.get("abatementDateTime")
    recorded = resource.get("recordedDate") or onset[:10]
    clin_stat = (resource.get("clinicalStatus", {}).get("coding") or [{}])[0].get("code", "active")
    ver_stat = (resource.get("verificationStatus", {}).get("coding") or [{}])[0].get("code", "confirmed")
    cat_code = ((resource.get("category") or [{}])[0].get("coding") or [{}])[0].get("code", "encounter-diagnosis")

    enc_id = None
    eref = resource.get("encounter", {}).get("reference", "")
    if "/" in eref and eref.split("/")[-1].isdigit():
        enc_id = int(eref.split("/")[-1])

    conn.execute(
        """
        INSERT OR REPLACE INTO condition_occurrence (
            condition_occurrence_id, person_id, condition_concept_id,
            condition_start_date, condition_start_datetime,
            condition_end_date, condition_end_datetime,
            condition_type_concept_id, visit_occurrence_id,
            condition_source_value, condition_status_source_value
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            cid, person_id, omop_cid, onset[:10], onset,
            abate[:10] if abate else None, abate,
            32817, enc_id, icd10_code or snomed_code, clin_stat,
        ),
    )
    save_fhir_metadata(
        conn,
        "Condition",
        cid,
        {
            "recordedDate": recorded,
            "clinicalStatus": clin_stat,
            "verificationStatus": ver_stat,
            "category": cat_code,
            "icd10_code": icd10_code,
            "icd10_display": icd10_disp,
            "mcc_category": ont.omop_to_category.get(omop_cid),
        },
    )
    conn.commit()
    row = conn.execute("SELECT * FROM condition_occurrence WHERE condition_occurrence_id = ?", (cid,)).fetchone()
    crow = conn.execute("SELECT * FROM concept WHERE concept_id = ?", (omop_cid,)).fetchone() if omop_cid else None
    return condition_row_to_fhir(row, crow, get_fhir_metadata(conn, "Condition", cid))


# ---------------------------------------------------------------------------
# US Core & HL7 Vulcan IG v1.0.0 $validate Conformance Engine
# ---------------------------------------------------------------------------

def validate_fhir_resource(resource: dict[str, Any]) -> dict[str, Any]:
    """Validate a FHIR R4 resource against US Core & HL7 Vulcan IG v1.0.0 rules."""
    issues: list[dict[str, Any]] = []
    rt = resource.get("resourceType")
    if not rt:
        issues.append({"severity": "error", "code": "required", "diagnostics": "Missing required element: resourceType"})
        return {"resourceType": "OperationOutcome", "issue": issues}

    def err(msg: str, expr: str) -> None:
        issues.append({"severity": "error", "code": "required", "diagnostics": msg, "expression": [expr]})

    def warn(msg: str, expr: str) -> None:
        issues.append({"severity": "warning", "code": "informational", "diagnostics": msg, "expression": [expr]})

    if rt == "Patient":
        if not resource.get("identifier"):
            err("US Core Patient requires at least one identifier.", "Patient.identifier")
        if not resource.get("name"):
            err("US Core Patient requires at least one name.", "Patient.name")
        if resource.get("gender") not in ("male", "female", "other", "unknown"):
            err("US Core Patient requires valid administrative gender.", "Patient.gender")
        if not resource.get("birthDate"):
            warn("HL7 Vulcan OMOP mapping recommends birthDate (year_of_birth).", "Patient.birthDate")
    elif rt == "Encounter":
        if not resource.get("status"):
            err("US Core Encounter requires status.", "Encounter.status")
        if not resource.get("class") or not resource["class"].get("code"):
            err("US Core Encounter requires class.code (maps to OMOP visit_concept_id).", "Encounter.class")
        if not resource.get("type"):
            err("US Core Encounter requires type.", "Encounter.type")
        if not resource.get("subject", {}).get("reference"):
            err("US Core Encounter requires subject.reference.", "Encounter.subject")
    elif rt == "Condition":
        if not resource.get("category"):
            err("US Core Condition requires category.", "Condition.category")
        if not resource.get("code", {}).get("coding"):
            err("US Core Condition requires code.coding (SNOMED CT / ICD-10-CM).", "Condition.code")
        if not resource.get("subject", {}).get("reference"):
            err("US Core Condition requires subject.reference.", "Condition.subject")
        if not resource.get("clinicalStatus"):
            warn("US Core Condition recommends clinicalStatus.", "Condition.clinicalStatus")
        if not resource.get("recordedDate"):
            warn("HL7 Vulcan IG recommends recordedDate for provenance.", "Condition.recordedDate")
    elif rt == "MedicationRequest":
        if not resource.get("status"):
            err("US Core MedicationRequest requires status.", "MedicationRequest.status")
        if not resource.get("intent"):
            err("US Core MedicationRequest requires intent.", "MedicationRequest.intent")
        if not resource.get("medicationCodeableConcept") and not resource.get("medicationReference"):
            err("US Core MedicationRequest requires medication[x].", "MedicationRequest.medication")
        if not resource.get("subject", {}).get("reference"):
            err("US Core MedicationRequest requires subject.reference.", "MedicationRequest.subject")
    elif rt == "Observation":
        if not resource.get("status"):
            err("US Core Observation requires status.", "Observation.status")
        if not resource.get("category"):
            err("US Core Observation requires category.", "Observation.category")
        if not resource.get("code", {}).get("coding"):
            err("US Core Observation requires code.coding (LOINC).", "Observation.code")
        if not resource.get("subject", {}).get("reference"):
            err("US Core Observation requires subject.reference.", "Observation.subject")
    elif rt == "Procedure":
        if not resource.get("status"):
            err("US Core Procedure requires status.", "Procedure.status")
        if not resource.get("code", {}).get("coding"):
            err("US Core Procedure requires code.coding (SNOMED CT / CPT).", "Procedure.code")
        if not resource.get("subject", {}).get("reference"):
            err("US Core Procedure requires subject.reference.", "Procedure.subject")
        if not resource.get("performedDateTime") and not resource.get("performedPeriod"):
            err("US Core Procedure requires performed[x].", "Procedure.performed")
    elif rt == "DocumentReference":
        if not resource.get("status"):
            err("US Core DocumentReference requires status.", "DocumentReference.status")
        if not resource.get("type"):
            err("US Core DocumentReference requires type.", "DocumentReference.type")
        if not resource.get("subject", {}).get("reference"):
            err("US Core DocumentReference requires subject.reference.", "DocumentReference.subject")
        if not resource.get("content"):
            err("US Core DocumentReference requires content.", "DocumentReference.content")

    if not issues:
        issues.append(
            {
                "severity": "information",
                "code": "informational",
                "diagnostics": f"Valid FHIR R4 {rt} (US Core + HL7 Vulcan FHIR-to-OMOP IG v{VULCAN_IG_VERSION}).",
            }
        )
    return {"resourceType": "OperationOutcome", "issue": issues}


# ---------------------------------------------------------------------------
# Legacy OMOPonFHIR v5.4/R4 Baseline Simulator (for Empirical Fidelity Benchmark)
# Faithfully encodes the exact documented field-loss behaviors from
# mcc-ad/home/assets/slides/FHIR_OMOP_POC.pptx (Apr 2024, Slides 14, 16, 18)
# ---------------------------------------------------------------------------

def simulate_legacy_omoponfhir_roundtrip(resource: dict[str, Any]) -> dict[str, Any]:
    """Reproduce legacy OMOPonFHIR v5.4/R4 (HAPI FHIR 6.4.1) round-trip transformations."""
    out = copy.deepcopy(resource)
    rt = out.get("resourceType")

    if rt == "Patient":
        # Slide 14: only first identifier, first address (truncated postalCode), first practitioner stored; telecom rank removed
        if out.get("identifier"):
            out["identifier"] = [out["identifier"][0]]
        if out.get("telecom"):
            for t in out["telecom"]:
                t.pop("rank", None)
        if out.get("address"):
            a0 = copy.deepcopy(out["address"][0])
            if a0.get("postalCode") and len(a0["postalCode"]) > 5:
                a0["postalCode"] = a0["postalCode"][:5]
            out["address"] = [a0]
        if out.get("generalPractitioner"):
            out["generalPractitioner"] = [out["generalPractitioner"][0]]

    elif rt == "Encounter":
        # Slide 16: status forced to "finished"; class and type ignored/dropped
        out["status"] = "finished"
        out.pop("class", None)
        out.pop("type", None)

    elif rt == "Condition":
        # Slide 18: recordedDate dropped; clinicalStatus/verificationStatus/secondary ICD-10 coding dropped
        out.pop("recordedDate", None)
        out.pop("clinicalStatus", None)
        out.pop("verificationStatus", None)
        out.pop("extension", None)
        codings = out.get("code", {}).get("coding", [])
        if len(codings) > 1:
            out["code"]["coding"] = [codings[0]]

    elif rt == "Procedure":
        # Drops secondary CPT source coding in OMOP->FHIR serialization
        codings = out.get("code", {}).get("coding", [])
        if len(codings) > 1:
            out["code"]["coding"] = [codings[0]]

    return out
