"""MAC-MAPPING-02: shell connectivity from an explicitly supplied Abaqus INP, checked against extracted FE data.

Reads one INP file the caller names (``read_inp``) or its text (``parse_inp``); writes nothing, starts no process, runs no
Abaqus. Only the elements S4, S4R, S8R and S8R5 are taken; every other element type is counted and left out.

Supported input: ``*Part`` / ``*End Part`` with ``*Node`` and ``*Element`` blocks, ``*Assembly`` with ``*Instance``
(a translation line is applied; a rotation line is REFUSED), and a flat input file without parts, whose one instance is
named ``PART-1-1`` as Abaqus names it in the output database. Refused: ``*Include``, ``*System``, node or element
generation (``*Ngen``, ``*Nfill``, ``*Ncopy``, ``*Nmap``, ``*Elgen``, ``*Elcopy``), ``input=`` data files and a
``system=`` node option, because the coordinates or connectivity read here would not be those of the model.

``match_package`` checks that every INP instance holding a shell element exists in the extracted data (instance names
compared without case: the output database writes them in capitals), that the node labels of that instance are the same
set, and that every node is at the same place within coordinate round-off. LIMITATION: equal labels and coordinates do
not prove that the extracted output database was solved from this INP's topology; the extraction holds no connectivity,
so that identity cannot be checked here. The caller must name the INP the model was built from.

MAC-MAPPING-05: ``parse_inp(..., solids=True)`` reads a single solid plate instead: the elements C3D8, C3D8R and C3D8I
of exactly one instance, and nothing else (another element type, or solid elements in a second instance such as a
sandwich, is refused). ``match_package`` then also refuses an extracted instance the INP does not hold and an inverted,
degenerate or distorted element. ``external_faces`` finds the measured surface on a plane normal to Z by connectivity
and geometry, never by a fixed Abaqus face number: a face of the plane is used only when all four of its corners are
on the plane, no other element has the same four corners (it is external), the rest of its element lies on the inner
side and the Abaqus face order turns about the inward normal (valid outward orientation); every FE node of the plane
must belong to such a face (complete coverage). LIMITATION (C3D8I): the faces carry the nodal, compatible displacement
field only; the element's internal incompatible modes are not in the nodal output and are not reconstructed.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
from pathlib import Path
from typing import Sequence

import numpy as np

from services.element_interpolation import JACOBIAN_ROUNDOFF

SHELL_NODES = {"S4": 4, "S4R": 4, "S8R": 8, "S8R5": 8}
FLAT_INSTANCE = "PART-1-1"  # the instance name Abaqus gives the model of an input file without parts
COORDINATE_ROUNDOFF = 1.0e-6  # of the largest coordinate magnitude: the ODB stores coordinates in single precision
                              # (relative round-off 2**-24, about 6e-8), plus the instance translation sum
TOPOLOGY_LIMITATION = ("Node labels and coordinates match the extracted FE data; this does not prove that the output "
                       "database was solved from this INP's element topology (the extraction holds no connectivity).")
SOLID_NODES = {"C3D8": 8, "C3D8R": 8, "C3D8I": 8}
# Abaqus faces of an eight-node brick: local nodes (0-based) in the Abaqus order of each face
HEX_FACES = {"S1": (0, 1, 2, 3), "S2": (4, 7, 6, 5), "S3": (0, 4, 5, 1), "S4": (1, 5, 6, 2), "S5": (2, 6, 7, 3),
             "S6": (3, 7, 4, 0)}
_HEX_NATURAL = np.array([(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1),
                         (-1, 1, 1)], dtype=float)
C3D8I_LIMITATION = ("C3D8I: the interpolation reconstructs only the nodal, compatible displacement field; the "
                    "element's internal incompatible-mode contribution is not in the nodal output and is not "
                    "reconstructed.")
_REFUSED_KEYWORDS = {"include", "system", "ngen", "nfill", "ncopy", "nmap", "elgen", "elcopy"}


class InpRefused(ValueError):
    """The INP is not one this reader supports, or does not match the FE data; the text says why."""


@dataclass(frozen=True)
class ShellElement:
    instance: str  # upper case, as in the output database
    label: int
    type: str  # S4, S4R, S8R or S8R5
    nodes: tuple  # node labels of the instance, in Abaqus order

    @property
    def id(self) -> str:
        return f"{self.instance}:{self.label}"


@dataclass(frozen=True)
class ShellModel:
    source: str  # file name, or the name given with the text
    sha256: str
    nodes: dict  # (INSTANCE, label) -> (x, y, z) in global coordinates
    elements: tuple  # ShellElement
    shell_types: dict  # type -> count
    other_types: dict  # element types left out -> count
    instances: tuple  # upper-case instance names, in the order of the file
    kind: str = "shell"  # "shell", or "solid" for parse_inp(..., solids=True)
    solid_types: dict = field(default_factory=dict)  # solid element type -> count (solid models only)


@dataclass(frozen=True)
class MatchedShells:
    """Shell elements with their nodes as rows of the extracted FE data."""
    element_ids: tuple  # "INSTANCE:label"
    types: tuple
    rows: tuple  # per element: FE rows in Abaqus node order
    info: dict


@dataclass(frozen=True)
class SurfaceFaces:
    """The external solid faces of one plane, as four FE rows each in the Abaqus order of the face."""
    element_ids: tuple  # "INSTANCE:label" of the solid element
    face_ids: tuple  # Abaqus face identifier, "S1" ... "S6"
    types: tuple
    rows: tuple


def _keyword(line: str) -> tuple:
    parts = [p.strip() for p in line[1:].split(",")]
    options = {}
    for part in parts[1:]:
        if not part:
            continue
        key, _sep, value = part.partition("=")
        options[key.strip().lower()] = value.strip().strip('"')
    return parts[0].strip().lower(), options


def _numbers(line: str) -> list:
    return [v.strip() for v in line.split(",") if v.strip()]


def parse_inp(text: str, source: str = "<text>", solids: bool = False) -> ShellModel:
    """The shell elements and nodes of an INP's text, in global coordinates; with ``solids`` the elements of a single
    C3D8, C3D8R or C3D8I plate instead (see the module text)."""
    table = SOLID_NODES if solids else SHELL_NODES
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    parts: dict = {}  # part name (upper) -> {"nodes": {label: xyz}, "elements": [(label, type, nodes)]}
    flat = {"nodes": {}, "elements": []}
    instances: list = []  # (name, part, translation, own mesh)
    other: Counter = Counter()
    current = flat  # where *Node / *Element data go
    block = None  # ("node",) or ("element", type, nodes per element) or ("instance",)
    in_part = in_instance = False
    pending: list = []
    instance_lines = 0
    seen_part = False

    def flush_element(values: list) -> None:
        kind, count = block[1], block[2]
        if len(values) != count + 1:
            raise InpRefused(f"Element {values[:1]} of type {kind} has {len(values) - 1} nodes, not {count}.")
        current["elements"].append((int(values[0]), kind, tuple(int(v) for v in values[1:])))

    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("**"):
            continue
        if line.startswith("*"):
            if pending:
                raise InpRefused(f"Line {number}: an element data line ends with a comma before a keyword.")
            name, options = _keyword(line)
            block = None
            if name in _REFUSED_KEYWORDS:
                raise InpRefused(f"Line {number}: *{name} is not supported by this reader (the coordinates or "
                                 "connectivity read here would not be the model's).")
            if "input" in options and name in ("node", "element"):
                raise InpRefused(f"Line {number}: *{name} with input= reads another file; not supported.")
            if name == "part":
                seen_part, in_part = True, True
                key = options.get("name", "").upper()
                if not key or key in parts:
                    raise InpRefused(f"Line {number}: a part needs a unique name.")
                current = parts[key] = {"nodes": {}, "elements": []}
            elif name == "end part":
                in_part, current = False, flat
            elif name == "instance":
                in_instance, instance_lines = True, 0
                key = options.get("name", "").upper()
                if not key or any(key == item[0] for item in instances):
                    raise InpRefused(f"Line {number}: an instance needs a unique name.")
                own = {"nodes": {}, "elements": []}
                instances.append([key, options.get("part", "").upper(), np.zeros(3), own])
                current, block = own, ("instance",)
            elif name == "end instance":
                in_instance, current = False, flat
            elif name == "node":
                if "system" in options:
                    raise InpRefused(f"Line {number}: *Node with system= is not supported.")
                if not (in_part or in_instance) and seen_part:
                    current = flat  # assembly-level nodes (reference points): kept apart, never shells
                block = ("node",)
            elif name == "element":
                kind = options.get("type", "").upper()
                block = ("element", kind, table.get(kind))
            continue
        if block is None:
            continue
        if block[0] == "instance":
            instance_lines += 1
            values = [float(v) for v in _numbers(line)]
            if instance_lines == 1 and len(values) == 3:
                instances[-1][2] = np.array(values)
            else:
                raise InpRefused(f"Instance {instances[-1][0]} is rotated or has an unreadable transform line; "
                                 "only a translation is supported.")
        elif block[0] == "node":
            values = _numbers(line)
            label = int(values[0])
            xyz = [float(v) for v in values[1:4]] + [0.0] * (3 - len(values[1:4]))
            if label in current["nodes"]:
                raise InpRefused(f"Line {number}: node {label} is defined twice.")
            current["nodes"][label] = tuple(xyz)
        elif block[0] == "element":
            if block[2] is None:
                if not pending:  # a new element of a type left out (its data may run over several lines)
                    other[block[1] or "?"] += 1
                pending = [True] if line.endswith(",") else []
                continue
            values = pending + _numbers(line)
            if line.endswith(","):
                pending = values
                continue
            pending = []
            flush_element(values)
    if pending:
        raise InpRefused("The file ends inside an element data line.")

    meshes: list = []  # (instance, translation, mesh)
    if seen_part:
        if not instances:
            raise InpRefused("The file defines parts but no assembly instance, so it names no instance of the output "
                             "database; not supported.")
        for key, part, translation, own in instances:
            mesh = parts.get(part)
            if mesh is None and part:
                raise InpRefused(f"Instance {key} names part {part}, which the file does not define.")
            for source_mesh in ([mesh] if mesh else []) + [own]:
                meshes.append((key, translation, source_mesh))
        if flat["elements"]:
            raise InpRefused("The file defines elements outside parts and instances; not supported with parts.")
    else:
        if instances:
            raise InpRefused("The file has instances but no parts; not supported.")
        meshes.append((FLAT_INSTANCE, np.zeros(3), flat))

    nodes: dict = {}
    elements: list = []
    for key, translation, mesh in meshes:
        for label, xyz in mesh["nodes"].items():
            if (key, label) in nodes:
                raise InpRefused(f"Node {label} of instance {key} is defined twice.")
            nodes[(key, label)] = tuple((np.asarray(xyz) + translation).tolist())
        for label, kind, element_nodes in mesh["elements"]:
            elements.append(ShellElement(key, label, kind, element_nodes))
    ids = [e.id for e in elements]
    if len(set(ids)) != len(ids):
        raise InpRefused("An element label is used twice in one instance.")
    for element in elements:
        for label in element.nodes:
            if (element.instance, label) not in nodes:
                raise InpRefused(f"Element {element.id} names node {label}, which its instance does not define.")
    order = [key for key, _p, _t, _o in instances] if seen_part else [FLAT_INSTANCE]
    types = dict(Counter(e.type for e in elements))
    if not solids:
        if not elements:
            raise InpRefused("The INP holds no S4, S4R, S8R or S8R5 element.")
        return ShellModel(source, sha, nodes, tuple(elements), types, dict(other), tuple(order))
    if not elements:
        raise InpRefused("The INP holds no C3D8, C3D8R or C3D8I element.")
    if other:
        raise InpRefused("The INP holds element types other than C3D8, C3D8R and C3D8I ("
                         + ", ".join(f"{k} {v}" for k, v in other.items()) + "); only a single solid plate of these "
                         "elements is supported.")
    holding = {e.instance for e in elements}
    if len(holding) != 1:
        raise InpRefused(f"Solid elements are in {len(holding)} instances; only a single solid plate (one instance) "
                         "is supported, not a sandwich or an assembly.")
    return ShellModel(source, sha, nodes, tuple(elements), {}, {}, tuple(order), "solid", types)


def read_inp(path, solids: bool = False) -> ShellModel:
    """Read one INP the caller named; the file is not changed."""
    path = Path(path)
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")  # a non-UTF-8 comment or name; numbers are ASCII either way
    return replace(parse_inp(text, path.name, solids), sha256=hashlib.sha256(data).hexdigest())


def match_package(model: ShellModel, fe_node_ids: Sequence, fe_xyz) -> MatchedShells:
    """The model's shell elements on rows of the extracted FE data, or InpRefused with the first difference found."""
    fe_xyz = np.asarray(fe_xyz, dtype=float)
    rows: dict = {}
    for row, node_id in enumerate(fe_node_ids):
        instance, _sep, label = str(node_id).rpartition(":")
        try:
            key = (instance.upper(), int(label))
        except ValueError as error:
            raise InpRefused(f"FE node {node_id!r} is not of the form INSTANCE:label.") from error
        if key in rows:
            raise InpRefused(f"FE node {node_id!r} occurs twice when instance names are compared without case.")
        rows[key] = row
    shell_instances = sorted({e.instance for e in model.elements})
    if model.kind == "solid":
        extra = {name for (name, _label) in rows} - set(shell_instances)
        if extra:
            raise InpRefused(f"The extracted FE data hold instance(s) {', '.join(sorted(extra))} that the INP's solid "
                             "plate does not; not the same single-plate model.")
    scale = max(1.0, float(np.abs(fe_xyz).max()) if fe_xyz.size else 1.0)
    tolerance = COORDINATE_ROUNDOFF * scale
    worst = 0.0
    for instance in shell_instances:
        inp_labels = {label for (name, label) in model.nodes if name == instance}
        fe_labels = {label for (name, label) in rows if name == instance}
        if not fe_labels:
            raise InpRefused(f"Instance {instance} of the INP is not in the extracted FE data.")
        if inp_labels != fe_labels:
            missing, extra = len(inp_labels - fe_labels), len(fe_labels - inp_labels)
            raise InpRefused(f"Instance {instance}: the INP and the FE data hold different node labels "
                             f"({missing} only in the INP, {extra} only in the FE data).")
        labels = sorted(inp_labels)
        inp = np.array([model.nodes[(instance, label)] for label in labels])
        fe = fe_xyz[[rows[(instance, label)] for label in labels]]
        gap = float(np.abs(inp - fe).max())
        worst = max(worst, gap)
        if gap > tolerance:
            raise InpRefused(f"Instance {instance}: an INP node is {gap:.3g} from the FE node of the same label "
                             f"(round-off allowance {tolerance:.3g}); the INP is not the extracted model.")
    element_rows = tuple(tuple(rows[(e.instance, label)] for label in e.nodes) for e in model.elements)
    ids = tuple(e.id for e in model.elements)
    if model.kind == "solid":
        _check_bricks(ids, element_rows, fe_xyz)
        info = {"inp": model.source, "inp_sha256": model.sha256, "solid_types": dict(model.solid_types),
                "solid_instances": tuple(shell_instances), "solid_elements": len(model.elements),
                "largest_coordinate_difference": worst, "coordinate_allowance": tolerance,
                "limitation": TOPOLOGY_LIMITATION}
        if "C3D8I" in model.solid_types:
            info["incompatible_modes"] = C3D8I_LIMITATION
        return MatchedShells(ids, tuple(e.type for e in model.elements), element_rows, info)
    info = {"inp": model.source, "inp_sha256": model.sha256, "shell_types": dict(model.shell_types),
            "other_types_left_out": dict(model.other_types), "shell_instances": tuple(shell_instances),
            "shell_elements": len(model.elements), "largest_coordinate_difference": worst,
            "coordinate_allowance": tolerance, "limitation": TOPOLOGY_LIMITATION}
    return MatchedShells(ids, tuple(e.type for e in model.elements), element_rows, info)


