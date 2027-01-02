"""WINDOWS PORTABLE RC6 (as in RC1-RC5): the entry script of the portable new interface (PyInstaller, onedir).

It starts ``new_gui`` as ``python -m new_gui`` does; the program's modules are frozen with it.

WINDOWS-PREVIEW-01-SOLID-WORKER-FIX: the packaged program is also the supervised solid worker of Research Tuning (in
the source tree that worker is ``python -m services.solid_forward_runner --child``; the packaged program has no
``-m``). The worker question is asked FIRST, before any interface module is imported: a worker invocation, well formed
or not, ends here with an exit code and never opens a window.

WINDOWS-PREVIEW-02-BUILD: ``--research-self-check <folder>`` runs the three standalone research modes of the Research
Tuning page (orthotropic plate, isotropic plate, cantilever beam) inside the packaged program on SYNTHETIC inputs that
the build wrote into ``<folder>``, through the page's own controls, with Qt's offscreen platform: no window is shown,
nothing is asked, no measured file is read and nothing is written outside ``<folder>``. It writes
``self_check_result.json`` there and ends with 0 (every check passed), 1 (a check failed) or 2 (it could not run). The
build uses it to verify the finished program; a normal start never reaches it.
"""

import sys

SELF_CHECK_OPTION = "--research-self-check"
SELF_CHECK_INPUTS, SELF_CHECK_RESULT = "self_check_inputs.json", "self_check_result.json"
SELF_CHECK_SECONDS = 600.0  # the longest any one background job of the check may take


