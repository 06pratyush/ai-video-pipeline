"""Where the GPU work runs: this computer, or a ComfyUI you brought yourself.

AI Video Studio is a local tool and stays one. Remote is strictly opt-in and needs three
separate things to be true at once -- a config file that does not ship, ``enabled: true``
inside it, and an explicit written acknowledgement that prompts and images leave the
machine -- because "my pictures went to a server I did not choose" is not a bug anyone
should be able to hit by accident.

There is almost nothing to a remote backend: ``ComfyClient`` already takes a URL and a
``requests.Session``, and already uploads and downloads files over HTTP. So this module
exists for the *rules*, not the transport:

* ``check_remote_url`` accepts exactly two shapes. ``http://`` is allowed only to a
  loopback address -- which is what an SSH local forward looks like
  (``ssh -N -L 8188:127.0.0.1:8188 user@host``) and is the blessed path, because the
  traffic is encrypted by SSH, no token is ever written to disk, and the claim that this
  program only talks to 127.0.0.1 stays literally true. ``https://`` is allowed to any
  host, but only with a non-empty auth header, since an open ComfyUI on the internet is a
  remote code execution endpoint for whoever finds it. Plain ``http://`` to anything else
  is refused.
* A token read from this file never enters a :class:`RenderSpec`. It lives in a
  ``requests.Session`` built here and handed to the clients, so it cannot be logged by
  something that prints the spec.
* Asking for remote when remote is not configured raises. It never quietly runs locally:
  after someone has chosen and paid for a rented GPU, a silent ten-times slowdown is worse
  than an error message.

``app/config/remote.json`` (gitignored; see ``remote.example.json``)::

    {
      "enabled": true,
      "url": "http://127.0.0.1:8188",
      "label": "RTX 4090 over SSH",
      "i_understand_prompts_and_images_leave_this_computer": true
    }
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

from app.backend.pipeline.render_spec import BackendSpec

CONFIG_PATH = Path(__file__).resolve().parents[1].parent / "config" / "remote.json"

# Spelled out in full, and required to be exactly True. A config file that merely exists is
# not consent; this is the line someone has to type themselves.
ACK = "i_understand_prompts_and_images_leave_this_computer"

LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}

KINDS = ("local", "remote")


class BackendError(RuntimeError):
    """A compute backend was asked for and cannot be used. The message is for a human."""


def local() -> BackendSpec:
    """This computer, which is what everything uses unless told otherwise."""
    return BackendSpec()


# --------------------------------------------------------------------------- the rules


def check_remote_url(url: str) -> str:
    """Return the URL unchanged if it is an allowed shape, else raise :class:`ValueError`.

    Allowed: ``http://`` to a loopback host (an SSH forward), or ``https://`` anywhere.
    A path, query or fragment is refused -- ComfyUI's endpoints hang off the root, so
    anything else means the URL is pointing at something that is not a ComfyUI.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("remote url is empty")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"remote url must be http or https, not {parsed.scheme or '(none)'}")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("remote url must be a bare origin, with no path or query")
    if not parsed.hostname:
        raise ValueError("remote url has no host")
    if parsed.scheme == "http" and parsed.hostname not in LOOPBACK:
        raise ValueError(
            f"plain http is only allowed to a loopback address, not {parsed.hostname}. "
            f"Use an SSH local forward (ssh -N -L 8188:127.0.0.1:8188 user@host) and point "
            f"this at http://127.0.0.1:8188, or use https with an auth header.")
    return url.strip()


def _auth_header(config: Mapping) -> tuple[str, str] | None:
    raw = config.get("auth_header") or {}
    name, value = str(raw.get("name", "")).strip(), str(raw.get("value", "")).strip()
    return (name, value) if name and value else None


