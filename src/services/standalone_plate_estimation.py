"""PLATE-DIRECT-ESTIMATION-01: bending stiffness of a standalone rectangular plate from measured frequencies (no Qt).

A small adapter. There is no Abaqus, no INP, no ODB and no registration in this route: the user gives a curve-fitted
experimental modal set and enters the plate (length, width, thickness, mass and a fixed Poisson ratio, each with its
provenance). Everything numerical is an existing service:

* the forward model is the Kirchhoff-Ritz free plate of ``plate_ritz_forward``;
* the fit is ``research_frequency_tuning.run_tuning`` on frequencies only, under ONE explicit record -> Ritz rank
  hypothesis with FIT / HOLDOUT / EXCLUDED roles that the user fixes before the fit;
* the stiffness conversion and the declared plate are those of ``registered_ritz_estimation``;
* the input sensitivities and ranges are ``registered_ritz_uncertainty.run_uncertainty`` with this route's fit.

What this route cannot have is a mode identity. No measured shape is compared with a Ritz shape, because nothing here
establishes where the measurement points lie on the plate. Every result is therefore a FREQUENCY-ONLY DIAGNOSTIC
HYPOTHESIS: it is never presented as a verified or numerically supported estimate, whatever the residuals are.

A frequency-only fit often has several minima (the rank order of the Ritz modes changes during the search). The tuning
service then reports ``STARTS_DISAGREE`` and issues no candidate; that rule is unchanged. This route lists EVERY minimum
that was reached, with its FIT and HOLDOUT residuals and its stiffnesses, as competing hypotheses. None is chosen, and
the input assessment (which needs one estimate) stays unavailable for such a result.

D11, D22 and D66 are the primary numbers (the frequencies fix D / surface mass; the thickness is not needed for them).
Ex, Ey and Gxy follow from D only through the declared thickness (E ~ h^-3 with the measured mass held) and are named by
the plate's EDGE axes: x along the length, y along the width. No material axis 1 is named.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Mapping, Optional, Sequence

import numpy as np

from domain.plate_material_problem import PlateForwardRefusal
from services import registered_ritz_estimation as rre
from services import registered_ritz_uncertainty as rru
from services import research_frequency_tuning as rft

SCHEMA = "standalone-plate-estimation/1"
EXPORT_KEY = "standalone_plate_estimation"
LABEL = ("STANDALONE_PLATE_FREQUENCY_ONLY_DIAGNOSTIC_HYPOTHESIS — NO_PHYSICAL_POINT_MAPPING — NOT_A_VERIFIED_ESTIMATE — "
         "NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
FREQUENCY_ONLY, NO_ESTIMATE = "FREQUENCY_ONLY_DIAGNOSTIC_HYPOTHESIS", rre.NO_ESTIMATE
COMPETING = "COMPETING_FREQUENCY_ONLY_HYPOTHESES"  # several minima: every one is listed, none is chosen
SHOWN_STATUSES = (rft.SUPPORTED, rft.MIRROR, rft.STARTS_DISAGREE)  # the optimizer statuses with numbers to show
PLATE_AXIS_VALUES, WITHHELD = "CONDITIONAL_PLATE_AXIS_VALUES", "WITHHELD"
UNRESOLVED = "UNRESOLVED_FREQUENCY_RANK_ONLY"
# PLATE-DIRECT-TRACKED-FIT-01: a fit that follows the Ritz branches the user fixed after a shape review. It is still a
# diagnostic hypothesis: the point mapping is declared (or carried over), never verified, and a MAC is not an identity.
LABEL_TRACKED = ("STANDALONE_PLATE_SHAPE_TRACKED_DIAGNOSTIC_HYPOTHESIS — POINT_MAPPING_DECLARED_NOT_VERIFIED — "
                 "NO_MODE_IDENTITY_ESTABLISHED — NOT_A_VERIFIED_ESTIMATE — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
SHAPE_TRACKED = "SHAPE_TRACKED_DIAGNOSTIC_HYPOTHESIS"
COMPETING_TRACKED = "COMPETING_SHAPE_TRACKED_HYPOTHESES"  # several minima under the same fixed branches: none is chosen
BRANCH_FIXED = "BRANCH_FIXED_BY_THE_USER_AFTER_SHAPE_REVIEW_NOT_AN_IDENTITY"
NOT_AN_IDENTITY = ("A MAC, also a unique best MAC, shows that two shapes are alike on the measured DOFs under the declared "
                   "point mapping and this Ritz model. It does not prove which mode a record is.")
INPUT_CATEGORIES = (rre.MEASURED, rre.DECLARED)  # there is no FE model to import a value from
NEUTRAL_REFERENCE = (rft.REFERENCE_MPA, rft.REFERENCE_MPA, rft.REFERENCE_MPA)  # for the "before" column only
NO_MAPPING = ("No independently established physical point mapping: no measured shape was compared with a Ritz shape, "
              "so every record -> Ritz mode correspondence is a hypothesis and no mode identity is established.")
ASSUMPTIONS = rre.ASSUMPTIONS[:4] + (
    "Each measured record is compared with the Ritz rank fixed by the user before the fit, by frequency only. No "
    "shape is compared: a missing, extra or exchanged mode cannot be seen by this route.",
    "Ex, Ey and Gxy are values along the plate's edges (x = length a, y = width b) of one homogeneous layer of the "
    "declared thickness. Whether an edge is a material axis is not known here.",
)
VALIDITY_TEXT = ("NOT ESTABLISHED. This is a frequency-only diagnostic hypothesis: a converged optimizer and small FIT and "
                 "HOLDOUT residuals do not verify the correspondence, the model or any material property. The values are "
                 "conditional on the entered plate, the fixed rank hypothesis and the Kirchhoff-Ritz model.")
CORRESPONDENCE_STATEMENT = ("UNVERIFIED CORRESPONDENCE HYPOTHESIS, fixed by the user before the fit: records are matched "
                            "to Ritz modes by frequency rank only. " + NO_MAPPING)
TRACKED_STATEMENT = ("CORRESPONDENCE FIXED BY THE USER AFTER A SHAPE REVIEW: each record is compared with the Ritz branch "
                     "that had its fixed rank at the reference constants, and the fit followed those branches by Ritz shape "
                     "(not by frequency rank). The measured shapes took no part in the fit, which minimized frequency "
                     "residuals only. The point mapping is declared by the user and not verified. " + NOT_AN_IDENTITY)
TRACKED_ASSUMPTIONS = rre.ASSUMPTIONS[:4] + (
    "The measurement points lie where the chosen document places them, in the plate frame the user states; the program "
    "verifies no position. Coordinates of another session are a conditional carryover.",
    "Each measured record is compared with the Ritz branch fixed by the user after the shape review; no pairing is made "
    "by frequency agreement, by MAC or by the fit, and no record is excluded by the program.",
    "Ex, Ey and Gxy are values along the plate's edges (x = length a, y = width b) of one homogeneous layer of the "
    "declared thickness. Whether an edge is a material axis is not known here.",
)
TRACKED_VALIDITY = ("NOT ESTABLISHED. This is a shape-tracked diagnostic hypothesis: followed branches, small residuals and "
                    "high MAC values do not verify the point mapping, the correspondence, the model or any material "
                    "property. The values are conditional on the entered plate, the declared point mapping, the fixed "
                    "correspondence and the Kirchhoff-Ritz model.")


@dataclass(frozen=True)
class PlateShapes:
    """PLATE-DIRECT-SHAPE-REVIEW-01: the measured shapes of the records at their measured DOFs, as read. No position on
    the plate belongs to them: that comes only from a point-coordinate document and the user's statements."""

    point_ids: tuple  # one per measured DOF: the point id as text
    components: tuple  # one per measured DOF: "x", "y" or "z", the experimental component that was measured
    values: np.ndarray  # (records, DOFs), complex as read
    identity: str

    @property
    def labels(self) -> tuple:
        return tuple(f"{point}:{component}" for point, component in zip(self.point_ids, self.components))

    @property
    def point_count(self) -> int:
        return len(set(self.point_ids))


@dataclass(frozen=True)
class PlateModalSet:
    """The curve-fitted records of one experimental file: numbers and frequencies, and the measured shapes when the file
    gives them with explicit measured DOFs. It carries no registration."""

    source: dict  # experimental_file, experimental_path, experimental_sha256, experimental_size, modal_set_title, ...
    records: tuple  # (record number as read, Hz)
    identity: str
    shapes: Optional[PlateShapes] = None  # None: frequency-only diagnostics remain available
    shapes_problem: str = ""  # why the file's shapes cannot be compared, when they cannot
    geometry: Optional["EmbeddedGeometry"] = None  # GUI-PREVIEW-R2: the measurement points of the file, in its own frame
    geometry_problem: str = ""  # what is missing, when the file gives none that can be used

    @property
    def ambiguous(self) -> dict:
        """{record: reason} of the records the importer could not classify as modes for certain. They stay in the set; no one of
        them enters a FIT unless the user puts it there."""
        return {int(record): str(reason) for record, kind, _identity, reason in self.source.get("records_read", ()) if kind == AMBIGUOUS_RECORD}

    registration = {}  # no physical registration exists in this route
    pairs = ()
    labels = ()


def _point_key(value) -> str:
    """A point id as text: whole numbers without a decimal part, so that 12, 12.0 and "12" name the same point."""
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and math.isfinite(value) and value == int(value):
        return str(int(value))
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        return text
    return str(int(number)) if math.isfinite(number) and number == int(number) else text


def plate_shapes(modes: Sequence) -> PlateShapes:
    """The measured DOFs of the records, by the registered route's own rules: an explicit measured-DOF mask, the same
    points and the same mask in every record, a finite value at every measured DOF. Nothing is assumed or completed."""
    modes = list(modes)
    if not modes:
        raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, "The modal set holds no record with a shape.")
    reference = np.asarray(modes[0].node_ids, dtype=object)
    masks = []
    for mode in modes:
        explicit = rre._explicit_measurement_mask(mode)
        if explicit is None:
            raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT,
                                        f"Record {mode.number} has no explicit measured-DOF mask: its measured directions "
                                        "are not known, and none is assumed.")
        if len(mode.node_ids) != len(reference) or any(str(a) != str(b) for a, b in zip(mode.node_ids, reference)):
            raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, f"Record {mode.number} is not given on the same points "
                                                                     f"as record {modes[0].number}.")
        masks.append(np.asarray(explicit, dtype=bool))
    if any(not np.array_equal(mask, masks[0]) for mask in masks[1:]):
        raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, "The measured DOFs differ between the records of the set.")
    rows, columns = np.nonzero(masks[0])
    if not rows.size:
        raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, "The modal set has no measured DOF.")
    values = np.array([rre._vectors_on_nodes(mode, reference)[rows, columns] for mode in modes])
    if not (np.all(np.isfinite(values.real)) and np.all(np.isfinite(values.imag))):
        raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, "A record has no value at a measured DOF.")
    points = tuple(_point_key(reference[row]) for row in rows)
    components = tuple("xyz"[column] for column in columns)
    if len(set(zip(points, components))) != len(points):
        raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, "A measurement point is given more than once in the file.")
    numbers = [int(mode.number) for mode in modes]
    return PlateShapes(points, components, values, rre._digest(numbers, points, components, values))


PHYSICAL_RECORD, AMBIGUOUS_RECORD = "physical", "ambiguous"  # the importer's own classes of a record that is kept


def _records_read(modes: Sequence) -> list:
    """[[record, class, source identity, reason]] as the importer classified them; [] when it did not. An unconfirmed FRF peak is
    no mode and refuses the set."""
    rows = []
    for mode in modes:
        facts = getattr(mode, "metadata", None) or {}
        if "frf" in f"{facts.get('source', '')} {facts.get('mode_source', '')}".lower() or facts.get("provisional"):
            raise rre.EstimationRefused(rre.INVALID_INPUT, f"Record {mode.number} is an unconfirmed FRF peak, not a curve-fitted mode. "
                                                           "Peaks are never used in an estimation.")
        if facts.get("record_classification"):
            rows.append([int(mode.number), str(facts["record_classification"]), str(facts.get("dataset_55_record_id", "")),
                         str(facts.get("record_classification_reason", ""))])
    return rows


def repeated_records(pset: PlateModalSet) -> list:
    """[(record, the earlier record it may repeat, MAC)]: records close in frequency, by the comparator's own close-mode rule,
    whose measured shapes are one shape at the tracking level. They may be one mode picked twice; nothing is removed."""
    if pset.shapes is None:
        return []
    ordered = sorted(range(len(pset.records)), key=lambda k: (pset.records[k][1], pset.records[k][0]))
    found = []
    for group in rre._close_groups([pset.records[k][1] for k in ordered]):
        members = [ordered[rank - 1] for rank in group]
        for at, later in enumerate(members):
            for earlier in members[:at]:
                value = rre.modal_assurance_criterion(pset.shapes.values[earlier], pset.shapes.values[later])
                if value is not None and math.isfinite(value) and value >= rre.TRACKING_MINIMUM_MAC:
                    found.append((pset.records[later][0], pset.records[earlier][0], float(value)))
                    break
    return found


def modal_set(*, experimental_file: str, experimental_path: str = "", experimental_sha256: str, experimental_size: int = 0,
              modal_set_title: str = "", records: Sequence, other_fitted_sets: Sequence[str] = (),
              modes: Optional[Sequence] = None, metadata: Optional[Mapping] = None,
              fitted_sets: Sequence[str] = (), fitted_set_index: int = 0) -> PlateModalSet:
    """The records as read. Refused: no record, a repeated record number, a frequency that is not positive and finite,
    a file without a content identity.

    ``modes`` (PLATE-DIRECT-SHAPE-REVIEW-01): the importer's mode objects of the same records. Their measured shapes
    are kept when they can be compared; when they cannot, the reason is kept instead and the set stays usable for the
    frequency-only route. The identity of the set (numbers and frequencies) does not depend on them. ``metadata``: the
    importer's metadata of the file, for the unit of the measurement points it holds."""
    if not str(experimental_sha256).strip():
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The experimental file has no content identity (it changed while "
                                                       "it was read, or could not be read again). Choose it again.")
    try:
        rows = tuple((int(record), float(hz)) for record, hz in records)
    except (TypeError, ValueError):
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The modal set holds a record without a number or a frequency.") from None
    if not rows:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The modal set holds no curve-fitted record.")
    numbers = [record for record, _hz in rows]
    if len(set(numbers)) != len(numbers):
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The modal set holds a record number more than once.")
    bad = [record for record, hz in rows if not math.isfinite(hz) or hz <= 0.0]
    if bad:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "Record(s) " + ", ".join(map(str, bad)) + " have no positive, "
                                                       "finite frequency.")
    source = {"experimental_file": str(experimental_file), "experimental_path": str(experimental_path),
              "experimental_sha256": str(experimental_sha256), "experimental_size": int(experimental_size),
              "modal_set_title": str(modal_set_title), "other_fitted_sets": [str(title) for title in other_fitted_sets]}
    if len(fitted_sets) > 1:  # several processings of one test: which one was taken is part of the source
        source.update(fitted_sets=[str(title) for title in fitted_sets], fitted_set_index=int(fitted_set_index))
    identity = rre._digest(source, rows)  # the numbers and the file; how a record was classified is kept beside it
    read = _records_read(modes or ())
    if read:
        source["records_read"] = read
    shapes, problem = None, ""
    if modes is not None:
        try:
            if [int(mode.number) for mode in modes] != numbers:
                raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, "The shapes are not those of the records read.")
            shapes = plate_shapes(modes)
        except rre.EstimationRefused as refusal:
            problem = str(refusal)
        except (AttributeError, TypeError, ValueError, IndexError) as error:
            problem = f"The shapes of the file could not be read as measured DOFs ({type(error).__name__}: {error})."
    try:
        geometry, missing = embedded_geometry(modes or (), metadata)
    except (AttributeError, TypeError, ValueError, IndexError) as error:
        geometry, missing = None, f"The measurement points of the file could not be read ({type(error).__name__}: {error})."
    return PlateModalSet(source, rows, identity, shapes, problem, geometry, missing)


