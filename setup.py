"""Builds the compiled core (`core/`, Rust) with the package; everything else is in pyproject.toml.

Where there is no Rust compiler the package installs without the core and routes with the Python router: much slower,
and only the first fill (`topo/route.py`). A compiler that is there and fails stops the installation."""
import pathlib
import shutil
import subprocess
import sys

from setuptools import Distribution, setup
from setuptools.command.build_py import build_py

CORE = pathlib.Path(__file__).resolve().parent / "core"
NAME = {"darwin": "libpcbweave_core.dylib", "win32": "pcbweave_core.dll"}.get(sys.platform, "libpcbweave_core.so")  # (as topo/core.py)
CARGO = shutil.which("cargo") or shutil.which("cargo", path=str(pathlib.Path.home() / ".cargo" / "bin"))


class Build(build_py):
    def run(self):
        super().run()
        if not CARGO:
            print("pcbweave: no Rust compiler (cargo) found: installed WITHOUT the compiled router, routing will be slow and stop at its "
                  "first step. Install Rust (https://rustup.rs) and install pcbweave again.", file=sys.stderr)
            return
        subprocess.run([CARGO, "build", "--release", "--locked"], cwd=CORE, check=True)
        if not self.editable_mode:          # (an editable installation finds it where cargo leaves it)
            shutil.copy2(CORE / "target" / "release" / NAME, pathlib.Path(self.build_lib) / "pcbweave" / "topo" / NAME)


class Compiled(Distribution):
    def has_ext_modules(self):              # (a wheel with the core in it is for one kind of machine)
        return bool(CARGO)


setup(cmdclass={"build_py": Build}, distclass=Compiled)
