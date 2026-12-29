#!/usr/bin/env python3
"""
Environment images for the notebook repos in a catalog (a chart values file).

    build_session_images.py list CATALOG            JSON for a CI matrix
    build_session_images.py build REPO REF IMAGE    build with repo2docker, push

CATALOG is a path or an https URL. IMAGE names come from app/images.py, the
same code the gallery uses to choose what to run.
"""
import json
import subprocess
import sys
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
            found[session_image(repository, repo, ref)] = {"repo": repo, "ref": ref}
    return [{"image": image, **source} for image, source in found.items()]


def build(repo: str, ref: str, image: str) -> None:
    # Session pods run as uid 1000 whatever the build machine's user is.
    subprocess.run(
        ["jupyter-repo2docker", "--no-run", "--push", "--user-id=1000", "--user-name=jovyan",
         f"--image-name={image}", f"--ref={ref}", repo], check=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["list"] and len(sys.argv) == 3:
        print(json.dumps(list_images(sys.argv[2])))
    elif sys.argv[1:2] == ["build"] and len(sys.argv) == 5:
        build(*sys.argv[2:])
    else:
        sys.exit(__doc__)
