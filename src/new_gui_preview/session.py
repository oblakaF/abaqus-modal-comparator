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

ORTHOTROPIC, ISOTROPIC = rm.WORKFLOW_ORTHOTROPIC, rm.WORKFLOW_ISOTROPIC
SETUP, FREQUENCIES, RESULTS = "Setup", "Frequencies", "Results"
FREE, TIED, WITH_NU, ISO_NU, ISO_HELD = "free", "tied", "with_nu", "iso_nu", "iso_held"
# value: (title, what is estimated and held)
MODES = {ORTHOTROPIC: ((FREE, "E1 and E2 independently", "Estimates E1, E2, G12. ν12 is fixed. For most orthotropic plates."),
                       (TIED, "E1 = E2", "Estimates E and G12. ν12 is fixed. For balanced laminates."),
                       (WITH_NU, "E1 = E2 with ν12", "Estimates E, G12 and ν12. Takes a few minutes.")),
         ISOTROPIC: ((ISO_NU, "E and ν", "Estimates both; the entered ν only names the modes."),
                     (ISO_HELD, "E with fixed ν", "Estimates E. ν is fixed at the entered value."))}
FORMS = {FREE: rft.FREE, TIED: rft.TIED, WITH_NU: rm.NU_FORM}
FITTED = {FREE: ("E1", "E2", "G12"), TIED: ("E", "G12")}
GEOMETRY = (("length", "Length", "mm"), ("width", "Width", "mm"), ("thickness", "Thickness", "mm"), ("mass", "Mass", "g"))
ORIGINS = (("", "Choose…"), *rm.SOURCE_KINDS, ("other", "Other, described beside"))
MEASURED, DECLARED = rre.MEASURED, rre.DECLARED
CALCULATIONS = ("registered_fit", "nu_profile", "isotropic")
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
        self.workflow = ORTHOTROPIC
        self.modes = {ORTHOTROPIC: FREE, ISOTROPIC: ISO_NU}
        self.texts = {key: "" for key in ("length", "width", "thickness", "mass", "nu12", "E1", "E2", "G12")}
        self.origin, self.origin_text = "", ""
        self.own_categories: dict = {}  # per value, when the user states it apart from the origin
        self.degree, self.factor = "14", "10"
        self.search = {}  # {(name, "initial" | "low" | "high"): text}
        self.nu_point = {"nu": f"{rm.NU_REFERENCE_NU:g}", "ratio": f"{rm.NU_REFERENCE_RATIO:g}", "sd": ""}
        self.ranks: dict = {}
        self.started = 0.0
        self.solves = 0
        self._running = ""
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
        """What every entered value is, as the user stated it: the origin says it for the four measured quantities, and nu12
        is a declared value unless stated otherwise. Without an origin nothing is stated."""
        base = {"specimen": MEASURED, "": ""}.get(self.origin, DECLARED)
        found = {key: base for key, _caption, _unit in GEOMETRY}
        found["nu12"] = DECLARED if self.origin else ""
        return {**found, **{k: v for k, v in self.own_categories.items() if v}}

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
        holdout = rm.default_holdout(self.records)
        self.ranks = {record: str(rank) for record, rank in rft.default_ranks(self.records).items()}
        for record, _hz in self.records:
            self.engine.set_role(record, rft.HOLDOUT if record in holdout else rft.FIT)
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
            engine.set_plate(source_kind=kind, source=self.origin_text, **self.texts)
            if self.workflow == ISOTROPIC:
                wanted = sip.NU_FIXED if self.mode == ISO_HELD else sip.NU_ESTIMATED
                if engine.iso_mode.value() != wanted:
                    engine.iso_mode.set_value(wanted)
        for field, text in ((engine.degree, self.degree), (engine.search, self.factor), (engine.declared, self._declared()),
                            (engine.nu_reference, self.nu_point["nu"]), (engine.nu_ratio, self.nu_point["ratio"]),
                            (engine.nu_sd, self.nu_point["sd"])):
            if field.text() != text:
                field.setText(text)
        self._soon()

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
        texts = {**self.texts, "source": rm.compose_source(kind, self.origin_text)}
        if self.workflow == ORTHOTROPIC and self.mode == WITH_NU:
            return rm.nu_plate(texts, self.categories(), {})
        return rm.parse_plate(texts, self.categories(), {}, True)

    def marks(self) -> dict:
        """{key: what is wrong} for the entries that hold something unusable; an empty one is only named as missing."""
        problems = self.plate()[1]
        return rm.plate_marks(problems, {**self.texts, "source": self.origin_text}, self.categories()) if problems else {}

    def missing(self) -> list:
        """[(page, short text)], in the order of the work; [] when a calculation can be started."""
        found = []
        if not self.records:
            found.append((SETUP, "load the modal file"))
        needed = [(key, caption.lower()) for key, caption, _unit in GEOMETRY]
        if self.mode != WITH_NU:
            needed.append(("nu12", "ν12" if self.workflow == ORTHOTROPIC else "ν"))
        empty = [caption for key, caption in needed if not self.texts[key].strip()]
        if empty:
            found.append((SETUP, "enter " + ", ".join(empty)))
        if not self.origin or (self.origin == "other" and not self.origin_text.strip()):
            found.append((SETUP, "state where the values come from"))
        if not found or all(page != SETUP or text == "load the modal file" for page, text in found):
            problems = self.plate()[1]
            if problems:
                found.append((SETUP, problems[0][:1].lower() + problems[0][1:].rstrip(".")))
        if self.workflow == ORTHOTROPIC and self.mode != WITH_NU:
            found += [(SETUP, text) for text in self.stated_search()[2][:1]]
        if self.records:
            problem = self.assignment_problem()
            if problem:
                found.append((FREQUENCIES, problem[:1].lower() + problem[1:].rstrip(".")))
            elif not self.confirmed():
                found.append((FREQUENCIES, "confirm the mode assignment"))
        return found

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
        self.push()
        self.solves, self.started = 0, time.monotonic()
        return self.engine.run_isotropic() if self.workflow == ISOTROPIC else self.engine.run()

    def cancel(self) -> bool:
        return self.engine.cancel()

    def calculating(self) -> bool:
        return self.engine._active in CALCULATIONS

    def busy(self) -> bool:
        return self.engine._active is not None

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
                "stability": "Leaving out one record at a time", "plate_read": "Reading the modal file"}.get(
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
        self.changed.emit()

    def file_name(self) -> str:
        return Path(self.engine.plate_path).name if self.engine.plate_path else ""


__all__ = ["Session"]
