"""Lifecycle of the per-visitor pods that run notebooks.

A session only ever runs the cells of its own notebook: the code is read from
the gallery's copy of the repo when the session starts, and the browser can
only ask for a cell by number (see kernel_proxy.py).
"""
from __future__ import annotations

import asyncio
import logging
import posixpath
import secrets
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Deque, Dict, List, Optional

import aiohttp
from kubernetes import client as k8s, config as k8s_config

from .config import AppConfig, NotebookEntry
from .images import session_image
from .notebook_fetcher import get_notebook_json, notebook_commit, notebook_digest

log = logging.getLogger(__name__)

# The chart's NetworkPolicy selects session pods by this label.
SESSION_LABEL = "notebook-gallery/role"
SESSION_VALUE = "session"
JUPYTER_PORT = 8888
WORK_DIR = "/work"
REPO_DIR = f"{WORK_DIR}/repo"

# Clones one exact commit. Values arrive as environment variables, so nothing
# from the catalog is ever parsed by the shell.
FETCH_SCRIPT = """
set -e
git init -q "$DEST"
cd "$DEST"
git remote add origin "$REPO"
git fetch -q --depth=1 origin "$COMMIT"
git checkout -q FETCH_HEAD
"""


class SessionLimitError(RuntimeError):
    """The visitor or the gallery is at a limit; the message is shown to them."""


class NotebookUnavailable(RuntimeError):
    """The notebook hasn't been fetched yet."""


