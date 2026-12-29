import json
import subprocess
import sys

from app.config import AppConfig, NotebookEntry
from app.images import session_image
from app.notebook_fetcher import discover_notebooks
from scripts.build_session_images import pin_python
from tests.conftest import start


def test_session_pods_are_locked_down(gallery, cluster):
    start(gallery())
    [pod] = cluster.created
    spec = pod.spec
    assert spec.automount_service_account_token is False
    assert spec.active_deadline_seconds
    assert spec.security_context.run_as_non_root and spec.security_context.run_as_user == 1000
    assert spec.security_context.seccomp_profile.type == "RuntimeDefault"
    for c in spec.init_containers + spec.containers:
        assert c.security_context.allow_privilege_escalation is False
        assert c.security_context.capabilities.drop == ["ALL"]
        assert c.resources.limits["memory"] and c.resources.limits["cpu"]
        assert ":" in c.image and not c.image.endswith(":latest")
    env = {e.name: e.value for e in spec.containers[0].env}
    assert len(env["JUPYTER_TOKEN"]) > 30
    # The label the chart's NetworkPolicy selects.
    assert pod.metadata.labels["notebook-gallery/role"] == "session"


def test_a_folder_passes_its_settings_to_its_notebooks(tmp_path):
    folder = NotebookEntry(name="F", repo="r", path="nbs", image="own:1", nodeSelector={"cpu": "new"})
    (tmp_path / folder.id / "repo" / "nbs").mkdir(parents=True)
    (tmp_path / folder.id / "repo" / "nbs" / "a.ipynb").write_text("{}")
    [child] = discover_notebooks(folder, str(tmp_path))
    assert (child.image, child.nodeSelector) == ("own:1", {"cpu": "new"})


def test_image_names():
    repository = "ghcr.io/o/session"
    expected = f"{repository}:projectpythia-cesm-lens-aws-cookbook-main"
    for repo in ("https://github.com/ProjectPythia/cesm-lens-aws-cookbook.git",
                 "https://github.com/ProjectPythia/cesm-lens-aws-cookbook/"):
        assert session_image(repository, repo, "main") == expected
    # Not "di", which stripping the letters of ".git" would give.
    assert session_image(repository, "https://github.com/o/digit.git", "a/b") == f"{repository}:o-digit-a-b"


def test_ci_lists_the_images_the_gallery_runs(tmp_path):
    catalog = tmp_path / "values.yaml"
    catalog.write_text(json.dumps({
        "sessionImages": {"repository": "ghcr.io/o/session"},
        "notebooks": [{"name": "A", "repo": "https://github.com/x/y.git", "path": "a.ipynb"},
                      {"name": "B", "repo": "https://github.com/x/y.git", "path": "b.ipynb"},
                      {"name": "C", "repo": "https://github.com/x/z", "path": "c.ipynb", "image": "own:1"}],
    }))
    out = subprocess.run([sys.executable, "scripts/build_session_images.py", "list", str(catalog)],
                         check=True, capture_output=True, text=True).stdout
    assert json.loads(out) == [
        {"image": "ghcr.io/o/session:x-y-main", "repo": "https://github.com/x/y.git", "ref": "main", "python": "",
         "paths": "a.ipynb b.ipynb"}]


def test_python_can_be_pinned():
    loose = "dependencies:\n  - python>=3.11\n  - python-dateutil\n  - ipython\n  - pip\n"
    assert pin_python(loose, "3.12") == loose.replace("python>=3.11", "python=3.12")
    assert pin_python("name: x\ndependencies:\n  - numpy\n", "3.12") == (
        "name: x\ndependencies:\n  - python=3.12\n  - numpy\n")


def test_chart_values_are_valid_settings():
    import yaml
    with open("chart/values.yaml") as f:
        values = yaml.safe_load(f)
    assert set(values["sessionDefaults"]) <= set(AppConfig().sessionDefaults.model_fields_set
                                                 | set(type(AppConfig().sessionDefaults).model_fields))
    AppConfig(**values)
