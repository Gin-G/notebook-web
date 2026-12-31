#!/usr/bin/env python3
"""
Environment images for the notebook repos in a catalog (a chart values file).

    build_session_images.py list CATALOG                     JSON for a CI matrix
    build_session_images.py build REPO REF IMAGE [PYTHON]    build with repo2docker, push
    build_session_images.py check IMAGE PATH...              run the notebooks in an image

In a path starting with "interactive:", cells after the first control may fail:
they can need a visitor to use it.

CATALOG is a path or an https URL. IMAGE names come from app/images.py, the
same code the gallery uses to choose what to run.
"""
import json
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.images import session_image


def list_images(catalog: str) -> list:
    import yaml

    if catalog.startswith("https://"):
        with urllib.request.urlopen(catalog, timeout=30) as resp:
            data = yaml.safe_load(resp)
    else:
        data = yaml.safe_load(Path(catalog).read_text())
    repository = (data.get("sessionImages") or {}).get("repository")
    if not repository:
        return []
    found = {}
    for nb in data.get("notebooks") or []:
        if not nb.get("image"):
            repo, ref = nb["repo"], nb.get("ref", "main")
            entry = found.setdefault(session_image(repository, repo, ref), {
                "repo": repo, "ref": ref, "python": "", "paths": ""})
            entry["python"] = str(nb.get("python") or entry["python"])
            path = ("interactive:" if nb.get("interactive") else "") + nb["path"]
            entry["paths"] = f"{entry['paths']} {shlex.quote(path)}".strip()
    return [{"image": image, **source} for image, source in found.items()]


def pin_python(environment: str, version: str) -> str:
    """The environment.yml text with its python dependency set to version."""
    text, found = re.subn(r"""^(\s*-\s*)["']?python(?![\w.-]).*$""", rf"\g<1>python={version}",
                          environment, flags=re.M)
    if not found:
        text, found = re.subn(r"^dependencies:[^\n]*$", f"dependencies:\n  - python={version}",
                              environment, flags=re.M)
    if not found:
        sys.exit("environment.yml has no dependencies to pin python in")
    return text


def build(repo: str, ref: str, image: str, python: str = "") -> None:
    # Session pods run as uid 1000 whatever the build machine's user is.
    command = ["jupyter-repo2docker", "--no-run", "--push", "--user-id=1000",
               "--user-name=jovyan", f"--image-name={image}"]
    if not python:
        subprocess.run([*command, f"--ref={ref}", repo], check=True)
        return
    # repo2docker starts from its own default Python unless environment.yml
    # names an exact version, and conda can fail when a loose requirement such
    # as python>=3.11 then moves it.
    with tempfile.TemporaryDirectory() as checkout:
        subprocess.run(["git", "clone", "--quiet", "--depth=1", "--recurse-submodules",
                        f"--branch={ref}", repo, checkout], check=True)
        # The same places, in the same order, as repo2docker.
        folder = next((d for d in ("binder", ".binder") if (Path(checkout) / d).is_dir()), ".")
        environment = Path(checkout) / folder / "environment.yml"
        environment.write_text(pin_python(environment.read_text(), python))
        subprocess.run([*command, checkout], check=True)


# Runs inside the image, where repo2docker left a copy of the repo.
CHECK = """
import pathlib, sys, nbformat
from nbclient import NotebookClient
VIEW = "application/vnd.jupyter.widget-view+json"
files = []
for arg in sys.argv[1:]:
    interactive = arg.startswith("interactive:")
    path = pathlib.Path(arg.removeprefix("interactive:"))
    files += [(f, interactive) for f in (sorted(path.rglob("*.ipynb")) if path.is_dir() else [path])]
failed = not files
for file, interactive in files:
    if ".ipynb_checkpoints" in file.parts: continue
    try:
        nb = nbformat.read(file, 4)
        # The gallery starts python3 too, whatever kernel name the author had.
        NotebookClient(nb, timeout=600, allow_errors=interactive, kernel_name="python3",
                       resources={"metadata": {"path": str(file.parent)}}).execute()
        note = ""
        for number, cell in enumerate(nb.cells if interactive else []):
            outputs = cell.get("outputs", [])
            for output in outputs:
                if output.output_type == "error":
                    raise RuntimeError(f"cell {number}, before any control: {output.ename}: {output.evalue}")
            if any(VIEW in output.get("data", {}) for output in outputs):
                note = f"(up to its first control, cell {number})"
                break
        print("ok    ", file, note, flush=True)
    except Exception as error:
        failed = True
        print("FAILED", file, str(error)[-1500:], sep="\\n", flush=True)
sys.exit(failed)
"""


def check(image: str, paths: list) -> None:
    """Fail unless every notebook runs without errors, locked down like a session pod."""
    sys.exit(subprocess.run(
        ["docker", "run", "--rm", "--cap-drop=ALL", "--security-opt=no-new-privileges",
         "--memory=4g", image, "python", "-c", CHECK, *paths]).returncode)


if __name__ == "__main__":
    if sys.argv[1:2] == ["list"] and len(sys.argv) == 3:
        print(json.dumps(list_images(sys.argv[2])))
    elif sys.argv[1:2] == ["build"] and len(sys.argv) in (5, 6):
        build(*sys.argv[2:])
    elif sys.argv[1:2] == ["check"] and len(sys.argv) > 3:
        check(sys.argv[2], sys.argv[3:])
    else:
        sys.exit(__doc__)
