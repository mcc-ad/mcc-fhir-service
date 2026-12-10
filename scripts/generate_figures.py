#!/usr/bin/env python3
"""Generate 3 publication-grade 300-DPI figures for the MCC-FHIR manuscript
directly from `paper/benchmark_results.json`."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BENCH_PATH = ROOT / "paper" / "benchmark_results.json"
FIG_DIR = ROOT / "paper" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "font.size": 9.5,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.5,
    "axes.edgecolor": "#334155",
    "axes.linewidth": 0.8,
    "xtick.color": "#1e293b",
    "ytick.color": "#1e293b",
    "figure.dpi": 300,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
})

NAVY = "#1e3a8a"
BLUE = "#2563eb"
TEAL = "#0f766e"
AMBER = "#d97706"
CORAL = "#dc2626"
SLATE = "#475569"
LIGHT_BG = "#f8fafc"


def draw_box(ax, x, y, w, h, title, body, fc, ec, title_color="#0f172a"):
    box = patches.FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.012,rounding_size=0.015",
        facecolor=fc, edgecolor=ec, linewidth=1.3
    )
    ax.add_patch(box)
    ax.text(x + w / 2, y + h - 0.032, title, ha="center", va="top", fontsize=9.2, fontweight="bold", color=title_color)
    ax.text(x + w / 2, y + h - 0.072, body, ha="center", va="top", fontsize=7.8, color="#1e293b", linespacing=1.35)


def make_fig1_architecture(data: dict) -> None:
    fig, ax = plt.subplots(figsize=(10.5, 5.6))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # Layer title banners
    ax.text(0.5, 0.97, "MCC-FHIR: Dual-Protocol HL7 FHIR R4 + MCP Architecture over Unmodified OMOP CDM v5.4",
            ha="center", va="top", fontsize=11.5, fontweight="bold", color="#0f172a")

    # Column 1: Data Layer
    draw_box(
        ax, 0.02, 0.50, 0.25, 0.40,
        "1. Unmodified OMOP CDM v5.4",
        "Zero core DDL mutations (no f_person)\n"
        "• person (N=1,200) & location\n"
        "• visit_occurrence (8,425)\n"
        "• condition_occurrence (7,222)\n"
        "• drug_exposure (4,806)\n"
        "• measurement (41,274 LOINC)\n"
        "• procedure_occurrence (3,245)\n"
        "• note (862) & concept (1,723)",
        "#eff6ff", NAVY, NAVY
    )
    draw_box(
        ax, 0.02, 0.06, 0.25, 0.38,
        "Lossless Sidecar & MCC Ontology",
        "• fhir_resource_metadata (non-invasive)\n"
        "  Preserves ZIP+4, multi-ID/address,\n"
        "  telecom rank, Encounter class/type,\n"
        "  Condition recordedDate & dual coding\n"
        "• Curated 16-MCC Ontology\n"
        "  6,312 ICD->OMOP->SNOMED rows\n"
        "  1,667 unique SNOMED CT concepts",
        "#f0fdfa", TEAL, TEAL
    )

    # Column 2: Dual-Protocol Interoperability Core
    draw_box(
        ax, 0.34, 0.56, 0.32, 0.34,
        "2A. HL7 FHIR R4 REST Facade (FastAPI)",
        "US Core + HL7 Vulcan FHIR-to-OMOP IG v1.0.0\n"
        "• GET/POST Patient, Encounter, Condition\n"
        "• GET MedicationRequest, Observation,\n"
        "  Procedure (fixed SNOMED code:not excl.),\n"
        "  DocumentReference & /fhir/metadata\n"
        "• POST /fhir/Group/$cohort (+ / - builder)\n"
        "• POST /fhir/$validate (OperationOutcome)",
        "#ffffff", BLUE, NAVY
    )
    draw_box(
        ax, 0.34, 0.31, 0.32, 0.21,
        "2B. Grounded MCP Server (10 Tools)",
        "FastMCP / MCP SDK v2 (stdio + SSE)\n"
        "• Deterministic MCC ontology expansion\n"
        "• Natural-language -> FHIR R4 cohort\n"
        "• Zero hallucinated SNOMED/LOINC codes",
        "#fefce8", AMBER, "#92400e"
    )
    draw_box(
        ax, 0.34, 0.06, 0.32, 0.21,
        "2C. NLP2FHIR & OHDSI DQD Auditor",
        "• POST $extract-mcc (zero-shot NER + negation)\n"
        "• 16 OHDSI DQD + Kahn/Bian quality checks\n"
        "• Automated round-trip fidelity comparator",
        "#fef2f2", CORAL, "#991b1b"
    )

    # Column 3: User-Facing & Downstream FHIR Consumers
    draw_box(
        ax, 0.73, 0.56, 0.25, 0.34,
        "3A. MCC-FHIR Studio Workbench",
        "Four-view interactive research UI\n"
        "• Spotlight NL & + / - filter popover\n"
        "• Live cohort stratification charts\n"
        "• Longitudinal timeline & MMSE sparkline\n"
        "• Annotated $extract-mcc highlighter\n"
        "• Interactive DQD & fidelity dashboard",
        "#f8fafc", SLATE, "#0f172a"
    )
    draw_box(
        ax, 0.73, 0.29, 0.25, 0.23,
        "3B. AI & Clinical Agent Clients",
        "Claude / Cursor / ClawAgents / EHR Apps\n"
        "• Connects via MCP SSE or stdio\n"
        "• Auditable FHIR Bundles & provenance\n"
        "• Population-level cohort discovery",
        "#f8fafc", SLATE, "#0f172a"
    )
    draw_box(
        ax, 0.73, 0.06, 0.25, 0.19,
        "3C. Downstream FHIR Consumers",
        "• SMART on FHIR research apps\n"
        "• US Core & Vulcan IG v1.0.0 pipelines\n"
        "• Multi-site federated EHR analytics",
        "#f0fdf4", "#15803d", "#14532d"
    )

    # Clean directional arrows routed strictly inside inter-column gutters (no box crossing)
    arrow_kw = dict(arrowstyle="-|>,head_width=0.32,head_length=0.45", color="#334155", lw=1.2)
    # Column 1 -> Column 2
    ax.annotate("", xy=(0.336, 0.74), xytext=(0.274, 0.74), arrowprops=arrow_kw)
    ax.annotate("", xy=(0.336, 0.45), xytext=(0.274, 0.60), arrowprops=arrow_kw)
    ax.annotate("", xy=(0.336, 0.38), xytext=(0.274, 0.30), arrowprops=arrow_kw)
    ax.annotate("", xy=(0.336, 0.17), xytext=(0.274, 0.17), arrowprops=arrow_kw)
    # Column 2 -> Column 3
    ax.annotate("", xy=(0.726, 0.74), xytext=(0.664, 0.74), arrowprops=arrow_kw)
    ax.annotate("", xy=(0.726, 0.41), xytext=(0.664, 0.41), arrowprops=arrow_kw)
    ax.annotate("", xy=(0.726, 0.17), xytext=(0.664, 0.17), arrowprops=arrow_kw)
    ax.annotate("", xy=(0.726, 0.21), xytext=(0.664, 0.62), arrowprops=dict(arrowstyle="-|>,head_width=0.32,head_length=0.45", color=BLUE, lw=1.1, linestyle="--", connectionstyle="arc3,rad=-0.12"))

    fig.savefig(FIG_DIR / "fig1_architecture.png", facecolor="white")
    plt.close(fig)


def make_fig2_roundtrip_fidelity(data: dict) -> None:
    fid = data["roundtrip_fidelity"]
    by_res = fid["by_resource"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.2, 5.2), gridspec_kw={"width_ratios": [1.0, 1.85]})

    # Panel A: Per-resource overall preservation
    rtypes = list(by_res.keys()) + ["Overall Mean"]
    mcc_vals = [by_res[r]["mcc_fhir_overall_pct"] for r in by_res] + [fid["overall_mcc_fhir_fidelity_pct"]]
    leg_vals = [by_res[r]["legacy_omoponfhir_overall_pct"] for r in by_res] + [fid["overall_legacy_omoponfhir_fidelity_pct"]]

    y = np.arange(len(rtypes))
    h = 0.36
    b1 = ax1.barh(y - h / 2, mcc_vals, h, label="MCC-FHIR (Sidecar + Vulcan IG)", color=NAVY)
    b2 = ax1.barh(y + h / 2, leg_vals, h, label="Legacy OMOPonFHIR v5.4/R4", color="#cbd5e1", edgecolor=SLATE)
    ax1.set_yticks(y)
    ax1.set_yticklabels(rtypes, fontweight="bold")
    ax1.invert_yaxis()
    ax1.set_xlim(0, 118)
    ax1.set_xlabel("Field Preservation Rate (%)")
    ax1.set_title("A. Overall Round-Trip Fidelity (N=200/Resource)", pad=44)
    ax1.grid(axis="x", linestyle="--", alpha=0.35)
    for bar, val in zip(b1, mcc_vals):
        ax1.text(val + 1.5, bar.get_y() + bar.get_height() / 2, f"{val:.1f}%", va="center", fontsize=8.2, fontweight="bold", color=NAVY)
    for bar, val in zip(b2, leg_vals):
        ax1.text(val + 1.5, bar.get_y() + bar.get_height() / 2, f"{val:.1f}%", va="center", fontsize=8.2, color=SLATE)
    ax1.legend(loc="lower center", bbox_to_anchor=(0.5, 1.02), ncol=1, fontsize=7.8, frameon=True)

    # Panel B: Field-level heatmap/bar breakdown
    field_labels = []
    f_mcc = []
    f_leg = []
    pretty = {
        "gender_birthDate": "Patient: gender & birthDate",
        "all_identifiers": "Patient: multi-identifier list",
        "telecom_rank_and_use": "Patient: telecom rank & use",
        "full_postalCode_zip9": "Patient: full ZIP+4 postalCode",
        "multi_address_preserved": "Patient: multi-address list",
        "multi_practitioner_preserved": "Patient: multi-practitioner refs",
        "status_preserved": "Encounter: non-finished status",
        "class_preserved": "Encounter: class (AMB/IMP/EMER/VR)",
        "type_snomed_preserved": "Encounter: SNOMED type",
        "period_preserved": "Encounter: start/end period",
        "snomed_primary_code": "Condition: SNOMED primary code",
        "icd10_dual_coding": "Condition: ICD-10-CM dual coding",
        "recordedDate_preserved": "Condition: recordedDate",
        "clinicalStatus_preserved": "Condition: clinicalStatus",
        "onset_abatement_preserved": "Condition: onset/abatement dates",
        "snomed_code_preserved": "Procedure: SNOMED code",
        "cpt_dual_coding": "Procedure: CPT dual coding",
        "performedDateTime_preserved": "Procedure: performedDateTime",
    }
    for rtype, info in by_res.items():
        for f in info["fields"]:
            field_labels.append(pretty.get(f["field"], f"{rtype}: {f['field']}"))
            f_mcc.append(f["mcc_fhir_pct"])
            f_leg.append(f["legacy_omoponfhir_pct"])

    y2 = np.arange(len(field_labels))
    h2 = 0.38
    ax2.barh(y2 - h2 / 2, f_mcc, h2, color=TEAL, label="MCC-FHIR")
    ax2.barh(y2 + h2 / 2, f_leg, h2, color=CORAL, alpha=0.75, label="Legacy OMOPonFHIR")
    ax2.set_yticks(y2)
    ax2.set_yticklabels(field_labels, fontsize=7.8)
    ax2.invert_yaxis()
    ax2.set_xlim(0, 112)
    ax2.set_xlabel("Field Preservation Across 200 Resources (%)")
    ax2.set_title("B. Granular Field-Level Fidelity (18 Audited Attributes)", pad=26)
    ax2.grid(axis="x", linestyle="--", alpha=0.35)
    ax2.legend(loc="lower center", bbox_to_anchor=(0.5, 1.01), ncol=2, fontsize=8.0, frameon=True)

    plt.tight_layout()
    fig.savefig(FIG_DIR / "fig2_roundtrip_fidelity.png", facecolor="white")
    plt.close(fig)


def make_fig3_latency_and_mcc(data: dict) -> None:
    lat = data["endpoint_latencies"]
    mcc_prev = sorted(data["cohort_characterization"]["mcc_prevalence"], key=lambda x: x["ad_pct"], reverse=True)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.4, 5.1), gridspec_kw={"width_ratios": [1.05, 1.25]})

    # Panel A: Endpoint Latency (p50, p95, p99)
    short_labels = [
        "GET /fhir/metadata",
        "GET /fhir/Patient/{id}",
        "GET /fhir/Patient (filter)",
        "GET /fhir/Condition (MCC)",
        "GET /fhir/Procedure (code:not)",
        "POST /fhir/Group/$cohort",
        "POST $extract-mcc (NLP)",
    ]
    p50 = [x["p50_ms"] for x in lat]
    p95 = [x["p95_ms"] for x in lat]
    p99 = [x["p99_ms"] for x in lat]

    y = np.arange(len(short_labels))
    ax1.barh(y - 0.22, p50, 0.22, label="p50 (median)", color=NAVY)
    ax1.barh(y, p95, 0.22, label="p95", color=BLUE)
    ax1.barh(y + 0.22, p99, 0.22, label="p99", color=AMBER)
    ax1.set_yticks(y)
    ax1.set_yticklabels(short_labels, fontsize=8.3)
    ax1.invert_yaxis()
    ax1.set_xlabel("Response Latency (ms, 30 runs/endpoint)")
    ax1.set_title("A. Live FHIR R4 Endpoint Latency Profile")
    ax1.set_xlim(0, max(p99) * 1.65)
    ax1.grid(axis="x", linestyle="--", alpha=0.35)
    for i, v in enumerate(p95):
        ax1.text(max(p99[i], v) + 0.6, i + 0.05, f"p50={p50[i]:.1f} | p95={v:.1f} ms", va="center", fontsize=7.4, color="#1e293b")
    ax1.legend(loc="lower right", fontsize=8.0)

    # Panel B: 16 MCC Prevalence AD vs Control
    names = [m["name"] for m in mcc_prev]
    ad_p = [m["ad_pct"] for m in mcc_prev]
    ct_p = [m["control_pct"] for m in mcc_prev]
    y2 = np.arange(len(names))
    ax2.barh(y2 - 0.2, ad_p, 0.38, label=f"AD Cases (n={data['cohort_characterization']['ad_n']})", color=CORAL, alpha=0.88)
    ax2.barh(y2 + 0.2, ct_p, 0.38, label=f"Controls (n={data['cohort_characterization']['control_n']})", color=TEAL, alpha=0.82)
    ax2.set_yticks(y2)
    ax2.set_yticklabels(names, fontsize=8.0)
    ax2.invert_yaxis()
    ax2.set_xlim(0, 92)
    ax2.set_xlabel("Cohort Prevalence (%)")
    ax2.set_title("B. 16-MCC Prevalence in Synthetic OMOP Cohort (AD vs. Control)")
    ax2.grid(axis="x", linestyle="--", alpha=0.35)
    ax2.legend(loc="lower right", fontsize=8.0)

    plt.tight_layout()
    fig.savefig(FIG_DIR / "fig3_latency_mcc_prevalence.png", facecolor="white")
    plt.close(fig)


def main() -> None:
    data = json.loads(BENCH_PATH.read_text(encoding="utf-8"))
    make_fig1_architecture(data)
    make_fig2_roundtrip_fidelity(data)
    make_fig3_latency_and_mcc(data)
    for f in sorted(FIG_DIR.glob("*.png")):
        print("Generated:", f, f"({f.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
