"""MCC-AD Ontology & Standardized Terminology Registry.

Loads the 16 Multiple Chronic Conditions (MCC) ICD-to-OMOP-to-SNOMED mapping
extracted from `mcc_code_list_with_SNOMED_mapping.xlsx` alongside canonical
Alzheimer's disease / MCI concepts, RxNorm medications, LOINC measurements,
and SNOMED CT procedures.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MCC_ONTOLOGY_PATH = DATA_DIR / "mcc_ontology_16.json"

# Canonical ADRD / Cognitive Outcome Concepts (OMOP CDM v5.4 + SNOMED CT + ICD-10CM)
ADRD_CONCEPTS: dict[str, dict[str, Any]] = {
    "alzheimers_disease": {
        "omop_concept_id": 378419,
        "snomed_code": "26929004",
        "snomed_term": "Alzheimer's disease",
        "icd10_code": "G30.9",
        "category": "Alzheimer's Disease",
    },
    "mci": {
        "omop_concept_id": 439795,
        "snomed_code": "386806002",
        "snomed_term": "Mild cognitive impairment",
        "icd10_code": "G31.84",
        "category": "Mild Cognitive Impairment",
    },
    "vascular_dementia": {
        "omop_concept_id": 379778,
        "snomed_code": "429998004",
        "snomed_term": "Vascular dementia",
        "icd10_code": "F01.50",
        "category": "Related Dementia",
    },
    "sleep_apnea": {
        "omop_concept_id": 313459,
        "snomed_code": "78275009",
        "snomed_term": "Obstructive sleep apnea syndrome",
        "icd10_code": "G47.33",
        "category": "Sleep Disorder",
    },
}

# Curated RxNorm Medications aligned with MCCs & ADRD
RXNORM_DRUGS: list[dict[str, Any]] = [
    {"omop_concept_id": 715997, "rxnorm_code": "135447", "name": "Donepezil 10 MG Oral Tablet", "mcc_link": "alzheimers_disease", "drug_class": "Cholinesterase Inhibitor"},
    {"omop_concept_id": 701322, "rxnorm_code": "6719", "name": "Memantine 10 MG Oral Tablet", "mcc_link": "alzheimers_disease", "drug_class": "NMDA Antagonist"},
    {"omop_concept_id": 1308216, "rxnorm_code": "29046", "name": "Lisinopril 20 MG Oral Tablet", "mcc_link": "hypertension", "drug_class": "ACE Inhibitor"},
    {"omop_concept_id": 1332418, "rxnorm_code": "17767", "name": "Amlodipine 5 MG Oral Tablet", "mcc_link": "hypertension", "drug_class": "Calcium Channel Blocker"},
    {"omop_concept_id": 1503297, "rxnorm_code": "6809", "name": "Metformin 500 MG Oral Tablet", "mcc_link": "diabetes_mellitus", "drug_class": "Biguanide"},
    {"omop_concept_id": 45774751, "rxnorm_code": "1545653", "name": "Empagliflozin 10 MG Oral Tablet", "mcc_link": "diabetes_mellitus", "drug_class": "SGLT2 Inhibitor"},
    {"omop_concept_id": 1545958, "rxnorm_code": "83367", "name": "Atorvastatin 40 MG Oral Tablet", "mcc_link": "hyperlipidemia", "drug_class": "Statin"},
    {"omop_concept_id": 1112807, "rxnorm_code": "1191", "name": "Aspirin 81 MG Oral Tablet", "mcc_link": "coronary_artery_disease", "drug_class": "Antiplatelet"},
    {"omop_concept_id": 1346823, "rxnorm_code": "20352", "name": "Carvedilol 12.5 MG Oral Tablet", "mcc_link": "heart_failure", "drug_class": "Beta Blocker"},
    {"omop_concept_id": 956874, "rxnorm_code": "4603", "name": "Furosemide 40 MG Oral Tablet", "mcc_link": "heart_failure", "drug_class": "Loop Diuretic"},
    {"omop_concept_id": 43013024, "rxnorm_code": "1364430", "name": "Apixaban 5 MG Oral Tablet", "mcc_link": "atrial_fibrillation", "drug_class": "Direct Oral Anticoagulant"},
    {"omop_concept_id": 739138, "rxnorm_code": "36437", "name": "Sertraline 50 MG Oral Tablet", "mcc_link": "depression", "drug_class": "SSRI"},
    {"omop_concept_id": 1133773, "rxnorm_code": "274766", "name": "Tiotropium 18 MCG Inhalation Capsule", "mcc_link": "copd", "drug_class": "LAMA Bronchodilator"},
    {"omop_concept_id": 1557272, "rxnorm_code": "46041", "name": "Alendronate 70 MG Oral Tablet", "mcc_link": "osteoporosis", "drug_class": "Bisphosphonate"},
    {"omop_concept_id": 1501700, "rxnorm_code": "10582", "name": "Levothyroxine 50 MCG Oral Tablet", "mcc_link": "thyroid_disorders", "drug_class": "Thyroid Hormone"},
    {"omop_concept_id": 715458, "rxnorm_code": "20481", "name": "Carbidopa-Levodopa 25-100 MG Oral Tablet", "mcc_link": "parkinson_s_disease", "drug_class": "Dopaminergic"},
    {"omop_concept_id": 1118084, "rxnorm_code": "140587", "name": "Celecoxib 200 MG Oral Capsule", "mcc_link": "arthritis", "drug_class": "NSAID"},
    {"omop_concept_id": 1310149, "rxnorm_code": "11289", "name": "Clopidogrel 75 MG Oral Tablet", "mcc_link": "stroke", "drug_class": "Antiplatelet"},
    {"omop_concept_id": 19074667, "rxnorm_code": "4301", "name": "Ferrous Sulfate 325 MG Oral Tablet", "mcc_link": "anemia", "drug_class": "Iron Supplement"},
    {"omop_concept_id": 1304643, "rxnorm_code": "42316", "name": "Epoetin Alfa Injectable Solution", "mcc_link": "chronic_kidney_disease", "drug_class": "Erythropoiesis-Stimulating Agent"},
]

# Curated LOINC Measurements (Cognitive Assessments + Clinical Labs + Vitals)
LOINC_MEASUREMENTS: list[dict[str, Any]] = [
    {"omop_concept_id": 3022217, "loinc_code": "72107-6", "name": "Mini-Mental State Examination [MMSE] Total Score", "unit": "{score}", "category": "survey", "low": 24.0, "high": 30.0},
    {"omop_concept_id": 44788181, "loinc_code": "72172-0", "name": "Montreal Cognitive Assessment [MoCA] Total Score", "unit": "{score}", "category": "survey", "low": 26.0, "high": 30.0},
    {"omop_concept_id": 3036453, "loinc_code": "72173-8", "name": "Clinical Dementia Rating Sum of Boxes [CDR-SB]", "unit": "{score}", "category": "survey", "low": 0.0, "high": 0.5},
    {"omop_concept_id": 3004249, "loinc_code": "8480-6", "name": "Systolic blood pressure", "unit": "mm[Hg]", "category": "vital-signs", "low": 90.0, "high": 130.0},
    {"omop_concept_id": 3012888, "loinc_code": "8462-4", "name": "Diastolic blood pressure", "unit": "mm[Hg]", "category": "vital-signs", "low": 60.0, "high": 85.0},
    {"omop_concept_id": 3038553, "loinc_code": "39156-5", "name": "Body mass index (BMI)", "unit": "kg/m2", "category": "vital-signs", "low": 18.5, "high": 24.9},
    {"omop_concept_id": 3004410, "loinc_code": "4548-4", "name": "Hemoglobin A1c/Hemoglobin.total in Blood", "unit": "%", "category": "laboratory", "low": 4.0, "high": 5.6},
    {"omop_concept_id": 3049187, "loinc_code": "62238-1", "name": "Glomerular filtration rate/1.73 sq M [eGFR]", "unit": "mL/min/{1.73_m2}", "category": "laboratory", "low": 60.0, "high": 120.0},
    {"omop_concept_id": 3028288, "loinc_code": "2089-1", "name": "Cholesterol in LDL [Mass/volume] in Serum or Plasma", "unit": "mg/dL", "category": "laboratory", "low": 40.0, "high": 100.0},
    {"omop_concept_id": 3000963, "loinc_code": "718-7", "name": "Hemoglobin [Mass/volume] in Blood", "unit": "g/dL", "category": "laboratory", "low": 12.0, "high": 16.5},
    {"omop_concept_id": 3009201, "loinc_code": "3016-3", "name": "Thyrotropin [TSH] in Serum or Plasma", "unit": "m[IU]/L", "category": "laboratory", "low": 0.4, "high": 4.5},
]

# Curated SNOMED CT / CPT Procedures (includes neuro & cardiac procedures for SNOMED exclusion benchmarking)
SNOMED_PROCEDURES: list[dict[str, Any]] = [
    {"omop_concept_id": 4013636, "snomed_code": "816077007", "cpt_code": "70551", "name": "Magnetic resonance imaging of brain without contrast"},
    {"omop_concept_id": 4058774, "snomed_code": "433112001", "cpt_code": "78814", "name": "Positron emission tomography of brain with amyloid radiotracer"},
    {"omop_concept_id": 4031094, "snomed_code": "165197003", "cpt_code": "96132", "name": "Neuropsychological testing and cognitive assessment"},
    {"omop_concept_id": 4013513, "snomed_code": "40701008", "cpt_code": "93306", "name": "Echocardiography transthoracic"},
    {"omop_concept_id": 4027553, "snomed_code": "41976001", "cpt_code": "93458", "name": "Cardiac catheterization"},
    {"omop_concept_id": 4249893, "snomed_code": "73761001", "cpt_code": "45378", "name": "Colonoscopy"},
    {"omop_concept_id": 4032243, "snomed_code": "108290001", "cpt_code": "77385", "name": "Radiation oncology treatment"},
    {"omop_concept_id": 4149419, "snomed_code": "302497006", "cpt_code": "90935", "name": "Hemodialysis"},
]

# OMOP Visit Concept Mapping (HL7 Vulcan IG v1.0.0 compliant)
VISIT_TYPES: list[dict[str, Any]] = [
    {"omop_concept_id": 9202, "fhir_class_code": "AMB", "fhir_class_display": "ambulatory", "snomed_code": "185349003", "snomed_display": "Encounter for check up (procedure)"},
    {"omop_concept_id": 9201, "fhir_class_code": "IMP", "fhir_class_display": "inpatient encounter", "snomed_code": "32485007", "snomed_display": "Hospital admission (procedure)"},
    {"omop_concept_id": 9203, "fhir_class_code": "EMER", "fhir_class_display": "emergency", "snomed_code": "50849002", "snomed_display": "Emergency room admission (procedure)"},
    {"omop_concept_id": 5083, "fhir_class_code": "VR", "fhir_class_display": "virtual", "snomed_code": "448337001", "snomed_display": "Telemedicine consultation with patient"},
]

# OMOP Gender / Race / Ethnicity standard concepts
GENDER_CONCEPTS = {
    8507: ("male", "Male"),
    8532: ("female", "Female"),
}
RACE_CONCEPTS = {
    8527: ("2106-3", "White"),
    8516: ("2054-5", "Black or African American"),
    8515: ("2028-9", "Asian"),
    8552: ("UNK", "Unknown"),
}
ETHNICITY_CONCEPTS = {
    38003563: ("2135-2", "Hispanic or Latino"),
    38003564: ("2186-5", "Not Hispanic or Latino"),
}


class MCCOntologyRegistry:
    """In-memory index of the 16 curated MCC categories and related terminologies."""

    def __init__(self, ontology_path: Path = MCC_ONTOLOGY_PATH) -> None:
        with open(ontology_path, "r", encoding="utf-8") as f:
            self.raw: dict[str, Any] = json.load(f)

        self.categories: list[dict[str, Any]] = self.raw["categories"]
        self.by_slug: dict[str, dict[str, Any]] = {}
        self.by_name_lower: dict[str, dict[str, Any]] = {}
        self.snomed_to_category: dict[str, str] = {}
        self.omop_to_category: dict[int, str] = {}
        self.snomed_to_record: dict[str, dict[str, Any]] = {}
        self.omop_to_record: dict[int, dict[str, Any]] = {}

        for cat in self.categories:
            slug = cat["slug"]
            self.by_slug[slug] = cat
            self.by_name_lower[cat["name"].lower()] = cat
            for rec in cat["codes"]:
                snomed = rec.get("snomed_code")
                omop_id = rec.get("omop_concept_id")
                if snomed:
                    self.snomed_to_category.setdefault(snomed, slug)
                    self.snomed_to_record.setdefault(snomed, {**rec, "mcc_slug": slug, "mcc_name": cat["name"]})
                if omop_id is not None:
                    self.omop_to_category.setdefault(omop_id, slug)
                    self.omop_to_record.setdefault(omop_id, {**rec, "mcc_slug": slug, "mcc_name": cat["name"]})

        # Add ADRD concepts into lookup tables
        for slug, rec in ADRD_CONCEPTS.items():
            self.snomed_to_category[rec["snomed_code"]] = slug
            self.omop_to_category[rec["omop_concept_id"]] = slug
            self.snomed_to_record[rec["snomed_code"]] = {
                "source_code": rec["icd10_code"],
                "source_vocab": "ICD10CM",
                "source_name": rec["snomed_term"],
                "omop_concept_id": rec["omop_concept_id"],
                "snomed_code": rec["snomed_code"],
                "snomed_term": rec["snomed_term"],
                "mcc_slug": slug,
                "mcc_name": rec["category"],
            }
            self.omop_to_record[rec["omop_concept_id"]] = self.snomed_to_record[rec["snomed_code"]]

    def summary(self) -> dict[str, Any]:
        return {
            "domain": self.raw.get("domain", "Multiple Chronic Conditions & Alzheimer's Disease (MCC-AD)"),
            "source_file": self.raw["source_file"],
            "total_categories": self.raw["total_categories"],
            "total_mappings": self.raw["total_mappings"],
            "total_unique_snomed": self.raw["total_unique_snomed"],
            "total_unique_omop_concepts": self.raw["total_unique_omop_concepts"],
            "categories": [
                {
                    "id": c["id"],
                    "slug": c["slug"],
                    "name": c["name"],
                    "mapping_count": c["mapping_count"],
                    "unique_snomed_count": c["unique_snomed_count"],
                    "unique_omop_count": c["unique_omop_count"],
                    "representative_code": c["codes"][0] if c["codes"] else None,
                }
                for c in self.categories
            ],
        }

    def resolve_category(self, query: str) -> dict[str, Any] | None:
        q = query.strip().lower().replace("-", "_").replace(" ", "_")
        if q in self.by_slug:
            return self.by_slug[q]
        aliases = {
            "htn": "hypertension",
            "high_blood_pressure": "hypertension",
            "t2d": "diabetes_mellitus",
            "t2dm": "diabetes_mellitus",
            "diabetes": "diabetes_mellitus",
            "type2_diabetes": "diabetes_mellitus",
            "cad": "coronary_artery_disease",
            "chf": "heart_failure",
            "hf": "heart_failure",
            "ckd": "chronic_kidney_disease",
            "afib": "atrial_fibrillation",
            "af": "atrial_fibrillation",
            "parkinsons": "parkinson_s_disease",
            "parkinson": "parkinson_s_disease",
            "thyroid": "thyroid_disorders",
            "hypothyroidism": "thyroid_disorders",
            "oa": "arthritis",
            "ra": "arthritis",
            "mdd": "depression",
        }
        if q in aliases and aliases[q] in self.by_slug:
            return self.by_slug[aliases[q]]
        for slug, cat in self.by_slug.items():
            if q in slug or q.replace("_", " ") in cat["name"].lower():
                return cat
        return None

    def get_snomed_codes_for_category(self, query: str) -> list[str]:
        q = query.strip().lower().replace("-", "_").replace(" ", "_")
        if q in ADRD_CONCEPTS:
            return [ADRD_CONCEPTS[q]["snomed_code"]]
        if q in ("ad", "alzheimers", "alzheimer"):
            return [ADRD_CONCEPTS["alzheimers_disease"]["snomed_code"]]
        cat = self.resolve_category(query)
        if not cat:
            return []
        return sorted({r["snomed_code"] for r in cat["codes"] if r.get("snomed_code")})

    def get_omop_ids_for_category(self, query: str) -> list[int]:
        q = query.strip().lower().replace("-", "_").replace(" ", "_")
        if q in ADRD_CONCEPTS:
            return [ADRD_CONCEPTS[q]["omop_concept_id"]]
        if q in ("ad", "alzheimers", "alzheimer"):
            return [ADRD_CONCEPTS["alzheimers_disease"]["omop_concept_id"]]
        cat = self.resolve_category(query)
        if not cat:
            return []
        return sorted({r["omop_concept_id"] for r in cat["codes"] if r.get("omop_concept_id") is not None})

    def search_concepts(self, text: str, limit: int = 25) -> list[dict[str, Any]]:
        q = text.strip().lower()
        hits: list[dict[str, Any]] = []
        seen: set[str] = set()
        for snomed, rec in self.snomed_to_record.items():
            haystack = f"{rec.get('snomed_term','')} {rec.get('source_name','')} {rec.get('source_code','')} {snomed} {rec.get('mcc_name','')}".lower()
            if q in haystack and snomed not in seen:
                seen.add(snomed)
                hits.append(rec)
                if len(hits) >= limit:
                    break
        return hits


@lru_cache(maxsize=1)
def get_ontology() -> MCCOntologyRegistry:
    return MCCOntologyRegistry()