def _check_bricks(ids: tuple, element_rows: tuple, fe_xyz: np.ndarray) -> None:
    """Every brick keeps a positive Jacobian, clear of zero, at its corners and centre (Abaqus node order gives a
    positive volume); a negative one everywhere is an inverted element, a mixed or vanishing one a distorted or
    degenerate element."""
    for element_id, element in zip(ids, element_rows):
        if len(set(element)) != 8:
            raise InpRefused(f"Element {element_id} repeats a node (a collapsed element is not supported).")
    c = fe_xyz[np.array(element_rows)]  # elements x 8 x 3
    samples = np.vstack([_HEX_NATURAL, np.zeros((1, 3))])
    dets = np.empty((len(c), len(samples)))
    for s, (xi, eta, zeta) in enumerate(samples):
        a, b, g = _HEX_NATURAL.T
        d = np.stack([0.125 * a * (1 + b * eta) * (1 + g * zeta), 0.125 * b * (1 + a * xi) * (1 + g * zeta),
                      0.125 * g * (1 + a * xi) * (1 + b * eta)])  # 3 x 8: dN/d(xi, eta, zeta)
        dets[:, s] = np.linalg.det(np.einsum("kn,enj->ekj", d, c))
    size = c.max(axis=1) - c.min(axis=1)
    floor = (JACOBIAN_ROUNDOFF * size.prod(axis=1))[:, None]
    inverted = (dets < -floor).all(axis=1)
    bad = ~((dets > floor).all(axis=1)) & ~inverted
    if inverted.any():
        raise InpRefused(f"Element {ids[int(np.flatnonzero(inverted)[0])]} is inverted (negative volume: its nodes are "
                         "not in the Abaqus order).")
    if bad.any():
        raise InpRefused(f"Element {ids[int(np.flatnonzero(bad)[0])]} is distorted or degenerate (its Jacobian changes "
                         "sign or vanishes).")