def _validate(config: Mapping) -> tuple[BackendSpec, tuple[str, str] | None]:
    """Turn a parsed config into a backend, or raise :class:`BackendError` saying why not."""
    if not isinstance(config, Mapping):
        raise BackendError("remote.json must contain a JSON object")
    if config.get("enabled") is not True:
        raise BackendError('remote.json does not set "enabled": true')
    if config.get(ACK) is not True:
        raise BackendError(f'remote.json does not set "{ACK}": true')
    try:
        url = check_remote_url(config.get("url", ""))
    except ValueError as e:
        raise BackendError(str(e)) from None
    header = _auth_header(config)
    if urlparse(url).scheme == "https" and header is None:
        raise BackendError("an https remote needs a non-empty auth_header {name, value}; "
                           "an unauthenticated ComfyUI is remote code execution for anyone "
                           "who finds it")
    label = str(config.get("label") or "").strip() or "Remote ComfyUI"
    return BackendSpec(kind="remote", comfyui_url=url, label=label), header


# --------------------------------------------------------------------------- reading it


def _read(path: Path | None = None) -> Mapping | None:
    path = Path(path) if path else CONFIG_PATH
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}      # present but unreadable: refused below, with a reason


def remote(path: Path | None = None) -> BackendSpec:
    """The configured remote backend, or raise :class:`BackendError` explaining the gap."""
    config = _read(path)
    if config is None:
        raise BackendError(f"no remote backend configured ({CONFIG_PATH} does not exist)")
    if not config:
        raise BackendError(f"{CONFIG_PATH} is not readable JSON")
    return _validate(config)[0]


def session_for(backend: BackendSpec, path: Path | None = None):
    """An HTTP session carrying the remote's auth header, or ``None`` for local.

    The header is read here and never stored on the spec, so printing or logging a
    RenderSpec cannot leak a token.
    """
    if backend.kind != "remote":
        return None
    config = _read(path)
    header = _auth_header(config) if config else None
    if header is None:
        return None
    import requests
    session = requests.Session()
    session.headers[header[0]] = header[1]
    return session


def resolve(requested: str | None, path: Path | None = None) -> BackendSpec:
    """The backend to use. ``"remote"`` raises rather than silently running locally."""
    kind = (requested or "local").strip().lower()
    if kind in ("", "local"):
        return local()
    if kind != "remote":
        raise BackendError(f"unknown compute backend {requested!r}; use one of {KINDS}")
    return remote(path)


def status(path: Path | None = None) -> dict:
    """What the UI needs to draw the choice, including *why* remote is unavailable."""
    try:
        spec = remote(path)
        remote_row = {"kind": "remote", "label": spec.label, "available": True,
                      "reason": None, "url": spec.comfyui_url}
    except BackendError as e:
        remote_row = {"kind": "remote", "label": "Remote ComfyUI", "available": False,
                      "reason": str(e), "url": None}
    here = local()
    return {
        "default": "local",
        "config_path": str(CONFIG_PATH),
        "backends": [
            {"kind": "local", "label": here.label, "available": True, "reason": None,
             "url": here.comfyui_url},
            remote_row,
        ],
    }


# --------------------------------------------------------------------------- preflight


def preflight(backend: BackendSpec, workflow_dir: Path | None = None,
              session=None) -> list[str]:
    """Problems that would otherwise surface deep inside a render. Empty list means ready.

    A rented GPU with no models on it, or without the custom nodes the workflows need, used
    to fail inside ``ComfyClient.wait`` with whatever ComfyUI happened to say. Asking
    ``/object_info`` once, before the first stage, turns that into a sentence.
    """
    from app.backend.pipeline.comfy_client import ComfyClient, WORKFLOW_DIR
    client = ComfyClient(backend.comfyui_url, session)
    if not client.is_up():
        return [f"{backend.label} is not answering at {backend.comfyui_url}"]
    try:
        info = client.object_info()
    except Exception as e:  # noqa: BLE001 - any transport fault is the same answer here
        return [f"{backend.label} did not return /object_info: {str(e)[:160]}"]
    problems = []
    for wf_file in sorted(Path(workflow_dir or WORKFLOW_DIR).glob("*.json")):
        try:
            wf = json.loads(wf_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        missing = ComfyClient.missing_classes(wf, info)
        if missing:
            problems.append(f"{backend.label} is missing node(s) for {wf_file.name}: "
                            + ", ".join(missing))
    return problems
