"""Start the experimental interface: ``python -m new_gui_preview`` with ``src`` on the path (RUN_GUI_PREVIEW.cmd)."""

from __future__ import annotations

import sys


def main(argv=None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("The preview needs PySide6. Start RUN_GUI_PREVIEW.cmd, which installs it into the local .venv.", file=sys.stderr)
        return 2
    from new_gui.theme import create_application
    from new_gui_preview import PREVIEW_NAME
    from new_gui_preview.window import PreviewWindow

    app = QApplication.instance() or create_application(list(sys.argv if argv is None else argv))
    app.setApplicationDisplayName(PREVIEW_NAME)
    window = PreviewWindow()
    window.setWindowTitle(PREVIEW_NAME)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