class NotebookChanged(RuntimeError):
    """The visitor's page shows an older version of the notebook."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Session:
    session_id: str
    notebook_id: str
    notebook_name: str
    pod_name: str
    owner: str = ""        # the visitor's cookie; never sent to anyone else
    client_ip: str = ""
    notebook_digest: str = ""
    working_dir: str = ""  # the notebook's folder within the repo
    # Code by cell number. The only code this session will ever run.
    code_cells: Dict[int, str] = field(default_factory=dict)
    # Controls the notebook has made: kind by comm id. The only ones that can be used.
    widgets: Dict[str, str] = field(default_factory=dict)
    jupyter_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    pod_ip: str = ""
    kernel_id: str = ""
    created_at: datetime = field(default_factory=_now)
    last_activity: datetime = field(default_factory=_now)
    status: str = "pending"  # pending | starting | running | error | terminating
    error: str = ""          # shown to the visitor

    @property
    def active(self) -> bool:
        return self.status in ("pending", "starting", "running")

    @property
    def auth_headers(self) -> Dict[str, str]:
        return {"Authorization": f"token {self.jupyter_token}"}


class SessionManager:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._sessions: Dict[str, Session] = {}
        self._lock = asyncio.Lock()
        self._starts: Dict[str, Deque[float]] = defaultdict(deque)
        self._k8s_api: Optional[k8s.CoreV1Api] = None

    # ── Kubernetes client ──────────────────────────────────────────────────

    def _api(self) -> k8s.CoreV1Api:
        if self._k8s_api is None:
            try:
                k8s_config.load_incluster_config()
            except k8s_config.ConfigException:
                k8s_config.load_kube_config()
            self._k8s_api = k8s.CoreV1Api()
        return self._k8s_api

    def _ns(self) -> str:
        return self.config.namespace

    # ── Pod spec ──────────────────────────────────────────────────────────

    def _image_for(self, notebook: NotebookEntry) -> str:
        if notebook.image:
            return notebook.image
        if self.config.sessionImages.repository:
            return session_image(self.config.sessionImages.repository, notebook.repo, notebook.ref)
        return self.config.sessionDefaults.image

    def _pod_spec(self, session: Session, notebook: NotebookEntry, commit: str) -> k8s.V1Pod:
        sd = self.config.sessionDefaults
        res = notebook.resources or sd.resources
        env = lambda **kv: [k8s.V1EnvVar(name=k, value=v) for k, v in kv.items()]
        work = k8s.V1VolumeMount(name="work", mount_path=WORK_DIR)
        locked_down = k8s.V1SecurityContext(
            allow_privilege_escalation=False,
            capabilities=k8s.V1Capabilities(drop=["ALL"]),
        )

        return k8s.V1Pod(
            metadata=k8s.V1ObjectMeta(
                name=session.pod_name,
                namespace=self._ns(),
                labels={SESSION_LABEL: SESSION_VALUE, "session-id": session.session_id},
                annotations={"notebook-gallery/notebook": notebook.id},
            ),
            spec=k8s.V1PodSpec(
                restart_policy="Never",
                # Kubernetes ends the pod even if the gallery has forgotten it.
                active_deadline_seconds=sd.maxLifetimeMinutes * 60 + sd.kernelStartupTimeoutSeconds,
                automount_service_account_token=False,
                enable_service_links=False,
                node_selector={**sd.nodeSelector, **notebook.nodeSelector} or None,
                security_context=k8s.V1PodSecurityContext(
                    run_as_non_root=True,
                    run_as_user=1000,
                    fs_group=1000,
                    seccomp_profile=k8s.V1SeccompProfile(type="RuntimeDefault"),
                ),
                init_containers=[
                    k8s.V1Container(
                        name="fetch-notebook",
                        image=sd.gitImage,
                        command=["sh", "-c", FETCH_SCRIPT],
                        env=env(HOME="/tmp", REPO=notebook.repo, COMMIT=commit, DEST=REPO_DIR),
                        security_context=locked_down,
                        resources=k8s.V1ResourceRequirements(
                            limits={"cpu": "1", "memory": "512Mi"},
                            requests={"cpu": "50m", "memory": "64Mi"},
                        ),
                        volume_mounts=[work],
                    )
                ],
                containers=[
                    k8s.V1Container(
                        name="jupyter",
                        image=self._image_for(notebook),
                        # Tags follow a branch, so check for a newer build.
                        image_pull_policy="Always",
                        command=[
                            "jupyter",
                            "server",
                            "--no-browser",
                            "--ip=0.0.0.0",
                            f"--port={JUPYTER_PORT}",
                            f"--ServerApp.root_dir={REPO_DIR}",
                            "--ServerApp.terminals_enabled=False",
                        ],
                        env=env(JUPYTER_TOKEN=session.jupyter_token),
                        ports=[k8s.V1ContainerPort(container_port=JUPYTER_PORT, name="http")],
                        security_context=locked_down,
                        resources=k8s.V1ResourceRequirements(
                            limits={
                                "cpu": res.limits.cpu,
                                "memory": res.limits.memory,
                                "ephemeral-storage": res.limits.ephemeralStorage,
                            },
                            requests={"cpu": res.requests.cpu, "memory": res.requests.memory},
                        ),
                        volume_mounts=[work],
                    )
                ],
                volumes=[
                    k8s.V1Volume(
                        name="work",
                        empty_dir=k8s.V1EmptyDirVolumeSource(size_limit=res.limits.ephemeralStorage),
                    )
                ],
            ),
        )

    # ── Limits ────────────────────────────────────────────────────────────

    def _to_replace(self, owner: str) -> List[Session]:
        """The visitor's oldest sessions that must end before they start another."""
        mine = sorted((s for s in self._sessions.values() if s.active and s.owner == owner),
                      key=lambda s: s.created_at)
        return mine[:max(0, len(mine) - self.config.sessionDefaults.maxSessionsPerVisitor + 1)]

    def _check_limits(self, owner: str, client_ip: str) -> None:
        sd = self.config.sessionDefaults
        # The visitor's own oldest session makes way, so it doesn't count.
        replaced = self._to_replace(owner)
        active = [s for s in self._sessions.values() if s.active and s not in replaced]
        if sum(s.client_ip == client_ip for s in active) >= sd.maxSessionsPerIp:
            raise SessionLimitError("Too many notebooks are running from your network. Try again soon.")
        if len(active) >= sd.maxSessions:
            raise SessionLimitError("Every notebook slot is in use right now. Try again in a few minutes.")

        now = time.monotonic()
        for ip in [ip for ip, seen in self._starts.items() if not seen or now - seen[-1] > 3600]:
            del self._starts[ip]
        recent = self._starts[client_ip]
        while recent and now - recent[0] > 3600:
            recent.popleft()
        if len(recent) >= sd.startsPerIpPerHour:
            raise SessionLimitError("Too many notebooks started from your network this hour. Try again later.")
        recent.append(now)

    # ── Public API ────────────────────────────────────────────────────────

    async def create_session(
        self, notebook: NotebookEntry, owner: str, client_ip: str, digest: str
    ) -> Session:
        nb = get_notebook_json(notebook, self.config.cacheDir)
        if nb is None:
            raise NotebookUnavailable("Notebook not yet synced — retry shortly")
        if notebook_digest(nb) != digest:
            raise NotebookChanged("This notebook was just updated. Reload the page to run it.")
        commit = notebook_commit(notebook, self.config.cacheDir)

        session_id = str(uuid.uuid4())
        session = Session(
            session_id=session_id,
            notebook_id=notebook.id,
            notebook_name=notebook.name,
            pod_name=f"nb-{session_id[:13]}",
            owner=owner,
            client_ip=client_ip,
            notebook_digest=digest,
            working_dir=posixpath.dirname(notebook.path),
            code_cells={
                i: cell["source"] for i, cell in enumerate(nb["cells"]) if cell["cell_type"] == "code"
            },
        )
        async with self._lock:
            self._check_limits(owner, client_ip)
            for old in self._to_replace(owner):
                await self.delete_session(old.session_id)
            self._sessions[session_id] = session

        try:
            await asyncio.to_thread(
                self._api().create_namespaced_pod, self._ns(), self._pod_spec(session, notebook, commit))
            log.info("Created pod %s for notebook %s", session.pod_name, notebook.id)
        except Exception:
            self._sessions.pop(session_id, None)
            raise

        asyncio.create_task(self._await_ready(session))
        return session

    async def delete_session(self, session_id: str) -> bool:
        session = self._sessions.get(session_id)
        if not session:
            return False
        session.status = "terminating"
        try:
            await self._delete_pod(session.pod_name)
        except Exception as e:
            # activeDeadlineSeconds still ends the pod if this never succeeds.
            log.warning("Error deleting pod %s: %s", session.pod_name, e)
        self._sessions.pop(session_id, None)
        return True

    async def _delete_pod(self, name: str) -> None:
        await asyncio.to_thread(
            self._api().delete_namespaced_pod, name, self._ns(),
            body=k8s.V1DeleteOptions(grace_period_seconds=5))
        log.info("Deleted pod %s", name)

    def get_session(self, session_id: str, owner: str) -> Optional[Session]:
        """The visitor's own session. Someone else's looks like it doesn't exist."""
        s = self._sessions.get(session_id)
        if s and owner and secrets.compare_digest(s.owner.encode(), owner.encode()):
            return s
        return None

    def list_sessions(self, owner: str) -> List[Session]:
        return [s for s in self._sessions.values() if self.get_session(s.session_id, owner)]

    async def interrupt_kernel(self, session: Session) -> bool:
        if session.status != "running":
            return False
        try:
            async with aiohttp.ClientSession(headers=session.auth_headers) as http:
                async with http.post(
                    f"http://{session.pod_ip}:{JUPYTER_PORT}/api/kernels/{session.kernel_id}/interrupt",
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    return resp.status == 204
        except Exception as e:
            log.warning("Interrupt failed for pod %s: %s", session.pod_name, e)
            return False

    # ── Cleanup ───────────────────────────────────────────────────────────

    async def delete_leftover_pods(self) -> None:
        """Sessions live in memory, so pods from a previous run have no owner."""
        try:
            pods = await asyncio.to_thread(
                self._api().list_namespaced_pod, self._ns(),
                label_selector=f"{SESSION_LABEL}={SESSION_VALUE}")
            known = {s.pod_name for s in self._sessions.values()}
            for pod in pods.items:
                if pod.metadata.name not in known:
                    await self._delete_pod(pod.metadata.name)
        except Exception as e:
            log.warning("Could not clean up leftover session pods: %s", e)

    async def delete_all(self) -> None:
        await asyncio.gather(*(self.delete_session(sid) for sid in list(self._sessions)))

    async def reap_sessions(self) -> int:
        sd = self.config.sessionDefaults
        now = _now()
        expired = []
        for sid, s in list(self._sessions.items()):
            idle = (now - s.last_activity).total_seconds()
            age = (now - s.created_at).total_seconds()
            if (
                (s.status == "running" and idle > sd.idleTimeoutMinutes * 60)
                or (s.status == "error" and age > 600)
                or age > sd.maxLifetimeMinutes * 60 + sd.kernelStartupTimeoutSeconds
            ):
                expired.append(sid)
        for sid in expired:
            await self.delete_session(sid)
        return len(expired)

    async def drop_lost_sessions(self) -> int:
        """End sessions whose pod is gone or finished, so they stop counting towards the limits."""
        running = [s for s in self._sessions.values() if s.status == "running"]
        if not running:
            return 0
        pods = await asyncio.to_thread(
            self._api().list_namespaced_pod, self._ns(),
            label_selector=f"{SESSION_LABEL}={SESSION_VALUE}")
        alive = {p.metadata.name for p in pods.items if p.status.phase not in ("Failed", "Succeeded")}
        lost = [s.session_id for s in running if s.pod_name not in alive]
        for sid in lost:
            await self.delete_session(sid)
        return len(lost)

    async def reaper_task(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                n = await self.reap_sessions() + await self.drop_lost_sessions()
                if n:
                    log.info("Ended %d idle, expired or lost session(s)", n)
            except Exception as e:
                log.error("Reaper error: %s", e)

    # ── Startup ───────────────────────────────────────────────────────────

    async def _await_ready(self, session: Session) -> None:
        session.status = "starting"
        try:
            await asyncio.wait_for(
                self._start_kernel(session), self.config.sessionDefaults.kernelStartupTimeoutSeconds)
        except Exception as e:
            log.error("Pod %s didn't start: %r", session.pod_name, e)
            if session.status == "terminating":
                return
            session.status = "error"
            session.error = "The notebook's environment couldn't start. Try again later."
            # Free the node right away; the session stays to report the error.
            try:
                await self._delete_pod(session.pod_name)
            except Exception as e:
                log.warning("Error deleting pod %s: %s", session.pod_name, e)
            return
        if session.status == "starting":
            session.status = "running"
            session.last_activity = _now()

    async def _start_kernel(self, session: Session) -> None:
        while not session.pod_ip:
            pod = await asyncio.to_thread(self._api().read_namespaced_pod, session.pod_name, self._ns())
            if pod.status.phase == "Running" and pod.status.pod_ip:
                session.pod_ip = pod.status.pod_ip
                break
            if pod.status.phase in ("Failed", "Succeeded"):
                raise RuntimeError(f"pod reached phase {pod.status.phase}")
            for c in (pod.status.init_container_statuses or []) + (pod.status.container_statuses or []):
                waiting = c.state and c.state.waiting
                if waiting and waiting.reason in ("ImagePullBackOff", "InvalidImageName"):
                    raise RuntimeError(f"cannot pull {c.image}: has CI built it, and is it public?")
            await asyncio.sleep(2)

        base = f"http://{session.pod_ip}:{JUPYTER_PORT}"
        async with aiohttp.ClientSession(headers=session.auth_headers) as http:
            while True:
                try:
                    async with http.get(f"{base}/api/status", timeout=aiohttp.ClientTimeout(total=3)) as resp:
                        if resp.status == 200:
                            break
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass
                await asyncio.sleep(1)

            # Start in the notebook's own folder so its relative paths work.
            async with http.post(
                f"{base}/api/kernels",
                json={"name": "python3", "path": session.working_dir},
                timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                resp.raise_for_status()
                session.kernel_id = (await resp.json())["id"]
        log.info("Kernel started on pod %s", session.pod_name)
