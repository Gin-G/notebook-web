# notebook-web

Showcase Jupyter notebooks that anyone can run from a web page. Visitors need nothing but a browser: no account, no JupyterLab, no Binder. They read the notebook, press Run, and the outputs come from a real Python kernel in your Kubernetes cluster.

Visitors can run the published cells but not change them.

## How it works

1. **Gallery**: the Helm values list the notebooks (repo, path, description, tags). The app clones each repo and re-syncs it hourly.
2. **Environment images**: a GitHub Actions workflow builds one image per notebook repo with [`repo2docker`](https://repo2docker.readthedocs.io/). The cluster never builds images.
3. **Sessions**: "Launch" starts a pod from that image with the notebook's repo checked out at the commit the gallery is showing.
4. **Kernel proxy**: the browser asks the app to run a cell by number. The app looks the code up in its own copy of the notebook, sends it to the pod's kernel, and streams the results back.

## What keeps it safe to leave open

| Risk | Guard |
|---|---|
| A visitor sends their own code | The WebSocket accepts only `{"run": <cell number>, "id": <uuid>}`. Anything else is ignored (`app/kernel_proxy.py`). |
| Someone joins or stops another visitor's session | A random HttpOnly cookie owns each session. To everyone else it doesn't exist. WebSockets from other sites are refused. |
| Notebook code reaches the cluster or home network | A NetworkPolicy allows session pods only DNS and the public internet. |
| Another pod connects to a session's Jupyter server | Only the gallery may connect, and each server has its own random token. |
| Notebook code escapes its container | Non-root, no capabilities, no privilege escalation, default seccomp, no service account token. |
| Someone uses up the cluster | Limits per visitor, per address, per hour and overall; idle and maximum lifetimes; CPU, memory and disk limits; a pod quota. |

The NetworkPolicy only works if the cluster's network plugin enforces it (Cilium and Calico do; plain Flannel doesn't).

You still decide what runs: code comes from the repos in your catalog, including whatever is pushed to the branch you list, and notebooks can put HTML and JavaScript on the page. List only repos you trust.

## Adding a notebook

1. Add it to the values file:

   ```yaml
   sessionImages:
     repository: ghcr.io/you/notebook-web/session

   notebooks:
     - name: "My Analysis"
       repo: "https://github.com/org/repo.git"
       ref: "main"                        # a branch
       path: "notebooks/analysis.ipynb"   # or a folder, for every notebook in it
       description: "What this notebook does"
       tags: ["python", "pandas"]
   ```

2. Run the **Session images** workflow (Actions tab). It also runs weekly to pick up environment changes. After building, it runs every listed notebook and fails if one has errors: take that notebook off the list. It reads the catalog at the URL in the `CATALOG_URL` repository variable, or the default in `session-images.yaml`.
3. The first time only: make the `session` package public in its GitHub package settings, so the cluster can pull it.

If a build fails because the repo's `environment.yml` leaves Python open (`python>=3.11`), add `python: "3.12"` to the notebook's entry.

If a notebook's libraries need a newer CPU than some of your nodes have (the kernel crashes on import), give its entry a `nodeSelector:`, which is added to `sessionDefaults.nodeSelector`.

### Controls

Sliders, number boxes, checkboxes, dropdowns, buttons and the other common `ipywidgets` controls work, `interact` included. Boxes for typing text are shown but switched off, because a notebook might run or look up whatever is typed. Libraries that bring their own controls, such as ipympl or ipyleaflet, aren't supported.

If later cells fail until a visitor has used a control, add `interactive: true` to the notebook's entry. The `Session images` check then only needs the cells up to the first control to work. "Run All" stops at the first error, so visitors see which step is waiting for them.

Images in the notebook's own repo, named by relative path, are shown too.

Until its image exists, launching the notebook shows an error. To use an image you built yourself, set `image:` on the notebook.

### Environment detection

repo2docker picks up dependencies automatically from standard files in the repo root or a `binder/` directory:

| File | Handled by |
|---|---|
| `environment.yml` | conda |
| `requirements.txt` | pip |
| `binder/environment.yml` | conda |
| `setup.py` / `pyproject.toml` | pip |

See the [repo2docker documentation](https://repo2docker.readthedocs.io/en/latest/usage/languages.html) for the full list.

## Deployment

```bash
helm upgrade --install notebook-web ./chart \
  --namespace notebook-web --create-namespace -f my-values.yaml
```

Pushing to `main` runs the tests, builds the app image, and updates `image.tag` in `chart/values.yaml`. Every setting is described in [chart/values.yaml](chart/values.yaml). The ones to look at before going public:

| Setting | Why |
|---|---|
| `ingress.*` | Host name and TLS. The proxy must pass WebSockets and keep the `Host` header. |
| `sessionDefaults.clientIpHeader` | Behind a proxy, name the header holding the visitor's address (Cloudflare: `CF-Connecting-IP`), or every visitor shares one per-address limit. |
| `sessionDefaults.maxSessions` | Multiply by the memory limit to see the most that sessions can use. |
| `sessionDefaults.nodeSelector` | Keep sessions on nodes with room for them and their images. |
| `sessionNetwork.blockedCidrs` | Private ranges are blocked already. Add any other network of yours. |

Label the namespace `pod-security.kubernetes.io/enforce: restricted` as a second barrier; everything in the chart meets it.

Run one replica. Sessions are held in memory, so restarting the app ends them.

## Local development

```bash
pip install -r requirements-dev.txt
python -m pytest
uvicorn app.main:app --reload
```

The app reads `chart/values.yaml` when run locally. Previews work without a cluster; launching needs one the app can reach, including its pod addresses.

## CI workflows

| Workflow | Trigger | What it does |
|---|---|---|
| `build.yaml` | push to `main`, pull requests | Runs `validate.yaml`, builds the app image; on `main`, pushes it and updates the chart |
| `validate.yaml` | called by `build.yaml` | Tests, chart lint and render |
| `session-images.yaml` | by hand, weekly | Builds each notebook repo's environment image |