def plate_problems(plate: rre.Plate) -> list:
    """The declared plate's problems for this route: those of the registered route, and no value 'from the FE model'."""
    problems = rre.plate_problems(plate)
    if any(category == rre.IMPORTED_FE for category in plate.categories):
        problems.append("There is no FE model in the standalone route: state each value as measured or as a declared "
                        "assumption.")
    if plate.material_axis:
        problems.append("The standalone route names no material axis: the constants are given along the plate edges.")
    return problems


def check_request(pset: PlateModalSet, plate: rre.Plate, request: rft.TuningRequest) -> rft.AbaqusPlateInputs:
    """Every refusal, before anything is solved. Returns the plate in the tuning service's form."""
    problems = plate_problems(plate)
    if problems:
        raise rre.EstimationRefused(rre.INVALID_INPUT, " ".join(problems))
    inputs = rre.plate_inputs(plate)
    if {o.record for o in request.observations} != {record for record, _hz in pset.records}:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The correspondence does not name exactly the records of the modal set.")
    rft.validate_correspondence(request.observations)
    names = rft.PARAMETERIZATIONS[request.parameterization]
    if len(request.fit_rows()) <= len(names):
        raise rre.EstimationRefused(rre.INVALID_INPUT, f"{len(request.fit_rows())} FIT frequencies cannot determine "
                                                       f"{len(names)} parameters; keep more than {len(names)} in the fit.")
    if request.parameterization == rft.TIED and inputs.E1 != inputs.E2:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The form E1 = E2 needs equal reference E1 and E2; enter equal "
                                                       "values, leave the reference empty or choose the three-parameter form.")
    if not request.search_factor > 1.0:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The search range factor must exceed 1.")
    unusable = rft.search_problems(request, plate.nu12)  # ORTHOTROPIC-ESTIMATION-R2: the stated start and ranges
    if unusable:
        raise rre.EstimationRefused(rre.INVALID_INPUT, " ".join(unusable))
    return inputs


def _surrogate(inputs: rft.AbaqusPlateInputs, request: rft.TuningRequest) -> rft.Surrogate:
    included = [o for o in request.observations if o.role in (rft.FIT, rft.HOLDOUT)]
    return rft.Surrogate(inputs, request.degree, max(max(o.surrogate_rank for o in included) + 4, 12))


# ------------------------------------------------------------------------- PLATE-DIRECT-SHAPE-REVIEW-01: the shape review
#
# A measured shape can be compared with a Ritz shape only when the measurement points have a position on the plate. This
# route holds no registration, so the positions come from ONE document that the user chooses (point id, x, y in the
# plate frame) together with the user's statements about it. The program checks what can be checked without a
# threshold of its own: every measured point is in the document once, every position is finite and inside the entered
# rectangle, and the measured component is one and the same. It verifies nothing else. Coordinates recorded in another
# session are a CONDITIONAL CARRYOVER and are named so in every output. No orientation, mirror or offset is tried, no
# pair is made and no record is excluded: the review is a diagnostic at DECLARED reference constants.

SHAPE_SCHEMA = "standalone-plate-shape-review/1"
SHAPE_LABEL = ("STANDALONE_PLATE_SHAPE_REVIEW — DIAGNOSTIC_AT_DECLARED_REFERENCE_CONSTANTS — POINT_MAPPING_DECLARED_NOT_VERIFIED "
               "— NO_PAIRING — NOT_A_REGISTRATION — NOT_PRODUCTION_AUTO_ID")
MAPPING_REQUIRED = "POINT_MAPPING_REQUIRED"
MAPPING_DECLARED = "DECLARED_POINT_COORDINATES_OF_THE_SAME_SESSION_NOT_VERIFIED_BY_THE_PROGRAM"
MAPPING_CONDITIONAL = "CONDITIONAL_CARRYOVER_OF_POINT_COORDINATES_FROM_ANOTHER_SESSION_NOT_VERIFIED"
FRAME_TEXT = ("origin at one corner of the plate, x along the length a, y along the width b, both in mm, seen from the "
              "measured side")
_ID_KEYS, _XY_KEYS, _PLATE_KEYS = ("point_ids", "unv_node_ids"), ("xy_mm", "scan_points_panel_mm"), ("plate_mm",
                                                                                                      "panel_dimensions_mm")


@dataclass(frozen=True)
class PointMapping:
    """The point coordinates of one document, as written. It states positions; it is not a registration."""

    source: dict  # file, path, sha256, size, schema, document_status, document_sources
    point_ids: tuple
    xy_mm: np.ndarray  # (points, 2)
    document_plate_mm: Optional[tuple]  # the plate plan the document states, when it states one
    identity: str


@dataclass(frozen=True)
class MappingStatement:
    """What the user states about the document. Nothing has a default that could pass for a statement."""

    evidence: str = ""  # where the coordinates come from (the independent record)
    frame_stated: bool = False  # the coordinates are in the plate frame of FRAME_TEXT
    normal_stated: bool = False  # the measured component is the motion normal to the plate
    same_session: bool = False  # recorded in the session of this modal file; otherwise a conditional carryover
    carryover_basis: str = ""  # on what the carryover from another session rests (needed when not the same session)

    @property
    def status(self) -> str:
        return MAPPING_DECLARED if self.same_session else MAPPING_CONDITIONAL


def point_coordinates(document, *, file: str, path: str = "", sha256: str, size: int = 0) -> PointMapping:
    """The coordinates of a document: a mapping with point ids and their x, y in mm (``point_ids`` / ``xy_mm``, or the
    corrected scan reconstruction's ``unv_node_ids`` / ``scan_points_panel_mm``), or rows of (id, x, y). Refused: a
    missing part, unequal counts, a repeated id, a value that is not a finite number, a file without an identity."""

    def refuse(text: str):
        raise rre.EstimationRefused(rre.INVALID_INPUT, f"The point-coordinate document {file} is not usable: {text}")

    if not str(sha256).strip():
        refuse("it has no content identity (it changed while it was read, or could not be read again).")
    info = {"schema": "", "document_status": "", "document_sources": ""}
    plate_mm = None
    if isinstance(document, Mapping):
        ids = next((document[key] for key in _ID_KEYS if key in document), None)
        xy = next((document[key] for key in _XY_KEYS if key in document), None)
        if ids is None or xy is None:
            refuse("it needs the point ids (" + " or ".join(_ID_KEYS) + ") and their x, y in mm (" + " or ".join(_XY_KEYS) + ").")
        plate_mm = next((document[key] for key in _PLATE_KEYS if key in document), None)
        info["schema"] = str(document.get("schema", ""))
        info["document_status"] = str(document.get("status", ""))
        sources = document.get("sources")
        if isinstance(sources, Mapping):
            info["document_sources"] = "; ".join(
                f"{name}: {value.get('file', '')}" for name, value in sources.items()
                if isinstance(value, Mapping) and value.get("file"))
    else:
        rows = list(document)
        ids, xy = [row[0] for row in rows if len(row) >= 3], [row[1:3] for row in rows if len(row) >= 3]
        if len(ids) != len(rows):
            refuse("every row needs a point id, x and y.")
    if isinstance(ids, (str, bytes)) or isinstance(xy, (str, bytes)):
        refuse("the point ids and coordinates must be lists.")
    try:
        keys = tuple(_point_key(value) for value in ids)
        values = np.array([[float(v) for v in row] for row in xy], dtype=float)
    except (TypeError, ValueError):
        refuse("a coordinate is not a number.")
    if not keys:
        refuse("it holds no point.")
    if values.ndim != 2 or values.shape != (len(keys), 2):
        refuse(f"{len(keys)} point ids but coordinates of shape {values.shape}; every point needs exactly x and y.")
    if not np.all(np.isfinite(values)):
        refuse(f"{int(np.sum(~np.all(np.isfinite(values), axis=1)))} point(s) have a coordinate that is not a finite number.")
    repeated = sorted({key for key in keys if keys.count(key) > 1})
    if repeated:
        refuse("point id(s) " + ", ".join(repeated[:8]) + " are given more than once.")
    if plate_mm is not None:
        try:
            plate_mm = tuple(float(v) for v in plate_mm)
        except (TypeError, ValueError):
            refuse("its plate dimensions are not numbers.")
        if len(plate_mm) != 2 or not all(math.isfinite(v) and v > 0.0 for v in plate_mm):
            refuse("its plate dimensions must be two positive numbers (mm).")
    source = {"file": str(file), "path": str(path), "sha256": str(sha256), "size": int(size), **info}
    return PointMapping(source, keys, values, plate_mm, rre._digest(source, keys, values, plate_mm))


# ------------------------------------------------------- GUI-PREVIEW-R2: measurement points kept in the modal file itself
#
# A modal file may hold the coordinates of its measurement points (dataset 15 or 2411). They are the positions in the frame
# of the MEASUREMENT (a scanner, usually with its own origin and axes), not positions on the plate. Which corner of the plate
# is the origin, how the plate lies in that frame, which side was measured and what the measured component is are the user's
# statements. Nothing here compares shapes, so no orientation can be chosen by a MAC.

EMBEDDED = "MEASUREMENT_POINTS_OF_THE_MODAL_FILE_PLACED_BY_THE_USER"
PLANE_ROUNDING = 1.0e-3  # of the scan's extent: a depth that varies more is not one flat plane


@dataclass(frozen=True)
class EmbeddedGeometry:
    """The measurement points of a modal file as written: ids and x, y, z in the file's own unit and frame."""

    point_ids: tuple
    xyz: np.ndarray  # (points, 3), as written
    unit_mm: Optional[float]  # mm in one file unit by the file's own unit record; None when it states none
    unit_text: str  # that record in words
    grid_angle_deg: float  # the direction of the smallest rectangle around the points: a fact of the grid, not of the plate
    identity: str


@dataclass(frozen=True)
class GeometryPlacement:
    """How the plate lies in the frame of the measurement, as the user states it."""

    unit_mm: float  # mm in one file unit
    angle_deg: float  # from the scan's x to the plate's length direction, counterclockwise as the scan shows it
    width_turn: int = 1  # +1: the width direction is a quarter turn counterclockwise from the length direction; -1: clockwise
    corner_mm: Optional[tuple] = None  # the plate's origin corner in the scan frame (mm); None: the grid is stated to be centred

    def text(self) -> str:
        corner = ("the point grid is stated to be centred on the plate" if self.corner_mm is None else
                  f"plate origin corner at scan x {self.corner_mm[0]:g}, y {self.corner_mm[1]:g} mm")
        return (f"{corner}; length direction at {self.angle_deg:g} deg to the scan x axis; width direction a quarter turn "
                f"{'counterclockwise' if self.width_turn > 0 else 'clockwise'} from it; 1 file unit = {self.unit_mm:g} mm")


def _grid_angle(points: np.ndarray) -> float:
    """The direction (deg, -45 to 45) of a side of the smallest rectangle around the points."""
    angles = np.radians(np.arange(-45.0, 45.0, 0.1))
    x = np.outer(np.cos(angles), points[:, 0]) + np.outer(np.sin(angles), points[:, 1])
    y = np.outer(np.cos(angles), points[:, 1]) - np.outer(np.sin(angles), points[:, 0])
    area = np.ptp(x, axis=1) * np.ptp(y, axis=1)
    return round(float(np.degrees(angles[int(np.argmin(area))])), 1) + 0.0


def embedded_geometry(modes: Sequence, metadata: Optional[Mapping] = None) -> tuple:
    """(the measurement points of a modal file or None, exactly what is missing). ``modes`` and ``metadata``: the
    importer's own. Nothing is completed: a file without usable positions gives the reason instead."""
    modes, metadata = list(modes or ()), metadata or {}
    if not modes:
        return None, "The file gives no mode shape, so no measurement point either."
    ids = getattr(modes[0], "node_ids", None)
    xyz = getattr(modes[0], "coordinates", None)
    if ids is None or xyz is None or not len(ids):
        return None, "The file holds no coordinates of its measurement points (no dataset 15 or 2411)."
    xyz = np.asarray(xyz, dtype=float)
    keys = tuple(_point_key(value) for value in ids)
    if xyz.shape != (len(keys), 3) or not np.all(np.isfinite(xyz)):
        return None, metadata.get("missing_coordinates") or "The coordinates of the measurement points in the file are incomplete."
    if len(set(keys)) != len(keys):
        return None, "The file gives a measurement point more than once."
    local = metadata.get("local_coordinate_system_diagnostics") or {}
    if local.get("coordinate_system_dataset_2420_present") or local.get("non_default_coordinate_system_node_entries"):
        return None, ("The points of the file refer to local coordinate systems (dataset 2420). The importer does not "
                      "transform them, so their positions cannot be used.")
    extent = float(max(np.ptp(xyz[:, 0]), np.ptp(xyz[:, 1])))
    if not extent > 0.0 or len(np.unique(xyz[:, :2], axis=0)) != len(xyz):
        return None, "The file gives the same x and y to several measurement points: they are not positions on a plate."
    if np.linalg.matrix_rank(xyz[:, :2] - xyz[:, :2].mean(axis=0)) < 2:
        return None, "The measurement points of the file lie on one line: a plate shape cannot be told on them."
    if float(np.ptp(xyz[:, 2])) > PLANE_ROUNDING * extent:
        return None, (f"The depth z of the points varies by {float(np.ptp(xyz[:, 2])):.4g} file units over a scan of "
                      f"{extent:.4g}: they do not lie in the x-y plane of the file.")
    unit_mm, text = None, "the file states no length unit"
    try:
        factor = float(metadata.get("length_scale"))
        if math.isfinite(factor) and factor > 0.0:
            unit_mm = 1000.0 / factor
            text = f"by the unit record of the file (dataset 164) one length unit is {unit_mm:g} mm"
    except (TypeError, ValueError):
        pass
    return EmbeddedGeometry(keys, xyz, unit_mm, text, _grid_angle(xyz[:, :2]), rre._digest(keys, xyz)), ""


def placed_points(geometry: EmbeddedGeometry, placement: GeometryPlacement, length_mm: float, width_mm: float) -> np.ndarray:
    """(points, 2): the points in the plate frame (mm) under the stated placement."""
    turn = math.radians(placement.angle_deg)
    along = np.array([math.cos(turn), math.sin(turn)])
    across = placement.width_turn * np.array([-math.sin(turn), math.cos(turn)])
    scan = geometry.xyz[:, :2] * placement.unit_mm
    xy = np.column_stack((scan @ along, scan @ across))
    if placement.corner_mm is None:
        middle = 0.5 * (xy.min(axis=0) + xy.max(axis=0))
        return xy - middle + 0.5 * np.array([length_mm, width_mm])
    corner = np.asarray(placement.corner_mm, dtype=float)
    return xy - np.array([corner @ along, corner @ across])


def plate_outline(placement: GeometryPlacement, geometry: EmbeddedGeometry, length_mm: float, width_mm: float) -> np.ndarray:
    """The four corners of the plate in the scan frame (mm), from the origin corner along the length first."""
    turn = math.radians(placement.angle_deg)
    along = np.array([math.cos(turn), math.sin(turn)])
    across = placement.width_turn * np.array([-math.sin(turn), math.cos(turn)])
    scan = geometry.xyz[0, :2] * placement.unit_mm
    first = placed_points(geometry, placement, length_mm, width_mm)[0]
    corner = scan - first[0] * along - first[1] * across
    return np.array([corner, corner + length_mm * along, corner + length_mm * along + width_mm * across,
                     corner + width_mm * across])


