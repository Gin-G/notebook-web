---
status: active
progress: 70
---

# Notebook Web

A self-hosted Jupyter notebook gallery. Browse a catalog, preview rendered notebooks, and click Launch to run cells in the browser — no JupyterLab, no Binder. Each session spins up a Kubernetes pod from a repo2docker pre-built image, and a FastAPI app proxies kernel WebSocket traffic to a fully custom browser-side renderer.

Core gallery, session pods, the WS kernel proxy, custom rendering, and in-cluster image builds are working end to end. Remaining work is mostly hardening: auth, per-session resource limits, idle cleanup, and tests.

<!--
IdeaBRD parses this file. It is the source of truth for this idea's tile:
the app re-reads it on every open and commits its own edits back here, so
the shape below matters more than it looks. Anything the parser
(backend/app/ideafile.py) can't read is dropped silently.

  frontmatter  status: one of idea, active, paused, done. progress: 0-100.
               Any other key is ignored.
  # heading    The idea title (first H1).
  prose        Everything outside the Todos section becomes the tile's
               notes, shown on the board — so keep it short. Documentation
               written here is published, not filed away.
  ## Todos     That heading exactly (or "## To-Dos"); "## ToDo", "## TODO"
               and "## Tasks" do not match and the whole list is lost.
               Inside it, only "- [ ] open" / "- [x] done" lines survive:
               sub-headings and blank-line grouping are discarded, and a
               wrapped item is cut at the line break, so keep each to-do on
               one line. The next "## " heading ends the list.
  (#12)        A to-do ending in an issue reference is backed by that issue
               in this repo. The issue wins: its title becomes the to-do's
               text and its open/closed state the checkbox, both here and on
               the board. Ticking the box in the app closes the issue.

Working in this repo? This file is the to-do list — use it rather than
starting a parallel one. Tick items off as you finish them, add new ones as
you find them, and keep status/progress honest: a TODO.md, a plan in a chat
window or a checklist in a commit message is invisible to everyone reading
the board. For work worth assigning, discussing, or writing up at length,
open a real issue and append its "(#12)" to the line — the item is then
tracked by number instead of text, and the issue holds the detail this file
has no room for (prose here is published to the board, not filed away).

To-dos without an issue are matched to the board by exact text, so rewording
one replaces it rather than editing it in place — expect a checked item to
come back unchecked if you reword it. Issue-backed to-dos are matched by
number instead, so keep the "(#12)" and reword freely; drop the reference and
the item becomes an ordinary to-do again (the issue itself is left alone).

HTML comments are stripped on read, so this block never reaches the board.
-->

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
- [ ] Add authentication / access control in front of the gallery and sessions
- [ ] Keep the public site off until the security items here are done: today anyone can start a session and run code in the cluster
- [ ] Tie each session to the visitor who started it: /api/sessions lists every session ID, so anyone can join or delete another visitor's session
- [ ] Add a NetworkPolicy for session pods: allow DNS and public internet only, and block the cluster, the home LAN and the Kubernetes API
- [ ] Allow only the gallery to reach session pods on port 8888, because their Jupyter server runs with no token, password or XSRF check
- [ ] Harden session pods: non-root, no privilege escalation, drop capabilities, seccomp RuntimeDefault, no service account token
- [ ] Replace the always-on privileged BuildKit service with builds in CI or rootless BuildKit, and block session pods from reaching it on port 1234
- [ ] Limit the gallery's Role to the one secret it needs: it can read every secret in the namespace, including the OpenBao token
- [ ] Rate-limit session starts per visitor and lower maxSessions from 20 to suit the cluster
- [ ] Pin jupyter/minimal-notebook and alpine/git to fixed versions instead of latest
- [ ] Enforce per-session CPU/memory resource limits and quotas
- [ ] Reap idle session pods automatically after a timeout
- [ ] Add automated tests and expand CI validation beyond chart linting
- [ ] Document configuration and deployment beyond the README quickstart
