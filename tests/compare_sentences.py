"""Which Ollama model understands "Change settings in words" best? Runs the
sentences of sentence_cases.py past models already downloaded, with the
settings the real window offers (built hidden, on the default settings).

    python -u tests/compare_sentences.py gemma3:4b ...          (or "learn" or "held" first: only those)

Not a test: it needs Ollama, and says how fast *this* PC answers."""

import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

import sentence_cases  # noqa: E402

from farmbot import ai, aicommand  # noqa: E402

URL = "http://localhost:11434"


def offered():
    """The settings as the window offers them."""
    from farmbot import gui, instances
    from farmbot.config import ensure_config

    instances.emulators, instances.choices = (lambda: []), (lambda cfg=None: [])
    gui.FarmbotWindow.LAZY_PAGES = False
    app = gui.create_app()
    path = Path(tempfile.mkdtemp()) / "farmbot.toml"
    ensure_config(path)
    window = gui.FarmbotWindow(str(path))
    window.kept = app
    return window, window.ai_settings()


def plain(value):
    """A value however it is written ("8", 8 and "8.0"; lists in any order)."""
    if isinstance(value, list):
        return sorted(map(str, value))
    try:
        return value if isinstance(value, bool) else float(str(value).replace(",", ""))
    except ValueError:
        return value


def right(changes, must, may):
    """Whether exactly the changes asked for were made."""
    fits = lambda got, want: any(plain(got) == plain(w) for w in (want if isinstance(want, tuple) else (want,)))  # noqa: E731
    return (all(k in changes and fits(changes[k], v) for k, v in must.items())
            and all(k in must or k in may and fits(v, may[k]) for k, v in changes.items()))


def main():
    window, settings = offered()
    print(f"{len(settings)} settings")
    sets = {"learn": sentence_cases.LEARN, "held": sentence_cases.HELD}
    only = [a for a in sys.argv[1:] if a in sets] or list(sets)
    for model in [a for a in sys.argv[1:] if a not in sets]:
        for name, cases in ((n, sets[n]) for n in only):
            good, harm, times, misses = 0, 0, [], []
            for sentence, must, may in cases:
                began = time.perf_counter()
                try:
                    changes = aicommand.ask(URL, model, sentence, settings).changes
                    failed = ""
                except ai.AIError as exc:
                    changes, failed = {}, str(exc)
                times.append(time.perf_counter() - began)
                fine = right(changes, must, may) and not failed
                good += fine
                harm += any(k not in must and k not in may for k in changes)
                if not fine:
                    misses.append(f"  {sentence!r}: {failed or changes}")
            print(f"{model} {name}: right {good}/{len(cases)}, changed something else {harm}, "
                  f"{statistics.median(times):.1f} s (longest {max(times):.1f})")
            print("\n".join(misses), flush=True)
    sys.stdout.flush()
    os._exit(0)  # (the hidden window's threads)


if __name__ == "__main__":
    main()
