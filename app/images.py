"""Name of the prebuilt environment image for a notebook repo.

Shared by the app (which image to run) and scripts/build_session_images.py
(which image to push), so the two can't disagree. Standard library only.
"""
from __future__ import annotations

import re


def session_image(repository: str, repo: str, ref: str) -> str:
    """One image per (repo, ref): <repository>:<owner>-<name>-<ref>."""
    path = re.sub(r"^[a-z+]+://", "", repo).rstrip("/").removesuffix(".git")
    owner_and_name = "-".join(path.split("/")[-2:])
    tag = re.sub(r"[^a-z0-9._-]+", "-", f"{owner_and_name}-{ref}".lower()).strip("-.")
    return f"{repository}:{tag[:128]}"
