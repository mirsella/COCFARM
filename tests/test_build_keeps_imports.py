"""The built COCFARM.exe keeps every Qt module the app imports (1.9.0 pruned
QtNetwork, which the window needs to open: issue 19)."""

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _build():
    spec = importlib.util.spec_from_file_location("cocfarm_build", ROOT / "packaging" / "build.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("cocfarm_build", module)
    spec.loader.exec_module(module)
    return module


def test_no_qt_module_the_app_imports_is_left_out_of_the_build():
    build = _build()
    used = set()
    for path in (ROOT / "farmbot").rglob("*.py"):
        used |= set(re.findall(r"PySide6\.(Qt\w+)", path.read_text(encoding="utf-8")))
    assert "QtNetwork" in used and "QtWidgets" in used
    excluded = {m.split(".", 1)[1] for m in build.UNUSED_QT if m.startswith("PySide6.")}
    pruned = {re.sub(r"\.pyd$", "", Path(f).name) for f in build.UNUSED_FILES if f.startswith("PySide6/") and f.endswith(".pyd")}
    pruned_dlls = {re.sub(r"^Qt6|\.dll$", "", Path(f).name) for f in build.UNUSED_FILES if f.startswith("PySide6/Qt6")}
    for module in used:
        assert module not in excluded, f"{module} is imported but excluded from the build"
        assert module not in pruned, f"{module}.pyd is imported but pruned from the build"
        assert module.removeprefix("Qt") not in pruned_dlls, f"Qt6{module.removeprefix('Qt')}.dll is pruned"