def research_self_check(folder) -> int:
    """The three research modes on the synthetic inputs of ``folder``, driven as a user drives the page. Returns the
    exit code and writes the result file. Every number is compared with the known value the inputs were made from."""
    import json
    import os
    from pathlib import Path
    import time
    import traceback

    folder = Path(folder)
    out = {"schema": "research-self-check/1", "synthetic_only": True, "window_shown": False, "modes": {}, "error": ""}

    def finish(code: int) -> int:
        out["exit_code"] = code
        try:
            (folder / SELF_CHECK_RESULT).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        except OSError:
            return 2
        return code

    try:
        given = json.loads((folder / SELF_CHECK_INPUTS).read_text(encoding="utf-8"))
        os.environ["QT_QPA_PLATFORM"] = "offscreen"  # no window, also when the caller did not set it
        from new_gui.theme import create_application
        from new_gui import production_window as pw
        from services import beam_analytical_estimation as bae
        from services import registered_ritz_estimation as rre
        from services import research_frequency_tuning as rft
        from services import standalone_isotropic_plate as sip
        from services import standalone_plate_estimation as spe

        app = create_application([sys.argv[0]])
        window = pw.ProductionWindow()
        window.resize(1366, 768)
        window.show()  # offscreen: nothing appears
        window.show_page(pw.TUNING_PAGE)
        panel = window.research_tuning
        panel._ask_confirm = lambda title, text: True  # the build confirms; a user is always asked

        def wait(what: str) -> None:
            end = time.monotonic() + SELF_CHECK_SECONDS
            while panel.busy():
                if time.monotonic() > end:
                    raise RuntimeError(f"{what} did not finish in {SELF_CHECK_SECONDS:g} s")
                app.processEvents()
                time.sleep(0.01)
            app.processEvents()

        def need(done, what: str, message) -> None:
            if not done:
                raise RuntimeError(f"{what}: {message() if callable(message) else message}")

        def close(value, known, tolerance) -> bool:
            return abs(float(value) / float(known) - 1.0) <= tolerance

        categories = dict(zip(rre.INPUT_NAMES, (rre.MEASURED,) * 4 + (rre.DECLARED,)))

        # ---------------------------------------------------------------- 1. orthotropic plate: review, tracked fit
        g = given["orthotropic_plate"]
        need(panel.choose_plate_file(g["unv"]), "orthotropic plate: modal file", panel.message.text)
        wait("reading the orthotropic plate file")
        need(panel.standalone, "orthotropic plate: modal file", panel.standalone_state.text)
        panel.set_plate(source="synthetic self-check", categories=categories, **g["plate"],
                        **dict(zip(("E1", "E2", "G12"), g["reference_mpa"])))
        need(panel.choose_points_file(g["points"]), "orthotropic plate: point coordinates", panel.points_state.text)
        panel.set_mapping(evidence="synthetic self-check grid", frame=True, normal=True, session=True)
        panel.parameterization.setCurrentIndex(panel.parameterization.findData(rft.FREE))
        need(panel.review_shapes(), "orthotropic plate: shape review", panel.message.text)
        wait("the shape review")
        need(panel.review is not None, "orthotropic plate: shape review", panel.message.text)
        most_alike = {row["record"]: row["best_rank"] for row in panel.review["records_review"]}
        panel.declared.setText(", ".join(f"{r}:{k}" for r, k in most_alike.items() if r != k))
        panel.track_check.setChecked(True)
        panel.reg_fixed.setChecked(True)
        need(panel.run(), "orthotropic plate: tracked fit", panel.message.text)
        wait("the tracked fit")
        need(panel.result is not None and panel.block is not None, "orthotropic plate: tracked fit", panel.message.text)
        fitted, block = panel.result.fitted, panel.block
        exported = folder / "orthotropic_plate_estimate.json"
        need(panel.export(str(exported)), "orthotropic plate: export", panel.message.text)
        live = [panel.table_cells(key) for key in ("reg_stiffness", "plate_mac_change", "reg_branch")]
        need(panel.open_result(str(exported)), "orthotropic plate: open the saved result", panel.message.text)
        truth = dict(zip(("E1", "E2", "G12"), g["truth_mpa"]))
        out["modes"]["orthotropic_plate"] = {
            "fitted_mpa": {k: fitted[k] for k in truth}, "truth_mpa": truth, "optimizer_status": panel.result.status,
            "verdict": block["presentation"]["verdict"], "tracked": spe.is_tracked(block),
            "branch_verdict": block["branch"]["verdict"], "minima": len(block["minima"]),
            "reference_order_differs": most_alike != {r: r for r in most_alike},
            "exported": exported.name, "exported_bytes": exported.stat().st_size,
            "reopened_identical": [panel.table_cells(key) for key in ("reg_stiffness", "plate_mac_change", "reg_branch")] == live,
            "reopened_tracked": spe.is_tracked(panel.block),
            "passed": all(close(fitted[k], truth[k], 1.0e-4) for k in truth) and spe.is_tracked(block)
            and block["presentation"]["verdict"] == spe.SHAPE_TRACKED and block["branch"]["verdict"] == rre.BRANCHES_TRACKED}
        mode = out["modes"]["orthotropic_plate"]
        mode["passed"] = bool(mode["passed"] and mode["reopened_identical"] and mode["reopened_tracked"])

        # ---------------------------------------------------------------- 2. isotropic plate: E and nu on the profile
        g = given["isotropic_plate"]
        need(panel.choose_plate_file(g["unv"]), "isotropic plate: modal file", panel.message.text)
        wait("reading the isotropic plate file")
        panel.set_plate(source="synthetic self-check", categories=categories, E1="", E2="", G12="", **g["plate"])
        panel.declared.setText("")  # plain frequency ranks at the reference nu; nothing of the first mode is carried
        panel.iso_mode.set_value(sip.NU_ESTIMATED)
        panel.reg_fixed.setChecked(True)
        need(panel.run_isotropic(), "isotropic plate: estimation", panel.message.text)
        wait("the isotropic profile")
        need(panel.iso_block is not None, "isotropic plate: estimation", panel.message.text)
        iso = panel.iso_block
        exported = folder / "isotropic_plate_estimate.json"
        need(panel.export_isotropic(str(exported)), "isotropic plate: export", panel.message.text)
        live = [panel.table_cells(key) for key in ("iso_quantities", "iso_minima", "iso_frequencies")]
        need(panel.open_isotropic_result(str(exported)), "isotropic plate: open the saved result", panel.message.text)
        out["modes"]["isotropic_plate"] = {
            "E_mpa": iso["best"]["E"], "nu": iso["best"]["nu"], "truth": {"E_mpa": g["E_mpa"], "nu": g["nu"]},
            "nu_resolution": iso["nu_resolution"]["verdict"], "verdict": iso["presentation"]["verdict"],
            "profile_points": len(iso["profile"]), "ritz_solves": iso["solves"],
            "exported": exported.name, "exported_bytes": exported.stat().st_size,
            "readable_text": exported.with_suffix(".txt").is_file(),
            "reopened_identical": [panel.table_cells(key) for key in ("iso_quantities", "iso_minima", "iso_frequencies")] == live,
            "passed": close(iso["best"]["E"], g["E_mpa"], 2.0e-3) and abs(iso["best"]["nu"] - g["nu"]) <= 2.0e-3
            and iso["nu_resolution"]["verdict"] == sip.NU_RESOLVED}
        mode = out["modes"]["isotropic_plate"]
        mode["passed"] = bool(mode["passed"] and mode["reopened_identical"] and mode["readable_text"])

        # ---------------------------------------------------------------- 3. cantilever beam: analytical
        g = given["cantilever_beam"]
        need(panel.choose_beam_file(g["unv"]), "cantilever beam: modal file", panel.beam_message.text)
        wait("reading the beam file")
        need(panel.beam is not None, "cantilever beam: modal file", panel.beam_message.text)
        panel.set_beam(source="synthetic self-check", categories={name: bae.MEASURED for name in g["beam"]},
                       assignments=g["assignments"], kind=bae.ROVING_EXCITATION, axis=g["axis"],
                       clamp_coordinate=g["clamp_coordinate"], factor=g["factor_to_mm"], **g["beam"])
        need(panel.take_beam_positions(), "cantilever beam: positions from the file", panel.beam_message.text)
        panel.set_beam(signs=g["signs"], applied="raw", transverse=True, reciprocity=True, evidence="synthetic self-check")
        need(panel.run_beam(), "cantilever beam: estimation", panel.beam_message.text)
        beam = panel.beam_block
        exported = folder / "cantilever_beam_estimate.json"
        need(panel.export_beam(str(exported)), "cantilever beam: export", panel.beam_message.text)
        live = [panel.table_cells(key) for key in ("beam_quantities", "beam_frequencies", "beam_mac")]
        need(panel.open_beam_result(str(exported)), "cantilever beam: open the saved result", panel.beam_message.text)
        lowest_mac = min(row["mac"] for row in beam["shapes"]["rows"] if row["mac"] is not None)
        out["modes"]["cantilever_beam"] = {
            "E_pa": beam["quantities"]["E"]["value"], "density": beam["quantities"]["density"]["value"],
            "truth": {"E_pa": g["E_pa"], "density": g["density"]}, "verdict": beam["presentation"]["verdict"],
            "lowest_mac_with_the_assigned_mode": lowest_mac, "exported": exported.name,
            "exported_bytes": exported.stat().st_size, "readable_text": exported.with_suffix(".txt").is_file(),
            "reopened_identical": [panel.table_cells(key) for key in ("beam_quantities", "beam_frequencies", "beam_mac")] == live,
            "passed": close(beam["quantities"]["E"]["value"], g["E_pa"], 1.0e-3)
            and close(beam["quantities"]["density"]["value"], g["density"], 1.0e-6)
            and beam["presentation"]["verdict"] == bae.CONDITIONAL_ESTIMATE and lowest_mac > 0.999}
        mode = out["modes"]["cantilever_beam"]
        mode["passed"] = bool(mode["passed"] and mode["reopened_identical"] and mode["readable_text"])

        panel.shutdown()
        window.close()
        app.processEvents()
        out["passed"] = all(mode["passed"] for mode in out["modes"].values()) and len(out["modes"]) == 3
        return finish(0 if out["passed"] else 1)
    except Exception as error:  # noqa: BLE001  (the build reads the reason from the result file)
        out["passed"] = False
        out["error"] = f"{type(error).__name__}: {error}"
        out["traceback"] = traceback.format_exc()
        return finish(2)


def main() -> int:
    from services.solid_forward_runner import frozen_worker_dispatch

    code = frozen_worker_dispatch(sys.argv[1:])
    if code is not None:
        return code
    if SELF_CHECK_OPTION in sys.argv[1:]:  # WINDOWS-PREVIEW-02-BUILD: the build's check; no window, no question
        arguments = sys.argv[1:]
        if len(arguments) != 2 or arguments[0] != SELF_CHECK_OPTION:
            return 2
        return research_self_check(arguments[1])
    from new_gui.__main__ import main as start_interface

    return start_interface()


if __name__ == "__main__":
    raise SystemExit(main())