def embedded_mapping(pset: PlateModalSet, placement: GeometryPlacement, length_mm: float, width_mm: float) -> PointMapping:
    """The measurement points of the modal file as a point mapping of the shape review. It is the user's placement, with the
    modal file itself as its document; the review checks it like any other document and verifies none of it."""
    if pset.geometry is None:
        raise rre.EstimationRefused(MAPPING_REQUIRED, pset.geometry_problem or "The file holds no measurement points.")
    numbers = [placement.unit_mm, placement.angle_deg, length_mm, width_mm, *(placement.corner_mm or ())]
    if not all(math.isfinite(float(v)) for v in numbers) or not (placement.unit_mm > 0.0 and length_mm > 0.0 and width_mm > 0.0):
        raise rre.EstimationRefused(MAPPING_REQUIRED, "The placement of the measurement points needs finite numbers, a "
                                                      "positive unit and the plate's length and width.")
    if placement.width_turn not in (1, -1):
        raise rre.EstimationRefused(MAPPING_REQUIRED, "State to which side of the length direction the width runs.")
    xy = placed_points(pset.geometry, placement, length_mm, width_mm)
    s = pset.source
    source = {"file": str(s.get("experimental_file", "")), "path": str(s.get("experimental_path", "")),
              "sha256": str(s.get("experimental_sha256", "")), "size": int(s.get("experimental_size", 0) or 0),
              "schema": EMBEDDED, "document_status": "Measurement points of the modal file itself. Placement stated by the "
                                                     "user, not verified: " + placement.text() + ".",
              "document_sources": "", "placement": {"unit_mm": placement.unit_mm, "angle_deg": placement.angle_deg,
                                                    "width_turn": placement.width_turn,
                                                    "corner_mm": None if placement.corner_mm is None else list(placement.corner_mm)}}
    return PointMapping(source, pset.geometry.point_ids, xy, None, rre._digest(source, pset.geometry.identity, xy))


def statement_problems(statement: MappingStatement) -> list:
    problems = []
    if not str(statement.evidence).strip():
        problems.append("State where the point coordinates come from (the independent record of the positions).")
    if not statement.frame_stated:
        problems.append(f"State that the coordinates are in the plate frame ({FRAME_TEXT}).")
    if not statement.normal_stated:
        problems.append("State that the measured component is the motion normal to the plate.")
    if not statement.same_session and not str(statement.carryover_basis).strip():
        problems.append("The coordinates are not stated to be of this modal file's session: state on what their carryover "
                        "from the other session rests (for example the owner's statement that the same points were "
                        "scanned). The review then stays conditional on it.")
    return problems


def _mapped(pset: PlateModalSet, mapping: Optional[PointMapping], statement: Optional[MappingStatement],
            plate: rre.Plate) -> tuple:
    """(the set at its documented positions, the plate frame, the facts of the mapping), or the refusal.

    The set is given in the form the registered route's shape functions read (``RegisteredSet``), with the plate's own
    corner frame in the place of FE coordinates; it is not a registration and is never stored as one."""
    problems = plate_problems(plate)
    if problems:
        raise rre.EstimationRefused(rre.INVALID_INPUT, " ".join(problems))
    if tuple(plate.reference) == NEUTRAL_REFERENCE:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "Enter the reference Ex, Ey and Gxy: the shapes are reviewed at "
                                                       "DECLARED reference stiffnesses, and nothing is fitted to make the "
                                                       "review.")
    if pset.shapes is None:
        raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT, "The measured shapes of this modal file cannot be compared: "
                                    + (pset.shapes_problem or "the file gave no shapes.") + " The frequency-only "
                                    "diagnostic stays available.")
    if mapping is None or statement is None:
        raise rre.EstimationRefused(MAPPING_REQUIRED, NO_MAPPING + " Choose a point-coordinate document to compare shapes; "
                                                                   "the frequency-only diagnostic stays available.")
    problems = statement_problems(statement)
    if problems:
        raise rre.EstimationRefused(MAPPING_REQUIRED, " ".join(problems))
    shapes = pset.shapes
    components = sorted(set(shapes.components))
    if len(components) != 1:
        raise rre.EstimationRefused(rre.UNSUPPORTED_MEASUREMENT,
                                    "The file measures the components " + ", ".join(components) + ". This route places no "
                                    "experimental axis in the plate: it compares one measured component that is stated to "
                                    "be normal to the plate, and treats no other measurement as transverse motion.")
    position = {key: index for index, key in enumerate(mapping.point_ids)}
    missing = [point for point in shapes.point_ids if point not in position]
    if missing:
        raise rre.EstimationRefused(MAPPING_REQUIRED, f"{len(missing)} of {len(shapes.point_ids)} measured points have no "
                                                      "coordinate in the document (for example point " + missing[0]
                                                      + "): no position is guessed or interpolated.")
    a, b = float(plate.length_mm), float(plate.width_mm)
    if mapping.document_plate_mm is not None:
        stated = mapping.document_plate_mm
        if any(abs(s - e) > rre.EDGE_ROUNDING * e for s, e in zip(stated, (a, b))):
            raise rre.EstimationRefused(MAPPING_REQUIRED, f"The document gives its coordinates on a {stated[0]:g} x "
                                                          f"{stated[1]:g} mm plate (x by y); the entered plate is {a:g} x "
                                                          f"{b:g} mm (length a by width b). Nothing is turned, exchanged or "
                                                          "scaled to make them agree.")
    xy = mapping.xy_mm[[position[point] for point in shapes.point_ids]]
    low, high = np.zeros(2), np.array([a, b])
    over = np.maximum(np.maximum(low - xy, xy - high), 0.0)
    outside = np.any(over > rre.EDGE_ROUNDING * high, axis=1)
    if np.any(outside):
        raise rre.EstimationRefused(MAPPING_REQUIRED, f"{int(np.sum(outside))} of {len(xy)} measured points lie outside the "
                                                      f"entered {a:g} x {b:g} mm plate (by up to {float(np.max(over)):.4g} "
                                                      "mm) in the stated corner frame: these are not positions on this plate.")
    xy = np.clip(xy, low, high)
    distinct = np.unique(np.round(xy, 9), axis=0)
    if len(distinct) != len(xy):
        raise rre.EstimationRefused(MAPPING_REQUIRED, f"{len(xy) - len(distinct)} measured point(s) share a position with "
                                                      "another point: the document does not place the points separately.")
    if len(distinct) < 3 or np.linalg.matrix_rank(distinct - distinct.mean(axis=0)) < 2:
        raise rre.EstimationRefused(MAPPING_REQUIRED, "The measured points lie on one line (or are fewer than three): a "
                                                      "plate shape cannot be told on them.")
    count = len(xy)
    directions = np.tile(np.array([0.0, 0.0, 1.0]), (count, 1))
    registration = {"registration_hash": rre._digest(mapping.identity, statement.__dict__, shapes.identity),
                    "kind": statement.status, "fe_unit": "mm"}
    points = np.column_stack((xy, np.zeros(count)))
    rset = rre.RegisteredSet(dict(pset.source), registration, pset.records, shapes.labels, points, directions,
                             shapes.values, (0.0, 0.0, 0.0), (a, b, 0.0), (),
                             rre._digest(pset.identity, registration, points, shapes.values))
    conditional = not statement.same_session
    gaps = (float(xy[:, 0].min()), float(a - xy[:, 0].max()), float(xy[:, 1].min()), float(b - xy[:, 1].max()))
    lines = (
        ("Point mapping", (MAPPING_CONDITIONAL if conditional else MAPPING_DECLARED) + ". The program verifies no position: "
                          "it checks only that every measured point is in the document once and lies inside the entered "
                          "plate."),
        ("Coordinate document", f"{mapping.source['file']}, SHA-256 {mapping.source['sha256'][:16]}…, "
                                f"{len(mapping.point_ids)} points" + (f"; schema {mapping.source['schema']}"
                                                                      if mapping.source.get("schema") else "")),
        ("The document about itself", (mapping.source.get("document_status") or "no status written in the document")
                                      + (f" Sources named in it: {mapping.source['document_sources']}."
                                         if mapping.source.get("document_sources") else "")),
        ("Evidence stated by the user", str(statement.evidence).strip()),
        ("Session of the coordinates", "stated by the user to be the session of this modal file" if not conditional else
                                       "ANOTHER SESSION — CONDITIONAL CARRYOVER, NOT VERIFIED. It rests on: "
                                       + str(statement.carryover_basis).strip()),
        ("Plate frame", f"DECLARED BY THE USER: {FRAME_TEXT}. Ritz x = length a ({a:g} mm), y = width b ({b:g} mm). No "
                        "other orientation, mirror or offset was tried."),
        ("Measured DOFs", f"{count} at {shapes.point_count} points, experimental component {components[0]} only, as the "
                          "file marks them; stated by the user to be normal to the plate (transverse w). Complex values "
                          "are compared as read."),
        ("Points on the plate", f"x from {xy[:, 0].min():.4g} to {xy[:, 0].max():.4g} mm, y from {xy[:, 1].min():.4g} to "
                                f"{xy[:, 1].max():.4g} mm; distance to the edges x = 0 / x = a / y = 0 / y = b: "
                                + " / ".join(f"{gap:.3g}" for gap in gaps) + " mm"
                                + (f"; {len(mapping.point_ids) - shapes.point_count} further point(s) of the document are "
                                   "not measured in this file" if len(mapping.point_ids) > shapes.point_count else "")),
    )
    frame = rre.Frame((xy[:, 0] - 0.5 * a) * 1.0e-3, (xy[:, 1] - 0.5 * b) * 1.0e-3, directions, None, lines)
    facts = {"status": statement.status, "conditional": conditional, "document": dict(mapping.source),
             "mapping_identity": mapping.identity, "evidence": str(statement.evidence).strip(),
             "carryover_basis": str(statement.carryover_basis).strip() if conditional else "",
             "frame": FRAME_TEXT, "component": components[0], "dof_count": count, "point_count": shapes.point_count,
             "xy_mm": xy}
    return rset, frame, facts


def check_review(pset: PlateModalSet, mapping: Optional[PointMapping], statement: Optional[MappingStatement],
                 plate: rre.Plate) -> None:
    """Every refusal of a shape review, before anything is solved."""
    _mapped(pset, mapping, statement, plate)


def _displayed(values: np.ndarray) -> tuple:
    """(the real part of a complex shape after the one phase rotation that makes it largest, the share of the shape
    that this real part holds). For drawing only; every MAC uses the complex values as read."""
    values = np.asarray(values, dtype=complex)
    rotated = values * np.exp(-0.5j * np.angle(np.sum(values ** 2)))
    norm = float(np.vdot(values, values).real)
    return rotated.real, (float(np.sum(rotated.real ** 2)) / norm if norm > 0.0 else 0.0)


def review_limitations(facts: Mapping) -> list:
    """What the review does not establish. Always given with it."""
    limits = []
    if facts["conditional"]:
        limits.append("CONDITIONAL: the point coordinates were recorded in another session. Their carryover to this modal "
                      "file is not verified by any instrument record; it rests on: " + facts["carryover_basis"] + ". If "
                      "the points of this session lie elsewhere, every MAC here changes.")
    else:
        limits.append("The point coordinates are stated by the user to be of this session; the program has no instrument "
                      "record to check them against.")
    limits += [
        "The plate frame of the document (which corner is the origin, which edge is x, the measured side) is the user's "
        "statement. A turned or mirrored frame gives other MAC values; none was tried, and none is chosen by MAC.",
        "The Ritz shapes are those of the DECLARED reference stiffnesses, of a free homogeneous Kirchhoff plate. Other "
        "stiffnesses give other shapes inside groups of close modes; nothing was fitted to raise a MAC.",
        "A MAC is computed on the measured DOFs only (one transverse component). It is a diagnostic: no record is paired "
        "with a Ritz mode, no record is excluded and no mode identity is established by this review.",
        "This is not a physical registration and it changes no accepted registration, gate or status.",
    ]
    return limits


def shape_review(pset: PlateModalSet, mapping: Optional[PointMapping], statement: Optional[MappingStatement],
                 plate: rre.Plate, degree: int = 14) -> dict:
    """The MAC of every record against every Ritz rank at the declared reference constants, at the documented points
    (``registered_ritz_estimation.shape_review`` on this route's frame), with what a reader needs beside it: the
    frequencies, for every record the Ritz modes it resembles most, the ambiguous records, the groups of close Ritz modes
    with their subspace values, the shapes for drawing, and the limitations. Nothing is paired, fitted or excluded."""
    rset, frame, facts = _mapped(pset, mapping, statement, plate)
    review = rre.shape_review(rset, plate, degree, frame=frame)
    shown = len(review["ranks"])
    solution = rre._solve(rre.plate_inputs(plate), degree, rre._window(len(rset.records), degree), plate.reference)
    ritz = rre._ritz_shapes(solution, rre.observation_set(rset, frame))[:, :shown]  # (DOFs, ranks)
    mac = np.asarray(review["mac"], dtype=float)
    hz = np.asarray(review["ritz_hz"], dtype=float)
    groups = [list(group) for group in review["close_groups"]]
    groups += [list(group) for group in review["degenerate_groups"] if list(group) not in groups]
    group_of = {rank: index for index, group in enumerate(groups) for rank in group}
    degenerate = {rank for group in review["degenerate_groups"] for rank in group}
    defined = np.isfinite(mac)  # an undefined MAC (a shape that is zero at every measured DOF) is no MAC of zero
    ranked = np.where(defined, mac, -1.0)
    best = [int(np.argmax(row)) + 1 if known.any() else 0 for row, known in zip(ranked, defined)]

    def mac_at(row, rank):
        return None if rank is None or not defined[row, rank - 1] else float(mac[row, rank - 1])

    rows = []
    for index, (record, record_hz) in enumerate(rset.records):
        order = np.argsort(ranked[index])[::-1]
        first, second = int(order[0]) + 1, (int(order[1]) + 1 if shown > 1 else None)
        nearest = int(np.argmin(np.abs(np.log(hz / record_hz)))) + 1
        sharing = [other for position, (other, _hz) in enumerate(rset.records) if position != index and best[position] == first]
        reasons = []
        if not defined[index].any():
            reasons.append("its MAC is not defined: the measured shape is zero at every measured DOF")
            sharing = []
        elif first in degenerate:
            reasons.append(f"its most alike Ritz mode {first} is exactly degenerate at the reference: that mode's own shape "
                           "is not defined")
        elif first in group_of:
            reasons.append("its most alike Ritz mode " + str(first) + " lies among close Ritz modes (ranks "
                           + ", ".join(map(str, groups[group_of[first]])) + "), which mix under small changes")
        if sharing:
            reasons.append("record(s) " + ", ".join(map(str, sharing)) + f" resemble the same Ritz mode {first} most")
        _real, real_share = _displayed(rset.values[index])
        rows.append({"record": record, "hz": record_hz, "best_rank": first, "best_hz": float(hz[first - 1]),
                     "best_mac": mac_at(index, first), "second_rank": second, "second_mac": mac_at(index, second),
                     "frequency_difference": float(hz[first - 1] / record_hz - 1.0),
                     "nearest_rank": nearest, "nearest_hz": float(hz[nearest - 1]),
                     "nearest_mac": mac_at(index, nearest),
                     "span_share": float(rre.clusters.subspace_mac(ritz, rset.values[index])) if defined[index].any() else None,
                     "real_share": real_share, "group": group_of.get(first), "ambiguous": bool(reasons),
                     "reasons": reasons})
    group_rows = []
    for index, group in enumerate(groups):
        members = [rank for rank in group if rank <= shown]
        if not members:
            continue
        model = ritz[:, [rank - 1 for rank in members]]
        inside = [row for row in rows if row["best_rank"] in members and row["best_mac"] is not None]
        item = {"ranks": members, "ritz_hz": [float(hz[rank - 1]) for rank in members],
                "exactly_degenerate": any(rank in degenerate for rank in members),
                "records": [[row["record"], row["best_rank"], row["best_mac"],
                             float(rre.clusters.subspace_mac(model, rset.values[position_of(rset, row["record"])]))]
                            for row in inside],
                "subspace_mac": None, "subspace_note": ""}
        if len(inside) >= 2:
            measured = np.column_stack([rset.values[position_of(rset, row["record"])] for row in inside])
            try:
                item["subspace_mac"] = float(rre.clusters.subspace_mac(model, measured))
                item["subspace_note"] = (f"{len(inside)} records against the {len(members)} Ritz modes of the group on "
                                         f"{model.shape[0]} DOFs; a group value, not an identity of any record")
            except ValueError as error:
                item["subspace_note"] = f"NOT_AVAILABLE: {error}"
        else:
            item["subspace_note"] = (f"NOT_AVAILABLE: {len(inside)} record(s) resemble a mode of this group most; a "
                                     "subspace of records needs at least two.")
        group_rows.append(item)
    review.update({
        "schema": SHAPE_SCHEMA, "label": SHAPE_LABEL, "plate": rre.plate_document(plate), "source": dict(pset.source),
        "mapping": {key: value for key, value in facts.items() if key != "xy_mm"},
        "records_review": rows, "groups": group_rows,
        "ambiguous_records": [row["record"] for row in rows if row["ambiguous"]],
        "limitations": review_limitations(facts),
        "display": {"x_mm": facts["xy_mm"][:, 0], "y_mm": facts["xy_mm"][:, 1],
                    "measured": np.array([_displayed(values)[0] for values in rset.values]), "ritz": ritz.T.copy()},
    })
    return review


