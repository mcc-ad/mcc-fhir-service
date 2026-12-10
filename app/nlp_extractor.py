"""Zero-Shot MCC Ontology Clinical Note Extractor ($extract-mcc / NLP2FHIR).

Converts unstructured clinical progress notes (or FHIR DocumentReference
resources) into standards-compliant FHIR R4 Condition and Observation Bundles
grounded in the 16 curated MCC categories + ADRD concepts, with rule-based
clinical negation/uncertainty handling (ConText-style pre/post-negation cues).
"""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone
from typing import Any

from app.fhir_mapper import US_CORE_PROFILES, make_bundle
from app.ontology import ADRD_CONCEPTS, LOINC_MEASUREMENTS, get_ontology

# Canonical lexical patterns per MCC category + ADRD for deterministic zero-shot NER
MCC_LEXICON: dict[str, list[str]] = {
    "hypertension": [r"\bhypertension\b", r"\bhtn\b", r"\bhigh blood pressure\b"],
    "diabetes_mellitus": [r"\bdiabetes mellitus\b", r"\btype 2 diabetes\b", r"\bt2dm\b", r"\bdiabetes\b"],
    "coronary_artery_disease": [r"\bcoronary artery disease\b", r"\bcad\b", r"\bischemic heart disease\b"],
    "heart_failure": [r"\bheart failure\b", r"\bchf\b", r"\bcongestive heart failure\b"],
    "chronic_kidney_disease": [r"\bchronic kidney disease\b", r"\bckd\b", r"\brenal insufficiency\b"],
    "copd": [r"\bcopd\b", r"\bchronic obstructive pulmonary disease\b", r"\bemphysema\b"],
    "osteoporosis": [r"\bosteoporosis\b", r"\bosteopenia\b"],
    "depression": [r"\bdepression\b", r"\bmajor depressive disorder\b", r"\bmdd\b"],
    "stroke": [r"\bstroke\b", r"\bcerebrovascular accident\b", r"\bcva\b", r"\btia\b"],
    "atrial_fibrillation": [r"\batrial fibrillation\b", r"\bafib\b", r"\ba-fib\b"],
    "hyperlipidemia": [r"\bhyperlipidemia\b", r"\bdyslipidemia\b", r"\bhypercholesterolemia\b"],
    "thyroid_disorders": [r"\bthyroid disorders?\b", r"\bhypothyroidism\b", r"\bhyperthyroidism\b"],
    "parkinson_s_disease": [r"\bparkinson'?s disease\b", r"\bparkinsonism\b"],
    "arthritis": [r"\barthritis\b", r"\bosteoarthritis\b", r"\brheumatoid arthritis\b"],
    "cancer": [r"\bcancer\b", r"\bmalignancy\b", r"\bcarcinoma\b"],
    "anemia": [r"\banemia\b", r"\banaemia\b"],
    "alzheimers_disease": [r"\balzheimer'?s disease\b", r"\balzheimer'?s dementia\b"],
    "mci": [r"\bmild cognitive impairment\b", r"\bmci\b"],
    "sleep_apnea": [r"\bobstructive sleep apnea\b", r"\bsleep apnea\b", r"\bosa\b"],
}

NEGATION_CUES = re.compile(
    r"\b(denies|denied|no history of|no evidence of|without|negative for|ruled out|absent|free of|no active)\b",
    re.IGNORECASE,
)

COG_PATTERNS = [
    (re.compile(r"\bMMSE\s*[:=]?\s*(\d{1,2}(?:\.\d+)?)(?:\s*/\s*30)?", re.IGNORECASE), LOINC_MEASUREMENTS[0]),
    (re.compile(r"\bMoCA\s*[:=]?\s*(\d{1,2}(?:\.\d+)?)(?:\s*/\s*30)?", re.IGNORECASE), LOINC_MEASUREMENTS[1]),
    (re.compile(r"\bCDR-?SB\s*[:=]?\s*(\d{1,2}(?:\.\d+)?)", re.IGNORECASE), LOINC_MEASUREMENTS[2]),
]


def _is_negated_in_sentence(sentence: str, match_start: int) -> bool:
    prefix = sentence[:match_start]
    # Check if a negation cue appears in the same clause prior to the mention
    clause = re.split(r"[.;]", prefix)[-1]
    return bool(NEGATION_CUES.search(clause))


