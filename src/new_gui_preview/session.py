"""The preview's link to the existing estimation page: one hidden ``ResearchTuningPanel`` does every read, check,
calculation, export and reopening. ``Session`` holds what is typed in the preview, hands it over, and says in short words
what is still missing. No estimation rule lives here."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from new_gui import research_tuning_model as rm
from new_gui.research_tuning_panel import ResearchTuningPanel
from services import orthotropic_nu_profile as onp
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft
from services import standalone_isotropic_plate as sip
from services import standalone_plate_estimation as spe
from services import thickness_study as ts

ORTHOTROPIC, ISOTROPIC = rm.WORKFLOW_ORTHOTROPIC, rm.WORKFLOW_ISOTROPIC
SETUP, FREQUENCIES, RESULTS = "Setup", "Frequencies", "Results"
FREE, TIED, WITH_NU, ISO_NU, ISO_HELD = "free", "tied", "with_nu", "iso_nu", "iso_held"
# value: (title, what is estimated and held)
MODES = {ORTHOTROPIC: ((FREE, "E1 and E2 independently", "Estimates E1, E2, G12. ν12 is fixed. For most orthotropic plates."),
                       (TIED, "E1 = E2", "Estimates E and G12. ν12 is fixed. Only for equal bending stiffness along length and width."),
                       (WITH_NU, "E1 = E2 with ν12", "Estimates E, G12 and ν12. Takes a few minutes.")),
         ISOTROPIC: ((ISO_NU, "E and ν", "Estimates both from the frequencies. No value has to be entered."),
                     (ISO_HELD, "E with fixed ν", "Estimates E. ν is fixed at the entered value."))}
FORMS = {FREE: rft.FREE, TIED: rft.TIED, WITH_NU: rm.NU_FORM}
FITTED = {FREE: ("E1", "E2", "G12"), TIED: ("E", "G12")}
GEOMETRY = (("length", "Length", "mm"), ("width", "Width", "mm"), ("thickness", "Thickness", "mm"), ("mass", "Mass", "g"))
ORIGINS = (("", "Choose…"), *rm.SOURCE_KINDS, ("other", "Other, described beside"))
MEASURED, DECLARED = rre.MEASURED, rre.DECLARED
# the length unit of the points in a modal file: mm in one file unit
UNITS = (("", "Choose…"), ("1000", "metres"), ("10", "centimetres"), ("1", "millimetres"), ("25.4", "inches"), ("304.8", "feet"))
NU_KINDS = (("", "This value is…"), (MEASURED, "measured on this plate"), (DECLARED, "a research assumption"))
POINT_CHECKS = ("origin", "axes", "face", "dof")
CALCULATIONS = ("registered_fit", "nu_profile", "isotropic", "thickness_study")
SOLVES_PER_NODE = 4.6  # of the ν12 profile, observed: it only scales the progress bar


def number(text) -> Optional[float]:
    try:
        return float(str(text).strip().replace(",", "."))
    except ValueError:
        return None


class Session(QObject):
    changed = Signal()
    finished = Signal()  # a calculation ended with a result to show, or a saved result was opened

    def __init__(self, parent, ask_confirm=None):
        super().__init__(parent)
        self.engine = ResearchTuningPanel(ask_confirm=ask_confirm)
        self.engine.setParent(parent)
        self.engine.hide()
        self.engine.set_isotropic_view(rm.ISO_VIEW_DETAILED)  # one plate form and one table serve both types
        self.engine.set_workflow(ORTHOTROPIC)
        self.engine.keep_result_with_points = True
        self.workflow = ORTHOTROPIC
        self.modes = {ORTHOTROPIC: FREE, ISOTROPIC: ISO_NU}
        self.texts = {key: "" for key in ("length", "width", "thickness", "mass", "nu12", "E1", "E2", "G12")}
        self.origin, self.origin_text = "", ""
        self.own_categories: dict = {}  # per value, when the user states it apart from the origin
        self.degree, self.factor = "14", "10"
        self.search = {}  # {(name, "initial" | "low" | "high"): text}
        self.iso_reference = f"{rm.NU_REFERENCE_NU:g}"  # where the ranks of an isotropic plate are read when ν is estimated
        self.ranges: dict = {}  # {"low_mass": text, ...}
        self.clear_placement()
        self.nu_point = {"nu": f"{rm.NU_REFERENCE_NU:g}", "ratio": f"{rm.NU_REFERENCE_RATIO:g}", "sd": ""}
        self.ranks: dict = {}
        self.started = 0.0
        self.solves = 0
        self._running = ""
        self.points_refusal = ""
        self._records = ()
        self._waiting = False
        self.engine.changed.connect(self._soon)
        self.engine._bridge.solved.connect(self._solved)

    # ------------------------------------------------------------------------------------------ what is entered

    @property
    def mode(self) -> str:
        return self.modes[self.workflow]

    @property
    def records(self) -> tuple:
        engine = self.engine
        return tuple(engine.registered.records) if engine.standalone and engine.registered is not None else ()

    def categories(self) -> dict:
        """What every entered value is, as the user stated it: the origin says it for the four measured quantities. A held
        Poisson ratio is stated by itself; where it is estimated only a numerical reference stands in its place."""
        base = {"specimen": MEASURED, "": ""}.get(self.origin, DECLARED)
        found = {key: base for key, _caption, _unit in GEOMETRY}
        found["nu12"] = "" if self.nu_held() else DECLARED
        return {**found, **{k: v for k, v in self.own_categories.items() if v and (k != "nu12" or self.nu_held())}}

    def nu_held(self) -> bool:
        return self.mode in (FREE, TIED, ISO_HELD)

    def plate_texts(self) -> dict:
        """The entries as the page takes them: with ν estimated for an isotropic plate the numerical reference is its ν."""
        return {**self.texts, "nu12": self.iso_reference} if self.mode == ISO_NU else dict(self.texts)

    def set_workflow(self, name: str) -> None:
        self.workflow = name
        self.engine.set_workflow(name)
        self.push()

    def set_mode(self, mode: str) -> None:
        self.modes[self.workflow] = mode
        self.push()

    def edit(self, key: str, text: str) -> None:
        self.texts[key] = text
        self.push()

    def set_rank(self, record: int, text: str) -> None:
        self.ranks[record] = text.strip()
        self.push()

    def set_role(self, record: int, role: str) -> None:
        self.engine.set_role(record, role)
        self.push()

    def reset_assignment(self) -> None:
        """The proposal again: the frequency order as ranks, the page's usual roles."""
        repeated = self.engine.repeated
        holdout = rm.default_holdout([item for item in self.records if item[0] not in repeated])
        self.ranks = {record: str(rank) for record, rank in rft.default_ranks(self.records).items()}
        for record, _hz in self.records:
            self.engine.set_role(record, rft.EXCLUDED if record in repeated else rft.HOLDOUT if record in holdout else rft.FIT)
        self.push()

    def _declared(self) -> str:
        """Only the ranks that differ from the frequency order, as the page takes them."""
        default, roles = rft.default_ranks(self.records) if self.records else {}, self.engine.roles()
        return ", ".join(f"{record}:{text}" for record, text in sorted(self.ranks.items())
                         if roles.get(record) != rft.EXCLUDED and text and text != str(default.get(record)))

    def push(self) -> None:
        """Hand everything that is entered to the page; what did not change is not touched, so a result of the same entries
        stays and a result of other entries is cleared by the page's own rules."""
        engine = self.engine
        engine._say("")
        if self.workflow == ORTHOTROPIC:
            index = engine.parameterization.findData(FORMS[self.mode])
            if engine.parameterization.currentIndex() != index:
                engine.parameterization.setCurrentIndex(index)
            engine.set_search(*self.stated_search()[:2])
        if engine.standalone:  # the page builds its plate form with the first modal file
            categories = self.categories()
            if any(engine.reg_categories[key].value() != value for key, value in categories.items()):
                for key, value in categories.items():
                    if value:
                        engine.reg_categories[key].set_value(value)
                    else:
                        engine.reg_categories[key].clear()
                engine._registered_changed()
            kind = self.origin if self.origin in dict(rm.SOURCE_KINDS) else ""
            engine.set_plate(source_kind=kind, source=self.origin_text, **self.plate_texts())
            if any(engine.reg_ranges[key].text() != text for key, text in self.ranges.items()):
                engine.set_ranges(**self.ranges)
            if self.workflow == ISOTROPIC:
                wanted = sip.NU_FIXED if self.mode == ISO_HELD else sip.NU_ESTIMATED
                if engine.iso_mode.value() != wanted:
                    engine.iso_mode.set_value(wanted)
        for field, text in ((engine.degree, self.degree), (engine.search, self.factor), (engine.declared, self._declared()),
                            (engine.nu_reference, self.nu_point["nu"]), (engine.nu_ratio, self.nu_point["ratio"]),
                            (engine.nu_sd, self.nu_point["sd"])):
            if field.text() != text:
                field.setText(text)
        self._place_points()
        self._soon()

    # ------------------------------------------------------------------------------------------ the measurement points

    def geometry(self) -> Optional[spe.EmbeddedGeometry]:
        """The measurement points the loaded modal file holds itself."""
        return getattr(self.engine.registered, "geometry", None) if self.records else None

    def geometry_problem(self) -> str:
        return getattr(self.engine.registered, "geometry_problem", "") if self.records else ""

    def clear_placement(self) -> None:
        """Nothing is stated about the points of the file; only the unit is proposed, by the file's own record."""
        self.place = {"unit": "", "corner": "", "x": "", "y": "", "angle": "", "turn": "", "evidence": ""}
        self.point_checks = dict.fromkeys(POINT_CHECKS, False)

    def set_place(self, key: str, text: str) -> None:
        """An entry about the placement; the confirmations it belongs to are withdrawn with it."""
        if self.place[key] == text:
            return
        self.place[key] = text
        for check in {"unit": ("origin",), "corner": ("origin",), "x": ("origin",), "y": ("origin",), "angle": ("axes",),
                      "turn": ("axes", "face")}.get(key, ()):
            self.point_checks[check] = False
        self.push()

    def set_point_check(self, key: str, on: bool) -> None:
        self.point_checks[key] = bool(on)
        self.push()

    def placement(self) -> tuple:
        """(the stated placement or None, what is still missing in words)."""
        if self.geometry() is None:
            return None, []
        place, missing = self.place, []
        size = [number(self.texts[key]) for key in ("length", "width")]
        if any(v is None or not v > 0.0 for v in size):
            missing.append("the plate's length and width (Setup)")
        if not place["unit"]:
            missing.append("the unit of the points")
        corner = None
        if not place["corner"]:
            missing.append("where the plate lies in the scan")
        elif place["corner"] == "entered":
            corner = tuple(number(place[key]) for key in ("x", "y"))
            if None in corner:
                missing.append("scan x and y of the plate's origin corner")
        angle = number(place["angle"])
        if angle is None:
            missing.append("the angle of the length direction")
        if not place["turn"]:
            missing.append("the side of the width direction")
        if missing:
            return None, missing
        return spe.GeometryPlacement(float(place["unit"]), angle, 1 if place["turn"] == "ccw" else -1, corner), []

    def points_missing(self) -> list:
        """What the points of the file still need before shapes can be compared, in words."""
        missing = list(self.placement()[1])
        if not self.place["evidence"].strip():
            missing.append("what the placement rests on")
        words = {"origin": "the origin", "axes": "the axes", "face": "the measured face", "dof": "the measured direction"}
        left = [words[key] for key in POINT_CHECKS if not self.point_checks[key]]
        return missing + (["confirm " + ", ".join(left)] if left else [])

    def uses_file_points(self) -> bool:
        mapping = self.engine.mapping
        return mapping is not None and mapping.source.get("schema") == spe.EMBEDDED

    def _place_points(self) -> None:
        """The points of the file go to the page only when their placement is stated and confirmed completely, and are taken
        back as soon as it is not. A point document the user chose is never touched here."""
        engine = self.engine
        if self.geometry() is None or (engine.mapping is not None and not self.uses_file_points()) or engine._active is not None:
            return
        self.points_refusal = ""
        if self.points_missing():
            if self.uses_file_points():
                engine.clear_points()
            return
        self.points_refusal = engine.use_file_points(self.placement()[0], number(self.texts["length"]), number(self.texts["width"]))
        if not self.points_refusal:
            engine.set_mapping(evidence=self.place["evidence"].strip(), carryover="", frame=True, normal=True, session=True)

    def points_ready(self) -> bool:
        """The positions of the measurement points are stated completely, from the file or from a document."""
        engine = self.engine
        return engine.mapping is not None and not spe.statement_problems(engine.mapping_statement())

    def compare(self) -> bool:
        """The solutions of the shown live result side by side, with their shapes when the points are placed."""
        self.engine._say("")
        return self.engine.run_comparison()

    def set_range(self, key: str, text: str) -> None:
        self.ranges[key] = text
        self.push()

    def input_ranges(self) -> dict:
        """{"mass" | "thickness": (low, high)} as stated now; of a saved result as it was saved."""
        if self.is_saved():
            return (self.engine.comparison() or {}).get("input_ranges") or {}
        ranges, problems = rm.parse_ranges(self.ranges, self.plate()[0])
        return {} if problems else {key: ranges[key] for key in ("mass", "thickness") if key in ranges}

    def stated_search(self) -> tuple:
        """(initial values, ranges, problems) of the entered search settings of the parameters the mode fits."""
        initial, bounds, problems = [], [], []
        for name in FITTED.get(self.mode, ()):
            given = {kind: str(self.search.get((name, kind), "")).strip() for kind in ("initial", "low", "high")}
            values = {kind: number(text) for kind, text in given.items() if text}
            if any(v is None for v in values.values()):
                problems.append(f"{name}: a search setting is not a number")
                continue
            if "initial" in values:
                initial.append((name, values["initial"]))
            if ("low" in values) != ("high" in values):
                problems.append(f"{name}: enter both ends of the search range")
            elif "low" in values:
                bounds.append((name, values["low"], values["high"]))
        return tuple(initial), tuple(bounds), problems

    # ------------------------------------------------------------------------------------------ what is missing

    def plate(self) -> tuple:
        """(plate or None, problems) by the page's own reading of the form."""
        kind = self.origin if self.origin in dict(rm.SOURCE_KINDS) else ""
        texts = {**self.plate_texts(), "source": rm.compose_source(kind, self.origin_text)}
        if self.workflow == ORTHOTROPIC and self.mode == WITH_NU:
            return rm.nu_plate(texts, self.categories(), {})
        return rm.parse_plate(texts, self.categories(), {}, True)

    def marks(self) -> dict:
        """{key: what is wrong} for the entries that hold something unusable; an empty one is only named as missing."""
        problems = self.plate()[1]
        return rm.plate_marks(problems, {**self.plate_texts(), "source": self.origin_text}, self.categories()) if problems else {}

    def missing(self) -> list:
        """[(page, short text, the entry it is about)], in the order of the work; [] when a calculation can be started."""
        found = []
        if not self.records:
            found.append((SETUP, "load the modal file", "load"))
        for key, caption, _unit in GEOMETRY:
            if not self.texts[key].strip():
                found.append((SETUP, "enter " + caption.lower(), key))
        nu = "ν12" if self.workflow == ORTHOTROPIC else "ν"
        if self.nu_held():
            if not self.texts["nu12"].strip():
                found.append((SETUP, f"enter {nu}", "nu12"))
            elif not self.own_categories.get("nu12"):
                found.append((SETUP, f"state what {nu} is: measured or assumed", "nu_kind"))
        if not self.origin or (self.origin == "other" and not self.origin_text.strip()):
            found.append((SETUP, "state where the values come from", "origin" if not self.origin else "origin_text"))
        if all(key == "load" for _page, _text, key in found):
            problems = self.plate()[1]
            if problems:
                marked = next(iter(self.marks()), "length")
                found.append((SETUP, problems[0][:1].lower() + problems[0][1:].rstrip("."), marked))
            elif self.engine.thickness.method != ts.UNIFORM:
                found += [(SETUP, text[:1].lower() + text[1:].rstrip("."), "thickness_points")
                          for text in self.engine.thickness_profile(self.plate()[0])[1][:1]]
                if self.engine.thickness.method == ts.VARIABLE and any(
                        self.ranges.get(f"{end}_thickness", "").strip() for end in ("low", "high")):
                    found.append((SETUP, "clear the thickness range: it belongs to the uniform plate", "thickness_points"))
        if self.workflow == ORTHOTROPIC and self.mode != WITH_NU:
            found += [(SETUP, text, "search") for text in self.stated_search()[2][:1]]
        if self.records:
            problem = self.assignment_problem()
            if problem:
                found.append((FREQUENCIES, problem[:1].lower() + problem[1:].rstrip("."), "ranks"))
            if self.workflow == ISOTROPIC and self.engine.mapping is not None and not self.points_ready():
                found.append((FREQUENCIES, "complete or remove the point document", "points"))
        return found

    def unconfirmed(self) -> bool:
        return bool(self.records) and not self.confirmed()

    def assignment_problem(self) -> str:
        roles = self.engine.roles()
        bare = [str(r) for r, _hz in self.records if roles.get(r) != rft.EXCLUDED and not self.ranks.get(r, "")]
        if bare:
            return "Record " + ", ".join(bare) + " has no model rank."
        return rm.correspondence_preview(self.records, roles, self._declared())[1]

    def confirmed(self) -> bool:
        engine = self.engine
        return bool(engine.reg_fields and engine.reg_fixed.isChecked()
                    and engine._fixed_signature == engine._correspondence_signature())

    def confirm(self, on: bool) -> None:
        self.push()
        if self.engine.reg_fields:
            self.engine.reg_fixed.setChecked(on)
        self._soon()

    # ------------------------------------------------------------------------------------------ actions

    def load(self, path: Optional[str] = None) -> bool:
        self.engine.set_workflow(self.workflow)
        return self.engine.choose_plate_file(path)

    def calculate(self) -> bool:
        """Start what is entered. The assignment is confirmed in the dialog the page asks with (``ask_confirm``), which shows
        it: when that dialog is declined, or the page refuses, an assignment that was not confirmed stays unconfirmed."""
        self.push()
        if self.busy() or self.missing():
            return False
        before = self.confirmed()
        if not before:
            self.engine.reg_fixed.setChecked(True)
        self.solves, self.started = 0, time.monotonic()
        done = self.engine.run_isotropic() if self.workflow == ISOTROPIC else self.engine.run()
        if not done and not before:
            self.engine.reg_fixed.setChecked(False)
        return done

    def cancel(self) -> bool:
        return self.engine.cancel()

    def calculating(self) -> bool:
        return self.engine._active in CALCULATIONS

    def busy(self) -> bool:
        return self.engine._active is not None or self._running in CALCULATIONS  # until its end was followed (``_tell``)

    def progress(self) -> Optional[float]:
        """The done share of the ν12 profile (its grid is known); None when the length of the work is not known."""
        if self.engine._active != "nu_profile" or not self.records:
            return None
        nodes = 1
        for low, high, step in ((onp.NU_LOW, onp.NU_HIGH, rm.NU_GRID_OPTIONS.get("nu_step", onp.NU_STEP)),
                                (0.0, rm.math.log(onp.RATIO_HIGH / onp.RATIO_LOW),
                                 rm.NU_GRID_OPTIONS.get("ln_ratio_step", onp.LN_RATIO_STEP))):
            nodes *= int((high - low) / step) + 1
        return min(self.solves / (SOLVES_PER_NODE * nodes), 0.98)

    def status(self) -> str:
        """The page's state while something runs, with the time it has taken."""
        text = {"registered_fit": "Searching for solutions", "nu_profile": "Searching over ν12 and G12 / E",
                "isotropic": "Searching over ν", "uncertainty": "Assessing the inputs", "review": "Comparing mode shapes",
                "stability": "Leaving out one record at a time",
                "thickness_study": "Estimating with both thickness methods", "mode_count": "Estimating from fewer records", "comparison": "Comparing the solutions", "solution_check": "Checking this solution", "plate_read": "Reading the modal file"}.get(
                    self.engine._active or "", "")
        if not text:
            return ""
        if self.engine._cancel is not None and self.engine._cancel.is_set():
            return "Cancelling…"
        done = f" · {self.solves:,} model solves".replace(",", " ") if self.solves else ""
        return f"{text}{done} · {time.monotonic() - self.started:.0f} s"

    def message(self) -> str:
        return self.engine.message.text()

    def has_result(self) -> bool:
        engine = self.engine
        if self.workflow == ISOTROPIC:
            return engine.iso_block is not None
        return engine.nu_block is not None or (engine.result is not None and engine.block is not None)

    def is_saved(self) -> bool:
        engine = self.engine
        return bool(engine.iso_saved_path if self.workflow == ISOTROPIC else
                    engine.nu_saved_path if engine.nu_block is not None else engine.saved_path)

    def export(self, path: Optional[str] = None) -> bool:
        engine = self.engine
        if self.workflow == ISOTROPIC:
            return engine.export_isotropic(path)
        return engine.export_nu(path) if engine.nu_block is not None else engine.export(path)

    def exported(self) -> str:
        engine = self.engine
        return (engine.iso_export_note if self.workflow == ISOTROPIC else
                engine.nu_export_note if engine.nu_block is not None else engine.export_note).text()

    def open_saved(self, path: str) -> str:
        """Open a saved result of any kind. "" when the preview shows it, "existing" when it is a result of a sample type the
        preview has no page for, else the refusal."""
        try:
            document = rft.read_export(path)
        except rft.TuningRefused as error:
            return f"Not opened: {error}"
        if document.get("schema") == sip.SCHEMA:
            done, name = self.engine.open_isotropic_result(path), ISOTROPIC
        elif rm.is_nu_export(path):
            done, name = self.engine.open_nu_result(path), ORTHOTROPIC
        elif rm.is_thickness_study(path):
            done = self.engine.open_thickness_study(path)
            name = self.engine.workflow if done else self.workflow
        else:
            try:
                block = rm.open_saved_fe(path)[2]
            except rft.TuningRefused as error:
                return f"Not opened: {error}"
            if block is None or not rm.is_standalone(block):
                return "existing"
            done, name = self.engine.open_result(path), ORTHOTROPIC
        if not done:
            return self.message() or "Not opened."
        self.workflow = name
        self._soon()
        self.finished.emit()
        return ""

    # ------------------------------------------------------------------------------------------ following the page

    def _solved(self, _token: int, count: int) -> None:
        self.solves = count

    def _soon(self) -> None:
        if not self._waiting:
            self._waiting = True
            QTimer.singleShot(0, self._tell)

    def _tell(self) -> None:
        self._waiting = False
        if self.records != self._records:
            self._records = self.records
            self.ranks = {record: str(rank) for record, rank in rft.default_ranks(self._records).items()} if self._records else {}
            self.clear_placement()  # what was stated about the points of another file does not belong to these
            if self.geometry() is not None and self.geometry().unit_mm is not None:
                self.place["unit"] = f"{self.geometry().unit_mm:g}"
            if self._records:
                self.push()  # what was entered before the file was read
        now = self.engine._active or ""
        if now != self._running:
            before, self._running = self._running, now
            if now and not self.started or now and before == "":
                self.started = self.started if now in CALCULATIONS else time.monotonic()
                self.solves = 0
            if before in CALCULATIONS and not now and self.has_result() and not self.is_saved():
                self.finished.emit()
                if self.engine.comparison() is None:
                    self.engine.run_comparison()
        self.changed.emit()

    def file_name(self) -> str:
        return Path(self.engine.plate_path).name if self.engine.plate_path else ""


__all__ = ["Session"]