def position_of(rset, record: int) -> int:
    return next(index for index, (number, _hz) in enumerate(rset.records) if number == record)


def review_key(pset: PlateModalSet, mapping: Optional[PointMapping], statement: Optional[MappingStatement],
               plate: Optional[rre.Plate], degree) -> tuple:
    """What a review was made for; a review is current only while this is unchanged."""
    return (pset.identity, None if pset.shapes is None else pset.shapes.identity, None if mapping is None else mapping.identity,
            statement, None if plate is None else plate.identity(), degree)


def review_correspondence(review: Mapping, pset: PlateModalSet, mapping: PointMapping, statement: MappingStatement,
                          plate: rre.Plate, observations: Sequence[rft.Observation]) -> dict:
    """The rank hypothesis of section 2 against the reviewed shapes, by the registered route's own table (no MAC limit).
    It changes nothing in the hypothesis and nothing in the fit, which stays a frequency-only fit."""
    rset, frame, _facts = _mapped(pset, mapping, statement, plate)
    return rre.review_correspondence(review, rset, plate, observations, frame=frame)


_REVIEW_KEYS = ("schema", "label", "degree", "reference", "records", "ranks", "ritz_hz", "mac", "close_groups",
                "degenerate_groups", "frame", "dof_count", "plate", "source", "mapping", "records_review", "groups",
                "ambiguous_records", "limitations")


def review_document(review: Mapping) -> dict:
    """The review as it is saved: every table and statement, without the shapes that are kept for drawing only."""
    return rre._plain({key: review[key] for key in _REVIEW_KEYS})


def review_from_document(document) -> dict:
    """A saved review, checked: the tables are shown as saved, the label and the limitations are this program's own (a
    file cannot make its mapping less conditional than its saved facts say)."""
    if not isinstance(document, dict) or document.get("schema") != SHAPE_SCHEMA:
        raise rft.TuningRefused("The export holds a shape review of another version; it is not opened.")
    missing = [key for key in _REVIEW_KEYS if key not in document]
    if missing:
        raise rft.TuningRefused(f"The saved shape review is incomplete: {', '.join(missing)} missing.")
    try:
        review = dict(document)
        mapping = dict(review["mapping"])
        mapping["conditional"] = mapping.get("status") != MAPPING_DECLARED
        mapping["status"] = MAPPING_CONDITIONAL if mapping["conditional"] else MAPPING_DECLARED
        mapping["carryover_basis"] = str(mapping.get("carryover_basis", "")) or "not stated in the file"
        review["mapping"] = mapping
        review["label"] = SHAPE_LABEL
        review["limitations"] = review_limitations(mapping)
        mac = np.asarray(review["mac"], dtype=float)
        if mac.shape != (len(review["records"]), len(review["ranks"])) or len(review["ritz_hz"]) != len(review["ranks"]):
            raise ValueError("the MAC table does not have one row per record and one column per Ritz rank")
        given = np.array([[value is not None for value in row] for row in review["mac"]], dtype=bool)
        if not np.all(np.isfinite(mac[given])) or np.any(mac[given] < 0.0) or np.any(mac[given] > 1.0 + 1.0e-12):
            raise ValueError("a MAC value is not a number between 0 and 1")
        for row in review["records_review"]:
            row["record"], row["hz"], row["best_rank"], row["best_mac"], row["ambiguous"], row["reasons"]
        for group in review["groups"]:
            group["ranks"], group["ritz_hz"], group["records"], group["subspace_note"]
        for line in review["frame"]:
            line[0], line[1]
        rre.plate_from_document(review["plate"])
    except rft.TuningRefused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The saved shape review is damaged ({type(error).__name__}: {error}).") from None
    review.pop("display", None)
    return review


# ------------------------------------------------------------------ PLATE-DIRECT-TRACKED-FIT-01: the fit on fixed branches
#
# With a current shape review the user may fix the correspondence as "record -> the Ritz mode of this rank AT THE
# REFERENCE CONSTANTS" and ask the fit to follow those modes. The fit is the same ``run_tuning`` on frequency residuals;
# only the spectrum it reads is ``registered_ritz_estimation.BranchTracker``'s, in which a place holds the frequency of
# the branch, wherever its rank has moved. Every calculation of one result reads that same spectrum: the fit, the
# HOLDOUT predictions, every competing minimum and every refit. Nothing falls back to frequency ranks: a review that is
# not the review of the present file, document, statements, plate and degree is refused.


def is_tracked(block: Optional[Mapping]) -> bool:
    return bool(block) and (block.get("correspondence") or {}).get("kind") == rre.SHAPE_REVIEWED


def tracked_request(pset: PlateModalSet, mapping: Optional[PointMapping], statement: Optional[MappingStatement],
                    plate: rre.Plate, request: rft.TuningRequest, review: Optional[Mapping]) -> tuple:
    """(the request with the branch tracker, the set at its documented positions, the frame, the plate inputs). Every
    refusal is raised here, before anything is fitted: an invalid request, a missing or unusable mapping, and a review
    that is missing or was made for another file, document, statement, plate or basis degree."""
    inputs = check_request(pset, plate, request)
    if review is None:
        raise rre.EstimationRefused(rre.REVIEW_STALE, "There is no shape review to follow. Review the shapes and fix the "
                                                      "correspondence again; a tracked fit never becomes a rank-only fit "
                                                      "by itself.")
    rset, frame, _facts = _mapped(pset, mapping, statement, plate)
    if review.get("schema") != SHAPE_SCHEMA or not rre.review_is_current(review, rset, plate, request.degree):
        raise rre.EstimationRefused(rre.REVIEW_STALE, "The shape review was made for other inputs (the modal file, the "
                                                      "point-coordinate document, a statement about it, the plate or the "
                                                      "basis degree changed). Review the shapes and fix the correspondence "
                                                      "again; a tracked fit never becomes a rank-only fit by itself.")
    included = [o for o in request.observations if o.role in (rft.FIT, rft.HOLDOUT)]
    top = max(o.surrogate_rank for o in included)
    if top > len(review["ranks"]):
        raise rre.EstimationRefused(rre.INVALID_INPUT, f"Rank {top} is above the {len(review['ranks'])} reviewed Ritz ranks.")
    tracker = rre.BranchTracker(inputs, plate.reference, top, request.degree,
                                [o.surrogate_rank for o in included if o.role == rft.FIT])
    return replace(request, tracked_spectrum=tracker), rset, frame, inputs


def _branches_at(rset, frame, tracker, moduli: Sequence[float], observations, nu12: Optional[float] = None) -> tuple:
    """(the branch report, the record-against-Ritz table) at ``moduli``: the fixed branches followed from the reference,
    and the MAC of each record with the Ritz mode its branch has become (the registered route's own functions)."""
    report, solution, compared = rre.branch_report(tracker, moduli, observations, nu12)
    shapes = rre._ritz_shapes(solution, rre.observation_set(rset, frame))
    hz = [float(v) for v in solution.frequencies_hz]
    table = rre.correspondence_table(rre._mac_table(rset, shapes, tracker.count), hz, rre._close_groups(hz),
                                     [[int(i) + 1 for i in cluster] for cluster in solution.clusters], rset, observations,
                                     compared)
    rre._group_subspaces(table, rset, shapes)
    return report, table


def tracked_minima_report(result: rft.TuningResult, request: rft.TuningRequest, rset, frame) -> tuple:
    """(every minimum the starts reached with what the fixed branches did there, the branch report and table of the
    lowest one). For each minimum: its values, its FIT RMS, the RMS of its HOLDOUT predictions READ FROM THE SAME
    BRANCHES, whether every FIT branch was followed to it, and the MAC of the records with their branches there.
    Nothing is chosen from the list."""
    tracker = request.tracked_spectrum
    fit_count = len(request.fit_rows())
    holdout = [o for o in request.observations if o.role == rft.HOLDOUT]
    rows, first = [], None
    for number, minimum in enumerate(result.minima, start=1):
        moduli = _minimum_moduli(result, minimum)
        values = (moduli["E1"], moduli["E2"], moduli["G12"])
        nu = rft.minimum_nu(minimum, tracker.inputs.nu12)
        row = {"minimum": number, "E1": moduli["E1"], "E2": moduli["E2"], "G12": moduli["G12"], "nu12": nu,
               "cost": float(minimum["cost"]), "fit_rms_ln": _fit_rms(minimum["cost"], fit_count), "holdout_rms_ln": None,
               "branch_verdict": None, "not_tracked": [], "lowest_fit_mac": None, "contradicting": [], "uncertain": []}
        try:
            if holdout:
                hz = tracker(rft.Surrogate(replace(tracker.inputs, nu12=nu), tracker.degree, tracker.count), *values)
                row["holdout_rms_ln"] = float(np.sqrt(np.mean(np.square(rft._residuals(hz, holdout)))))
            report, table = _branches_at(rset, frame, tracker, values, request.observations, nu)
            fit_mac = [r["mac"] for r in table["rows"] if r["role"] == rft.FIT and r["mac"] is not None]
            row.update(branch_verdict=report["verdict"],
                       not_tracked=[[r["record"], r["role"], r["status"]] for r in report["rows"] if r["status"] != rre.TRACKED],
                       lowest_fit_mac=min(fit_mac) if fit_mac else None,
                       contradicting=list(table["contradicting"]), uncertain=list(table["uncertain"]))
            if number == 1:
                first = (report, table)
        except (PlateForwardRefusal, rft.TuningRefused) as refusal:
            row["branch_verdict"] = f"NOT_EVALUATED: {refusal}"
        rows.append(row)
    if first is None:
        raise rre.EstimationRefused(rre.MODEL_REFUSED, "The fixed branches could not be evaluated at the fitted values.")
    return rows, first


def mac_change_rows(reference: Mapping, fitted: Mapping, branch: Mapping) -> list:
    """Every record: the MAC with its fixed Ritz mode at the reference constants and with the same branch at the fitted
    values, and what became of the branch. A table for the reader; it decides nothing."""
    after = {row["record"]: row for row in fitted["rows"]}
    followed = {row["record"]: row for row in branch["rows"]}
    rows = []
    for before in reference["rows"]:
        record = before["record"]
        later, path = after.get(record, {}), followed.get(record, {})
        rows.append({"record": record, "hz": before["hz"], "role": before["role"], "reference_rank": before["rank"],
                     "reference_hz": before["ritz_hz"], "reference_mac": before["mac"],
                     "reference_verdict": before["verdict"], "fitted_rank": later.get("compared_rank"),
                     "fitted_hz": later.get("ritz_hz"), "fitted_mac": later.get("mac"),
                     "fitted_best_rank": later.get("best_rank"), "fitted_best_mac": later.get("best_mac"),
                     "fitted_verdict": later.get("verdict", rre.NOT_COMPARED), "branch": path.get("status"),
                     "branch_note": path.get("note", "")})
    return rows


def tracked_identities_report(result: rft.TuningResult, request: rft.TuningRequest, block: Mapping) -> dict:
    """What stays open in a tracked result, in the form of the frequency-only route's report: for every record the
    branch it was fixed to and what the shapes say there, and every reason for doubt. No identity is established."""
    mapping = block["shape_review"]["mapping"]
    changes = {row["record"]: row for row in block["mac_change"]}
    rows = []
    for o in sorted(request.observations, key=lambda item: item.record):
        if o.role == rft.EXCLUDED:
            rows.append({"record": o.record, "hz": o.hz, "role": o.role, "rank": None, "ritz_hz": None, "nearest_rank": None,
                         "nearest_hz": None, "close_group": None, "status": "EXCLUDED_BY_THE_USER",
                         "note": "not used; no other record takes its place"})
            continue
        c = changes[o.record]
        notes = [f"MAC {c['reference_mac']:.3f} with Ritz mode {c['reference_rank']} at the reference"
                 if c["reference_mac"] is not None else "not compared at the reference",
                 (f"MAC {c['fitted_mac']:.3f} with that branch at the fitted values (rank {c['fitted_rank']} there)"
                  if c["fitted_mac"] is not None else "not compared at the fitted values"),
                 f"branch {c['branch']}" + (f": {c['branch_note']}" if c["branch_note"] else "")]
        if c["fitted_best_rank"] not in (None, c["fitted_rank"]):
            notes.append(f"most alike at the fitted values is Ritz mode {c['fitted_best_rank']} "
                         f"(MAC {c['fitted_best_mac']:.3f}), not its branch")
        rows.append({"record": o.record, "hz": o.hz, "role": o.role, "rank": o.surrogate_rank, "ritz_hz": c["fitted_hz"],
                     "nearest_rank": c["fitted_best_rank"], "nearest_hz": None, "close_group": None, "status": BRANCH_FIXED,
                     "note": "; ".join(notes)})
    ambiguity = []
    if mapping["conditional"]:
        ambiguity.append("CONDITIONAL: the point coordinates are carried over from another session and are not verified "
                         f"(it rests on: {mapping.get('carryover_basis', '')}). Every MAC and every reviewed branch is "
                         "conditional on that carryover.")
    not_tracked = [row for row in block["branch"]["rows"] if row["status"] != rre.TRACKED]
    if not_tracked:
        ambiguity.append("Branch(es) not followed to the fitted values: " + "; ".join(
            f"record {row['record']} ({row['role']}): {row['status']}" + (f", {row['note']}" if row["note"] else "")
            for row in not_tracked) + ".")
    for key, text in (("reference", "at the reference constants"), ("fitted", "at the fitted values")):
        table = block["correspondence"][key]
        if table["contradicting"]:
            ambiguity.append("FIT record(s) " + ", ".join(map(str, table["contradicting"])) + f" do not resemble their fixed "
                             f"Ritz mode most {text}.")
        if table["uncertain"]:
            ambiguity.append("FIT record(s) " + ", ".join(map(str, table["uncertain"])) + f" lie among close Ritz modes "
                             f"{text}: which of them a record is cannot be told there.")
        if table["holdout_not_agreeing"]:
            ambiguity.append("HOLDOUT record(s) " + ", ".join(map(str, table["holdout_not_agreeing"])) + " do not agree by "
                             f"shape {text}.")
    others = len(result.minima) - (2 if result.status == rft.MIRROR else 1)
    if result.status == rft.MIRROR:
        ambiguity.append(rre.exchanged_minima_note(result.minima, len(request.fit_rows()), "the moduli along x and y")
                         + " Both were found under the same fixed branches. Both are shown; neither is chosen.")
    if others > 0:
        ambiguity.append(f"{others} further minimum/minima were reached from the starts under the same fixed branches: the "
                         "fit is not unique in the search range. The rows here describe the lowest minimum only; it is not "
                         "chosen as the answer.")
    lowest = min(request.observations, key=lambda o: (o.hz, o.record))
    if lowest.role == rft.EXCLUDED:
        ambiguity.append(f"The lowest measured record {lowest.record} ({lowest.hz:.4f} Hz) is EXCLUDED by the user; it "
                         "was not discarded by the program.")
    return {"rows": rows, "ritz_hz": [], "close_groups": block["branch"].get("close_groups_at_fitted_values", []),
            "degenerate_groups": [], "ambiguity": ambiguity, "lowest_measured_record": lowest.record,
            "lowest_measured_role": lowest.role,
            "unresolved_records": [row["record"] for row in rows if row["status"] == BRANCH_FIXED],
            "statement": ("NO MODE IDENTITY IS ESTABLISHED. Each included record is compared with the Ritz branch the user "
                          "fixed after a shape review on a point mapping that is "
                          + ("a CONDITIONAL carryover from another session" if mapping["conditional"] else
                             "declared by the user") + " and not verified. " + NOT_AN_IDENTITY
                          + (" Reasons for doubt: " + " ".join(ambiguity) if ambiguity else
                             " No further reason for doubt was found by the checks made here; that verifies nothing."))}


