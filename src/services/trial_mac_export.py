"""TRIAL-MAC-EXPORT-1: one ZIP archive of a completed exploratory trial (``services.trial_point_mac``).

Export only. Every number written is read from the given ``TrialRun`` and its ``Trial`` records: no MAC is computed, no
point is mapped, no placement is chosen or put in an order of preference, and no source file is copied. A rejected
placement is recorded with its reason and gets no matrix and no assumed node.

The archive is written to a temporary file beside the destination and takes its name only when it is complete. An
existing file is never replaced, and nothing is left behind when the export fails.

MAC-MAPPING-03: two formats. A nearest-node run is written exactly as before (``trial-mac-export/1``). A run mapped by
shell element interpolation is written as ``trial-mac-export/2``: its points carry the shell element, the natural
coordinates (xi, eta) and the nodal interpolation weights, never a single FE node, and the manifest and README name the
INP (file, SHA-256), the person's acknowledgement that it is the topology source and the topology limitation. A run whose
mapping records are incomplete or inconsistent is refused, never written in part.

MAC-MAPPING-06: a third format. A run mapped on the external faces of a single solid plate (C3D8, C3D8R, C3D8I; the run's
``mapping_info`` names ``solid_types``) is written as ``trial-mac-export/3``: each point also carries the Abaqus face
identifier (S1 ... S6) of its solid element, and the manifest and README state the C3D8I incompatible-mode limitation
next to the topology limitation. The formats /1 and /2 are written exactly as before.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from typing import Callable, Mapping, Optional
import zipfile

import numpy as np

from services import trial_point_mac as tp

SCHEMA = "trial-mac-export/1"
UNCONFIRMED = "UNCONFIRMED"
NOT_VERIFIED = "not verified by this export"
README, MANIFEST, PLACEMENTS, POINTS, FAMILIES, MATRICES = ("README.txt", "manifest.json", "placements.csv",
                                                           "point_mapping.csv", "families.csv", "matrices")
NOT_STATEMENTS = ("a physically confirmed registration", "verified modal pairs", "accepted material properties",
                  "a production Auto-ID result")
PLACEMENT_HEADERS = ("status", "placement", "fe_face", "fe_face_z", "scan_z_along_fe_z", "quarter_turns", "shift_x",
                     "shift_y", "grid_axis_a_in_fe_xy", "grid_axis_b_in_fe_xy", "determinant", "points",
                     "points_inside_and_near_a_node", "different_fe_nodes", "rms_distance", "max_distance",
                     "distance_limit", "edge_margin", "usable", "rejection_reason", "matrix_file")
POINT_HEADERS = ("status", "placement", "placement_state", "point_order", "exp_point_id", "assumed_fe_node_id",
                 "placed_fe_x", "placed_fe_y", "assumed_fe_face_z")
FAMILY_HEADERS = ("status", "family", "placement")
FACE_SIGN = dict(tp.FACES)
# MAC-MAPPING-03: the element-interpolation format
SCHEMA_ELEMENT = "trial-mac-export/2"
WEIGHTS = "interpolation_weights.csv"
ELEMENT_PLACEMENT_HEADERS = ("status", "placement", "mapping_method", "fe_face", "fe_face_z", "scan_z_along_fe_z",
                             "quarter_turns", "shift_x", "shift_y", "grid_axis_a_in_fe_xy", "grid_axis_b_in_fe_xy",
                             "determinant", "points", "points_inside_and_in_one_shell_element", "edge_margin", "usable",
                             "rejection_reason", "matrix_file")
ELEMENT_POINT_HEADERS = ("status", "placement", "placement_state", "point_order", "exp_point_id", "mapping_method",
                         "point_state", "assumed_fe_element_id", "xi", "eta", "support_nodes", "placed_fe_x", "placed_fe_y",
                         "assumed_fe_face_z")
WEIGHT_HEADERS = ("status", "placement", "point_order", "exp_point_id", "assumed_fe_element_id", "support_fe_node_id",
                  "weight")
IN_ELEMENT = "in one conforming shell element"
NOT_IN_ELEMENT = ("in no single conforming shell element of the face (outside the face's elements, or in overlapping or "
                  "non-conforming ones); nothing is extrapolated")
_ROUNDOFF = 1.0e-9  # weights summing to one and natural coordinates within the element: numerical round-off only
_INFO_KEYS = ("inp", "inp_sha256", "limitation", "acceptance", "shell_types")
# MAC-MAPPING-06: the solid-plate format
SCHEMA_SOLID = "trial-mac-export/3"
SOLID_FACE_IDS = ("S1", "S2", "S3", "S4", "S5", "S6")  # the Abaqus faces of an eight-node brick
SOLID_PLACEMENT_HEADERS = ELEMENT_PLACEMENT_HEADERS[:13] + ("points_inside_and_on_one_external_solid_face",) \
    + ELEMENT_PLACEMENT_HEADERS[14:]
SOLID_POINT_HEADERS = ELEMENT_POINT_HEADERS[:8] + ("assumed_abaqus_face",) + ELEMENT_POINT_HEADERS[8:]
SOLID_WEIGHT_HEADERS = WEIGHT_HEADERS[:5] + ("assumed_abaqus_face",) + WEIGHT_HEADERS[5:]
ON_SOLID_FACE = "on one conforming external face of a solid element"
NOT_ON_SOLID_FACE = ("on no single conforming external solid face of the plane (outside the faces, or on overlapping or "
                     "non-conforming ones); nothing is extrapolated")
_SOLID_INFO_KEYS = ("inp", "inp_sha256", "limitation", "acceptance", "solid_types", "face_ids")
ELEMENT_KIND_SOLID = "single solid plate (C3D8, C3D8R, C3D8I)"  # the INP provenance of a solid-plate run states it


class ExportRefused(ValueError):
    """Nothing was exported; the text says why."""


def _number(value) -> str:
    """A float at full precision (shortest text that reads back to the same value); empty when it is not finite."""
    value = float(value)
    return repr(value) if np.isfinite(value) else ""


def _csv(headers, rows) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")  # the label holds a dash outside ASCII; spreadsheet programs need the mark


def matrix_name(trial) -> str:
    return f"{MATRICES}/{trial.name}.csv"


def _letter(index: int) -> str:
    return chr(ord("A") + index) if index < 26 else str(index + 1)


def placement_rows(run) -> list:
    limit = _number(run.half_mesh_diagonal)
    return [(run.label, t.name, t.face, _number(run.faces[t.face]), f"{FACE_SIGN[t.face]:+g}", t.turn, _number(t.shift[0]),
             _number(t.shift[1]), ";".join(_number(v) for v in t.grid_a), ";".join(_number(v) for v in t.grid_b),
             _number(t.determinant), t.points, t.valid_points, t.unique_nodes, _number(t.rms_distance),
             _number(t.max_distance), limit, _number(t.edge_margin), "yes" if t.usable else "no", t.rejected_because,
             matrix_name(t) if t.usable else "") for t in run.trials]


def point_rows(run) -> list:
    rows = []
    for t in run.trials:
        state = "mapped under this assumption" if t.usable else f"rejected: {t.rejected_because}"
        face_z = _number(run.faces[t.face])
        for order, point in enumerate(run.point_ids):
            node = t.node_ids[order] if t.usable else ""  # a rejected placement maps no point
            rows.append((UNCONFIRMED, t.name, state, order + 1, point, node, _number(t.placed[order, 0]),
                         _number(t.placed[order, 1]), face_z))
    return rows


def family_rows(run) -> list:
    return [(run.label, _letter(index), name) for index, names in enumerate(run.families) for name in names]


def matrix_csv(run, trial) -> bytes:
    """Rows are the experimental modes, columns the FE modes, as ``trial.mac`` holds them."""
    corner = f"{run.label} | placement {trial.name} | rows: EXP mode, columns: FE mode"
    headers = (corner, "EXP frequency (Hz)") + tuple(
        f"FE {n} ({_number(f)} Hz)" for n, f in zip(run.fe_numbers, run.fe_frequencies))
    rows = [(f"EXP {n}", _number(f), *(_number(v) for v in row))
            for n, f, row in zip(run.experimental_numbers, run.experimental_frequencies, trial.mac)]
    return _csv(headers, rows)


def is_element(run) -> bool:
    return getattr(run, "mapping", tp.MAPPING_NEAREST) == tp.MAPPING_ELEMENT


def is_solid(run) -> bool:
    """MAC-MAPPING-06: an element-interpolation run on the external faces of a single solid plate."""
    return is_element(run) and "solid_types" in dict(getattr(run, "mapping_info", None) or {})


def check_records(run, provenance: Optional[Mapping] = None) -> None:
    """ExportRefused unless every record of ``run`` is complete and of the one mapping the run states."""
    mapping = getattr(run, "mapping", tp.MAPPING_NEAREST)
    if mapping not in (tp.MAPPING_NEAREST, tp.MAPPING_ELEMENT):
        raise ExportRefused(f"The trial states an unknown mapping method ({mapping!r}); nothing was exported.")
    count = len(run.point_ids)
    if any(getattr(t, "mapping", tp.MAPPING_NEAREST) != mapping for t in run.trials):
        raise ExportRefused("The placements of this trial do not all state the run's mapping method; nothing was exported.")
    if mapping == tp.MAPPING_NEAREST:
        for t in run.trials:
            if t.element_ids or t.support or t.parametric is not None or getattr(t, "element_faces", ()):
                raise ExportRefused(f"Placement {t.name} holds element-interpolation records in a nearest-node trial; "
                                    "nothing was exported.")
        return
    info = dict(getattr(run, "mapping_info", None) or {})
    solid = is_solid(run)
    if solid and info.get("shell_types"):
        raise ExportRefused("The trial states both shell and solid element types; nothing was exported.")
    missing = [key for key in (_SOLID_INFO_KEYS if solid else _INFO_KEYS) if not info.get(key)]
    if solid and "C3D8I" in dict(info.get("solid_types") or {}) and not info.get("incompatible_modes"):
        missing.append("incompatible_modes")
    sha = str(info.get("inp_sha256") or "")
    if missing or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise ExportRefused("The element-interpolation trial does not record its INP identity completely "
                            f"({', '.join(missing) or 'SHA-256'}); nothing was exported.")
    inp = dict((provenance or {}).get("inp") or {})
    if inp.get("sha256") != sha or inp.get("acknowledged_topology_source") is not True:
        raise ExportRefused("The INP of this element-interpolation trial is not the INP checked and acknowledged for this "
                            "export; nothing was exported.")
    if (inp.get("element_kind") == ELEMENT_KIND_SOLID) != solid:
        raise ExportRefused("The INP was checked for another element kind than the one this trial used; nothing was "
                            "exported.")
    for t in run.trials:
        if t.node_ids:
            raise ExportRefused(f"Placement {t.name} records interpolated points as FE nodes; nothing was exported.")
        faces = tuple(getattr(t, "element_faces", ()) or ())
        if not solid and faces:
            raise ExportRefused(f"Placement {t.name} records solid faces in a shell-element trial; nothing was exported.")
        if solid and (len(faces) != count or len(t.element_ids) != count
                      or any(bool(face) != bool(element) or (face and face not in SOLID_FACE_IDS)
                             for face, element in zip(faces, t.element_ids))):
            raise ExportRefused(f"Placement {t.name} does not hold one Abaqus face per located point; nothing was "
                                "exported.")
        parametric = None if t.parametric is None else np.asarray(t.parametric, dtype=float)
        if (len(t.element_ids) != count or len(t.support) != count or parametric is None
                or parametric.shape != (count, 2) or t.placed is None or len(t.placed) != count):
            raise ExportRefused(f"Placement {t.name} does not hold one element record per point; nothing was exported.")
        if not t.usable:
            continue
        if t.mac is None or t.fe_at is None:
            raise ExportRefused(f"Placement {t.name} is usable but has no matrix; nothing was exported.")
        for order, (element, (xi, eta), support) in enumerate(zip(t.element_ids, parametric, t.support)):
            weights = [w for _node, w in support]
            if (not element or not support or any(not str(node) for node, _w in support)
                    or not (np.isfinite(xi) and np.isfinite(eta)) or max(abs(xi), abs(eta)) > 1.0 + _ROUNDOFF
                    or not np.isfinite(weights).all() or abs(sum(weights) - 1.0) > _ROUNDOFF):
                raise ExportRefused(f"Point {order + 1} of placement {t.name} has an incomplete or inconsistent "
                                    "interpolation record; nothing was exported.")


def element_placement_rows(run) -> list:
    return [(run.label, t.name, t.mapping, t.face, _number(run.faces[t.face]), f"{FACE_SIGN[t.face]:+g}", t.turn,
             _number(t.shift[0]), _number(t.shift[1]), ";".join(_number(v) for v in t.grid_a),
             ";".join(_number(v) for v in t.grid_b), _number(t.determinant), t.points, t.valid_points,
             _number(t.edge_margin), "yes" if t.usable else "no", t.rejected_because,
             matrix_name(t) if t.usable else "") for t in run.trials]


def element_point_rows(run) -> list:
    """Every point of every placement. A rejected placement maps no point: it gets no element, coordinates or weights,
    only whether the point lay in one conforming shell element."""
    rows = []
    for t in run.trials:
        state = "mapped under this assumption" if t.usable else f"rejected: {t.rejected_because}"
        face_z = _number(run.faces[t.face])
        for order, point in enumerate(run.point_ids):
            located = bool(t.element_ids[order])
            element = t.element_ids[order] if t.usable else ""
            xi, eta = (_number(t.parametric[order, 0]), _number(t.parametric[order, 1])) if t.usable else ("", "")
            support = ";".join(f"{node}={_number(w)}" for node, w in t.support[order]) if t.usable else ""
            rows.append((UNCONFIRMED, t.name, state, order + 1, point, t.mapping, IN_ELEMENT if located else NOT_IN_ELEMENT,
                         element, xi, eta, support, _number(t.placed[order, 0]), _number(t.placed[order, 1]), face_z))
    return rows


def weight_rows(run) -> list:
    return [(UNCONFIRMED, t.name, order + 1, point, t.element_ids[order], node, _number(weight))
            for t in run.trials if t.usable for order, point in enumerate(run.point_ids)
            for node, weight in t.support[order]]


def solid_point_rows(run) -> list:
    """MAC-MAPPING-06: the rows of ``element_point_rows`` with the Abaqus face of each point's solid element; a rejected
    placement maps no point and gets neither."""
    rows = []
    for t in run.trials:
        state = "mapped under this assumption" if t.usable else f"rejected: {t.rejected_because}"
        face_z = _number(run.faces[t.face])
        for order, point in enumerate(run.point_ids):
            located = bool(t.element_ids[order])
            element, face = (t.element_ids[order], t.element_faces[order]) if t.usable else ("", "")
            xi, eta = (_number(t.parametric[order, 0]), _number(t.parametric[order, 1])) if t.usable else ("", "")
            support = ";".join(f"{node}={_number(w)}" for node, w in t.support[order]) if t.usable else ""
            rows.append((UNCONFIRMED, t.name, state, order + 1, point, t.mapping,
                         ON_SOLID_FACE if located else NOT_ON_SOLID_FACE, element, face, xi, eta, support,
                         _number(t.placed[order, 0]), _number(t.placed[order, 1]), face_z))
    return rows


def solid_weight_rows(run) -> list:
    return [(UNCONFIRMED, t.name, order + 1, point, t.element_ids[order], t.element_faces[order], node, _number(weight))
            for t in run.trials if t.usable for order, point in enumerate(run.point_ids)
            for node, weight in t.support[order]]


def _element_readme(run, provenance: Mapping) -> str:
    """The README of the nearest-node format with the mapping stated as element interpolation and the INP named."""
    info, inp = dict(run.mapping_info), dict(provenance.get("inp") or {})
    text = _readme(run, provenance)
    nearest = ("  - Each measured point takes the nearest FE node of the assumed face. A placement is used only when every\n"
               "    point is inside the FE outline, within half a mesh diagonal of its node and on a node of its own.\n")
    element = (
        "  - Mapping method: SHELL ELEMENT INTERPOLATION. Each measured point takes the FE displacement interpolated by\n"
        "    the shape functions of the S4, S4R, S8R or S8R5 shell element of the assumed face that holds it. A point is\n"
        "    NOT an FE node: it is recorded with its element, its natural coordinates (xi, eta) and the weights of the\n"
        "    element's nodes. A placement is used only when every point is inside the FE outline and inside exactly one\n"
        "    conforming shell element. Nothing is extrapolated.\n"
        "  - Topology source: the INP named below, chosen by a person, who acknowledged it as the topology source of\n"
        "    the ODB. " + str(info.get("limitation", "")) + "\n"
        f"  - INP: {inp.get('name') or info.get('inp')}\n"
        f"    SHA-256: {info.get('inp_sha256')}\n"
        f"    {'hashed again at export: unchanged' if inp.get('verified_at_export') else NOT_VERIFIED}\n"
        f"    Shell elements: {', '.join(f'{k} {v}' for k, v in dict(info.get('shell_types') or {}).items())}\n")
    files_nearest = (f"  {POINTS}  for every placement: experimental point, ASSUMED FE node, placed FE coordinates.\n"
                     "                     Every row is an unconfirmed mapping. A rejected placement has no assumed node.\n")
    files_element = (f"  {POINTS}  for every placement: experimental point, ASSUMED shell element, xi, eta, support\n"
                     "                     nodes with weights, placed FE coordinates. Every row is an unconfirmed mapping.\n"
                     "                     A rejected placement has no element, no natural coordinates and no weights.\n"
                     f"  {WEIGHTS}  one row per support node and weight of every mapped point.\n")
    if nearest not in text or files_nearest not in text:
        raise ExportRefused("The README could not be stated for element interpolation; nothing was exported.")
    text = text.replace(nearest, element).replace(files_nearest, files_element)
    return text.replace("distances (FE units)", "points in one shell element", 1)


def _solid_readme(run, provenance: Mapping) -> str:
    """MAC-MAPPING-06: the README of the nearest-node format with the mapping stated as solid-plate surface
    interpolation, the INP named and both limitations stated."""
    info, inp = dict(run.mapping_info), dict(provenance.get("inp") or {})
    text = _readme(run, provenance)
    nearest = ("  - Each measured point takes the nearest FE node of the assumed face. A placement is used only when every\n"
               "    point is inside the FE outline, within half a mesh diagonal of its node and on a node of its own.\n")
    faces = "; ".join(f"{name}: " + ", ".join(f"{k} {v}" for k, v in dict(ids).items())
                      for name, ids in dict(info.get("face_ids") or {}).items())
    solid = (
        "  - Mapping method: SOLID PLATE SURFACE INTERPOLATION. Each measured point takes the FE displacement\n"
        "    interpolated on the external face of the C3D8, C3D8R or C3D8I element of the assumed face that holds it\n"
        "    (the four-node restriction of the brick's trilinear shape functions to that face). The external faces\n"
        "    were found from the connectivity and the geometry, never from a fixed Abaqus face number. A point is\n"
        "    NOT an FE node: it is recorded with its solid element, the Abaqus face identifier (S1 ... S6), its\n"
        "    natural coordinates (xi, eta) on that face and the weights of the face's nodes. A placement is used only\n"
        "    when every point is inside the FE outline and on exactly one conforming external solid face. Nothing is\n"
        "    extrapolated.\n"
        "  - Topology source: the INP named below, chosen by a person, who acknowledged it as the topology source of\n"
        "    the ODB. " + str(info.get("limitation", "")) + "\n"
        + (f"  - {info['incompatible_modes']}\n" if info.get("incompatible_modes") else "")
        + f"  - INP: {inp.get('name') or info.get('inp')}\n"
        f"    SHA-256: {info.get('inp_sha256')}\n"
        f"    {'hashed again at export: unchanged' if inp.get('verified_at_export') else NOT_VERIFIED}\n"
        f"    Solid elements: {', '.join(f'{k} {v}' for k, v in dict(info.get('solid_types') or {}).items())}\n"
        f"    External faces used (Abaqus face identifiers): {faces}\n")
    files_nearest = (f"  {POINTS}  for every placement: experimental point, ASSUMED FE node, placed FE coordinates.\n"
                     "                     Every row is an unconfirmed mapping. A rejected placement has no assumed node.\n")
    files_solid = (f"  {POINTS}  for every placement: experimental point, ASSUMED solid element, Abaqus face, xi, eta,\n"
                   "                     support nodes with weights, placed FE coordinates. Every row is an unconfirmed\n"
                   "                     mapping. A rejected placement has no element, face, natural coordinates or weights.\n"
                   f"  {WEIGHTS}  one row per support node and weight of every mapped point, with its element and face.\n")
    if nearest not in text or files_nearest not in text:
        raise ExportRefused("The README could not be stated for solid-plate interpolation; nothing was exported.")
    text = text.replace(nearest, solid).replace(files_nearest, files_solid)
    return text.replace("distances (FE units)", "points on one external solid face", 1)


def _readme(run, provenance: Mapping) -> str:
    usable = len(run.usable)
    grid = run.grid
    sources = provenance.get("sources") or {}
    lines = [
        run.label,
        "=" * len(run.label),
        "",
        "What this archive is",
        "--------------------",
        "The results of the exploratory Trial MAC of Abaqus Modal Comparator, exactly as the program calculated them.",
        "The measured grid was placed on the FE model in a fixed set of assumed ways, and for each of them the measured",
        "mode shapes were compared with the FE mode shapes (MAC: 1 = the same shape, near 0 = unrelated shapes).",
        "",
        "What this archive is NOT",
        "------------------------",
        "Every placement here is an assumption that nobody has confirmed. These results are not:",
        *(f"  - {text};" for text in NOT_STATEMENTS[:-1]),
        f"  - {NOT_STATEMENTS[-1]}.",
        "No placement is selected, preferred or put in an order by its MAC values. A large MAC value does not show",
        "that a placement is the physical one, and nearby frequencies do not show that two modes are the same mode.",
        "Which placement is physical can only be settled by independent physical evidence (which face was measured,",
        "how the grid was turned and where it lay on the specimen).",
        "",
        "This calculation",
        "----------------",
        f"  Measured points: {len(run.point_ids)} (grid {grid['counts'][0]} x {grid['counts'][1]}, pitch "
        f"{grid['pitch']:.4f} FE units, turned {grid['theta_deg']:.2f} deg in the scan plane)",
        f"  Experimental modes: {len(run.experimental_numbers)}; elastic FE modes: {len(run.fe_numbers)}",
        f"  Placements: {len(run.trials)}; mapped every point: {usable}; rejected: {len(run.trials) - usable}",
        f"  Source files: {sources.get('verification', NOT_VERIFIED)}",
        "",
        "Assumptions",
        "-----------",
        f"  - Measured coordinates are multiplied by {run.scale:g} to give FE units (metres to millimetres).",
        "  - Only the measured Z component is used, at every point of every mode.",
        f"  - Placements: {len(tp.FACES)} faces (T: the FE face of largest Z, scan +Z along FE +Z; B: the FE face of",
        f"    smallest Z, scan +Z along FE -Z) x {len(tp.TURNS)} quarter turns x {len(tp.SHIFTS)} positions (C: the grid",
        "    centre on the centre of the FE outline, which is itself an assumption; X+5, X-5, Y+5, Y-5: shifts of 5 FE",
        "    units). A placement name is face, quarter turns, position: for example T1_X+5.",
        "  - Each measured point takes the nearest FE node of the assumed face. A placement is used only when every",
        "    point is inside the FE outline, within half a mesh diagonal of its node and on a node of its own.",
        "  - No point is dropped, no reflection is used and the grid is not stretched.",
        "",
        "Files",
        "-----",
        f"  {MANIFEST}      identities of the source files, the modal set, the assumptions, the modes and frequencies",
        f"  {PLACEMENTS}     every placement: geometric checks, distances (FE units), usable or rejected and why",
        f"  {POINTS}  for every placement: experimental point, ASSUMED FE node, placed FE coordinates.",
        "                     Every row is an unconfirmed mapping. A rejected placement has no assumed node.",
        f"  {FAMILIES}       centred placements whose matrices are numerically equal (within {tp.FAMILY_TOLERANCE:g} in",
        "                     every entry). The letters follow the fixed order of the placements; they are not a preference.",
        f"  {MATRICES}/<placement>.csv  the MAC matrix of each usable placement at full precision: rows are experimental",
        "                     modes, columns are FE modes. An empty cell is a value that is not defined.",
        "                     A rejected placement has no matrix file.",
        "",
        "Limitations",
        "-----------",
        "  - The original ODB / UNV / UFF files are not in this archive.",
        "  - Identities marked as not verified were recorded earlier and were not checked again by this export.",
        "  - Placements that differ only by a symmetry of the mode shapes give equal matrices and cannot be told apart",
        "    by these numbers.",
        "",
        run.label,
        "",
    ]
    return "\n".join(lines)


def _manifest(run, provenance: Mapping, members: Mapping, created: str) -> dict:
    grid = run.grid
    return {
        "schema": SCHEMA,
        "label": run.label,
        "status": "exploratory; every placement is an unconfirmed assumption",
        "these_results_are_not": list(NOT_STATEMENTS),
        "selection": "no placement is selected, preferred or ordered by MAC",
        "created_utc": created,
        "sources": dict(provenance.get("sources") or {"verification": NOT_VERIFIED}),
        "source_files_included": False,
        "modal_set": dict(provenance.get("modal_set") or {}),
        "rigid_body_fe_modes_excluded": list(provenance.get("rigid_body_fe_modes") or ()),
        "assumptions": {
            "experimental_to_fe_scale": run.scale,
            "measured_component": "Z alone, at every point of every mode",
            "node_choice": "nearest FE node of the assumed face",
            "distance_limit_half_mesh_diagonal": run.half_mesh_diagonal,
            "family_tolerance": tp.FAMILY_TOLERANCE,
            "faces": {name: {"fe_z": run.faces[name], "scan_z_along_fe_z": sign} for name, sign in tp.FACES},
            "quarter_turns": list(tp.TURNS),
            "positions": {name: [dx, dy] for name, dx, dy in tp.SHIFTS},
            "centre": "the grid centre on the centre of the FE outline (an assumption)",
            "every_transform_determinant": 1,
        },
        "measured_grid": {"points": len(run.point_ids), "counts": list(grid["counts"]), "pitch": grid["pitch"],
                          "theta_deg": grid["theta_deg"], "extent": list(grid["extent"])},
        "experimental_modes": [{"number": int(n), "frequency_hz": float(f)}
                               for n, f in zip(run.experimental_numbers, run.experimental_frequencies)],
        "fe_modes": [{"number": int(n), "frequency_hz": float(f)} for n, f in zip(run.fe_numbers, run.fe_frequencies)],
        "placements": {"count": len(run.trials), "usable": [t.name for t in run.trials if t.usable],
                       "rejected": {t.name: t.rejected_because for t in run.trials if not t.usable}},
        "families": [list(names) for names in run.families],
        "files": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in members.items()},
    }


def _element_manifest(run, provenance: Mapping, members: Mapping, created: str) -> dict:
    manifest = _manifest(run, provenance, members, created)
    info = dict(run.mapping_info)
    manifest["schema"] = SCHEMA_ELEMENT
    manifest["assumptions"].pop("distance_limit_half_mesh_diagonal")
    manifest["assumptions"]["node_choice"] = "none: points are not FE nodes"
    manifest["assumptions"]["point_value"] = ("FE displacement interpolated by the shape functions of the shell element "
                                              "of the assumed face that holds the point")
    manifest["mapping"] = {
        "method": tp.MAPPING_ELEMENT,
        "acceptance": info["acceptance"],
        "topology_limitation": info["limitation"],
        "inp": {"file": info["inp"], "sha256": info["inp_sha256"], **dict(provenance.get("inp") or {})},
        "shell_types": dict(info["shell_types"]),
        "other_element_types_left_out": dict(info.get("other_types_left_out") or {}),
        "shell_instances": list(info.get("shell_instances") or ()),
        "face_elements": dict(info.get("face_elements") or {}),
        "largest_coordinate_difference": info.get("largest_coordinate_difference"),
        "coordinate_allowance": info.get("coordinate_allowance"),
        "parametric_roundoff": info.get("parametric_roundoff"),
        "points_are_fe_nodes": False,
    }
    return manifest


def _solid_manifest(run, provenance: Mapping, members: Mapping, created: str) -> dict:
    manifest = _manifest(run, provenance, members, created)
    info = dict(run.mapping_info)
    manifest["schema"] = SCHEMA_SOLID
    manifest["assumptions"].pop("distance_limit_half_mesh_diagonal")
    manifest["assumptions"]["node_choice"] = "none: points are not FE nodes"
    manifest["assumptions"]["point_value"] = ("FE displacement interpolated on the external face of the solid element of "
                                              "the assumed face that holds the point (four-node restriction of the "
                                              "brick's trilinear shape functions)")
    manifest["mapping"] = {
        "method": tp.MAPPING_ELEMENT,
        "element_kind": ELEMENT_KIND_SOLID,
        "surface": info.get("surface"),
        "acceptance": info["acceptance"],
        "topology_limitation": info["limitation"],
        "incompatible_modes_limitation": info.get("incompatible_modes"),
        "inp": {"file": info["inp"], "sha256": info["inp_sha256"], **dict(provenance.get("inp") or {})},
        "solid_types": dict(info["solid_types"]),
        "solid_instances": list(info.get("solid_instances") or ()),
        "solid_elements": info.get("solid_elements"),
        "face_elements": dict(info.get("face_elements") or {}),
        "abaqus_face_ids": {name: dict(ids) for name, ids in dict(info["face_ids"]).items()},
        "largest_coordinate_difference": info.get("largest_coordinate_difference"),
        "coordinate_allowance": info.get("coordinate_allowance"),
        "parametric_roundoff": info.get("parametric_roundoff"),
        "points_are_fe_nodes": False,
    }
    return manifest


def build_files(run, provenance: Optional[Mapping] = None, created: Optional[str] = None) -> dict:
    """{archive name: bytes} for ``run``, in the order they are written. ``provenance`` is recorded as given."""
    if run is None or not getattr(run, "trials", None):
        raise ExportRefused("There is no completed trial to export.")
    provenance = provenance or {}
    check_records(run, provenance)
    element, solid = is_element(run), is_solid(run)
    if solid:
        members = {PLACEMENTS: _csv(SOLID_PLACEMENT_HEADERS, element_placement_rows(run)),
                   POINTS: _csv(SOLID_POINT_HEADERS, solid_point_rows(run)),
                   WEIGHTS: _csv(SOLID_WEIGHT_HEADERS, solid_weight_rows(run)),
                   FAMILIES: _csv(FAMILY_HEADERS, family_rows(run))}
    elif element:
        members = {PLACEMENTS: _csv(ELEMENT_PLACEMENT_HEADERS, element_placement_rows(run)),
                   POINTS: _csv(ELEMENT_POINT_HEADERS, element_point_rows(run)),
                   WEIGHTS: _csv(WEIGHT_HEADERS, weight_rows(run)), FAMILIES: _csv(FAMILY_HEADERS, family_rows(run))}
    else:
        members = {PLACEMENTS: _csv(PLACEMENT_HEADERS, placement_rows(run)), POINTS: _csv(POINT_HEADERS, point_rows(run)),
                   FAMILIES: _csv(FAMILY_HEADERS, family_rows(run))}
    for trial in run.trials:
        if trial.usable and trial.mac is not None:
            members[matrix_name(trial)] = matrix_csv(run, trial)
    created = created or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if solid:
        manifest, readme = _solid_manifest(run, provenance, members, created), _solid_readme(run, provenance)
    else:
        manifest = (_element_manifest if element else _manifest)(run, provenance, members, created)
        readme = (_element_readme if element else _readme)(run, provenance)
    return {README: readme.encode("utf-8-sig"), MANIFEST: json.dumps(manifest, indent=1, ensure_ascii=False).encode("utf-8"),
            **members}


# Where hard links are missing, only a rename that can never replace a file is used instead: that is the Windows rename.
_RENAME_NEVER_REPLACES = os.name == "nt"


def _publish(temporary: str, target: Path) -> None:
    """Give the finished file its name without ever replacing a file that is there, and without ever leaving anything
    under that name when the step fails: each way used is one atomic step that fails when the name is taken."""
    exists = ExportRefused(f"{target} already exists and is not replaced. Choose a new name.")
    try:
        os.link(temporary, target)  # atomic, and fails when the name is taken
        return
    except FileExistsError as error:
        raise exists from error
    except OSError as error:  # a file system without hard links
        no_links = error
    if os.path.lexists(target):
        raise exists from no_links
    if not _RENAME_NEVER_REPLACES:
        raise ExportRefused(f"The archive was not written to {target}: this folder's file system cannot give a new file its "
                            f"name without the risk of replacing another file ({no_links}). Choose a folder on another "
                            "drive.") from no_links
    try:
        os.rename(temporary, target)  # on Windows a rename never replaces
    except FileExistsError as error:
        raise exists from error


def write_archive(path, run, provenance: Optional[Mapping] = None, verify: Optional[Callable[[], None]] = None) -> Path:
    """Write the archive of ``run`` to the new file ``path``. ``verify`` runs once the archive is complete and before it
    takes its name; whatever it raises leaves no file. Raises ``ExportRefused`` with the reason."""
    target = Path(path)
    if target.exists():
        raise ExportRefused(f"{target} already exists and is not replaced. Choose a new name.")
    files = build_files(run, provenance)
    temporary = None
    try:
        handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".partial", dir=target.parent)
        with os.fdopen(handle, "wb") as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.comment = run.label.encode("utf-8")
            for name, data in files.items():
                archive.writestr(name, data)
        if verify is not None:
            verify()
        _publish(temporary, target)
    except ExportRefused:
        raise
    except OSError as error:
        raise ExportRefused(f"The archive could not be written to {target} ({error}).") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return target


__all__ = ["ELEMENT_KIND_SOLID", "ExportRefused", "SCHEMA", "SCHEMA_ELEMENT", "SCHEMA_SOLID", "build_files",
           "check_records", "is_element", "is_solid", "matrix_name", "write_archive"]
