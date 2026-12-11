# AGENTS.md

Self-hosted Jupyter notebook gallery: FastAPI app with a custom browser-side renderer that launches per-session Kubernetes pods and proxies kernel WebSockets to them.

Project status, goals and the open to-do list live in [IDEA.md](IDEA.md). The IdeaBRD tracker app reads and writes that file, so keep its YAML frontmatter (`status`, `progress`) and the `## Todos` checkbox list format intact when you edit it, and tick or add to-dos there when your change completes or creates one.

## Stack

- Python 3.11, FastAPI + uvicorn, pydantic v2, `kubernetes` client, nbconvert/nbformat, GitPython (`requirements.txt`)
- Frontend: Jinja templates + vanilla JS (CodeMirror, marked.js) in `app/static/`, no build step
- Helm chart `notebook-gallery` with optional `buildkit-service` subchart (`chart/Chart.yaml`, enabled by `build.enabled`)
- Session images built from notebook repos via repo2docker (Dockerfile generation) + in-cluster BuildKit

## Layout

- `app/main.py` – FastAPI routes: gallery pages, `/api/notebooks*`, `/api/sessions*`, `/ws/kernel/{session_id}`
- `app/config.py` – pydantic `AppConfig`; loads catalog/settings from `CONFIG_PATH` (JSON or YAML)
- `app/session_manager.py` – creates/deletes session pods
- `app/kernel_proxy.py` – browser <-> in-pod Jupyter kernel WebSocket proxy
- `app/build_manager.py` – one K8s Job per unique `(repo, ref)`: git clone -> repo2docker dry-run -> buildctl push; results cached in a ConfigMap
- `app/notebook_fetcher.py` – clones repos into `cacheDir`, discovers `environment.yml` / `requirements.txt`
- `app/templates/`, `app/static/{css,js}/` – UI (`notebook.js`, `kernel.js`, `renderers.js`)
- `chart/` – Helm chart; `chart/values.yaml` is also the notebook catalog and the local-dev config
- `scripts/build_session_images.py` – standalone repo2docker build that writes `image:` back into `chart/values.yaml` (needs `ruamel.yaml`, `jupyter-repo2docker`, not in `requirements.txt`)

## Setup

```bash
pip install -r requirements.txt
```

Running anything that touches sessions/builds needs a reachable cluster: the app tries in-cluster config, then falls back to your local kubeconfig.

## Build

```bash
docker build -t notebook-web .   # python:3.11-slim, runs as uid 1000, listens on 8080
```

CI (`.github/workflows/build.yaml`): Buildx multi-arch (`linux/amd64,linux/arm64`) image to `ghcr.io/<owner>/notebook-web` on push to `main` and `v*` tags; PRs build without pushing.

## Test

No test suite in this repo. CI (`.github/workflows/validate.yaml`) runs only:

```bash
helm lint chart/ --strict
helm template notebook-gallery chart/ --namespace default --set image.tag=test > /dev/null
python -m py_compile app/config.py app/notebook_fetcher.py app/session_manager.py app/kernel_proxy.py app/main.py
CONFIG_PATH=chart/values.yaml python -c "from app.config import load_config; print('config OK')"
```

Run these before pushing. If you add a module under `app/`, consider adding it to the `py_compile` step.

## Run locally

```bash
uvicorn app.main:app --reload
```

With no file at `CONFIG_PATH` (default `/etc/notebook-gallery/config.json`), config falls back to `chart/values.yaml`. `TEMPLATE_OVERRIDE_DIR` points at a directory of Jinja overrides (set by the chart's init container in-cluster).

## Deploy

```bash
helm upgrade --install notebook-web ./chart \
  --namespace notebook-web --create-namespace -f chart/values.yaml
```

- On push to `main`, CI rewrites `image.tag` in `chart/values.yaml` to the 7-char SHA and commits it back as `github-actions[bot]` with `[skip ci]`. Pull before editing `chart/values.yaml` to avoid conflicts.
- Nothing in this repo shows an ArgoCD Application or which cluster consumes the chart.
- Session image pre-builds need `build.enabled: true`, `build.registry`, and `build.pushSecretName` (a K8s Secret in the release namespace; never commit its contents).

## Conventions

- All runtime settings are pydantic models in `app/config.py` mirroring `chart/values.yaml` keys (camelCase). Add a field in both places.
- Chart deploys with a non-root, drop-ALL security context; keep the container compatible (uid 1000, writable `/tmp/notebook-cache`).
- Single uvicorn worker (`--workers 1` in the Dockerfile); session state lives in-process.

## Gotchas

- The README describes session builds as Docker-in-Docker and lists a `build-sessions.yaml` workflow; the code actually uses repo2docker dry-run + the BuildKit subchart, and that workflow file does not exist in `.github/workflows/`.
- `chart/values.yaml` catalog entries are placeholders (`github.com/org/notebooks.git`).
- `chart/charts/buildkit-service-1.4.0.tgz` is a vendored subchart; update via `Chart.yaml` + `helm dependency update`, not by hand.
- Not yet implemented (see IDEA.md): auth, idle-session reaping, per-session quotas, tests.

## Other docs

- [README.md](README.md) – how it works, adding notebooks, environment detection
- [IDEA.md](IDEA.md) – status and to-dos