def tracked_presentation(status: str, quality: Mapping, block: Mapping, minima_count: int = 1) -> dict:
    """How a tracked result may be presented, from its saved facts: never a supported or verified estimate.
    ``numerically_consistent``: one estimate, every FIT branch followed, no FIT record contradicting or uncertain by
    shape, the FIT residuals within the diagnostic level and no HOLDOUT record disagreeing (existing levels only)."""
    if status not in SHOWN_STATUSES:
        return {"verdict": NO_ESTIMATE, "reasons": [f"The optimizer status {status} gives no estimate."],
                "numerically_consistent": False}
    mapping = (block.get("shape_review") or {}).get("mapping") or {}
    base = [("The point mapping is a CONDITIONAL carryover of coordinates from another session, not verified (it rests on: "
             f"{mapping.get('carryover_basis', '')})." if mapping.get("conditional", True) else
             "The point mapping is declared by the user and not verified by the program.") + " " + NOT_AN_IDENTITY]
    reasons = []
    if status == rft.STARTS_DISAGREE:
        reasons.append(f"The starts ended at {minima_count} different minima under the same fixed branches: there is no "
                       "single estimate. Every minimum is listed with its residuals and what the branches did there; none "
                       "is chosen.")
    branch, correspondence = block.get("branch") or {}, block.get("correspondence") or {}
    if branch.get("verdict") != rre.BRANCHES_TRACKED:
        reasons.append(branch.get("statement") or "The fixed branches were not followed to the fitted values.")
    unfollowed = [row for row in branch.get("rows") or () if row["role"] == rft.HOLDOUT and row["status"] != rre.TRACKED]
    if unfollowed:
        reasons.append("HOLDOUT record(s) " + ", ".join(f"{row['record']} ({row['status']})" for row in unfollowed)
                       + " are predicted on a branch that could not be followed from the reviewed reference to the fitted "
                         "values: their prediction check is not established.")
    for key, text in (("reference", "at the reviewed reference constants"), ("fitted", "at the fitted values")):
        table = correspondence.get(key) or {}
        if table.get("contradicting"):
            reasons.append("FIT record(s) " + ", ".join(map(str, table["contradicting"])) + " do not resemble their fixed "
                           f"Ritz mode most {text}.")
        if table.get("uncertain"):
            reasons.append("FIT record(s) " + ", ".join(map(str, table["uncertain"])) + " lie in a group of close Ritz "
                           f"modes {text}, where an individual shape decides nothing (group agreement is not an identity).")
    if quality.get("verdict") != rft.FIT_WITHIN:
        reasons.append(f"Spectral fit quality {quality.get('verdict')} at the lowest minimum: the model and the fixed "
                       "correspondence do not reproduce the FIT frequencies.")
    if quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES:
        reasons.append("HOLDOUT record(s) " + ", ".join(map(str, quality.get("holdout_records_off", []))) + " are not "
                       "predicted on their fixed branches.")
    if quality.get("holdout_verdict") == rft.NO_HOLDOUT:
        reasons.append("There is no HOLDOUT record: nothing outside the fit was predicted.")
    return {"verdict": COMPETING_TRACKED if status == rft.STARTS_DISAGREE else SHAPE_TRACKED, "reasons": base + reasons,
            "numerically_consistent": not reasons}


# ---------------------------------------------------------------------------------------------- what stays unresolved


def identities_report(inputs: rft.AbaqusPlateInputs, result: rft.TuningResult, request: rft.TuningRequest) -> dict:
    """Every included record against the Ritz spectrum at the fitted values (the lowest minimum), by frequency alone:
    the rank it was fixed to, the Ritz rank nearest to it in frequency, and the close or degenerate Ritz modes around
    its rank. It resolves nothing; it says where the frequency-only hypothesis is weakest. One Ritz solve."""
    fitted = result.fitted
    try:
        solution = _surrogate(replace(inputs, nu12=rft.minimum_nu(fitted, inputs.nu12)), request).solution(
            fitted["E1"], fitted["E2"], fitted["G12"])
    except PlateForwardRefusal as refusal:
        raise rre.EstimationRefused(rre.MODEL_REFUSED, f"The Ritz model refuses the fitted values: {refusal.reason}") from refusal
    hz = [float(v) for v in solution.frequencies_hz]
    close = rre._close_groups(hz)
    degenerate = [[int(i) + 1 for i in cluster] for cluster in solution.clusters]
    rows = []
    for o in sorted(request.observations, key=lambda item: item.record):
        if o.role == rft.EXCLUDED:
            rows.append({"record": o.record, "hz": o.hz, "role": o.role, "rank": None, "ritz_hz": None, "nearest_rank": None,
                         "nearest_hz": None, "close_group": None, "status": "EXCLUDED_BY_THE_USER",
                         "note": "not used; no other record takes its place"})
            continue
        rank = o.surrogate_rank
        nearest = int(np.argmin([abs(math.log(value / o.hz)) for value in hz])) + 1
        group = next((g for g in close if rank in g), None)
        notes = []
        if nearest != rank:
            notes.append(f"Ritz rank {nearest} ({hz[nearest - 1]:.3f} Hz) is nearer in frequency than the fixed rank {rank}")
        if any(rank in g for g in degenerate):
            notes.append("the fixed rank is exactly degenerate at the fitted values: its own shape is not defined")
        elif group:
            notes.append("the fixed rank lies among close Ritz modes (ranks " + ", ".join(map(str, group)) + "): their "
                         "order cannot be told by frequency")
        rows.append({"record": o.record, "hz": o.hz, "role": o.role, "rank": rank, "ritz_hz": hz[rank - 1],
                     "nearest_rank": nearest, "nearest_hz": hz[nearest - 1], "close_group": group, "status": UNRESOLVED,
                     "note": "; ".join(notes) or "no shape was compared"})
    correspondence = result.correspondence or {}
    lowest = min(request.observations, key=lambda o: (o.hz, o.record))
    ambiguity = []
    if result.status == rft.MIRROR:
        ambiguity.append(rre.exchanged_minima_note(result.minima, len(request.fit_rows()), "the moduli along x and y")
                         + " Both are shown; neither is chosen.")
    others = len(result.minima) - (2 if result.status == rft.MIRROR else 1)
    if others > 0:
        ambiguity.append(f"{others} further minimum/minima were reached from the starts: the fit is not unique in the "
                         "search range. The rows here describe the lowest minimum only; it is not chosen as the answer.")
    nearer = [r["record"] for r in rows if r["status"] == UNRESOLVED and r["nearest_rank"] != r["rank"]]
    if nearer:
        ambiguity.append("Record(s) " + ", ".join(map(str, nearer)) + " are nearer in frequency to another Ritz rank than "
                         "to the fixed one: another correspondence hypothesis may fit as well or better.")
    grouped = [r["record"] for r in rows if r["status"] == UNRESOLVED and r["close_group"]]
    if grouped:
        ambiguity.append("Record(s) " + ", ".join(map(str, grouped)) + " are fixed to close Ritz modes, whose order "
                         "frequencies cannot decide.")
    if correspondence.get("unmatched_ranks"):
        ambiguity.append("Ritz rank(s) " + ", ".join(map(str, correspondence["unmatched_ranks"])) + " below the highest "
                         "used rank have no measured record: a mode missing from the measurement, or a wrong hypothesis.")
    if lowest.role == rft.EXCLUDED:
        ambiguity.append(f"The lowest measured record {lowest.record} ({lowest.hz:.4f} Hz) is EXCLUDED by the user; it "
                         "was not discarded by the program.")
    return {"rows": rows, "ritz_hz": hz, "close_groups": close, "degenerate_groups": degenerate, "ambiguity": ambiguity,
            "lowest_measured_record": lowest.record, "lowest_measured_role": lowest.role,
            "unresolved_records": [r["record"] for r in rows if r["status"] == UNRESOLVED],
            "statement": ("The identity of every included record is UNRESOLVED: " + NO_MAPPING
                          + (" Further ambiguity: " + " ".join(ambiguity) if ambiguity else
                             " No further ambiguity was found by frequency; that does not verify the correspondence."))}


def _fit_rms(cost: float, fit_count: int) -> Optional[float]:
    """The FIT residual RMS (ln f) of a minimum from the optimizer's cost, which is half the sum of squares."""
    return math.sqrt(2.0 * float(cost) / fit_count) if fit_count else None


def _minimum_moduli(result: rft.TuningResult, minimum: Mapping) -> dict:
    return rft._moduli(result.parameter_names, [minimum["values"][n] for n in result.parameter_names], None)


def minima_report(inputs: rft.AbaqusPlateInputs, result: rft.TuningResult, request: rft.TuningRequest) -> list:
    """Every minimum the starts reached, lowest cost first: its values, its FIT RMS and the RMS of its HOLDOUT
    predictions (one Ritz solve each). A list for the reader; nothing is chosen from it."""
    fit_count = len(request.fit_rows())
    holdout = [o for o in request.observations if o.role == rft.HOLDOUT]
    rows = []
    for number, minimum in enumerate(result.minima, start=1):
        moduli = _minimum_moduli(result, minimum)
        holdout_rms, nu = None, rft.minimum_nu(minimum, inputs.nu12)
        if holdout:
            try:
                hz = _surrogate(replace(inputs, nu12=nu), request).frequencies(moduli["E1"], moduli["E2"], moduli["G12"])
                holdout_rms = float(np.sqrt(np.mean(np.square(rft._residuals(hz, holdout)))))
            except (PlateForwardRefusal, rft.TuningRefused):
                holdout_rms = None
        rows.append({"minimum": number, "E1": moduli["E1"], "E2": moduli["E2"], "G12": moduli["G12"], "nu12": nu,
                     "cost": float(minimum["cost"]), "fit_rms_ln": _fit_rms(minimum["cost"], fit_count),
                     "holdout_rms_ln": holdout_rms})
    return rows


# ---------------------------------------------------------------------------------------------- the estimate


def stiffness_report(result: rft.TuningResult, plate: rre.Plate, minima: Sequence[Mapping]) -> dict:
    """The registered route's stiffness report; for competing minima every minimum is an alternative (none chosen)."""
    report = rre.stiffness_report(result.fitted, plate, result.status, result.minima, result.parameter_names)
    if result.status == rft.STARTS_DISAGREE:
        report["alternatives"] = []
        for row in minima:
            d = rft.bending_stiffness(row["E1"], row["E2"], rft.minimum_nu(row, plate.nu12), row["G12"], plate.thickness_mm)
            rms = row.get("fit_rms_ln")
            report["alternatives"].append({
                "alternative": f"minimum {row['minimum']}" + ("" if rms is None else f" (FIT RMS {rms:.2%})"),
                "D11": d.D11, "D22": d.D22, "D66": d.D66, "D12": d.D12, "E1": row["E1"], "E2": row["E2"], "G12": row["G12"],
                "cost": row["cost"]})
    return report


def presentation_of(status: str, quality: Mapping, minima_count: int = 1) -> dict:
    """Never a supported or verified estimate. ``numerically_consistent``: one estimate (the optimizer converged to it
    from every start, or to it and its exchanged twin), the FIT residuals within the diagnostic threshold and no
    HOLDOUT record disagreeing (the existing levels; none is added)."""
    if status not in SHOWN_STATUSES:
        return {"verdict": NO_ESTIMATE, "reasons": [f"The optimizer status {status} gives no estimate."],
                "numerically_consistent": False}
    reasons = [NO_MAPPING]
    if status == rft.STARTS_DISAGREE:
        reasons.append(f"The starts ended at {minima_count} different minima: there is no single estimate. Every minimum "
                       "is listed as a competing hypothesis with its residuals; none is chosen.")
    if quality.get("verdict") != rft.FIT_WITHIN:
        reasons.append(f"Spectral fit quality {quality.get('verdict')} at the lowest minimum: the model and the rank "
                       "hypothesis do not reproduce the FIT frequencies.")
    if quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES:
        reasons.append("HOLDOUT record(s) " + ", ".join(map(str, quality.get("holdout_records_off", []))) + " are not "
                       "predicted: the fit does not predict the frequencies it did not use.")
    if quality.get("holdout_verdict") == rft.NO_HOLDOUT:
        reasons.append("There is no HOLDOUT record: nothing outside the fit was predicted.")
    return {"verdict": COMPETING if status == rft.STARTS_DISAGREE else FREQUENCY_ONLY, "reasons": reasons,
            "numerically_consistent": len(reasons) == 1}


def constants_report(result: rft.TuningResult, plate: rre.Plate, presentation: Mapping,
                     thickness_range: Optional[Sequence[float]] = None, minima: Sequence[Mapping] = ()) -> dict:
    """Ex, Ey and Gxy along the plate edges, conditional on the declared thickness, and their values over a stated
    thickness range (exact: with the measured mass held, D does not depend on the thickness and E goes as h^-3)."""
    conditions = (f"thickness {plate.thickness_mm:g} mm, mass {plate.mass_g:g} g, {plate.length_mm:g} x {plate.width_mm:g} "
                  f"mm, nu12 {plate.nu12:g}, the fixed frequency-rank hypothesis and the Kirchhoff-Ritz model")
    tracked = presentation["verdict"] in (SHAPE_TRACKED, COMPETING_TRACKED)
    reasons = ["Plate-edge axes only: no material axis 1 is named, because this route holds no independent evidence of "
               "the material axes.",
               ("Shape-tracked diagnostic hypothesis on a point mapping that is not verified: no mode identity is "
                "established." if tracked else "Frequency-only diagnostic hypothesis: no mode identity is established.")]
    if tracked:
        conditions = conditions.replace("the fixed frequency-rank hypothesis", "the declared point mapping, the "
                                        "correspondence fixed after the shape review")
    if presentation["verdict"] == NO_ESTIMATE:
        return {"kind": WITHHELD, "rows": [], "thickness_rows": [], "thickness_range_mm": None, "thickness_note": "",
                "reasons": list(presentation["reasons"]), "conditions": conditions, "axis_evidence": ""}
    tied = "E" in result.parameter_names

    def named(values: Mapping[str, float], prefix: str = "") -> list:
        if tied:
            return [[prefix + "Ex = Ey (tied by the chosen form)", values["E1"]], [prefix + "Gxy", values["G12"]]]
        return [[prefix + "Ex (along x = length a)", values["E1"]], [prefix + "Ey (along y = width b)", values["E2"]],
                [prefix + "Gxy (in the plate's edge axes)", values["G12"]]]

    if result.status == rft.STARTS_DISAGREE:
        reasons.append("The starts ended at different minima: every minimum is listed and none is chosen.")
        rows = []
        for row in minima:
            rows += named(row, f"minimum {row['minimum']}: ")
    elif result.status == rft.MIRROR:
        fit_count = sum(row.get("role") == rft.FIT for row in result.rows)
        reasons.append(rre.exchanged_minima_note(result.minima, fit_count, "Ex and Ey")
                       + " Both alternatives are listed and neither is chosen.")
        rows = []
        for label, minimum in zip(("alternative A: ", "alternative B: "), result.minima[:2]):
            rows += named(_minimum_moduli(result, minimum), label)
    else:
        rows = named(result.fitted)
    thickness_rows = []
    if thickness_range is not None:
        low, high = (float(v) for v in thickness_range)
        for name, value in rows:
            ends = sorted(value * (end / plate.thickness_mm) ** -3 for end in (low, high))
            thickness_rows.append([name, ends[0], ends[1]])
    return {"kind": PLATE_AXIS_VALUES, "rows": rows, "thickness_rows": thickness_rows,
            "thickness_range_mm": None if thickness_range is None else [float(v) for v in thickness_range],
            "thickness_note": ("Exact scaling of the homogeneous plate with the measured mass held: D11, D22 and D66 do not "
                               "depend on the thickness, and every modulus goes as thickness^-3."
                               + ("" if thickness_range is not None else " No thickness range was stated: the moduli are "
                                  "given at the entered thickness only.")),
            "reasons": reasons, "conditions": conditions, "axis_evidence": ""}


