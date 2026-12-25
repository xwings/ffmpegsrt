"""Check that the bundled kerness submodule is installed.

Kerness lives at ``vendor/kerness`` as a git submodule.  Unlike a pure-Python
dependency it cannot be made importable by putting a directory on ``sys.path``:
the framework is Rust, and ``kerness._core`` is a compiled extension that has
to be built before anything can import it.  So there is no fallback here, only
a check and the instruction that fixes it.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from ffmpegsrt.errors import FfmpegSrtError

#: Repository root — two levels up from this file (ffmpegsrt/_vendor.py).
PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENDOR_KERNESS = PROJECT_ROOT / "vendor" / "kerness"

#: The maturin project inside the submodule — what pip is pointed at.
KERNESS_PYTHON = VENDOR_KERNESS / "bindings" / "python"


class KernessMissing(FfmpegSrtError):
    """The kerness submodule is not installed, or its build is out of date."""


def ensure_kerness() -> None:
    """Raise unless a ``kerness`` this code can drive is installed.

    Raises:
        KernessMissing: If the package is not installed, or is too old. An
            unchecked-out submodule, an unbuilt one and a stale build need
            different fixes, so they are reported separately.
    """
    if importlib.util.find_spec("kerness") is not None:
        import kerness  # noqa: PLC0415 — only imported once it is known to exist

        # pip installs a copy, so bumping the submodule leaves the old build
        # behind. Its version does not give it away: the builds on either side
        # of add_agent both call themselves 0.1.0.
        if hasattr(kerness.Session, "add_agent"):
            return
        raise KernessMissing(
            f"the kerness in {Path(kerness.__file__).parent} is too old for "
            "this checkout. Rebuild it with:\n"
            "    git submodule update --init --recursive\n"
            "    pip install ./vendor/kerness/bindings/python"
        )

    if not (KERNESS_PYTHON / "pyproject.toml").is_file():
        raise KernessMissing(
            "kerness was not found. It ships as a git submodule — run:\n"
            "    git submodule update --init --recursive\n"
            "    pip install ./vendor/kerness/bindings/python"
        )

    raise KernessMissing(
        "kerness is checked out but not installed. It is a Rust extension and "
        "cannot be imported straight from the source tree — build it with:\n"
        "    pip install ./vendor/kerness/bindings/python\n"
        "That needs a Rust toolchain (rustc 1.88+): https://rustup.rs"
    )
