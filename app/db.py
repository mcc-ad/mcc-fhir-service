"""OMOP CDM v5.4 Database Layer (Zero Core-Schema Mutation).

Supports zero-config SQLite locally for immediate reproducible testing and
PostgreSQL (compatible with `omop-lite` / `UTH-OMOP-5.4-PostgreSQL`) in Docker.
Stores FHIR-specific multi-valued attributes (multiple addresses, full postal
codes, telecom rank/use, Encounter status/class/type, Condition recordedDate)
in an optional non-invasive sidecar table `fhir_resource_metadata` so core OMOP
CDM v5.4 tables remain 100% OHDSI-compliant with zero DDL alterations (unlike
legacy OMOPonFHIR's `f_person` and `f_observation_view` extensions).
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_SQLITE_PATH = DATA_DIR / "mcc_ad_synthetic_omop.db"

OMOP_V54_SQLITE_DDL = """
PRAGMA foreign_keys = OFF;

CREATE TABLE IF NOT EXISTS concept (
    concept_id INTEGER PRIMARY KEY,
    concept_name TEXT NOT NULL,
    domain_id TEXT NOT NULL,
    vocabulary_id TEXT NOT NULL,
    concept_class_id TEXT NOT NULL,
    standard_concept TEXT,
    concept_code TEXT NOT NULL,
    valid_start_date TEXT DEFAULT '1970-01-01',
    valid_end_date TEXT DEFAULT '2099-12-31',
    invalid_reason TEXT
);

CREATE TABLE IF NOT EXISTS location (
    location_id INTEGER PRIMARY KEY,
    address_1 TEXT,
    address_2 TEXT,
    city TEXT,
    state TEXT,
    zip TEXT,
    county TEXT,
    location_source_value TEXT,
    country_concept_id INTEGER,
    country_source_value TEXT
);

CREATE TABLE IF NOT EXISTS care_site (
    care_site_id INTEGER PRIMARY KEY,
    care_site_name TEXT,
    place_of_service_concept_id INTEGER,
    location_id INTEGER,
    care_site_source_value TEXT,
    place_of_service_source_value TEXT
);

CREATE TABLE IF NOT EXISTS provider (
    provider_id INTEGER PRIMARY KEY,
    provider_name TEXT,
    npi TEXT,
    dea TEXT,
    specialty_concept_id INTEGER,
    care_site_id INTEGER,
    year_of_birth INTEGER,
    gender_concept_id INTEGER,
    provider_source_value TEXT,
    specialty_source_value TEXT
);

CREATE TABLE IF NOT EXISTS person (
    person_id INTEGER PRIMARY KEY,
    gender_concept_id INTEGER NOT NULL,
    year_of_birth INTEGER NOT NULL,
    month_of_birth INTEGER,
    day_of_birth INTEGER,
    birth_datetime TEXT,
    race_concept_id INTEGER NOT NULL,
    ethnicity_concept_id INTEGER NOT NULL,
    location_id INTEGER,
    provider_id INTEGER,
    care_site_id INTEGER,
    person_source_value TEXT,
    gender_source_value TEXT,
    race_source_value TEXT,
    ethnicity_source_value TEXT
);

CREATE TABLE IF NOT EXISTS death (
    person_id INTEGER PRIMARY KEY,
    death_date TEXT NOT NULL,
    death_datetime TEXT,
    death_type_concept_id INTEGER,
    cause_concept_id INTEGER,
    cause_source_value TEXT
);

CREATE TABLE IF NOT EXISTS visit_occurrence (
    visit_occurrence_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    visit_concept_id INTEGER NOT NULL,
    visit_start_date TEXT NOT NULL,
    visit_start_datetime TEXT,
    visit_end_date TEXT NOT NULL,
    visit_end_datetime TEXT,
    visit_type_concept_id INTEGER NOT NULL,
    provider_id INTEGER,
    care_site_id INTEGER,
    visit_source_value TEXT,
    visit_source_concept_id INTEGER,
    admitted_from_concept_id INTEGER,
    discharged_to_concept_id INTEGER
);

CREATE TABLE IF NOT EXISTS condition_occurrence (
    condition_occurrence_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    condition_concept_id INTEGER NOT NULL,
    condition_start_date TEXT NOT NULL,
    condition_start_datetime TEXT,
    condition_end_date TEXT,
    condition_end_datetime TEXT,
    condition_type_concept_id INTEGER NOT NULL,
    condition_status_concept_id INTEGER,
    stop_reason TEXT,
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    condition_source_value TEXT,
    condition_source_concept_id INTEGER,
    condition_status_source_value TEXT
);

CREATE TABLE IF NOT EXISTS drug_exposure (
    drug_exposure_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    drug_concept_id INTEGER NOT NULL,
    drug_exposure_start_date TEXT NOT NULL,
    drug_exposure_start_datetime TEXT,
    drug_exposure_end_date TEXT NOT NULL,
    drug_exposure_end_datetime TEXT,
    drug_type_concept_id INTEGER NOT NULL,
    quantity REAL,
    days_supply INTEGER,
    sig TEXT,
    route_concept_id INTEGER,
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    drug_source_value TEXT,
    drug_source_concept_id INTEGER,
    route_source_value TEXT
);

