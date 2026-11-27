"""Project commands that work the same on Windows, macOS and Linux.

    python scripts/dev.py setup          create .venv and install the pinned packages
    python scripts/dev.py check          lint, tests and a quick replay
    python scripts/dev.py lint           lint only
    python scripts/dev.py test           tests only
    python scripts/dev.py run            start the API on http://127.0.0.1:8000
    python scripts/dev.py replay         full replay and policy comparison
    python scripts/dev.py replay-quick   one quick replay
    python scripts/dev.py smoke          test the real container (needs Docker)

On Windows, use `py` instead of `python` if `python` is not found.
On Linux and macOS, `make <command>` does the same thing.
"""

import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"


def project_python() -> str:
    """The Python inside .venv, or the one running this script if there is no
    .venv (as in CI, where packages are installed straight into it)."""
    for candidate in (VENV / "Scripts" / "python.exe", VENV / "bin" / "python"):
        if candidate.exists():
            return str(candidate)
    return sys.executable


def run(*args: str) -> None:
    print("+", " ".join(args), flush=True)
    process = subprocess.Popen(args, cwd=ROOT)
    try:
        code = process.wait()
    except KeyboardInterrupt:
        code = process.wait()  # Ctrl+C reached the child too: let it shut down cleanly
    if code:
        sys.exit(code)


def setup() -> None:
    if not VENV.exists():
        print("+ creating .venv", flush=True)
        venv.create(VENV, with_pip=True)
    run(project_python(), "-m", "pip", "install", "-r", "requirements-dev.txt")


def lint() -> None:
    run(project_python(), "-m", "ruff", "check", ".")


def test() -> None:
    run(project_python(), "-m", "pytest", "-q")


def replay() -> None:
    run(project_python(), "scripts/replay_trace.py")


def replay_quick() -> None:
    run(project_python(), "scripts/replay_trace.py", "--quick")


def check() -> None:
    lint()
    test()
    replay_quick()


def serve() -> None:
    run(project_python(), "-m", "app.main")


def smoke() -> None:
    run(sys.executable, "scripts/smoke_test.py")


COMMANDS = {
    "setup": setup,
    "check": check,
    "lint": lint,
    "test": test,
    "run": serve,
    "replay": replay,
    "replay-quick": replay_quick,
    "smoke": smoke,
}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(2)
    COMMANDS[sys.argv[1]]()


if __name__ == "__main__":
    main()