def quantity_table(pset: PlateModalSet, plate: rre.Plate, parameter_names: Sequence[str],
                   review: Optional[Mapping] = None) -> list:
    """``review``: the shape review whose branches a tracked fit followed; None for the frequency-only fit."""
    source = pset.source
    mapping = None if review is None else review["mapping"]
    categories = dict(zip(rre.INPUT_NAMES, plate.categories))
    where = str(plate.inputs_source).strip()
    surface = plate.mass_g * 1.0e-3 / (plate.length_mm * plate.width_mm * 1.0e-6)
    fitted = ", ".join("Ex = Ey" if n == "E" else {"E1": "Ex", "E2": "Ey", "G12": "Gxy"}[n] for n in parameter_names)
    neutral = tuple(plate.reference) == NEUTRAL_REFERENCE
    return [
        {"quantity": f"Natural frequencies ({len(pset.records)} curve-fitted records)", "category": rre.MEASURED,
         "source": f"{source.get('experimental_file', '')}, SHA-256 {str(source.get('experimental_sha256', ''))[:12]}…, "
                   f"modal set {source.get('modal_set_title', '')}"},
        ({"quantity": "Measured mode shapes and point positions", "category": "NOT USED",
          "source": "no physical point mapping is established in this route; no shape is compared"} if mapping is None else
         {"quantity": f"Measured mode shapes ({mapping['dof_count']} DOFs at {mapping['point_count']} points, component "
                      f"{mapping['component']})", "category": rre.MEASURED + ", REVIEWED, NOT FITTED",
          "source": "compared with Ritz shapes to review and follow the fixed correspondence; no part of the objective"}),
        {"quantity": f"Length a {plate.length_mm:g} mm", "category": categories["length"], "source": where},
        {"quantity": f"Width b {plate.width_mm:g} mm", "category": categories["width"], "source": where},
        {"quantity": f"Thickness {plate.thickness_mm:g} mm", "category": categories["thickness"], "source": where},
        {"quantity": f"Mass {plate.mass_g:g} g", "category": categories["mass"], "source": where},
        {"quantity": f"nu12 = {plate.nu12:g}", "category": categories["nu12"] + ", FIXED, NOT IDENTIFIED", "source": where},
        {"quantity": f"Surface mass {surface:.5g} kg/m²", "category": rre.COMPUTED, "source": "mass / (length x width)"},
        {"quantity": "Comparison reference " + ", ".join(f"{n} {v:g}" for n, v in zip(("Ex", "Ey", "Gxy"), plate.reference))
                     + " MPa", "category": "NEUTRAL, NOT A STATEMENT" if neutral else rre.DECLARED,
         "source": "for the 'before' column only; it sets neither the start nor the bounds of the fit"},
        ({"quantity": "Record -> Ritz rank correspondence", "category": "HYPOTHESIS FIXED BY THE USER BEFORE THE FIT",
          "source": "frequency rank only: unverified"} if mapping is None else
         {"quantity": "Record -> Ritz branch correspondence", "category": "FIXED BY THE USER AFTER THE SHAPE REVIEW",
          "source": "the Ritz mode of the fixed rank at the reference constants, followed by Ritz shape during the fit; "
                    "not an established identity"}),
        {"quantity": "Support", "category": rre.DECLARED, "source": "free on all edges; "
                                                                   + (str(plate.suspension).strip() or "no suspension note")},
        {"quantity": f"D11, D22, D66; {fitted}", "category": ("FREQUENCY-ONLY DIAGNOSTIC HYPOTHESIS" if mapping is None else
                                                               "SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS"),
         "source": "this fit (Kirchhoff-Ritz model)"},
    ] + ([] if mapping is None else [
        {"quantity": "Point positions on the plate",
         "category": ("CONDITIONAL CARRYOVER FROM ANOTHER SESSION, NOT VERIFIED" if mapping["conditional"] else
                      "DECLARED BY THE USER, NOT VERIFIED"),
         "source": f"{mapping['document'].get('file', '')}, SHA-256 {str(mapping['document'].get('sha256', ''))[:12]}…; "
                   f"evidence stated: {mapping.get('evidence', '')}"
                   + (f"; carryover rests on: {mapping.get('carryover_basis', '')}" if mapping["conditional"] else "")}])


def statements(result: rft.TuningResult, block: Mapping) -> list:
    """Seven separate statements: [title, verdict, text]. None of them implies another."""
    quality = result.fit_quality or rft.assess_fit_quality(result.rows)
    identities = block.get("identities") or {}

    def rms(value) -> str:
        return "—" if value is None else f"{value:.2%}"

    return [
        ["1. Optimizer convergence", result.status, "; ".join(result.reasons) or "converged from every start"],
        ["2. Parameter identifiability (rank)", f"practical rank {result.practical_rank} of {len(result.parameter_names)}",
         f"condition number {result.condition_number:.4g}; {len(result.minima)} minimum/minima reached"
         if result.condition_number is not None else "not assessed"],
        ["3. FIT spectral residuals", quality.get("verdict", rft.FIT_NOT_ASSESSED),
         f"RMS {rms(quality.get('fit_rms_ln'))} (ln f) over {quality.get('fit_count', 0)} FIT record(s)"],
        ["4. HOLDOUT predictive residuals", quality.get("holdout_verdict", rft.NO_HOLDOUT),
         f"RMS {rms(quality.get('holdout_rms_ln'))} (ln f) over {quality.get('holdout_count', 0)} HOLDOUT record(s); they "
         "took no part in the fit"],
        (["5. Modal correspondence, branches and ambiguity", f"{rre.SHAPE_REVIEWED}; {block['branch']['verdict']}",
          block["branch"].get("statement", "") + " " + (identities.get("statement") or TRACKED_STATEMENT)]
         if is_tracked(block) else
         ["5. Modal correspondence and ambiguity", rre.RANK_HYPOTHESIS,
          identities.get("statement") or block["correspondence"]["statement"]]),
        ["6. Model assumptions", "DECLARED, NOT VERIFIED", " ".join(block.get("assumptions") or ASSUMPTIONS)],
        ["7. Physical validity", rft.NOT_ESTABLISHED, TRACKED_VALIDITY if is_tracked(block) else VALIDITY_TEXT],
    ]


def complete(block: dict, result: rft.TuningResult) -> dict:
    """The parts that follow from the saved facts and the result: how it may be presented, the stiffnesses, the
    constants and the statements. Computed here every time, also when a file is opened; never read from a file."""
    plate = rre.plate_from_document(block["plate"])
    quality = result.fit_quality or rft.assess_fit_quality(result.rows)
    minima = block.get("minima") or []
    if len(minima) != len(result.minima):
        raise rft.TuningRefused("The standalone-plate part does not list the minima of its own result.")
    for number, (row, minimum) in enumerate(zip(minima, result.minima), start=1):
        row.update(_minimum_moduli(result, minimum))  # the result's own values; only the HOLDOUT RMS is a saved fact
        row.update({key: minimum[key] for key in ("orientation", "nu12_material") if key in minimum})
        row.update(minimum=number, cost=float(minimum["cost"]), nu12=rft.minimum_nu(minimum, plate.nu12),
                   fit_rms_ln=_fit_rms(minimum["cost"], quality.get("fit_count", 0)))
    block["presentation"] = (tracked_presentation(result.status, quality, block, len(minima)) if is_tracked(block) else
                             presentation_of(result.status, quality, len(minima)))
    block["stiffness"] = rre._plain(stiffness_report(result, plate, minima))
    block["constants"] = rre._plain(constants_report(result, plate, block["presentation"], block.get("thickness_range_mm"),
                                                     minima))
    block["statements"] = rre._plain(statements(result, block))
    return block


def thickness_range_of(plate: rre.Plate, ranges: Optional[Mapping[str, Sequence[float]]]) -> Optional[list]:
    """The stated thickness range, checked by the uncertainty service's own rule; None when none is stated."""
    if not ranges or "thickness" not in ranges:
        return None
    problems = rru.range_problems(plate, {"thickness": ranges["thickness"]})
    if problems:
        raise rre.EstimationRefused(rre.INVALID_INPUT, " ".join(problems))
    return [float(v) for v in ranges["thickness"]]


def run_estimation(pset: PlateModalSet, plate: rre.Plate, request: rft.TuningRequest, cancel=None, progress=None,
                   ranges: Optional[Mapping[str, Sequence[float]]] = None, review: Optional[Mapping] = None,
                   tracking: Optional[tuple] = None) -> tuple:
    """(result, block). ``request`` holds the FIXED rank hypothesis and roles; ``ranges``: the stated input ranges, of
    which only the thickness is used here (for the conditional moduli). Refused before anything is solved: an
    inadmissible plate, an invalid correspondence, too few FIT records, an invalid thickness range.

    ``review`` (PLATE-DIRECT-SHAPE-REVIEW-01): a current shape review of the same plate, kept beside the result as a
    diagnostic. Without ``tracking`` it takes no part in the fit, which stays a frequency-only fit under the fixed rank
    hypothesis.

    ``tracking`` (PLATE-DIRECT-TRACKED-FIT-01): (point mapping, statement). The fit then follows the Ritz branches that
    the fixed ranks had at the reference constants of ``review``, which must be the current review of exactly these
    inputs: a missing or stale review is refused, and nothing falls back to the rank-only fit."""
    if tracking is not None:
        return _run_tracked(pset, plate, request, cancel, progress, ranges, review, tracking)
    inputs = check_request(pset, plate, request)
    thickness_range = thickness_range_of(plate, ranges)
    names = rft.PARAMETERIZATIONS[request.parameterization]
    request = replace(request, tracked_spectrum=None)
    result = _wrap_fit(lambda: rft.run_tuning(
        inputs, request, (), cancel, progress,
        "not used: there is no FE model; measured frequencies are compared with the Ritz model only"), plate)
    if result.status == rft.CANCELLED:
        return result, None
    statistical = {n: math.exp(v) - 1.0 for n, v in (result.log_sd or {}).items()}
    result = replace(
        result, quantities=quantity_table(pset, plate, names), assumptions=ASSUMPTIONS,
        warnings=[w for w in result.warnings if not w.startswith("FE classification unavailable")],
        accuracy_statement=("Frequency errors are not parameter errors. The statistical SD is conditional on the model, the "
                            "fixed rank hypothesis and the entered inputs; it leaves out the thickness, mass and dimension "
                            "uncertainty, the support and any wrong correspondence."
                            + (" Statistical SD: " + ", ".join(f"{n} ±{v:.1%}" for n, v in statistical.items())
                               if statistical else "")))
    block = {"schema": SCHEMA, "label": LABEL, "source": pset.source, "registration": {}, "set_identity": pset.identity,
             "plate": rre.plate_document(plate), "records": [[record, hz] for record, hz in pset.records], "fe_pairs": [],
             "frame": [], "review": None, "thickness_range_mm": thickness_range,
             "shape_review": None if review is None else review_document(review),
             "correspondence": {"kind": rre.RANK_HYPOTHESIS, "reference": None, "fitted": None,
                                "statement": CORRESPONDENCE_STATEMENT},
             "branch": {"verdict": rre.BRANCHES_NOT_FOLLOWED, "rows": [],
                        "statement": "No shape is compared in this route: the fixed ranks are plain frequency ranks."},
             "identities": identities_report(inputs, result, request),
             "minima": minima_report(inputs, result, request),
             "assumptions": list(ASSUMPTIONS), "validity": VALIDITY_TEXT}
    block = rre._plain(block)
    return result, complete(block, result)


def _wrap_fit(call, plate: rre.Plate):
    """The fit with the route's wording of the two refusals a search can end in."""
    try:
        return call()
    except PlateForwardRefusal as refusal:
        raise rre.EstimationRefused(rre.MODEL_REFUSED, f"The Ritz model refused a value during the fit: {refusal.reason}") from refusal
    except rft.TuningRefused as refusal:
        if "nu12*nu21" not in str(refusal):
            raise
        limit = f"below about {1.0 / abs(plate.nu12):.3g}" if plate.nu12 else "smaller"
        raise rre.EstimationRefused(rre.MODEL_REFUSED, (
            "The search reached values that are not admissible with the fixed nu12 (1 - nu12^2 Ey / Ex must stay "
            f"positive). Nothing was estimated. Use a smaller search range factor (for nu12 = {plate.nu12:g}: {limit}) "
            "or the form with one in-plane modulus.")) from refusal


def _run_tracked(pset: PlateModalSet, plate: rre.Plate, request: rft.TuningRequest, cancel, progress, ranges, review,
                 tracking: tuple) -> tuple:
    """The tracked fit of ``run_estimation``. One tracker serves the fit, the HOLDOUT predictions, every minimum and the
    branch report, so that all of them read the same correspondence."""
    mapping, statement = tracking
    request, rset, frame, inputs = tracked_request(pset, mapping, statement, plate, request, review)
    thickness_range = thickness_range_of(plate, ranges)
    names = rft.PARAMETERIZATIONS[request.parameterization]
    result = _wrap_fit(lambda: rft.run_tuning(
        inputs, request, (), cancel, progress,
        "not used: there is no FE model; measured frequencies are compared with the Ritz model only"), plate)
    if result.status == rft.CANCELLED:
        return result, None
    reference = rre.review_correspondence(review, rset, plate, request.observations, frame=frame)
    minima, (branch, fitted) = tracked_minima_report(result, request, rset, frame)
    statistical = {n: math.exp(v) - 1.0 for n, v in (result.log_sd or {}).items()}
    result = replace(
        result, quantities=quantity_table(pset, plate, names, review), assumptions=TRACKED_ASSUMPTIONS,
        warnings=[w for w in result.warnings if not w.startswith("FE classification unavailable")],
        accuracy_statement=("Frequency errors are not parameter errors. The statistical SD is conditional on the model, the "
                            "declared point mapping, the fixed correspondence and the entered inputs; it leaves out the "
                            "thickness, mass and dimension uncertainty, the support, the point positions and any wrong "
                            "correspondence."
                            + (" Statistical SD: " + ", ".join(f"{n} ±{v:.1%}" for n, v in statistical.items())
                               if statistical else "")))
    block = {"schema": SCHEMA, "label": LABEL_TRACKED, "source": pset.source, "registration": {},
             "set_identity": pset.identity, "plate": rre.plate_document(plate),
             "records": [[record, hz] for record, hz in pset.records], "fe_pairs": [], "frame": review["frame"],
             "review": None, "thickness_range_mm": thickness_range, "shape_review": review_document(review),
             "correspondence": {"kind": rre.SHAPE_REVIEWED, "reference": reference, "fitted": fitted,
                                "statement": TRACKED_STATEMENT},
             "branch": branch, "minima": minima, "assumptions": list(TRACKED_ASSUMPTIONS), "validity": TRACKED_VALIDITY,
             "tracking": tracking_record(rset, plate, request)}
    block = rre._plain(block)
    block["mac_change"] = rre._plain(mac_change_rows(block["correspondence"]["reference"],
                                                     block["correspondence"]["fitted"], block["branch"]))
    block["identities"] = rre._plain(tracked_identities_report(result, request, block))
    return result, complete(block, result)