CREATE TABLE IF NOT EXISTS measurement (
    measurement_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    measurement_concept_id INTEGER NOT NULL,
    measurement_date TEXT NOT NULL,
    measurement_datetime TEXT,
    measurement_type_concept_id INTEGER NOT NULL,
    operator_concept_id INTEGER,
    value_as_number REAL,
    value_as_concept_id INTEGER,
    unit_concept_id INTEGER,
    range_low REAL,
    range_high REAL,
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    measurement_source_value TEXT,
    measurement_source_concept_id INTEGER,
    unit_source_value TEXT,
    value_source_value TEXT
);

CREATE TABLE IF NOT EXISTS procedure_occurrence (
    procedure_occurrence_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    procedure_concept_id INTEGER NOT NULL,
    procedure_date TEXT NOT NULL,
    procedure_datetime TEXT,
    procedure_end_date TEXT,
    procedure_type_concept_id INTEGER NOT NULL,
    modifier_concept_id INTEGER,
    quantity INTEGER,
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    procedure_source_value TEXT,
    procedure_source_concept_id INTEGER
);

CREATE TABLE IF NOT EXISTS note (
    note_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    note_date TEXT NOT NULL,
    note_datetime TEXT,
    note_type_concept_id INTEGER NOT NULL,
    note_class_concept_id INTEGER NOT NULL,
    note_title TEXT,
    note_text TEXT NOT NULL,
    encoding_concept_id INTEGER DEFAULT 32678,
    language_concept_id INTEGER DEFAULT 4180186,
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    note_source_value TEXT
);

-- Non-invasive lossless FHIR R4 provenance sidecar (keeps OMOP CDM v5.4 core tables untouched)
CREATE TABLE IF NOT EXISTS fhir_resource_metadata (
    resource_type TEXT NOT NULL,
    resource_id INTEGER NOT NULL,
    metadata_json TEXT NOT NULL,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (resource_type, resource_id)
);

CREATE INDEX IF NOT EXISTS idx_cond_person ON condition_occurrence(person_id);
CREATE INDEX IF NOT EXISTS idx_cond_concept ON condition_occurrence(condition_concept_id);
CREATE INDEX IF NOT EXISTS idx_visit_person ON visit_occurrence(person_id);
CREATE INDEX IF NOT EXISTS idx_drug_person ON drug_exposure(person_id);
CREATE INDEX IF NOT EXISTS idx_meas_person ON measurement(person_id);
CREATE INDEX IF NOT EXISTS idx_meas_concept ON measurement(measurement_concept_id);
CREATE INDEX IF NOT EXISTS idx_proc_person ON procedure_occurrence(person_id);
CREATE INDEX IF NOT EXISTS idx_proc_concept ON procedure_occurrence(procedure_concept_id);
CREATE INDEX IF NOT EXISTS idx_note_person ON note(person_id);
CREATE INDEX IF NOT EXISTS idx_concept_code ON concept(vocabulary_id, concept_code);
"""


def get_db_path() -> Path:
    env_path = os.environ.get("MCC_FHIR_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_SQLITE_PATH


def init_db(db_path: Path | None = None) -> None:
    path = db_path or get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(OMOP_V54_SQLITE_DDL)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    path = db_path or get_db_path()
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def save_fhir_metadata(
    conn: sqlite3.Connection, resource_type: str, resource_id: int, metadata: dict[str, Any]
) -> None:
    conn.execute(
        """
        INSERT INTO fhir_resource_metadata (resource_type, resource_id, metadata_json, updated_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(resource_type, resource_id) DO UPDATE SET
            metadata_json = excluded.metadata_json,
            updated_at = CURRENT_TIMESTAMP
        """,
        (resource_type, resource_id, json.dumps(metadata)),
    )


def get_fhir_metadata(
    conn: sqlite3.Connection, resource_type: str, resource_id: int
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT metadata_json FROM fhir_resource_metadata WHERE resource_type = ? AND resource_id = ?",
        (resource_type, resource_id),
    ).fetchone()
    return json.loads(row["metadata_json"]) if row else {}


def get_fhir_metadata_bulk(
    conn: sqlite3.Connection, resource_type: str, resource_ids: list[int]
) -> dict[int, dict[str, Any]]:
    if not resource_ids:
        return {}
    placeholders = ",".join("?" for _ in resource_ids)
    rows = conn.execute(
        f"SELECT resource_id, metadata_json FROM fhir_resource_metadata "
        f"WHERE resource_type = ? AND resource_id IN ({placeholders})",
        [resource_type, *resource_ids],
    ).fetchall()
    return {int(r["resource_id"]): json.loads(r["metadata_json"]) for r in rows}


def get_table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = [
        "concept",
        "location",
        "care_site",
        "provider",
        "person",
        "death",
        "visit_occurrence",
        "condition_occurrence",
        "drug_exposure",
        "measurement",
        "procedure_occurrence",
        "note",
        "fhir_resource_metadata",
    ]
    out: dict[str, int] = {}
    for t in tables:
        out[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
    return out
