"""Check the local release files without access to a package index."""

import argparse
from importlib.metadata import distributions
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import zipfile

from readme_renderer.markdown import render


ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd):
    subprocess.run([sys.executable, "-m", *args], cwd=cwd, check=True)


def check_files(wheel, source):
    package = {"freenet/py.typed", "freenet/typed.pyi"}
    modules = (ROOT / "freenet").glob("*.py")
    package.update(f"freenet/{p.name}" for p in modules)
    required = package | {
        "README.md", "RELEASE.md", "pyproject.toml", "tools/check_dist.py",
        "tests/reference.json", "tests/reference.cjs", "tests/__init__.py",
        "MANIFEST.in", "LICENSE", "THIRD_PARTY_NOTICES.md",
        "CONTRIBUTING.md", "SECURITY.md",
    }
    required.update(f"tests/{p.name}" for p in (ROOT / "tests").glob("*.py"))
    for pattern in ("tests/*.json", "tests/*.cjs", "tests/*.rs",
                    "docs/*.md"):
        required.update(p.relative_to(ROOT).as_posix()
                        for p in ROOT.glob(pattern))
    prefix = source.name.removesuffix(".tar.gz")
    with tarfile.open(source) as archive:
        files = {f.name for f in archive if f.isfile()}
        for name in sorted(required):
            path = f"{prefix}/{name}"
            if path not in files:
                raise SystemExit(f"Missing from source archive: {name}")
            if archive.extractfile(path).read() != (ROOT / name).read_bytes():
                raise SystemExit(f"Source file differs: {name}")
    with zipfile.ZipFile(wheel) as archive:
        files = {p for p in archive.namelist() if ".dist-info/" not in p}
        if files != package:
            raise SystemExit(f"Unexpected wheel contents: {files ^ package}")
        for name in package:
            if archive.read(name) != (ROOT / name).read_bytes():
                raise SystemExit(f"Wheel file differs: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    folder = parser.parse_args().directory.resolve()
    wheels = list(folder.glob("*.whl"))
    sources = list(folder.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        parser.error("Supply one wheel and one source archive")
    wheel, source = wheels[0], sources[0]
    run("twine", "check", "--strict", wheel, source, cwd=ROOT)
    check_files(wheel, source)
    with TemporaryDirectory() as tmp:
        run("pip", "install", "--no-index", "--no-deps", "--target", tmp,
            wheel, cwd=tmp)
        dist, = distributions(path=[tmp])
        if (dist.name != "freenet-sdk"
                or source.name != f"freenet_sdk-{dist.version}.tar.gz"):
            raise SystemExit("Incorrect project name or version")
        if dist.metadata.get("License-Expression") != "MIT":
            raise SystemExit("Incorrect license expression")
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            path, = [f for f in dist.files if f.name == name and
                     f.parent.name == "licenses"]
            if path.locate().read_bytes() != (ROOT / name).read_bytes():
                raise SystemExit(f"Incorrect license file: {name}")
        classifiers = dist.metadata.get_all("Classifier", [])
        if len(set(classifiers)) != len(classifiers):
            raise SystemExit("Duplicate project classifier")
        description = dist.metadata.get("Description", "")
        expected = (ROOT / "README.md").read_text(encoding="utf-8")
        if description.strip() != expected.strip() or not render(description):
            raise SystemExit("Incorrect or empty package description")
        scripts = dist.entry_points.select(group="console_scripts")
        for name in ("freenet-sdk", "freenet-async"):
            if scripts[name].value != "freenet.__main__:main":
                raise SystemExit(f"Incorrect command entry point: {name}")
        script = ("Scripts/freenet-sdk.exe" if sys.platform == "win32"
                  else "bin/freenet-sdk")
        subprocess.run([Path(tmp) / script, "--help"], cwd=tmp, check=True,
                       env={**os.environ, "PYTHONPATH": tmp})
        shutil.copytree(ROOT / "tests", Path(tmp) / "tests")
        run("freenet", "--help", cwd=tmp)
        run("unittest", "discover", cwd=tmp)


if __name__ == "__main__":
    main()