def external_faces(matched: MatchedShells, fe_xyz, plane_z: float, flat: float, outward: float) -> SurfaceFaces:
    """The external faces of the solid elements on the plane z = ``plane_z`` (within ``flat``) whose outward normal is
    ``outward`` * Z, or InpRefused. Uses the connectivity and the FE coordinates; no Abaqus face number is assumed."""
    fe_xyz = np.asarray(fe_xyz, dtype=float)
    shared: Counter = Counter()
    for element in matched.rows:
        for local in HEX_FACES.values():
            shared[frozenset(element[k] for k in local)] += 1
    if shared and max(shared.values()) > 2:
        raise InpRefused("A solid face is shared by more than two elements (non-manifold topology).")
    on = np.abs(fe_xyz[:, 2] - plane_z) <= flat
    ids, faces, types, quads = [], [], [], []
    for element_id, kind, element in zip(matched.element_ids, matched.types, matched.rows):
        flags = on[list(element)]
        if not flags.any():
            continue
        for face, local in HEX_FACES.items():
            corners = [element[k] for k in local]
            count = int(flags[list(local)].sum())
            if count == 3:
                raise InpRefused(f"Face {face} of element {element_id} lies partly on the plane z = {plane_z:g}: the "
                                 "surface is not planar.")
            if count != 4:
                continue
            if shared[frozenset(corners)] != 1:
                raise InpRefused(f"Face {face} of element {element_id} on the plane z = {plane_z:g} is shared with "
                                 "another element: an internal face, not the external surface.")
            rest = [element[k] for k in range(8) if k not in local]
            if not (outward * (fe_xyz[rest, 2] - plane_z) < -flat).all():
                raise InpRefused(f"Element {element_id} does not lie on the inner side of its face {face} on the plane "
                                 f"z = {plane_z:g}.")
            p = fe_xyz[corners]
            normal_z = float(np.cross(p[2] - p[0], p[3] - p[1])[2])  # Abaqus face order turns about the inward normal
            if not outward * normal_z < 0.0:
                raise InpRefused(f"Face {face} of element {element_id} has no valid outward orientation on the plane "
                                 f"z = {plane_z:g}.")
            ids.append(element_id)
            faces.append(face)
            types.append(kind)
            quads.append(tuple(corners))
    if not quads:
        raise InpRefused(f"No external C3D8, C3D8R or C3D8I face lies on the plane z = {plane_z:g}.")
    covered = {row for quad in quads for row in quad}
    loose = int(on.sum()) - len(covered & set(np.flatnonzero(on).tolist()))
    if loose:
        raise InpRefused(f"{loose} FE nodes on the plane z = {plane_z:g} belong to no external solid face: the surface "
                         "is not completely covered by supported faces.")
    return SurfaceFaces(tuple(ids), tuple(faces), tuple(types), tuple(quads))


__all__ = ["C3D8I_LIMITATION", "COORDINATE_ROUNDOFF", "FLAT_INSTANCE", "HEX_FACES", "InpRefused", "MatchedShells",
           "SHELL_NODES", "SOLID_NODES", "ShellElement", "ShellModel", "SurfaceFaces", "TOPOLOGY_LIMITATION",
           "external_faces", "match_package", "parse_inp", "read_inp"]
