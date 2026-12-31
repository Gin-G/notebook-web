# AGENTS.md

Showcase of Jupyter notebooks that anyone can run, but not edit, from a web page. A FastAPI app renders them, starts a Kubernetes pod per visitor session, and runs published cells on request.

Project status, goals and the open to-do list live in [IDEA.md](IDEA.md). The IdeaBRD tracker app reads and writes that file, so keep its YAML frontmatter (`status`, `progress`) and the `## Todos` checkbox list format intact when you edit it, and tick or add to-dos there when your change completes or creates one.

## Stack

- Python 3.11, FastAPI + uvicorn, pydantic v2, `kubernetes` client, nbconvert/nbformat, GitPython (`requirements.txt`)
- Frontend: Jinja templates + vanilla JS (CodeMirror, marked.js) in `app/static/`, no build step
- Helm chart `notebook-gallery`
- Session images built by GitHub Actions with repo2docker; nothing is built in the cluster

## Layout

- `app/main.py` – FastAPI routes: gallery pages, `/api/notebooks*`, `/api/sessions*`, `/ws/kernel/{session_id}`
- `app/config.py` – pydantic `AppConfig`; loads catalog/settings from `CONFIG_PATH` (JSON or YAML)
- `app/session_manager.py` – session pods, ownership, limits, cleanup
- `app/kernel_proxy.py` – turns "run cell N" from the browser into a kernel request; streams results back
- `app/images.py` – session image names, shared by the app and the CI build script
- `app/notebook_fetcher.py` – clones repos into `cacheDir`, reads notebooks, renders previews
- `app/templates/`, `app/static/{css,js}/` – UI (`notebook.js`, `kernel.js`, `renderers.js`, `widgets.js`: ipywidgets controls)
- `chart/` – Helm chart; `chart/values.yaml` is also the notebook catalog and the local-dev config
- `scripts/build_session_images.py` – lists and builds session images, and checks that the listed notebooks run; run by `session-images.yaml`
- `tests/` – pytest suite; `test_kernel.py` uses a real Jupyter server; `test_page.py` also uses Chromium (`playwright install chromium`, or `BROWSER_CHANNEL=chrome` for the installed Chrome)

## Setup

```bash
pip install -r requirements.txt
```

Running anything that touches sessions needs a reachable cluster: the app tries in-cluster config, then falls back to your local kubeconfig.

## Build

```bash
docker build -t notebook-web .   # python:3.11-slim, runs as uid 1000, listens on 8080
```

CI (`.github/workflows/build.yaml`): Buildx multi-arch (`linux/amd64,linux/arm64`) image to `ghcr.io/<owner>/notebook-web` on push to `main` and `v*` tags; PRs build without pushing.

## Test

```bash
pip install -r requirements-dev.txt
python -m pytest
helm lint chart/ --strict
helm template notebook-gallery chart/ --set image.tag=test > /dev/null
```

`build.yaml` runs all of these (through `validate.yaml`) before building.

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
- Argo CD deploys it from `Gin-G/argo-k8s-stuff` (`personal/templates/notebook-web.yaml`, catalog in `values/notebook-web-values.yaml`).
- After changing the catalog, run the `Session images` workflow.

## Conventions

- All runtime settings are pydantic models in `app/config.py` mirroring `chart/values.yaml` keys (camelCase). Add a field in both places.
- Chart deploys with a non-root, drop-ALL security context; keep the container compatible (uid 1000, writable `/tmp/notebook-cache`).
- Single uvicorn worker (`--workers 1` in the Dockerfile) and one replica; session state lives in-process.
- Never let the browser choose what runs. Code, image, repo and paths come from the catalog and the gallery's own clone; `tests/test_kernel.py` guards this. Controls may send only the values listed in `WIDGETS` (`app/kernel_proxy.py`), and never text.
- Look sessions up through `get_session(id, owner)` only, so nobody can reach another visitor's.
- Session pods must keep the `notebook-gallery/role: session` label (the NetworkPolicy selects it) and meet the `restricted` Pod Security level.
- Versions are pinned in `requirements.txt` and for every image; never use `latest`.

## Gotchas

- `chart/values.yaml` catalog entries are placeholders (`github.com/org/notebooks.git`).
- Cell numbers count every cell, markdown included. The page sends the notebook digest it rendered; a mismatch returns 409 so numbers always refer to what the visitor sees.
- The NetworkPolicy does nothing unless the cluster's network plugin enforces it.
- Notebook and markdown HTML is not sanitized: catalog repos are trusted.
- If the tests die with `undefined symbol: XML_SetHashSalt16Bytes`, unset `LD_LIBRARY_PATH` (a conda libexpat is shadowing the system one).

## Other docs

- [README.md](README.md) – how it works, adding notebooks, environment detection
- [IDEA.md](IDEA.md) – status and to-dos
