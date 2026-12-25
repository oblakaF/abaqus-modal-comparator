"""WINDOWS-PREVIEW-03 (final UI polish): the five pages read alike and show no more than they have.

- a status is read in words and keeps its machine-readable code beside it (Analyze, Review, Research Tuning);
- a file is shown by its name, with the whole path in the tooltip;
- a page without a result shows its title and one sentence; an empty part takes no room;
- the comparison's tab row is as high as the tab that is shown;
- a drawing is never cut in a window made narrower, and the tiles of a result stand in even rows;
- the standalone workflows open with their own words, and nothing of a result is dropped by folding it;
- no page scrolls sideways at 900 x 680, 1366 x 768 or 1920 x 1080: as it opens, with a frequency-only result and
  (WINDOWS-PREVIEW-03-F1) with the result of a cantilever beam, an isotropic plate and an orthotropic plate, with the
  fonts of the machine the test runs on;
- (F1) the result of an orthotropic plate keeps its tiles, its verdict, its frequency residuals and its export in view
  and its other tables one press away: opening the parts shows every table again;
- (F1) a statement beside a check box wraps, a caption that has no room ends in an ellipsis, and the title of the MAC
  picture is never cut by the edge of the picture.

Presentation only: every number is made by the services on synthetic inputs; nothing is paired, chosen or fitted by a
widget. Qt offscreen; no window appears and no input is sent. No Abaqus."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tests"))

from PySide6.QtGui import QColor, QPixmap  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget  # noqa: E402

import test_universal_two_file_analysis as base  # noqa: E402
import test_working_draft_r2_project as r2  # noqa: E402
from new_gui import analyze_model as am  # noqa: E402
from new_gui import analyze_panel as apanel  # noqa: E402
from new_gui import comparison_model as cm  # noqa: E402
from new_gui import mac_points_panel as macp  # noqa: E402
from new_gui import production_window as pw  # noqa: E402
from new_gui import research_tuning_model as rm  # noqa: E402
from new_gui import research_tuning_panel as rtp  # noqa: E402
from new_gui import review_panel as rp  # noqa: E402
from new_gui.theme import STYLE, create_application  # noqa: E402
from new_gui import review_model as rv  # noqa: E402
from new_gui.tuning_widgets import Button, Fold, Picture, StatusLine, Tile, WrapCheck, level_tiles  # noqa: E402
from new_gui.workspace_state import EXPERIMENTAL, FE  # noqa: E402
from services import beam_analytical_estimation as bae  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402

SIZES = ((900, 680), (1366, 768), (1920, 1080))


def _build_module():
    spec = importlib.util.spec_from_file_location("build_portable_rc6_p3", REPO / "packaging" / "portable_rc6" / "build_portable.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _app():
    return QApplication.instance() or create_application(["test"])


class WidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_a_status_is_read_in_words_and_keeps_every_code(self):
        said = ("DIAGNOSTIC ONLY — not a supported estimate. nu: NU_NOT_RESOLVED. | STANDALONE_ISOTROPIC_PLATE_RESEARCH_ESTIMATE"
                " — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
        line = StatusLine("isoPresentation")
        detail = QLabel()
        line.detail_label = detail
        line.setText(said)
        self.assertEqual(line.text(), said)  # what the page states is unchanged, to the letter
        drawn = QLabel.text(line)
        self.assertTrue(drawn.startswith("<b>DIAGNOSTIC ONLY</b>"))
        self.assertIn("nu: NU_NOT_RESOLVED", drawn)  # the verdict and its limitation are in view
        # MANUAL-USER-UX-01 (owner-authorised change): the codes are in the line's detail, one press away
        self.assertNotIn(StatusLine.CODES, drawn)
        self.assertEqual(detail.text(), line.detail())
        self.assertIn(StatusLine.CODES + "STANDALONE_ISOTROPIC_PLATE_RESEARCH_ESTIMATE", line.detail())
        for word in said.replace(" | ", " ").split():  # nothing is dropped: every word is drawn or in the detail
            self.assertTrue(word in drawn or word in line.detail(), word)
        self.assertTrue(line.wordWrap())
        plain = StatusLine()
        plain.setText("A statement without codes & with a sign")
        self.assertEqual(plain.text(), "A statement without codes & with a sign")
        self.assertNotIn(StatusLine.CODES, QLabel.text(plain))
        self.assertIn("&amp;", QLabel.text(plain))  # words are shown as words, never read as markup
        for name in ("#isoPresentation", "#beamPresentation", "#tuningPresentation", "#statusWords", "QScrollBar::handle",
                     "QTabBar::tab:selected"):
            self.assertIn(name, STYLE, name)

    def test_a_status_code_has_words_and_an_unknown_one_is_still_read(self):
        self.assertEqual(apanel.status_words(am.REGISTRATION_REQUIRED), "Registration required")
        self.assertEqual(apanel.status_words(am.CONFIRMED_COMPARISON), "User-confirmed comparison")
        self.assertEqual(apanel.status_words(cm.NO_PAIR), "No admissible pair")
        self.assertEqual(apanel.status_words(cm.PAIRS_FOUND), "Verified comparison")
        self.assertEqual(apanel.status_words("SOME_NEW_CODE"), "Some new code")

    def test_a_drawing_wider_than_its_place_is_shown_whole(self):
        holder = QWidget()
        holder.resize(1300, 400)
        picture = Picture("somePlot")
        picture.setParent(holder)
        holder.show()
        self.addCleanup(holder.close)
        pixmap = QPixmap(1000, 300)
        pixmap.fill(QColor("#ffffff"))
        picture.setGeometry(0, 0, 600, 300)
        picture.setPixmap(pixmap)
        picture.setFixedHeight(300)
        self.assertLessEqual(picture.shown_width(), 600.0)  # not cut at the sides
        self.assertAlmostEqual(picture.height(), 180, delta=2)  # in proportion
        picture.setGeometry(0, 0, 1200, picture.height())
        picture.resize(1200, picture.height())
        self.app.processEvents()
        self.assertEqual(picture.shown_width(), 1000.0)  # and never enlarged
        self.assertEqual(picture.height(), 300)
        picture.clear()
        self.assertEqual(picture.shown_width(), 0.0)

    def test_the_tiles_of_a_result_stand_in_even_rows(self):
        tiles = [Tile("E (Young's modulus)", "42100.0 MPa (42.1000 GPa)", "RESEARCH ESTIMATE, DIAGNOSTIC ONLY", rm.WARN),
                 Tile("Density", "2666.7 kg/m^3", "COMPUTED"), Tile("FIT residual RMS", "0.00%")]
        self.assertGreater(len({tile.sizeHint().height() for tile in tiles}), 1)
        level_tiles(tiles)
        self.assertEqual(len({tile.height() for tile in tiles}), 1)
        self.assertEqual(tiles[0].note.text(), "RESEARCH ESTIMATE, DIAGNOSTIC ONLY")  # never cut short
        level_tiles([])


class NarrowWidgetTests(unittest.TestCase):
    """WINDOWS-PREVIEW-03-F1: the controls that used to widen the page."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def holder(self, widget, width):
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(widget)
        layout.addStretch(1)
        holder.resize(width, 600)
        holder.show()
        self.addCleanup(holder.close)
        for _ in range(5):
            self.app.processEvents()
        return holder

    def test_a_statement_beside_a_check_box_wraps_and_is_still_the_check_box(self):
        said = ("The coordinates were recorded in the session of these records, on this plate, and nothing was moved "
                "between the two; I state this and it is not verified by the program.")
        check = WrapCheck(said)
        check.setObjectName("someStatement")
        self.assertIsInstance(check, QCheckBox)
        self.assertEqual(check.text(), said)  # to the letter
        plain = QCheckBox(said)
        self.assertGreater(plain.minimumSizeHint().width(), 400)  # the plain box asks for the whole line
        self.assertLessEqual(check.minimumSizeHint().width(), WrapCheck.LEAST)
        holder = self.holder(check, 320)
        self.assertLessEqual(check.width(), 320)
        self.assertGreater(check.lines(), 1)  # the statement continues on the next lines
        self.assertGreaterEqual(check.height(), check.lines() * check.fontMetrics().lineSpacing())  # none of them is cut
        self.assertEqual(check.height(), check.heightForWidth(check.width()))
        one = check.height()
        holder.resize(3000, 600)
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(check.lines(), 1)
        self.assertLess(check.height(), one)
        seen = []
        check.toggled.connect(seen.append)
        self.assertFalse(check.isChecked())  # never ticked by the program
        QTest.mouseClick(check, Qt.MouseButton.LeftButton, pos=QPoint(check.width() // 2, check.height() // 2))
        self.assertTrue(check.isChecked())  # a press on the words is a press on the box
        check.setChecked(False)
        self.assertEqual(seen, [True, False])
        self.assertFalse(check.grab().toImage().isNull())  # it draws

    def test_a_caption_without_room_ends_in_an_ellipsis_and_is_whole_in_the_tooltip(self):
        caption = "What the point-coordinate document must hold for the plate"
        button = Button(caption)
        self.assertIsInstance(button, QPushButton)
        self.assertLessEqual(button.minimumSizeHint().width(), Button.LEAST)
        self.assertGreater(QPushButton(caption).minimumSizeHint().width(), Button.LEAST)
        holder = self.holder(button, 140)
        self.assertLessEqual(button.width(), 140)
        self.assertEqual(button.text(), caption)  # what it is called is unchanged
        self.assertTrue(button.shown_text().endswith("…"))
        self.assertEqual(button.toolTip(), caption)
        holder.resize(1600, 600)
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(button.shown_text(), caption)
        self.assertEqual(button.toolTip(), "")
        short = Button("Run")
        self.assertEqual(short.minimumSizeHint().width(), QPushButton("Run").sizeHint().width())
        told = Button(caption)
        told.setToolTip("its own words")
        self.holder(told, 140)
        self.assertEqual(told.toolTip(), "its own words")  # a tooltip that was given is never replaced
        self.assertFalse(told.grab().toImage().isNull())

    def test_the_title_of_the_mac_picture_is_never_cut_by_the_edge_of_the_picture(self):
        class View:
            def __init__(self, count):
                self.mac_fe_modes = tuple(range(7, 7 + count))
                self.mac_experimental_modes = tuple(range(1, count + 1))
                self.mac_values = tuple(tuple(1.0 if i == j else None if (i + j) % 5 == 4 else 0.1 for j in range(count))
                                        for i in range(count))
                self.assigned_cells = ((0, 0),)

        lines = set()
        for count in (1, 2, 4, 8, 12, 20, 30):
            figure = rv.mac_figure(View(count))
            title = figure.axes[0]._left_title
            box = title.get_window_extent()
            self.assertGreaterEqual(box.x0, 0.0, count)
            self.assertLessEqual(box.x1, figure.bbox.x1, count)  # the whole title is inside the picture
            self.assertGreaterEqual(box.y0, 0.0, count)
            self.assertLessEqual(box.y1, figure.bbox.y1, count)
            self.assertGreaterEqual(title.get_fontsize(), 7.0, count)  # and it stays readable
            self.assertEqual(title.get_text().replace(";\n", "; "), "; ".join(rv.MAC_TITLE))  # every word of it
            lines.add(title.get_text().count("\n") + 1)
            self.assertTrue(rv.mac_plot(View(count)).startswith(b"\x89PNG"))
        self.assertEqual(lines, {1, 2})  # two lines in a narrow picture, one in a wide one


class ComparisonPageTests(r2._Project):
    """Analyze, Review, MAC / Points and Materials, on the synthetic two-file analysis of the existing tests."""

    def setUp(self):
        super().setUp()
        self.addCleanup(self.app.processEvents)

    def sideways(self, window) -> int:
        area = window.stack.currentWidget()
        for _ in range(5):
            self.app.processEvents()
        return area.horizontalScrollBar().maximum()

    def test_the_empty_pages_have_a_title_one_sentence_and_no_empty_part(self):
        window = self.window()
        review, mac = window.review, window.mac_points
        window.show_page(pw.REVIEW_PAGE)
        self.app.processEvents()
        self.assertTrue(review.empty_title.isVisible() and review.empty.isVisible())
        self.assertEqual((review.empty_title.text(), review.empty_title.objectName()), (rp.TITLE, "pageTitle"))
        self.assertLess(review.empty.mapTo(review, review.empty.rect().topLeft()).y(), 120)  # at the top, like every page
        self.assertFalse(review.top.isVisible() or review.splitter.isVisible())
        window.show_page(pw.MAC_PAGE)
        self.app.processEvents()
        self.assertFalse(mac.details_card.isVisible())  # the readiness card already says there is no result
        self.assertTrue(mac.readiness_answers()["MAC"].startswith("No result yet"))
        self.assertFalse(window.analyze.registration_box.isVisible() or window.analyze.comparison_box.isVisible())
        self.assertFalse(mac.measured_card.isVisible() or mac.pair_card.isVisible())
        for index in range(len(pw.PAGES)):
            window.show_page(index)
            for width, height in SIZES:
                window.resize(width, height)
                if index != pw.REVIEW_PAGE:
                    self.assertEqual(self.sideways(window), 0, (pw.PAGES[index], width))
        for subtitle in (pw.MAC_SUBTITLE, pw.MATERIALS_PAGE_SUBTITLE, pw.TUNING_SUBTITLE):
            self.assertLessEqual(len(subtitle), 110, subtitle)
        self.assertIn("Nothing here is computed from a manual choice", pw.MAC_SUBTITLE)  # the limitation is kept
        self.assertIn("No material value is issued", pw.MATERIALS_PAGE_SUBTITLE)

    def test_a_file_is_shown_by_its_name_with_the_path_in_the_tooltip(self):
        window = self.window()
        panel, workspace = window.analyze, window.materials_workspace
        unv = self.unv(self.nodes())
        panel.choose_file(FE, str(self.odb))
        panel.choose_file(EXPERIMENTAL, str(unv))
        self.assertEqual(panel.fields[FE].text(), self.odb.name)
        self.assertEqual(panel.fields[FE].toolTip(), str(self.odb))
        self.assertEqual(panel.fields[EXPERIMENTAL].text(), unv.name)
        self.assertEqual(Path(panel.fields[EXPERIMENTAL].toolTip()), unv)
        self.assertEqual(panel.paths[FE], self.odb)  # what is used is the path, not the words of the field
        self.assertTrue(workspace.choose_file(EXPERIMENTAL, str(unv)))
        self.assertTrue(window.wait_for_reads())
        self.assertEqual(workspace.fields[EXPERIMENTAL].text(), unv.name)
        self.assertEqual(Path(workspace.fields[EXPERIMENTAL].toolTip()), unv)
        self.assertEqual(workspace.paths[EXPERIMENTAL], unv)
        refused = panel.choose_file(FE, str(self.root / "x.unv"))  # a refusal is said and changes nothing shown
        self.assertTrue(refused)
        self.assertEqual(panel.fields[FE].text(), self.odb.name)

    def test_the_status_is_in_words_beside_its_code_and_the_result_replaces_the_empty_page(self):
        window, panel = self.analysed()
        self.assertEqual(panel.status_label.text(), am.REGISTRATION_REQUIRED)  # the code, unchanged
        self.assertEqual(panel.status_words.text(), "Registration required")
        self.assertTrue(panel.status_label.toolTip())
        review, mac = window.review, window.mac_points
        self.assertTrue(review.header_area.widget().isAncestorOf(panel.status_words))
        self.assertFalse(review.empty_title.isVisible() or review.empty.isVisible())
        self.assertTrue(review.top.isVisible() and review.splitter.isVisible())
        window.show_page(pw.MAC_PAGE)
        self.app.processEvents()
        self.assertTrue(mac.details_card.isVisible() and not mac.badge.isHidden())  # why MAC is missing stays in view
        self.assertTrue(mac.measured_card.isVisible())
        self.assertTrue(panel.registration_box.isVisible())  # the registration commands
        self.assertFalse(panel.comparison_box.isVisible())  # no comparison: no empty part
        for width, height in SIZES:
            window.resize(width, height)
            self.assertEqual(self.sideways(window), 0, width)

    def test_the_comparison_tabs_are_as_high_as_the_tab_that_is_shown(self):
        window, panel = self.analysed()
        self.confirmed(panel)
        self.compare(panel)
        window.show_page(pw.MAC_PAGE)
        self.app.processEvents()
        self.assertEqual(panel.status_words.text(), apanel.status_words(panel.analysis.status))
        tabs = panel.comparison_tabs
        self.assertTrue(panel.comparison_box.isVisible())
        titles = [tabs.tabText(i) for i in range(tabs.count())]
        for title in (macp.TAB_POINTS, macp.TAB_PROVENANCE, macp.TAB_PROFILE):  # the tabs this page adds count too
            self.assertIn(title, titles)
        pages = [tabs.widget(i) for i in range(tabs.count())]
        self.assertTrue(all(isinstance(page, apanel.TabPage) for page in pages))

        def state():
            return [page.shown for page in pages]

        self.assertEqual(state(), [i == tabs.currentIndex() for i in range(tabs.count())])
        shown = pages[tabs.currentIndex()]
        self.assertLessEqual(tabs.sizeHint().height(), shown.sizeHint().height() + 80)  # not the highest of all tabs
        last = tabs.count() - 1
        tabs.setCurrentIndex(last)
        self.app.processEvents()
        self.assertEqual(state(), [i == last for i in range(tabs.count())])
        self.assertGreater(pages[last].sizeHint().height(), 0)
        self.assertEqual(pages[0].sizeHint().height(), 0)
        self.assertTrue(pages[0].findChildren(QWidget))  # a tab that is not shown keeps its content


class _Tuning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls.folder = tempfile.TemporaryDirectory()
        build = _build_module()
        build.write_self_check_inputs(Path(cls.folder.name))
        cls.given = json.loads((Path(cls.folder.name) / build.SELF_CHECK_INPUTS).read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def window(self, width=1366, height=768):
        window = pw.ProductionWindow()
        window.resize(width, height)
        window.show()
        window.show_page(pw.TUNING_PAGE)
        self.app.processEvents()
        self.addCleanup(window.close)
        panel = window.research_tuning
        panel._ask_confirm = lambda title, text: True
        self.addCleanup(panel.shutdown)
        return window, panel

    def wait(self, panel, limit=300.0):
        end = time.monotonic() + limit
        while panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        for _ in range(5):
            self.app.processEvents()
        self.assertFalse(panel.busy())

    def beam(self, panel, **changed):
        g = self.given["cantilever_beam"]
        self.assertTrue(panel.choose_beam_file(g["unv"]))
        self.wait(panel)
        panel.set_beam(source="synthetic sheet", categories={name: bae.MEASURED for name in g["beam"]},
                       assignments=g["assignments"], kind=bae.ROVING_EXCITATION, axis=g["axis"],
                       clamp_coordinate=g["clamp_coordinate"], factor=g["factor_to_mm"], **dict(g["beam"], **changed))
        self.assertTrue(panel.take_beam_positions())
        panel.set_beam(signs=g["signs"], applied="raw", transverse=True, reciprocity=True, evidence="synthetic sheet")
        return g


class TuningPageTests(_Tuning):
    def test_every_sample_type_opens_with_its_own_words_and_fits_the_three_window_sizes(self):
        window, panel = self.window()
        area = window.stack.currentWidget()
        wanted = {rm.WORKFLOW_ORTHOTROPIC: rtp.ONE_FILE, rm.WORKFLOW_ISOTROPIC: rtp.ONE_FILE, rm.WORKFLOW_FE: rtp.TWO_FILES}
        for name, _text in rm.WORKFLOW_CHOICES:
            panel.set_workflow(name)
            if name in wanted:
                self.assertEqual(panel.state.text(), wanted[name], name)  # a plate type takes one file, not two
            for width, height in SIZES:
                window.resize(width, height)
                for _ in range(5):
                    self.app.processEvents()
                self.assertEqual(area.horizontalScrollBar().maximum(), 0, (name, width))
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        self.assertEqual(panel.quick_state.text(), rm.QUICK_STATE_NONE)
        # short titles that still name their sample type; the limits of a type stay under the selector
        for title, name in ((rm.STANDALONE_TITLE, "Orthotropic plate"), (rm.ISO_CARD_TITLE, "Isotropic plate"),
                            (rm.BEAM_TITLE, "Cantilever beam")):
            self.assertIn(name, title)
            self.assertLessEqual(len(title), 48, title)
        for name in (rm.WORKFLOW_ORTHOTROPIC, rm.WORKFLOW_ISOTROPIC, rm.WORKFLOW_BEAM):
            self.assertIn("No FE model", rm.WORKFLOW_TEXT[name].replace("no FE model", "No FE model"))
        # one primary action for the type that is shown
        for name, button in ((rm.WORKFLOW_ORTHOTROPIC, panel.run_button), (rm.WORKFLOW_ISOTROPIC, panel.quick_run_button),
                             (rm.WORKFLOW_BEAM, panel.beam_run_button), (rm.WORKFLOW_FE, panel.run_button)):
            panel.set_workflow(name)
            self.app.processEvents()
            primary = [b for b in (panel.run_button, panel.iso_run_button, panel.quick_run_button, panel.beam_run_button)
                       if b.isVisible()]
            self.assertIn(primary, ([button], []), name)  # the beam's own action appears with its file
            self.assertTrue(button.objectName() == "primary" or button.property("kind") == "primary", name)

    def test_the_fe_route_keeps_its_label_and_its_trial_explanation_one_press_away(self):
        window, panel = self.window()
        panel.set_workflow(rm.WORKFLOW_FE)
        self.app.processEvents()
        self.assertTrue(panel.banner.isVisible() and panel.sandwich_badge.isVisible())  # the limitations stay in view
        words = [label.text() for label in panel.findChildren(QLabel)]
        self.assertIn(rm.SANDWICH_INTRO, words)  # behind its toggle, not removed
        self.assertIn(rm.SANDWICH_STEPS, words)
        intro = next(label for label in panel.findChildren(QLabel) if label.text() == rm.SANDWICH_INTRO)
        self.assertFalse(intro.isVisible())

    def test_a_file_of_a_workflow_is_shown_by_its_name(self):
        window, panel = self.window()
        g = self.given["cantilever_beam"]
        self.assertTrue(panel.choose_beam_file(g["unv"]))
        self.wait(panel)
        self.assertEqual(panel.beam_file_field.text(), Path(g["unv"]).name)
        self.assertEqual(panel.beam_file_field.toolTip(), str(g["unv"]))
        g = self.given["isotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        self.assertEqual(panel.plate_field.text(), Path(g["unv"]).name)
        self.assertEqual(panel.plate_field.toolTip(), str(g["unv"]))
        self.assertIsInstance(panel.plate_field, QLineEdit)

    def test_a_beam_result_states_its_status_in_words_and_codes_and_its_drawings_are_never_cut(self):
        window, panel = self.window(1920, 1080)
        self.beam(panel)
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.app.processEvents()
        block = panel.beam_block
        said = panel.beam_presentation
        self.assertIsInstance(said, StatusLine)
        self.assertEqual(said.text(), rm.beam_presentation_text(block))  # the statement, unchanged
        # MANUAL-USER-UX-01 (owner-authorised change): the codes are in the "why this verdict" part, one press away
        self.assertIn(StatusLine.CODES, panel.beam_detail_label.text())
        self.assertIn("NO_MATERIAL_PROPERTY_ASSUMED", panel.beam_detail_label.text())
        self.assertTrue(panel.beam_verdict_fold.isAncestorOf(panel.beam_detail_label))
        self.assertTrue(said.isVisible())
        tiles = [panel.beam_tiles.layout().itemAt(i).widget() for i in range(panel.beam_tiles.layout().count())]
        self.assertEqual(len({tile.height() for tile in tiles}), 1)
        self.assertEqual([(t.caption.text(), t.value.text(), t.note.text()) for t in tiles],
                         [(c, v, n) for c, v, n, _s in rm.beam_tiles(block)])  # every tile says what the model gave
        for width, height in reversed(SIZES):  # drawn in the widest window, then shown in narrower ones
            window.resize(width, height)
            for _ in range(8):
                self.app.processEvents()
            for key, picture in panel.beam_plots.items():
                self.assertIsInstance(picture, Picture)
                self.assertTrue(picture.isVisible(), key)
                self.assertGreater(picture.shown_width(), 100.0, key)
                self.assertLessEqual(picture.shown_width(), picture.width() + 1.0, (key, width))
        # MANUAL-USER-UX-01 (owner-authorised change): the separate statements are one press away, not removed
        panel.reveal(panel.beam_verdict_fold)  # WORKSPACE-UX-02: on the Diagnostics tab
        self.assertFalse(panel._tables["beam_statements"].isVisible())
        panel.beam_verdict_fold.toggle.click()
        self.assertTrue(panel._tables["beam_statements"].isVisible())
        self.assertTrue(panel.beam_export_button.isEnabled())

    def test_a_quantity_that_cannot_be_given_stays_a_warning(self):
        window, panel = self.window()
        self.beam(panel, mass="")
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        tiles = {tile.caption.text(): tile for tile in (panel.beam_tiles.layout().itemAt(i).widget()
                                                        for i in range(panel.beam_tiles.layout().count()))}
        self.assertEqual(tiles["E (Young's modulus)"].value.text(), "not available")
        self.assertEqual(tiles["E (Young's modulus)"].property("state"), rm.WARN)
        self.assertEqual(panel.beam_presentation.text(), rm.beam_presentation_text(panel.beam_block))
        self.assertIn(tiles["E (Young's modulus)"].note.text(), [n for _c, _v, n, _s in rm.beam_tiles(panel.beam_block)])

    # ------------------------------------------------------------------------------------------ WINDOWS-PREVIEW-03-F1
    def no_sideways_scroll(self, window, what):
        area = window.stack.currentWidget()
        for width, height in SIZES + tuple(reversed(SIZES)):  # made wider and made narrower
            window.resize(width, height)
            for _ in range(8):
                self.app.processEvents()
            self.assertEqual(area.horizontalScrollBar().maximum(), 0, (what, width))
            self.assertLessEqual(area.widget().minimumSizeHint().width(), area.viewport().width(), (what, width))

    def test_a_beam_result_fits_the_three_window_sizes(self):
        window, panel = self.window()
        self.beam(panel)
        self.no_sideways_scroll(window, "beam, loaded")
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.app.processEvents()
        self.assertIsNotNone(panel.beam_block)
        self.no_sideways_scroll(window, "beam, result")
        for fold in panel.findChildren(Fold):  # and with every part of the page opened
            fold.expand()
        self.no_sideways_scroll(window, "beam, result, all parts opened")

    def test_an_isotropic_result_fits_the_three_window_sizes(self):
        window, panel = self.window()
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        g = self.given["isotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        panel.set_quick(**{key: g["plate"][key] for key in ("length", "width", "thickness", "mass")})
        self.no_sideways_scroll(window, "isotropic, loaded")
        roles = [combo.currentData() for combo in panel.quick_role_combos.values()]
        panel.set_quick(confirmed=True, fixed=True)
        self.assertTrue(panel.run_quick(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.iso_block)
        self.assertEqual([combo.currentData() for combo in panel.quick_role_combos.values()], roles)
        self.no_sideways_scroll(window, "isotropic, result")
        for fold in panel.findChildren(Fold):
            fold.expand()
        self.no_sideways_scroll(window, "isotropic, result, all parts opened")

    def orthotropic(self, panel):
        """A shape-tracked fit of the synthetic orthotropic plate, as the portable build's self-check makes it."""
        panel.set_workflow(rm.WORKFLOW_ORTHOTROPIC)
        g = self.given["orthotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        categories = dict(zip(rre.INPUT_NAMES, (rre.MEASURED,) * 4 + (rre.DECLARED,)))
        panel.set_plate(source="synthetic sheet", categories=categories, **g["plate"],
                        **dict(zip(("E1", "E2", "G12"), g["reference_mpa"])))
        panel.choose_points_file(g["points"])
        panel.set_mapping(evidence="synthetic grid sheet", frame=True, normal=True, session=True)
        panel.parameterization.setCurrentIndex(panel.parameterization.findData(rft.FREE))
        panel.review_shapes()
        self.wait(panel)
        most = {row["record"]: row["best_rank"] for row in panel.review["records_review"]}
        panel.declared.setText(", ".join(f"{r}:{k}" for r, k in most.items() if r != k))
        panel.track_check.setChecked(True)
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.result, panel.message.text())
        self.assertIsNotNone(panel.block)
        return g

    def test_an_orthotropic_result_is_compact_and_opening_its_parts_shows_every_table(self):
        window, panel = self.window()
        self.orthotropic(panel)
        block, page = panel.block, window.stack.currentWidget().widget()
        self.no_sideways_scroll(window, "orthotropic, result")
        window.resize(1366, 768)
        for _ in range(8):
            self.app.processEvents()
        # in view without a press: the status statement with its codes, the tiles, the verdict, the residuals, the export
        self.assertTrue(panel.presentation.isVisible())
        self.assertIn(block["label"], panel.presentation.text())  # the machine-readable label, unchanged
        self.assertEqual(panel.presentation.text(), rm.presentation_text(block) + " | " + block["label"])
        tiles = [panel.plate_tiles.layout().itemAt(i).widget() for i in range(panel.plate_tiles.layout().count())]
        self.assertEqual([(t.caption.text(), t.value.text(), t.note.text()) for t in tiles],
                         [(c, v, n) for c, v, n, _s in rm.plate_tiles(block)])  # every tile says what the model gave
        self.assertTrue(all(tile.isVisible() for tile in tiles))
        in_view = ["frequencies", "plate_mac_change"]  # MANUAL-USER-UX-01: the seven statements are folded
        # WORKSPACE-UX-02: "in view" is on its tab (Results or Diagnostics) with no fold to open
        for key in in_view:
            self.assertTrue(panel.shown(panel._tables[key]), key)
        self.assertTrue(panel.plot.isVisible() and panel.plot.shown_width() > 100.0)  # the frequency error drawing
        for widget in (panel.accuracy, panel.constants_note, panel.error_line,
                       panel.identity_statement, panel.uncertainty_note, panel.mac_change_title, panel.export_button,
                       panel.summary_button, panel.uncertainty_button, panel.stability_button):
            self.assertTrue(panel.shown(widget), widget.objectName() or widget.text()[:40])  # no warning is folded away
        # MANUAL-USER-UX-01 (owner-authorised change): the three statements of the fit are in the verdict part
        for widget in (panel.status, panel.quality, panel.validity, panel.reasons):
            self.assertTrue(panel.verdict_fold.isAncestorOf(widget) and not panel.shown(widget))
        self.assertTrue(panel.export_button.isEnabled() and panel.summary_button.isEnabled())

        def top(widget):
            return widget.mapTo(page, QPoint(0, 0)).y()

        def after(widget, other):  # WORKSPACE-UX-02: on a later tab, or lower on the same tab
            mine, theirs = panel.tabs.page_of(widget), panel.tabs.page_of(other)
            return mine > theirs or (mine == theirs and top(widget) > top(other))

        def height():  # WORKSPACE-UX-02: the result is on two tabs; their heights together
            total = 0
            for tab in (rtp.RESULTS_TAB, rtp.DIAGNOSTICS_TAB):
                panel.show_tab(tab)
                for _ in range(8):
                    self.app.processEvents()
                total += page.height()
            panel.show_tab(rtp.RESULTS_TAB)
            return total

        # the export is beside the verdict: above the drawing and above every folded part, not at the end of the page
        self.assertLess(top(panel.export_button), top(panel.plot))
        self.assertLess(top(panel.export_button) - top(panel.presentation), 900)
        folds = [panel.stiffness_fold, panel.identity_fold, panel.uncertainty_fold, panel.summary_fold, panel.branch_fold,
                 panel.verdict_fold, panel.fit_fold, panel.diagnostics_fold]
        for fold in folds:
            self.assertTrue(panel.shown(fold) and panel.shown(fold.toggle), fold.toggle.text())  # one press away
            self.assertFalse(fold.toggle.isChecked(), fold.toggle.text())  # closed until asked
            self.assertTrue(after(fold, panel._tables["frequencies"]), fold.toggle.text())
        folded = sorted(key for key, table in panel._tables.items() if panel.results_card.isAncestorOf(table)
                        and not panel.shown(table))
        self.assertEqual(folded, sorted(["assumptions", "correspondence", "diagnostics", "first_mode", "fit_quality", "minima",
                                         "plate_identities", "plate_minima", "quantities", "reg_branch", "reg_constants",
                                         "reg_fitted", "reg_fitted_groups", "reg_reference", "reg_result_frame",
                                         "reg_statements", "reg_stiffness", "reg_summary", "sensitivity", "surrogate"]))
        cells = {key: panel.table_cells(key) for key in folded if key != "reg_summary"}  # a closed part keeps its numbers
        self.assertEqual(cells["reg_stiffness"], [list(row) for row in rm.stiffness_rows(block)])
        self.assertEqual(cells["reg_constants"], [list(row) for row in rm.constant_rows(block)])
        self.assertEqual(cells["plate_identities"], [list(row) for row in rm.identity_rows(block)])
        self.assertEqual(cells["reg_branch"], [list(row) for row in rm.branch_rows(block)])
        self.assertEqual(len(panel.summary_points()), 10)
        compact = height()
        for fold in folds:
            fold.toggle.click()  # the press a user makes
        for _ in range(8):
            self.app.processEvents()
        result = sorted(key for key, table in panel._tables.items() if panel.results_card.isAncestorOf(table))
        self.assertEqual(sorted(folded + in_view), result)
        for key in result:
            self.assertTrue(panel.shown(panel._tables[key]), key)  # every table of the result is shown again
        for label in panel.results_card.findChildren(QLabel, "sectionTitle"):
            if label.text() in ("Input uncertainty: what was stated", "Local sensitivity of the estimates to each input",
                                "Bending stiffness of the plate (in its edge axes)", "Convergence, rank and coupling"):
                self.assertTrue(panel.shown(label), label.text())
        self.assertEqual({key: panel.table_cells(key) for key in cells}, cells)  # and holds what it held
        self.assertGreater(height(), compact + 2500)  # what the folding saves
        self.no_sideways_scroll(window, "orthotropic, result, all parts opened")
        # the exports are what they were: the document of the service and the readable summary
        out = Path(self.folder.name) / "f1_plate.json"
        self.assertTrue(panel.export(str(out)), panel.message.text())
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")),
                         json.loads(json.dumps(rtp.spe.export_document(panel.result, block, panel.stability))))
        text = Path(self.folder.name) / "f1_plate.txt"
        self.assertTrue(panel.export_summary(str(text)))
        self.assertEqual(text.read_text(encoding="utf-8"), panel.summary_document())

    def test_the_plate_result_parts_are_folded_not_removed(self):
        window, panel = self.window()
        self.assertIsInstance(panel.summary_fold, Fold)
        self.assertFalse(panel.summary_fold.toggle.isChecked())  # closed until asked: the tiles and tables come first
        self.assertIs(panel.registered_result_boxes["reg_summary"].parentWidget(), panel.summary_fold.body)
        for name in ("plot", "iso_plot", "iso_frequency_plot"):
            self.assertIsInstance(getattr(panel, name), Picture, name)
        g = self.given["orthotropic_plate"]  # the plate form, with its shape drawings, is built with the first plate file
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        for name in ("shape_plot", "review_mac_plot"):
            self.assertIsInstance(getattr(panel, name), Picture, name)
        for said in (panel.presentation, panel.iso_presentation, panel.beam_presentation):
            self.assertIsInstance(said, StatusLine)
        self.assertEqual(panel.presentation.objectName(), "tuningPresentation")


if __name__ == "__main__":
    unittest.main()
