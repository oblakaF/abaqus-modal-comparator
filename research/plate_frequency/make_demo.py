"""PLATE-FREQUENCY-01: the demonstration of the frequency-first study (no Abaqus, no Qt, nothing fitted to a real plate).

    python research/plate_frequency/make_demo.py [--unv <measured UNV / UFF file>] [--out <folder>]

1. SYNTHETIC recovery: for plates of different sizes, models and boundary conditions, observations are made by the
   reference at declared constants, a declaration (FIT / HOLDOUT) is stated, and the constants are estimated from a
   different start. The result is written to ``SYNTHETIC_RECOVERY.json``.
2. With ``--unv``: a READ-ONLY import of a measured file with the existing importer — its SHA-256, dataset types,
   modal sets, every record with its kind (curve-fitted or an FRF peak), groups within 3 %. No plate, no reference
   and no fit are involved (``REAL_UNV_IMPORT.json``).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from services import plate_frequency_study as pf  # noqa: E402

CASES = (
    ("isotropic free plate 300 × 200 × 2 mm", pf.Plate(300.0, 200.0, 2.0, mass_g=320.0, poisson=0.31),
     {"E": 4210.0}, {"E": 3000.0}, (1, 2, 3, 4, 5), (6, 7), 8),
    ("balanced orthotropic free plate 420 × 260 × 3.2 mm",
     pf.Plate(420.0, 260.0, 3.2, mass_g=540.0, poisson=0.05, model=pf.ORTHOTROPIC),
     {"E_in_plane": 52000.0, "G12": 4300.0}, {"E_in_plane": 40000.0, "G12": 6000.0}, (1, 2, 3, 4), (7,), 8),
    ("balanced orthotropic simply supported plate 500 × 350 × 4 mm",
     pf.Plate(500.0, 350.0, 4.0, density_kg_m3=1550.0, boundary="SSSS", poisson=0.08, model=pf.ORTHOTROPIC),
     {"E_in_plane": 61000.0, "G12": 5200.0}, {"E_in_plane": 25000.0, "G12": 12000.0}, (1, 2, 3), (6,), 8),
)


def synthetic() -> list:
    out = []
    for name, plate, truth, start, fit, holdout, count in CASES:
        records, made = pf.synthetic_records(plate, truth, count)
        assignments = [pf.Assignment(r.number, r.number, pf.FIT if r.number in fit else
                                     (pf.HOLDOUT if r.number in holdout else pf.UNASSIGNED),
                                     "synthetic: the record number is the reference mode") for r in records]
        result = pf.estimate(plate, records, start, {k: (v / 5.0, v * 5.0) for k, v in start.items()}, assignments,
                             made=made)
        out.append({"case": name, "labels": result["labels"], "status": result["status"],
                    "start_mpa": start, "truth_mpa": truth,
                    "candidate_mpa": {k: v["value_mpa"] for k, v in result["candidate"].items()},
                    "error_percent": {k: v["error_percent"] for k, v in result["recovery"].items()},
                    "conditional_sd_ln": {k: v["sd_ln"] for k, v in result["candidate"].items()},
                    "rank": result["identifiability"]["status"], "consistency": result["consistency"],
                    "evaluations": result["evaluations"], "rounds": len(result["rounds"]),
                    "terms": [{k: t[k] for k in ("term", "role", "f_exp_hz", "f_initial_hz", "f_model_hz",
                                                 "difference_percent", "sensitivity")} for t in result["terms"]],
                    "unassigned_records": result["unassigned_records"]})
        print(f"{name}: {result['status']}; " + ", ".join(
            f"{k} {v['value_mpa']:.6g} MPa (truth {truth[k]:g}, {result['recovery'][k]['error_percent']:+.5f} %)"
            for k, v in result["candidate"].items()))
    return out


def measured(path: str) -> dict:
    data = pf.read_modal_file(path)
    out = {"file": Path(data["path"]).name, "sha256": data["sha256"], "kind": data["kind"],
           "kind_text": data["kind_text"], "dataset_types": data["dataset_types"], "sets": [],
           "note": "READ-ONLY import and frequency listing. No plate, no reference model and no fit: a physical "
                   "frequency fit is blocked (" + pf.PHYSICAL_FIT_BLOCKED.split(":")[0] + ")."}
    for item in data["sets"]:
        records = item["records"]
        groups = pf._close_groups([(f"EXP{r.number}", r.hz) for r in records])
        out["sets"].append({"title": item["title"], "records": len(records),
                            "curve_fitted": sum(1 for r in records if r.fitted),
                            "not_fitted_modes": [r.number for r in records if not r.fitted],
                            "frequencies_hz": {str(r.number): r.hz for r in records},
                            "labels": sorted({r.label for r in records}),
                            "within_3_percent": groups, "study_kind": pf.study_kind(records)})
        print(f"{out['file']}: {item['title']}; {out['sets'][-1]['curve_fitted']} curve-fitted of {len(records)}; "
              f"first {records[0].hz:.3f} Hz, last {records[-1].hz:.3f} Hz; groups within 3 %: {len(groups)}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--unv", action="append", default=[], help="a measured UNV / UFF file (read only)")
    parser.add_argument("--out", default=str(ROOT / "docs" / "research" / "plate_frequency"))
    arguments = parser.parse_args()
    folder = Path(arguments.out)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SYNTHETIC_RECOVERY.json").write_text(json.dumps(synthetic(), indent=1, ensure_ascii=False),
                                                    encoding="utf-8", newline="\n")
    if arguments.unv:
        (folder / "REAL_UNV_IMPORT.json").write_text(
            json.dumps([measured(path) for path in arguments.unv], indent=1, ensure_ascii=False), encoding="utf-8",
            newline="\n")


if __name__ == "__main__":
    main()
