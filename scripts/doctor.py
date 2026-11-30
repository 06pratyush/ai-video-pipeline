"""AI Video Studio v2 health check: is every stage ready, and will it run on the GPU?

    venv311\\Scripts\\python.exe scripts\\doctor.py

    venv311\\Scripts\\python.exe scripts\\doctor.py --remote

With ``--remote`` the workflow check runs against the ComfyUI named in
``app/config/remote.json`` instead of the local one, and the checks that are facts about
*this* machine -- the model files on this disk, this ComfyUI's venv and custom nodes, and
the LAN-binding probe -- drop to warnings, because on a remote render they are the remote
machine's business. Without it, nothing about this script's behaviour has changed.

Exit code 0 only when every required check passes. Checks:
  * backend venv: PyTorch sees CUDA (Kokoro), CTranslate2 sees CUDA (faster-whisper)
  * ComfyUI venv: PyTorch sees CUDA; the catalog's custom nodes present at their pinned commits
  * every model file in installer/catalog.json for the v2 stack, at its exact size
  * ComfyUI answers on 127.0.0.1 only, and knows every node the v2 workflows use
  * FFmpeg can encode with NVENC (GPU)
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
COMFY = ROOT / "app" / "runtime" / "comfyui"
V2_MODELS = ["wan2.2-ti2v-5b", "flux-schnell", "flux-kontext", "ace-step-3.5b", "rife-esrgan"]

# The custom nodes and the commits they are pinned at come from installer/catalog.json, the
# same source scripts/setup_nodes.py installs from -- a second list here would drift from it.
from setup_nodes import catalog_nodes, installed_commit  # noqa: E402

results: list[tuple[str, bool, str, bool]] = []


def check(name: str, ok: bool, detail: str = "", required: bool = True):
    results.append((name, ok, detail, required))


def comfy_python() -> Path:
    for p in (COMFY / "venv" / "Scripts" / "python.exe", COMFY / "venv" / "bin" / "python"):
        if p.exists():
            return p
    return Path(sys.executable)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remote", action="store_true",
                    help="check the ComfyUI in app/config/remote.json, not the local one")
    args = ap.parse_args(argv)
    # With --remote, anything that is a fact about this machine's own GPU stack is the
    # remote machine's problem instead, so it is reported but does not fail the run.
    here = not args.remote

    # Backend GPU.
    try:
        import torch
        check("backend torch CUDA (Kokoro)", torch.cuda.is_available(),
              f"torch {torch.__version__}" + (f", {torch.cuda.get_device_name(0)}"
                                              if torch.cuda.is_available() else ""))
    except ImportError:
        check("backend torch CUDA (Kokoro)", False, "torch not installed")
    try:
        from app.backend.pipeline import whisper_client
        whisper_client._add_cuda_dll_dirs()
        dev = whisper_client._device()
        check("faster-whisper on CUDA", dev[0] == "cuda", f"{dev[0]} / {dev[1]}")
    except Exception as e:  # noqa: BLE001
        check("faster-whisper on CUDA", False, str(e)[:120])

    # ComfyUI venv GPU.
    r = subprocess.run([str(comfy_python()), "-c",
                        "import torch;print(torch.__version__, torch.cuda.is_available())"],
                       capture_output=True, text=True)
    check("ComfyUI torch CUDA", r.returncode == 0 and r.stdout.strip().endswith("True"),
          r.stdout.strip() or r.stderr.strip()[-120:], required=here)
    for node in catalog_nodes():
        d = COMFY / "custom_nodes" / node["dir"]
        pinned = node["commit"]
        at = installed_commit(d) if d.is_dir() else ""
        if not d.is_dir():
            detail = "not installed (run scripts/setup_nodes.py)"
        elif at == pinned:
            detail = f"@ {pinned[:12]}"
        elif at:
            detail = f"@ {at[:12]}, pinned {pinned[:12]} (run scripts/setup_nodes.py)"
        else:
            detail = f"not a git checkout, cannot confirm {pinned[:12]}"
        check(f"custom node {node['dir']}", at == pinned, detail, required=here)

    # Models at exact size.
    catalog = json.loads((ROOT / "installer" / "catalog.json").read_text(encoding="utf-8"))
    for m in catalog["models"]:
        if m["id"] not in V2_MODELS:
            continue
        for f in m.get("files", []):
            p = ROOT / f["install_path"] / Path(f["file"]).name
            size = p.stat().st_size if p.exists() else 0
            ok = p.exists() and (not f.get("bytes") or size == f["bytes"])
            check(f"model {Path(f['file']).name}", ok,
                  f"{size / 1e9:.2f} GB" + ("" if ok else f" (want {f.get('bytes', 0) / 1e9:.2f} GB)"),
                  required=here and m["id"] != "flux-kontext")

    # ComfyUI running, and knowing every node our workflows use.
    from app.backend.pipeline.comfy_client import ComfyClient, WORKFLOW_DIR
    c, where = ComfyClient(), "127.0.0.1:8188"
    if args.remote:
        from app.backend.services import compute_backend
        try:
            backend = compute_backend.remote()
            check("remote backend configured", True,
                  f"{backend.label} at {backend.comfyui_url}")
            c = ComfyClient(backend.comfyui_url, compute_backend.session_for(backend))
            where = backend.comfyui_url
        except compute_backend.BackendError as e:
            check("remote backend configured", False, str(e)[:160])
            c = None
    up = c is not None and c.is_up()
    if c is not None:
        check(f"ComfyUI answering on {where}", up,
              "" if up else ("not answering" if args.remote
                             else "not running (starts on demand)"),
              required=args.remote)
    if up:
        try:
            info = c.object_info()
        except Exception as e:  # noqa: BLE001
            info = {}
            check("ComfyUI /object_info", False, str(e)[:120])
        for wf_file in sorted(WORKFLOW_DIR.glob("*.json")):
            wf = json.loads(wf_file.read_text(encoding="utf-8"))
            missing = ComfyClient.missing_classes(wf, info) if info else ["(no object_info)"]
            check(f"workflow {wf_file.name}", not missing,
                  "missing " + ", ".join(missing) if missing else "")
    # Only meaningful for the ComfyUI on this machine. A remote one is supposed to answer
    # over the network: that is the entire point of it.
    if here:
        try:
            import socket
            s = socket.create_connection((socket.gethostbyname(socket.gethostname()), 8188), timeout=2)
            s.close()
            check("ComfyUI not reachable from the network", False, "answers on the LAN address")
        except OSError:
            check("ComfyUI not reachable from the network", True, "bound to 127.0.0.1 only")

    # FFmpeg NVENC.
    t = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.1",
                        "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True)
    check("FFmpeg NVENC (GPU encode)", t.returncode == 0, "" if t.returncode == 0 else
          "falls back to libx264 (CPU)", required=False)

    if args.remote:
        print("  note  --remote: this machine's models, ComfyUI venv and custom nodes are")
        print("        reported above but do not fail the run; the remote host needs its own.")

    width = max(len(n) for n, *_ in results)
    failed = 0
    for name, ok, detail, required in results:
        mark = "PASS" if ok else ("FAIL" if required else "warn")
        failed += (not ok) and required
        print(f"  {mark}  {name.ljust(width)}  {detail}")
    print(f"\n{'all required checks passed' if not failed else f'{failed} required check(s) failed'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