# ----------------------------------------------------- PLATE-DIRECT-TRACKED-REFIT-FIX-01: refits of a tracked result
#
# The input assessment repeats the fit with one input changed. For a tracked result that is safe only when (1) the
# refits are tracked fits of the SAME tracking context that made the result, and (2) a changed input cannot quietly
# make "rank r at the reference" another physical mode. Both are enforced here, at the service boundary: the caller
# gives the result's own block (its provenance), and a tracked block is refitted only with the point mapping and
# statement it was made with. For every refit the fixed reference branches are recognised again on the changed plate by
# their Ritz shape (the M-weighted MAC between the Ritz coefficient vectors of the two plates, whose basis lives on the
# same normalized rectangle); the refit follows those modes, whatever their rank has become. A branch that cannot be
# recognised, or a refit whose FIT branches were not followed, is NOT_ASSESSED with its reason. Nothing is ever
# refitted by frequency rank in the place of a tracked refit.

TRACKING_REQUIRED, TRACKING_MISMATCH, BRANCH_NOT_CARRIED = ("TRACKING_CONTEXT_REQUIRED", "TRACKING_CONTEXT_DOES_NOT_MATCH",
                                                            "REFERENCE_BRANCH_NOT_RECOGNISED")


def tracking_record(rset, plate: rre.Plate, request: rft.TuningRequest) -> dict:
    """What a tracked result was tracked with: the modal set at its documented positions under the user's statements
    (one digest), the plate, the basis degree and the fixed branch of every record."""
    return {"set_identity": rset.identity, "plate_identity": plate.identity(), "degree": int(request.degree),
            "parameterization": request.parameterization,
            "branches": [[o.record, o.role, None if o.role == rft.EXCLUDED else int(o.surrogate_rank)]
                         for o in sorted(request.observations, key=lambda item: item.record)]}


def check_uncertainty_context(pset: PlateModalSet, plate: rre.Plate, request: rft.TuningRequest, result: rft.TuningResult,
                              block: Optional[Mapping], tracking: Optional[tuple]) -> bool:
    """True for a tracked result, False for a frequency-only one; every other case is refused. The result must come
    with its own block, the block must be the block of this modal set, plate and estimate, and a tracked block must
    come with the tracking context it records. Nothing is assumed, and nothing is downgraded to a rank-only refit."""
    def refuse(code: str, text: str):
        raise rre.EstimationRefused(code, text + " Nothing was refitted, and nothing is refitted by frequency rank "
                                                 "instead.")

    if not isinstance(block, Mapping) or block.get("schema") != SCHEMA:
        refuse(rre.INVALID_INPUT, "The input assessment needs the result's own standalone-plate part (its provenance); "
                                  "none was given.")
    try:
        same_plate = rre.plate_from_document(block["plate"]) == plate
        lowest = block["minima"][0]
        same_estimate = all(abs(float(lowest[name]) / float(result.fitted[name]) - 1.0) < 1.0e-9
                            for name in ("E1", "E2", "G12"))
        kind = block["correspondence"]["kind"]
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError, rft.TuningRefused):
        refuse(rre.INVALID_INPUT, "The result's standalone-plate part is incomplete: its plate, estimate or kind of "
                                  "correspondence cannot be read.")
    if block.get("set_identity") != pset.identity:
        refuse(TRACKING_MISMATCH, "The result was made from another modal set than the one given.")
    if not same_plate:
        refuse(TRACKING_MISMATCH, "The result was made for another plate than the one given.")
    if not same_estimate:
        refuse(TRACKING_MISMATCH, "The given result is not the estimate its standalone-plate part describes.")
    if kind != rre.SHAPE_REVIEWED:
        if kind != rre.RANK_HYPOTHESIS:
            refuse(rre.INVALID_INPUT, "The result names a kind of correspondence this route cannot have.")
        if tracking is not None:
            refuse(TRACKING_MISMATCH, "A tracking context was given for a frequency-only result: it was not fitted on "
                                      "followed branches, and it is not assessed as if it had been.")
        return False
    if tracking is None or tracking[0] is None or tracking[1] is None:
        refuse(TRACKING_REQUIRED, "This is a tracked result: its refits need the point mapping and the statement it was "
                                  "fitted with, and none was given.")
    record = block.get("tracking")
    if not isinstance(record, Mapping):
        refuse(TRACKING_REQUIRED, "The tracked result does not record what it was tracked with, so a tracking context "
                                  "cannot be shown to be its own.")
    mapping, statement = tracking
    rset, _frame, _facts = _mapped(pset, mapping, statement, plate)
    now = rre._plain(tracking_record(rset, plate, request))
    differing = [name for name in ("set_identity", "plate_identity", "degree", "parameterization", "branches")
                 if now[name] != record.get(name)]
    if differing:
        words = {"set_identity": "the modal file, the point-coordinate document or a statement about it",
                 "plate_identity": "the plate", "degree": "the basis degree", "parameterization": "the fitted form",
                 "branches": "the fixed branches or roles"}
        refuse(TRACKING_MISMATCH, "The tracking context is not the one the result was fitted with: "
                                  + ", ".join(words[name] for name in differing) + " changed.")
    if (block.get("branch") or {}).get("verdict") != rre.BRANCHES_TRACKED:
        refuse(rre.INVALID_INPUT, "The FIT branches of the result itself were not followed to its fitted values: the "
                                  "sensitivity of such an estimate is not assessed.")
    return True


def carried_request(reference, plate: rre.Plate, changed: rre.Plate, request: rft.TuningRequest) -> tuple:
    """(the request for the changed plate, what was done). ``reference``: the Ritz solution of the ORIGINAL plate at its
    reference constants. Each fixed branch (a rank there) is recognised among the modes of the changed plate at the same
    constants by Ritz shape, one-to-one, at the Ritz service's own tracking level; the returned request names the
    rank that branch has on the changed plate. A branch that is not recognised is refused: it is never replaced by the
    mode that happens to have its old rank."""
    included = [o for o in request.observations if o.role in (rft.FIT, rft.HOLDOUT)]
    count = reference.coefficients.shape[1]
    solution = rre._solve(rre.plate_inputs(changed), request.degree, count, changed.reference)
    cross = reference.coefficients.T @ reference.mass @ solution.coefficients
    norms = (np.einsum("ij,ij->j", reference.coefficients, reference.mass @ reference.coefficients)[:, np.newaxis]
             * np.einsum("ij,ij->j", solution.coefficients, reference.mass @ solution.coefficients)[np.newaxis, :])
    mac = cross * cross / norms
    rows = np.array([o.surrogate_rank - 1 for o in included], dtype=int)
    picked, columns = rre.linear_sum_assignment(-mac[rows])
    found = {included[i].record: (int(columns[j]) + 1, float(mac[rows[i], columns[j]])) for j, i in enumerate(picked)}
    weak = {record: value for record, (_rank, value) in found.items() if value < rre.TRACKING_MINIMUM_MAC}
    if weak:
        raise rre.EstimationRefused(BRANCH_NOT_CARRIED, (
            "The fixed reference branch of record(s) " + ", ".join(f"{record} (MAC {value:.3f})" for record, value
                                                                    in sorted(weak.items()))
            + f" is not recognised on the changed plate at the reference constants (tracking level "
              f"{rre.TRACKING_MINIMUM_MAC:g}): it is ambiguous or lost there. The refit is NOT_ASSESSED; the record is "
              "not compared with whatever mode has its old rank."))
    moved = {o.record: [o.surrogate_rank, found[o.record][0]] for o in included if found[o.record][0] != o.surrogate_rank}
    observations = tuple(replace(o, surrogate_rank=found[o.record][0]) if o.record in found else o
                         for o in request.observations)
    note = {"reference_ranks_moved": moved, "lowest_reference_mac": min(value for _rank, value in found.values())}
    return replace(request, observations=observations, tracked_spectrum=None,
                   correspondence=rft.DECLARED if moved else request.correspondence), note


def _no_refit(*_args):
    raise rre.EstimationRefused(rre.INVALID_INPUT, "There is no estimate to refit.")


def run_uncertainty(pset: PlateModalSet, plate: rre.Plate, request: rft.TuningRequest, result: rft.TuningResult,
                    ranges: Mapping[str, Sequence[float]], cancel=None, progress=None,
                    tracking: Optional[tuple] = None, block: Optional[Mapping] = None) -> Optional[dict]:
    """The uncertainty service's sensitivities and one-input ranges, every refit by this route's own fit. Like that
    service it needs ONE estimate: a result with competing minima is refused there.

    ``block``: the standalone-plate part of ``result`` (its provenance), required. ``tracking``: (point mapping,
    statement), required for a tracked result and refused for a frequency-only one; it must be the context the result
    records (``check_uncertainty_context``). Every refit of a tracked result is a tracked fit of the changed plate, on
    the reference branches of the result recognised again by Ritz shape (``carried_request``). A refit whose review,
    tracking or branch recognition is refused, or whose FIT branches were not followed, is listed as NOT_ASSESSED with
    its reason; it is never replaced by a rank-only refit. ``tracked_refits`` in the outcome lists what every refit
    did."""
    if result.status not in (rft.SUPPORTED, rft.MIRROR):  # the uncertainty service's own refusal, in its own words
        return rru.run_uncertainty(pset, plate, request, None, result, ranges, cancel, progress, estimate=_no_refit)
    if not check_uncertainty_context(pset, plate, request, result, block, tracking):
        return rru.run_uncertainty(pset, plate, request, None, result, ranges, cancel, progress,
                                   estimate=lambda changed, same, c, p: run_estimation(pset, changed, same, c, p))
    mapping, statement = tracking
    top = max(o.surrogate_rank for o in request.observations if o.role in (rft.FIT, rft.HOLDOUT))
    reference = rre._solve(rre.plate_inputs(plate), request.degree, rre._window(top, request.degree), plate.reference)
    log = []

    def refit(changed, same, c, p):
        entry = {"changed": {name: getattr(changed, name) for name in changed.__dataclass_fields__
                             if getattr(changed, name) != getattr(plate, name)}, "status": rru.NOT_ASSESSED, "reason": ""}
        log.append(entry)
        try:
            carried, note = carried_request(reference, plate, changed, same)
            entry.update(note)
            review = shape_review(pset, mapping, statement, changed, carried.degree)
            refitted, part = run_estimation(pset, changed, carried, c, p, review=review, tracking=tracking)
            if part is not None:
                entry["branch_verdict"] = part["branch"]["verdict"]
                failed = [row for row in part["branch"]["rows"] if row["status"] != rre.TRACKED and row["role"] == rft.FIT]
                if failed or not is_tracked(part):
                    raise rre.EstimationRefused(BRANCH_NOT_CARRIED, (
                        "In the refit the FIT branch of record(s) " + ", ".join(
                            f"{row['record']} ({row['status']})" for row in failed) + " was not followed from the "
                        "reference to the fitted values (ambiguous or lost): the refit is NOT_ASSESSED."))
                if refitted.status in (rft.SUPPORTED, rft.MIRROR):
                    entry["status"] = rru.ASSESSED
                else:
                    entry["reason"] = f"the refit gives no estimate (optimizer status {refitted.status})"
            return refitted, part
        except rft.TuningRefused as refusal:
            entry["reason"] = str(refusal)
            raise

    found = rru.run_uncertainty(pset, plate, request, None, result, ranges, cancel, progress, estimate=refit)
    if found is not None:
        found["tracked_refits"] = rre._plain(log)
        found["tracking"] = dict(block["tracking"])
    return found


# -------------------------------------------------- GUI-PREVIEW-R2: the competing solutions side by side, at their own values
#
# Every solution of a finished estimation at ITS OWN fitted values: the frequencies of its modes, how strongly each of them
# answers to every parameter, and, with placed measurement points, the shape review of ``shape_review`` with the fitted
# values in the place of declared reference constants. It is a picture of the alternatives for a reader. No solution is
# ranked, chosen or accepted here, no record is paired, and nothing is fitted again.

COMPARISON_SCHEMA, COMPARISON_KEY = "plate-solution-comparison/1", "solution_comparison"
COMPARISON_LABEL = ("SHAPE_REVIEW_AT_THE_FITTED_VALUES_OF_ONE_HYPOTHESIS — POINT_MAPPING_DECLARED_NOT_VERIFIED — NO_PAIRING — "
                    "NO_SOLUTION_CHOSEN — NOT_A_REGISTRATION — NOT_PRODUCTION_AUTO_ID")
COMPARISON_NOTE = ("The solutions are shown at their own fitted values. A higher MAC or a lower error does not choose a "
                   "solution, an orientation or a material property.")
FITTED_LIMIT = ("The model shapes are those of ONE fitted hypothesis, of a free homogeneous Kirchhoff plate. The values come "
                "from the frequencies only; no MAC took part in finding them, and a high MAC does not confirm them.")
# form: (the values a solution has, which of them the estimation held)
FORMS = {"E1_E2_G12": (("E1", "E2", "G12", "nu12"), ("nu12",)), "E_G12": (("E", "G12", "nu12"), ("nu12",)),
         "E_G12_NU12": (("E", "G12", "nu12"), ()), "ISOTROPIC": (("E", "nu"), ()), "ISOTROPIC_NU_HELD": (("E", "nu"), ("nu",))}
SENSITIVITY_STEP = 1.0e-5  # of ln p or of nu, for the closed-form stiffnesses only: numerical
NU_PER_UNIT = "d ln f / d nu"  # a comparison of before ABM-PLATE-H-01 holds d ln f / d ln nu, and none for nu <= 0


def constants_of(values: Mapping[str, float]) -> tuple:
    """(E1, E2, G12, nu12) of a solution of any form."""
    nu = float(values["nu"] if "nu" in values else values["nu12"])
    E1, E2 = float(values.get("E1", values.get("E"))), float(values.get("E2", values.get("E")))
    return E1, E2, float(values["G12"]) if "G12" in values else E1 / (2.0 * (1.0 + nu)), nu


def _solution_plate(plate: rre.Plate, values: Mapping[str, float]) -> rre.Plate:
    E1, E2, G12, nu = constants_of(values)
    return replace(plate, nu12=nu, reference=(E1, E2, G12))


def _spectrum(plate: rre.Plate, values: Mapping[str, float], degree: int, count: int) -> np.ndarray:
    at = _solution_plate(plate, values)
    return np.asarray(rre._solve(rre.plate_inputs(at), degree, count, at.reference).frequencies_hz, dtype=float)


def mode_sensitivity(solution, values: Mapping[str, float], thickness_mm: float) -> dict:
    """{parameter: d ln f of every mode} from the modes themselves, q^T dK q / (2 lambda q^T M q): by ln p for a modulus, by nu
    itself for a Poisson ratio. Every number belongs to one mode of this solution, also beside a crossing; inside a cluster of
    equal frequencies, or in one the window cuts, a single mode is not defined and the value is NaN."""
    q, out = solution.coefficients, {}
    parts = {name: np.sum(q * (matrix @ q), axis=0) for name, matrix in solution.matrices.by_name().items()}
    undefined = sorted({int(k) for cluster in solution.clusters for k in cluster if int(k) < q.shape[1]})
    for name, value in values.items():
        poisson = name.startswith("nu")
        ends = []
        for sign in (1.0, -1.0):
            E1, E2, G12, nu = constants_of({**values, name: value + sign * SENSITIVITY_STEP if poisson else
                                            value * math.exp(sign * SENSITIVITY_STEP)})
            ends.append(rft.bending_stiffness(E1, E2, nu, G12, thickness_mm))
        slope = sum((getattr(ends[0], k) - getattr(ends[1], k)) / (2.0 * SENSITIVITY_STEP) * part for k, part in parts.items())
        out[name] = slope / (2.0 * np.asarray(solution.eigenvalues, dtype=float))
        out[name][undefined] = math.nan
    return out


def material_sensitivity(slopes: Mapping[str, np.ndarray], values: Mapping[str, float]) -> dict:
    """``mode_sensitivity`` of a solution with the material turned by 90 degrees, along the parameters the material itself has. In plate
    axes nu12 along x is held when E1 or E2 changes; the material holds ITS nu12 (the one of the direction along y), and
    nu_xy = nu12 E1 / E2 then moves with both moduli. Parameters: E1 and E2 along x and y, G12, and the material's own nu12."""
    nu, ratio = float(values["nu12"]), float(values["E1"]) / float(values["E2"])
    return {"E1": slopes["E1"] + nu * slopes["nu12"], "E2": slopes["E2"] - nu * slopes["nu12"], "G12": slopes["G12"],
            "nu12": slopes["nu12"] * ratio}


