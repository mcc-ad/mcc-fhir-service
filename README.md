# MCC-FHIR: Dual-Protocol HL7 FHIR R4 + MCP Interoperability Service over OMOP CDM v5.4

A zero-schema-mutation HL7 FHIR R4 REST and Model Context Protocol (MCP) server built over an unmodified **OHDSI OMOP CDM v5.4** warehouse for Multiple Chronic Conditions (MCC) and Alzheimer's Disease and Related Dementias (ADRD) research.

## Overview

`MCC-FHIR` wraps an unmodified **OHDSI OMOP CDM v5.4** database with:

1. **HL7 FHIR R4 REST Facade (`/fhir/*`)** aligned with **US Core** and **HL7 Vulcan FHIR-to-OMOP IG v1.0.0** (`Patient`, `Encounter`, `Condition`, `MedicationRequest`, `Observation`, `Procedure`, `DocumentReference`, `Group/$cohort`, `$extract-mcc`, `$validate`).
2. **Zero Core-Schema Mutation & Lossless Round-Trip**: Uses an optional non-invasive sidecar (`fhir_resource_metadata`) rather than altering OMOP core tables (`f_person`, etc.), eliminating silent field-loss defects observed in legacy Java/Tomcat `OMOPonFHIR` v5.4/R4 (`Encounter.class/type/status`, `Condition.recordedDate`, multi-address/identifier retention, full ZIP+4 postal codes, `telecom.rank`).
3. **Fixed SNOMED CT Procedure & Condition Exclusion (`code:not`)**: Directly resolves procedure-interface SNOMED exclusion leakage and enables population-level boolean cohort discovery without patient-anchored restrictions.
4. **Grounded Model Context Protocol (MCP) Server (`app/mcp_server.py`)**: **10 deterministic MCP tools** grounded in a **16-category MCC ontology** (6,312 ICD-to-OMOP-to-SNOMED mappings; 1,667 unique SNOMED CT concepts).
5. **Automated Data Quality & Fidelity Auditor (`/api/dqd/*`)**: 16 Kahn (2016) / Bian (JAMIA 2020) / OHDSI DQD checks + live round-trip semantic fidelity comparator.
6. **MCC-FHIR Studio Web Workbench (`/`)**: Four-view interactive workbench featuring a Spotlight natural-language cohort bar, searchable `+ Add filter` popover, live Cohort Analytics histograms, slide-over Patient Longitudinal Timeline drawer with MMSE sparkline, inline annotated `$extract-mcc` clinical note highlighter, Fidelity/DQD auditor, and 10-tool MCP SNOMED lookup.

## Live Cloud Run Deployment (Zero-PHI Synthetic Demo)

- **Web Workbench (MCC-FHIR Studio):** https://mcc-fhir-765428358644.us-central1.run.app
- **Visual Interactive Tutorial (`/tutorial`):** https://mcc-fhir-765428358644.us-central1.run.app/tutorial
- **FHIR R4 CapabilityStatement:** https://mcc-fhir-765428358644.us-central1.run.app/fhir/metadata
- **OpenAPI / Swagger Docs:** https://mcc-fhir-765428358644.us-central1.run.app/docs

## Quick Start (Local, Zero-PHI Synthetic Cohort)

```bash
cd mcc_fhir_service
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt

# 1. Generate deterministic 1,200-patient synthetic OMOP CDM v5.4 database
.venv/bin/python scripts/generate_synthetic_omop.py --patients 1200 --seed 42

# 2. Run automated test suite
.venv/bin/pytest -v

# 3. Start FHIR R4 REST API + Interactive Workbench on http://localhost:8080
#    (Optional: export OPENAI_API_KEY and OPENAI_MODEL=gpt-6-luna for ontology-grounded LLM cohort parsing;
#     falls back seamlessly to deterministic rule-based parsing when unset.)
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080

# 4. (Optional) Start MCP Server (stdio or SSE on port 8100)
.venv/bin/python -m app.mcp_server --sse 8100
```

## Docker / Cloud Run Deployment

```bash
# Local Docker Compose
docker compose -f docker/docker-compose.yml up --build

# Google Cloud Run
gcloud run deploy mcc-fhir \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --memory 1Gi --cpu 1
```

## Reproducing Benchmarks & Figures

```bash
.venv/bin/python scripts/run_benchmarks.py
.venv/bin/python scripts/generate_figures.py
```

Running both scripts generates `paper/benchmark_results.json` and 300-DPI evaluation figures locally (excluded from Git via `.gitignore`).

## Acknowledgments

This work was supported in part by the National Institute on Aging (NIA), National Institutes of Health (NIH), under Award Number R01AG083039.
