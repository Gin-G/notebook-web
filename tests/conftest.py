"""A gallery with one real git repo, a fake Kubernetes API and, for the kernel
tests, a real Jupyter server standing in for the session pod."""
import base64
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import nbformat
import pytest
from kubernetes import client as k8s
import yaml
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import kernel_proxy, main, session_manager
from app.config import AppConfig

NOTEBOOK_ID = "demo-analysis"
PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")

# One of each kind of control, saying what it was set to.
CONTROLS = """
import ipywidgets as w
from IPython.display import HTML, clear_output, display
made = {
    "slider": w.FloatSlider(value=0.5, min=0, max=1, step=0.1, description="slider", continuous_update=False),
    "log": w.FloatLogSlider(value=10, min=0, max=4, step=1, description="log"),
    "span": w.IntRangeSlider(value=[2, 5], min=0, max=10, description="span"),
    "stop": w.SelectionSlider(options=["low", "mid", "high"], value="low", description="stop"),
    "count": w.BoundedIntText(value=0, min=0, max=100, description="count"),
    "check": w.Checkbox(value=False, description="check", indent=False),
    "pick": w.Dropdown(options=[("One", 1), ("Two", 2)], description="pick"),
    "many": w.SelectMultiple(options=["a", "b", "c"], description="many"),
    "radio": w.RadioButtons(options=["x", "y"], description="radio"),
    "modes": w.ToggleButtons(options=["fast", "slow"], description="modes"),
    "toggle": w.ToggleButton(description="toggle"),
}
words = w.Text("typed", description="words")
log, early, button = w.Output(), w.Output(), w.Button(description="Go", button_style="primary")
def changed(change):
    with log:
        clear_output(wait=True)
        print("now", change["owner"].description, change["new"])
for control in made.values():
    control.observe(changed, names="value")
clicks = []
def clicked(b):
    clicks.append(1)
    print("outside")
    with log:
        log.clear_output(wait=True)
        display(HTML("<b class='clicked'>clicked %d</b><img src='../images/pixel.png'>" % len(clicks)))
    if len(clicks) == 2:
        raise ValueError("second click")
button.on_click(clicked)
with early:
    print("before it was shown")
play, follower = w.Play(min=0, max=3, interval=60), w.IntSlider(max=3, description="follower")
w.jslink((play, "value"), (follower, "value"))
tabs = w.Tab([w.Label("first page"), w.Label("second page")], titles=["A", "B"])
display(w.VBox([w.HTML("<h3>Controls</h3>"), *made.values(), words, w.HBox([button, play]), follower, early, log, tabs]))
"""


class FakeCluster:
    """Just enough of CoreV1Api. Pods never start unless `jupyter_port` is set."""

    def __init__(self):
        self.pods, self.created, self.processes = {}, [], []
        self.jupyter_port = None
        self.waiting_reason = None

    def create_namespaced_pod(self, namespace, pod):
        pod.status = k8s.V1PodStatus(phase="Running")
        self.pods[pod.metadata.name] = pod
        self.created.append(pod)
        if self.jupyter_port:
            jupyter = pod.spec.containers[0]
            root = Path(self.repo_dir)
            env = {**os.environ, **{e.name: e.value for e in jupyter.env}}
            self.processes.append(subprocess.Popen(
                [sys.executable, "-m", "jupyter_server", "--no-browser", "--ip=127.0.0.1",
                 f"--port={self.jupyter_port}", f"--ServerApp.root_dir={root}",
                 "--ServerApp.terminals_enabled=False"],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def read_namespaced_pod(self, name, namespace):
        waiting = self.waiting_reason and NS(reason=self.waiting_reason)
        return NS(status=NS(
            phase="Running" if self.jupyter_port else "Pending",
            pod_ip="127.0.0.1" if self.jupyter_port else None,
            init_container_statuses=[],
            container_statuses=[NS(image="img", state=NS(waiting=waiting))]))

    def list_namespaced_pod(self, namespace, label_selector):
        key, value = label_selector.split("=")
        return NS(items=[p for p in self.pods.values() if p.metadata.labels.get(key) == value])

    def delete_namespaced_pod(self, name, namespace, body):
        self.pods.pop(name, None)
        for p in self.processes:
            p.terminate()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "source"
    (root / "notebooks").mkdir(parents=True)
    (root / "images").mkdir()
    (root / "images" / "pixel.png").write_bytes(PIXEL)
    (root / "images" / "drawing.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    (root / "images" / "secret.png").symlink_to("/etc/passwd")
    (root / "notebooks" / "data.txt").write_text("from the repo")
    nb = nbformat.v4.new_notebook(cells=[
        nbformat.v4.new_markdown_cell("# Analysis"),
        nbformat.v4.new_code_cell("print(open('data.txt').read())"),
        nbformat.v4.new_code_cell("import time\nprint('sleeping', flush=True)\ntime.sleep(60)"),
        nbformat.v4.new_code_cell("import os, signal\nos.kill(os.getpid(), signal.SIGILL)"),
        nbformat.v4.new_code_cell(
            "from ipywidgets import interact, IntSlider\n"
            "@interact(n=IntSlider(3, 0, 10))\ndef square(n):\n    print(n * n)"),
        nbformat.v4.new_code_cell(CONTROLS),
        nbformat.v4.new_markdown_cell("![pixel](../images/pixel.png)"),
    ])
    nbformat.write(nb, root / "notebooks" / "analysis.ipynb")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", ".")
    git(root, "commit", "-qm", "first")
    return root


@pytest.fixture
def cluster(monkeypatch, tmp_path, repo):
    fake = FakeCluster()
    fake.repo_dir = tmp_path / "cache" / "demo" / "repo"
    monkeypatch.setattr(session_manager.SessionManager, "_api", lambda self: fake)
    yield fake
    for p in fake.processes:
        p.kill()


@pytest.fixture
def settings():
    return {}


@pytest.fixture
def catalog(monkeypatch, tmp_path, repo, cluster, settings):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({
        "cacheDir": str(tmp_path / "cache"),
        "namespace": "test",
        "notebooks": [{"name": "Demo", "repo": str(repo), "path": "notebooks"}],
        "sessionDefaults": {"clientIpHeader": "CF-Connecting-IP", **settings},
    }))
    monkeypatch.setenv("CONFIG_PATH", str(path))


@pytest.fixture
def kernels(cluster, monkeypatch):
    """Let session pods start: each is a Jupyter server on this computer."""
    cluster.jupyter_port = free_port()
    for module in (session_manager, kernel_proxy):
        monkeypatch.setattr(module, "JUPYTER_PORT", cluster.jupyter_port)


@pytest.fixture
def gallery(catalog):
    """Start the app; call it to get another visitor's browser."""
    with TestClient(main.app) as started:
        def visitor(ip="203.0.113.1"):
            browser = TestClient(main.app, headers={"CF-Connecting-IP": ip})
            browser.portal = started.portal  # share the running event loop
            return browser
        yield visitor


def digest(browser):
    return browser.get(f"/api/notebooks/{NOTEBOOK_ID}/ipynb").headers["X-Notebook-Digest"]


def start(browser, **overrides):
    return browser.post("/api/sessions", json={
        "notebook_id": NOTEBOOK_ID, "notebook_digest": digest(browser), **overrides})
