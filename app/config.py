"""Load and validate the notebook catalog + settings from ConfigMap JSON or values.yaml."""
from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional

import yaml
from pydantic import BaseModel


class ResourceSpec(BaseModel):
    cpu: str = "1"
    memory: str = "2Gi"
    ephemeralStorage: str = "5Gi"  # only used as a limit


class Resources(BaseModel):
    limits: ResourceSpec = ResourceSpec()
    requests: ResourceSpec = ResourceSpec(cpu="250m", memory="512Mi")


class NotebookEntry(BaseModel):
    name: str
    repo: str
    ref: str = "main"
    path: str
    image: str = ""     # pre-built session image; overrides the image CI built for the repo
    thumbnail: str = "" # URL for card preview image (optional)
    tags: List[str] = []
    description: str = ""
    resources: Optional[Resources] = None
    nodeSelector: Dict[str, str] = {}  # added to sessionDefaults.nodeSelector
    # Later cells need the visitor to use a control first, so they fail when CI runs them.
    interactive: bool = False
    id: str = ""
    cacheId: str = ""  # cache directory key; set to parent id for notebooks expanded from a directory

    def model_post_init(self, __context) -> None:
        if not self.id:
            self.id = re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-")


class SessionDefaults(BaseModel):
    image: str = "quay.io/jupyter/minimal-notebook:2026-12-22"
    # Fetches the notebook repo before the kernel starts.
    gitImage: str = "alpine/git:v2.54.1"
    resources: Resources = Resources()
    nodeSelector: Dict[str, str] = {}
    idleTimeoutMinutes: int = 15
    maxLifetimeMinutes: int = 120
    kernelStartupTimeoutSeconds: int = 900
    maxSessions: int = 6
    maxSessionsPerVisitor: int = 1
    maxSessionsPerIp: int = 3
    startsPerIpPerHour: int = 20
    # Header the proxy sets with the visitor's address, e.g. CF-Connecting-IP.
    # Empty: use the connection's own address.
    clientIpHeader: str = ""


class Theme(BaseModel):
    title: str = "Notebook Gallery"
    primaryColor: str = "#1a5276"
    fontFamily: str = "Inter, system-ui, sans-serif"
    customCssPath: str = ""
    customJsPath: str = ""
    codeTheme: str = "one-dark"


class IngressConfig(BaseModel):
    enabled: bool = True
    host: str = "notebooks.example.com"


class ImageConfig(BaseModel):
    repository: str = "ghcr.io/org/notebook-gallery"
    tag: str = "latest"


class SessionImages(BaseModel):
    # Where CI pushes one environment image per notebook repo. Empty: every
    # session uses sessionDefaults.image.
    repository: str = ""


class AppConfig(BaseModel):
    notebooks: List[NotebookEntry] = []
    sessionDefaults: SessionDefaults = SessionDefaults()
    theme: Theme = Theme()
    ingress: IngressConfig = IngressConfig()
    image: ImageConfig = ImageConfig()
    sessionImages: SessionImages = SessionImages()
    namespace: str = "default"
    cacheDir: str = "/tmp/notebook-cache"


_config: Optional[AppConfig] = None


def load_config(path: Optional[str] = None) -> AppConfig:
    global _config

    if path is None:
        path = os.environ.get("CONFIG_PATH", "/etc/notebook-gallery/config.json")

    if os.path.isfile(path):
        with open(path) as f:
            data = yaml.safe_load(f) if path.endswith((".yaml", ".yml")) else json.load(f)
    else:
        # Local dev fallback: read chart/values.yaml
        local = os.path.join(os.path.dirname(__file__), "..", "chart", "values.yaml")
        if os.path.isfile(local):
            with open(local) as f:
                data = yaml.safe_load(f)
        else:
            data = {}

    _config = AppConfig(**(data or {}))
    return _config


def get_config() -> AppConfig:
    global _config
    if _config is None:
        _config = load_config()
    return _config