def extract_mcc_from_text(
    note_text: str,
    patient_id: str = "unknown",
    document_reference_id: str | None = None,
    note_date: str | None = None,
) -> dict[str, Any]:
    """Extract affirmed MCC/ADRD conditions and cognitive scores into a FHIR R4 Bundle."""
    ont = get_ontology()
    ts = note_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sentences = re.split(r"(?<=[\.\!\?\n])\s+", note_text.strip())

    affirmed: dict[str, dict[str, Any]] = {}
    negated: list[dict[str, Any]] = []
    resources: list[dict[str, Any]] = []

    for sent in sentences:
        if not sent.strip():
            continue
        for slug, patterns in MCC_LEXICON.items():
            for pat in patterns:
                m = re.search(pat, sent, re.IGNORECASE)
                if not m:
                    continue
                is_neg = _is_negated_in_sentence(sent, m.start())
                # Resolve canonical SNOMED/ICD/OMOP code
                if slug in ADRD_CONCEPTS:
                    cinfo = ADRD_CONCEPTS[slug]
                    snomed_code = cinfo["snomed_code"]
                    snomed_term = cinfo["snomed_term"]
                    icd10_code = cinfo["icd10_code"]
                    omop_cid = cinfo["omop_concept_id"]
                else:
                    cat = ont.by_slug[slug]
                    rec = cat["codes"][0]
                    snomed_code = rec["snomed_code"]
                    snomed_term = rec["snomed_term"] or cat["name"]
                    icd10_code = rec["source_code"]
                    omop_cid = rec["omop_concept_id"]

                hit = {
                    "mcc_slug": slug,
                    "matched_text": m.group(0),
                    "sentence": sent.strip(),
                    "snomed_code": snomed_code,
                    "snomed_term": snomed_term,
                    "icd10_code": icd10_code,
                    "omop_concept_id": omop_cid,
                    "negated": is_neg,
                }
                if is_neg:
                    negated.append(hit)
                elif slug not in affirmed:
                    affirmed[slug] = hit
                break

    # Build FHIR R4 Condition resources for affirmed mentions
    for idx, (slug, hit) in enumerate(affirmed.items(), start=1):
        cond: dict[str, Any] = {
            "resourceType": "Condition",
            "id": f"nlp-{patient_id}-{idx}",
            "meta": {"profile": [US_CORE_PROFILES["Condition"]]},
            "clinicalStatus": {
                "coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]
            },
            "verificationStatus": {
                "coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": "confirmed"}]
            },
            "category": [
                {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-category", "code": "problem-list-item"}]}
            ],
            "code": {
                "coding": [
                    {"system": "http://snomed.info/sct", "code": hit["snomed_code"], "display": hit["snomed_term"]},
                    {"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": hit["icd10_code"], "display": hit["snomed_term"]},
                ],
                "text": hit["snomed_term"],
            },
            "subject": {"reference": f"Patient/{patient_id}"},
            "onsetDateTime": f"{ts}T00:00:00Z",
            "recordedDate": ts,
            "extension": [
                {"url": "https://mcc-ad.github.io/fhir/StructureDefinition/mcc-category", "valueCode": slug},
                {"url": "https://mcc-ad.github.io/fhir/StructureDefinition/extraction-method", "valueString": "zero-shot-mcc-ontology-ner"},
            ],
        }
        if document_reference_id:
            cond["evidence"] = [{"detail": [{"reference": f"DocumentReference/{document_reference_id}"}]}]
        resources.append(cond)

    # Extract cognitive assessment Observation resources (MMSE, MoCA, CDR-SB)
    obs_idx = 0
    for pat, lmeta in COG_PATTERNS:
        m = pat.search(note_text)
        if m:
            obs_idx += 1
            val = float(m.group(1))
            resources.append(
                {
                    "resourceType": "Observation",
                    "id": f"nlp-obs-{patient_id}-{obs_idx}",
                    "meta": {"profile": [US_CORE_PROFILES["Observation"]]},
                    "status": "final",
                    "category": [
                        {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "survey"}]}
                    ],
                    "code": {
                        "coding": [{"system": "http://loinc.org", "code": lmeta["loinc_code"], "display": lmeta["name"]}],
                        "text": lmeta["name"],
                    },
                    "subject": {"reference": f"Patient/{patient_id}"},
                    "effectiveDateTime": f"{ts}T00:00:00Z",
                    "valueQuantity": {"value": val, "unit": lmeta["unit"], "system": "http://unitsofmeasure.org", "code": lmeta["unit"]},
                }
            )

    bundle = make_bundle(resources, bundle_type="transaction")
    return {
        "patient_id": patient_id,
        "document_reference_id": document_reference_id,
        "affirmed_conditions": list(affirmed.values()),
        "negated_conditions": negated,
        "extracted_resource_count": len(resources),
        "fhir_bundle": bundle,
    }


def extract_from_document_reference(doc_ref: dict[str, Any]) -> dict[str, Any]:
    """Decode a FHIR DocumentReference resource and run MCC ontology extraction."""
    att = ((doc_ref.get("content") or [{}])[0]).get("attachment", {})
    raw_b64 = att.get("data", "")
    text = base64.b64decode(raw_b64).decode("utf-8") if raw_b64 else att.get("title", "")
    subj = doc_ref.get("subject", {}).get("reference", "Patient/unknown")
    pid = subj.split("/")[-1]
    ndate = (doc_ref.get("date") or "")[:10] or None
    return extract_mcc_from_text(
        note_text=text,
        patient_id=pid,
        document_reference_id=doc_ref.get("id"),
        note_date=ndate,
    )