def solution_ranks(pset: PlateModalSet, plate: rre.Plate, request: rft.TuningRequest, minima: Sequence[Mapping],
                   review: Optional[Mapping] = None, tracking: Optional[tuple] = None) -> list:
    """[{record: the model rank it is compared with}] for every solution of an E1 / E2 / G12 result: the fixed ranks, or in a
    tracked result the ranks its followed branches have at that solution."""
    included = [o for o in request.observations if o.role in (rft.FIT, rft.HOLDOUT)]
    fixed = {o.record: int(o.surrogate_rank) for o in included}
    if tracking is None:
        return [dict(fixed) for _minimum in minima]
    request, rset, frame, _inputs = tracked_request(pset, tracking[0], tracking[1], plate, request, review)
    found = []
    for minimum in minima:  # a branch that was not followed there has no rank: it is never given the one it once had
        report, _table = _branches_at(rset, frame, request.tracked_spectrum, (minimum["E1"], minimum["E2"], minimum["G12"]),
                                      request.observations, rft.minimum_nu(minimum, plate.nu12))
        found.append({row["record"]: int(row["fitted_rank"]) for row in report["rows"]
                      if row["status"] == rre.TRACKED and row["fitted_rank"] is not None})
    return found


def compare_solutions(pset: PlateModalSet, plate: rre.Plate, form: str, solutions: Sequence[Mapping],
                      observations: Sequence[rft.Observation], degree: int, mapping: Optional[PointMapping] = None,
                      statement: Optional[MappingStatement] = None, cancel=None, progress=None) -> Optional[dict]:
    """The comparison of ``solutions`` ({"number", "values", "ranks": {record: rank}}), or None when cancelled. Without a
    usable point mapping it holds the frequencies and sensitivities, and the reason why there are no shapes."""
    names, held = FORMS[form]
    roles = {o.record: o.role for o in observations}
    count = rre._window(max([len(pset.records)] + [rank for s in solutions for rank in s["ranks"].values()]), degree)
    problem, facts, solves = "", None, 0
    if mapping is None or statement is None:
        problem = "The position of the measurement points on the plate is not stated."
    elif solutions:
        try:
            _rset, _frame, facts = _mapped(pset, mapping, statement, _solution_plate(plate, solutions[0]["values"]))
        except rft.TuningRefused as refusal:
            problem = str(refusal)
    items, display = [], None
    for solution in solutions:
        if cancel is not None and cancel.is_set():
            return None
        values = {name: float(solution["values"][name]) for name in names}
        at = _solution_plate(plate, values)
        solved = rre._solve(rre.plate_inputs(at), degree, count, at.reference)
        hz = np.asarray(solved.frequencies_hz, dtype=float)
        slopes = mode_sensitivity(solved, values, float(plate.thickness_mm))
        along = material_sensitivity(slopes, values) if solution.get("turned") and form == "E1_E2_G12" else None
        solves += 1
        if progress is not None:
            progress(solves)
        rows = []
        for record, record_hz in pset.records:
            rank = solution["ranks"].get(record)
            rows.append({"record": int(record), "role": roles.get(record, rft.EXCLUDED), "exp_hz": float(record_hz), "rank": rank,
                         "model_hz": None if rank is None else float(hz[rank - 1]),
                         "sensitivity": None if rank is None else {
                             name: None if math.isnan(slope[rank - 1]) else float(slope[rank - 1]) for name, slope in slopes.items()}})
            if along is not None and rank is not None:
                rows[-1]["material_sensitivity"] = {name: None if math.isnan(slope[rank - 1]) else float(slope[rank - 1])
                                                    for name, slope in along.items()}
        E1, E2, G12, nu = constants_of(values)
        stiffness = rft.bending_stiffness(E1, E2, nu, G12, float(plate.thickness_mm))
        item = {"number": int(solution["number"]), "values": values,
                "stiffness": {name: float(getattr(stiffness, name)) for name in ("D11", "D22", "D12", "D66")}, "rows": rows,
                "spectrum_hz": [float(v) for v in hz], "shapes": None, "ritz": None}
        if along is not None:
            item["turned"] = True
        if facts is not None:
            if cancel is not None and cancel.is_set():
                return None
            review = shape_review(pset, mapping, statement, _solution_plate(plate, values), degree)
            item["shapes"] = fitted_review(review_document(review))
            item["ritz"] = [[round(float(v), 4) for v in _unit(shape)] for shape in review["display"]["ritz"]]
            if display is None:
                display = {"x_mm": [round(float(v), 4) for v in review["display"]["x_mm"]],
                           "y_mm": [round(float(v), 4) for v in review["display"]["y_mm"]],
                           "measured": [[round(float(v), 4) for v in _unit(shape)] for shape in review["display"]["measured"]]}
            solves += 2
        items.append(item)
    return rre._plain({"schema": COMPARISON_SCHEMA, "note": COMPARISON_NOTE, "form": form, "parameters": list(names),
                       "nu_sensitivity": NU_PER_UNIT, "held": list(held), "degree": int(degree), "source": dict(pset.source),
                       "plate": {key: float(getattr(plate, key)) for key in ("length_mm", "width_mm", "thickness_mm", "mass_g")},
                       "solutions": items, "display": display, "shapes_problem": problem, "input_ranges": {}, "solves": solves})


def without_shapes(comparison: Mapping, reason: str) -> dict:
    """The comparison without its shape part: the measurement points it rested on are no longer the stated ones."""
    return dict(comparison, display=None, shapes_problem=reason,
                solutions=[dict(item, shapes=None, ritz=None) for item in comparison["solutions"]])


def _unit(shape) -> np.ndarray:
    shape = np.asarray(shape, dtype=float)
    return shape / (float(np.max(np.abs(shape))) or 1.0)


def fitted_review(review: dict) -> dict:
    """A shape review made at the fitted values of one solution, with the label and the limitations that belong to it."""
    review = dict(review, label=COMPARISON_LABEL)
    review["limitations"] = [FITTED_LIMIT if "DECLARED reference stiffnesses" in text else text for text in
                             review_limitations(review["mapping"])]
    return review


def comparison_from_document(document, solutions: Sequence[Mapping]) -> dict:
    """A saved comparison, checked against the solutions of the result it was saved with; nothing is calculated. The notes,
    labels and limitations are this program's own."""
    if not isinstance(document, Mapping) or document.get("schema") != COMPARISON_SCHEMA:
        raise rft.TuningRefused("The file holds a solution comparison of another version; it is not opened.")
    try:
        found = rft.restore_record_keys(dict(document))
        found["note"] = COMPARISON_NOTE
        names, held = FORMS[found["form"]]
        if list(names) != found["parameters"] or list(held) != found["held"]:
            raise ValueError("its parameters are not those of its form")
        if [item["number"] for item in found["solutions"]] != [int(s["number"]) for s in solutions]:
            raise ValueError("it does not list the solutions of the result")
        points, display = None, found["display"]
        if display is not None:
            points = len(display["x_mm"])
            measured = np.asarray(display["measured"], dtype=float)
            if len(display["y_mm"]) != points or measured.ndim != 2 or measured.shape[1] != points or not np.all(
                    np.isfinite(measured)) or not np.all(np.isfinite(np.asarray(display["x_mm"] + display["y_mm"], dtype=float))):
                raise ValueError("the measured shapes are incomplete")
        if any(not (isinstance(found["plate"][key], (int, float)) and found["plate"][key] > 0.0)
               for key in ("length_mm", "width_mm", "thickness_mm", "mass_g")):
            raise ValueError("the plate is not given")
        for item, solution in zip(found["solutions"], solutions):
            for name in names:
                if abs(float(item["values"][name]) - float(solution["values"][name])) > 1.0e-6 * abs(float(solution["values"][name])):
                    raise ValueError(f"solution {item['number']} has another {name} than the result")
            for name in ("D11", "D22", "D12", "D66"):
                float(item["stiffness"][name])
            for row in item["rows"]:
                row["record"], row["role"], float(row["exp_hz"]), row["rank"]
                if row["rank"] is not None and not float(row["model_hz"]) > 0.0:
                    raise ValueError("a model frequency is not positive")
                for key in ("sensitivity", "material_sensitivity"):
                    if row.get(key) is not None and (set(row[key]) != set(names) or any(
                            v is not None and not math.isfinite(float(v)) for v in row[key].values())):
                        raise ValueError("a sensitivity is incomplete")
            if item["shapes"] is not None:
                item["shapes"] = fitted_review(review_from_document(item["shapes"]))
                ritz = np.asarray(item["ritz"], dtype=float)
                if display is None or ritz.shape != (len(item["shapes"]["ranks"]), points) or not np.all(np.isfinite(ritz)):
                    raise ValueError("the model shapes are incomplete")
                if len(display["measured"]) != len(item["shapes"]["records"]):
                    raise ValueError("the measured shapes do not belong to the records")
        found["input_ranges"] = {key: [float(v) for v in pair] for key, pair in (found.get("input_ranges") or {}).items()}
    except rft.TuningRefused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The saved solution comparison is damaged ({type(error).__name__}: {error}).") from None
    return found


def export_document(result: rft.TuningResult, block: Mapping, stability: Optional[Mapping] = None) -> dict:
    """The tuning service's export of the result with the standalone part; no Abaqus block is written (there is no INP)."""
    plate = rre.plate_from_document(block["plate"])
    source = block["source"]
    sources = {"inp": "", "inp_sha256": "", "dat": "", "unv": source.get("experimental_path") or source.get("experimental_file", ""),
               "unv_sha256": source.get("experimental_sha256", ""), "modal_set": source.get("modal_set_title", "")}
    document = rft.export_document(result, rre.plate_inputs(plate), sources, stability)
    document[EXPORT_KEY] = dict(block)
    document["statement"] = (("Shape-tracked diagnostic hypothesis of a standalone Kirchhoff-Ritz plate: no FE model; the "
                              "fit followed Ritz branches fixed by the user after a shape review on a declared point "
                              "mapping that is not verified; no mode identity. Not a verified estimate, not a material "
                              "property, not a production identification. " + LABEL_TRACKED) if is_tracked(block) else
                             ("Frequency-only diagnostic hypothesis of a standalone Kirchhoff-Ritz plate: no FE model, no "
                              "physical point mapping, no mode identity. Not a verified estimate, not a material property, "
                              "not a production identification. " + LABEL))
    return document


_BLOCK_KEYS = ("schema", "label", "source", "set_identity", "plate", "records", "correspondence", "branch", "identities",
               "minima", "assumptions", "validity")


def block_from_export(document: Mapping, result: rft.TuningResult) -> Optional[dict]:
    """The standalone part of an export, or None when the export has none. The presentation, the stiffnesses, the
    constants and the statements are computed again from the saved facts; a file cannot raise its own status."""
    block = document.get(EXPORT_KEY)
    if block is None:
        return None
    if not isinstance(block, dict) or block.get("schema") != SCHEMA or block.get("label") not in (LABEL, LABEL_TRACKED):
        raise rft.TuningRefused("The export holds a standalone-plate part of another version; it is not opened.")
    missing = [key for key in _BLOCK_KEYS if key not in block]
    if missing:
        raise rft.TuningRefused(f"The standalone-plate part is incomplete: {', '.join(missing)} missing.")
    block = rft.restore_record_keys(dict(block))
    try:
        kind = block["correspondence"]["kind"]
        if kind not in (rre.RANK_HYPOTHESIS, rre.SHAPE_REVIEWED):
            raise rft.TuningRefused("The standalone-plate part names a correspondence this route cannot have.")
        if (block["label"] == LABEL_TRACKED) != (kind == rre.SHAPE_REVIEWED):
            raise rft.TuningRefused("The standalone-plate part carries the label of another kind of fit; it is not opened.")
        block["correspondence"]["statement"] = TRACKED_STATEMENT if kind == rre.SHAPE_REVIEWED else CORRESPONDENCE_STATEMENT
        plate = rre.plate_from_document(block["plate"])
        problems = plate_problems(plate)
        if problems:
            raise rft.TuningRefused("The saved plate is not admissible: " + " ".join(problems))
        saved_range = block.get("thickness_range_mm")
        block["thickness_range_mm"] = thickness_range_of(plate, {"thickness": saved_range} if saved_range else None)
        for row in block["identities"]["rows"]:
            row["record"], row["status"], row["note"], row["role"]
        block["identities"]["ambiguity"], block["identities"]["statement"]
        if block.get("shape_review") is not None:
            block["shape_review"] = review_from_document(block["shape_review"])
        if kind == rre.SHAPE_REVIEWED:  # a tracked result is shown only with every fact its presentation rests on
            if block.get("shape_review") is None:
                raise rft.TuningRefused("The tracked standalone-plate part has no shape review; it is not opened.")
            for key in ("reference", "fitted"):
                table = block["correspondence"][key]
                table["rows"], table["groups"], table["contradicting"], table["uncertain"], table["holdout_not_agreeing"]
            if block["branch"]["verdict"] not in (rre.BRANCHES_TRACKED, rre.BRANCH_NOT_IDENTIFIABLE):
                raise rft.TuningRefused("The tracked standalone-plate part does not say what became of its branches.")
            for row in block["branch"]["rows"]:
                row["record"], row["status"], row["reference_rank"], row["fitted_rank"], row["mac_to_reference"]
            failed = [row for row in block["branch"]["rows"] if row["status"] != rre.TRACKED and row["role"] == rft.FIT]
            if bool(failed) != (block["branch"]["verdict"] == rre.BRANCH_NOT_IDENTIFIABLE):
                raise rft.TuningRefused("The branch verdict of the tracked part contradicts its own rows.")
            block["mac_change"] = rre._plain(mac_change_rows(block["correspondence"]["reference"],
                                                             block["correspondence"]["fitted"], block["branch"]))
            block["assumptions"], block["validity"] = list(TRACKED_ASSUMPTIONS), TRACKED_VALIDITY
        complete(block, result)
    except rft.TuningRefused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The standalone-plate part is damaged ({type(error).__name__}: {error}).") from None
    return block


__all__ = ["ASSUMPTIONS", "BRANCH_FIXED", "COMPARISON_KEY", "EmbeddedGeometry", "GeometryPlacement", "compare_solutions",
           "comparison_from_document", "constants_of", "embedded_geometry", "embedded_mapping", "placed_points",
           "plate_outline", "solution_ranks", "without_shapes",
           "COMPETING", "COMPETING_TRACKED", "LABEL_TRACKED", "SHAPE_TRACKED",
           "TRACKED_STATEMENT", "is_tracked", "mac_change_rows", "tracked_request", "BRANCH_NOT_CARRIED", "TRACKING_MISMATCH", "TRACKING_REQUIRED", "carried_request",
           "check_uncertainty_context", "tracking_record", "EXPORT_KEY", "FRAME_TEXT", "FREQUENCY_ONLY", "INPUT_CATEGORIES", "LABEL",
           "MAPPING_CONDITIONAL", "MAPPING_DECLARED", "MAPPING_REQUIRED", "MappingStatement", "NEUTRAL_REFERENCE",
           "NO_ESTIMATE", "NO_MAPPING", "NOT_AN_IDENTITY", "PLATE_AXIS_VALUES", "PlateModalSet", "PlateShapes", "PointMapping", "SCHEMA",
           "SHAPE_LABEL", "SHAPE_SCHEMA", "SHOWN_STATUSES", "UNRESOLVED", "WITHHELD", "block_from_export", "check_request", "check_review",
           "complete", "constants_report", "export_document", "identities_report", "minima_report", "modal_set",
           "plate_problems", "plate_shapes", "point_coordinates", "presentation_of", "quantity_table", "review_correspondence",
           "review_document", "review_from_document", "review_key", "review_limitations", "run_estimation",
           "run_uncertainty", "shape_review", "statement_problems", "statements", "stiffness_report", "thickness_range_of"]
