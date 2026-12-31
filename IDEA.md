---
status: active
progress: 100
---

# Notebook Web

Showcase Jupyter notebooks that anyone can run from a web page, in the spirit of Project Pythia Cookbooks but with no Binder, JupyterLab or account. Visitors press Run and see live outputs; they can't edit the code.

Each visit gets its own locked-down Kubernetes pod, started from an image CI builds for the notebook's repo. Pods can reach the public internet but nothing in the cluster or at home.

## Todos

- [x] Initial notebook-gallery implementation (FastAPI app, gallery UI, session pods)
- [x] Custom browser-side notebook rendering (CodeMirror editors, marked.js, renderers.js)
- [x] WebSocket kernel proxy (browser to in-pod Jupyter kernel)
- [x] Auto-discover notebooks from directory paths in the catalog
- [x] Dependency support via requirements.txt and conda environment.yml
- [x] repo2docker pre-built session images built in-cluster on startup
- [x] Cache build results in a ConfigMap to skip unnecessary rebuilds
- [x] Auto-set new session images to public on push to ghcr.io
- [x] Pre-pull session images after build to warm the node cache
- [x] Persist notebook cache via PVC to survive pod restarts
- [x] Support fetching Jinja template overrides from URLs
- [x] Thumbnail preview images on notebook cards
- [x] Resume in-progress sessions across page reloads
- [x] Tie each session to the visitor who started it: /api/sessions lists every session ID, so anyone can join or delete another visitor's session
- [x] Add a NetworkPolicy for session pods: allow DNS and public internet only, and block the cluster, the home LAN and the Kubernetes API
- [x] Allow only the gallery to reach session pods on port 8888, because their Jupyter server runs with no token, password or XSRF check
- [x] Harden session pods: non-root, no privilege escalation, drop capabilities, seccomp RuntimeDefault, no service account token
- [x] Replace the always-on privileged BuildKit service with builds in CI or rootless BuildKit, and block session pods from reaching it on port 1234
- [x] Limit the gallery's Role to the one secret it needs: it can read every secret in the namespace, including the OpenBao token
- [x] Rate-limit session starts per visitor and lower maxSessions from 20 to suit the cluster
- [x] Pin jupyter/minimal-notebook and alpine/git to fixed versions instead of latest
- [x] Enforce per-session CPU/memory resource limits and quotas
- [x] Reap idle session pods automatically after a timeout
- [x] Add automated tests and expand CI validation beyond chart linting
- [x] Document configuration and deployment beyond the README quickstart
- [x] Let anyone run notebooks without an account, but never change the code: the server accepts only a cell number
- [x] Bring back the Run All, Interrupt and search controls, which vanished when the navbar became its own file
- [x] Fix notebooks failing to open when the math library was slow to download
- [x] Say so when a kernel crashes, instead of waiting forever
- [x] Support ipywidgets sliders, which the Unidata machine learning lesson needs
- [x] Check in CI that every published notebook runs without errors, so broken ones are never listed
- [x] Turn the public site back on: build the session images, make their package public, then enable it in argo-k8s-stuff
