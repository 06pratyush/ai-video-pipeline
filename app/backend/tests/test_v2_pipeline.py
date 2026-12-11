"""v2 pipeline tests: workflow wiring, ComfyUI client behaviour, timeline maths, captions,
and the safety properties the v2 code relies on.

Runs without a GPU, ComfyUI or models: ComfyUI is replaced by a tiny fake HTTP server.

    venv311\\Scripts\\python.exe app\\backend\\tests\\test_v2_pipeline.py
    (or: python -m pytest app/backend/tests/test_v2_pipeline.py)
"""
import ast
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.backend.pipeline import story_edit as E  # noqa: E402
from app.backend.pipeline import comfy_client as C  # noqa: E402
from app.backend.pipeline import wan_client, image_client, smooth_client, music_client  # noqa: E402

WF = ROOT / "app" / "workflows"


# ----------------------------------------------------------------------------- workflows


def _links_resolve(wf: dict):
    for nid, node in wf.items():
        for name, val in node["inputs"].items():
            if isinstance(val, list) and len(val) == 2 and isinstance(val[0], str):
                assert val[0] in wf, f"{nid}.{name} links to missing node {val[0]}"


def test_every_workflow_is_valid_api_json_with_resolving_links():
    files = sorted(WF.glob("*.json"))
    assert len(files) >= 5, files
    for f in files:
        wf = json.loads(f.read_text(encoding="utf-8"))
        for nid, node in wf.items():
            assert "class_type" in node and "inputs" in node, f"{f.name}:{nid}"
        _links_resolve(wf)


def test_wan_t2v_and_i2v_build():
    tpl = C.load_workflow("wan22_ti2v_5b_gguf.json")
    wf = wan_client.build_workflow(tpl, "a boat", 481, 833, 121, 20, 7)
    assert wf["latent"]["inputs"]["width"] == 480 and wf["latent"]["inputs"]["height"] == 832
    assert "start_image" not in wf["latent"]["inputs"]
    neg = tpl["negative"]["inputs"]["text"]
    assert wf["negative"]["inputs"]["text"] == neg, "negative prompt must not be overwritten"
    wf2 = wan_client.build_workflow(tpl, "a boat", 480, 832, 121, 20, 7, start_image="aivs_x.png")
    assert wf2["latent"]["inputs"]["start_image"] == ["start", 0]
    assert wf2["start"]["class_type"] == "LoadImage"
    _links_resolve(wf2)
    assert "start" not in tpl, "template must not be mutated"


def test_frames_rule():
    for s in (0.1, 1, 2.5, 5, 5.04):
        n = wan_client.frames_for_seconds(s)
        assert (n - 1) % 4 == 0 and n >= 5
    assert wan_client.frames_for_seconds(5.0) == 121


def test_image_modes():
    tpl = C.load_workflow("flux_kontext_gguf.json")
    try:
        image_client.build_workflow(tpl, "kontext", "x", 768, 1344, 1)
        raise AssertionError("kontext without a reference must fail")
    except ValueError:
        pass
    wf = image_client.build_workflow(tpl, "kontext", "x", 770, 1350, 1, references="aivs_r.png")
    assert wf["ref"]["inputs"]["image"] == "aivs_r.png"
    # A bare path and a one-item sequence mean the same thing.
    assert image_client.build_workflow(tpl, "kontext", "x", 770, 1350, 1,
                                       references=["aivs_r.png"]) == wf
    try:
        image_client.build_workflow(tpl, "kontext", "x", 768, 1344, 1,
                                    references=["a.png", "b.png"])
        raise AssertionError("kontext accepted two references; it conditions on one image")
    except ValueError:
        pass
    assert wf["latent"]["inputs"]["width"] % 16 == 0 and wf["latent"]["inputs"]["height"] % 16 == 0
    w, h = image_client.keyframe_size(480, 832)
    assert w % 16 == 0 and h % 16 == 0 and abs(w / h - 480 / 832) < 0.03 and 0.8e6 < w * h < 1.2e6


def test_smooth_without_upscale_rewires():
    tpl = C.load_workflow("rife_upscale.json")
    wf = smooth_client.build_workflow(tpl, "clip.mp4", upscale=False)
    assert wf["video"]["inputs"]["images"] == ["rife", 0] and "upscale" not in wf
    _links_resolve(wf)
    wf = smooth_client.build_workflow(tpl, "clip.mp4", fps=48)
    assert wf["video"]["inputs"]["fps"] == 48.0 and wf["load"]["inputs"]["file"] == "clip.mp4"


def test_music_length_clamped():
    tpl = C.load_workflow("ace_step_music.json")
    assert music_client.build_workflow(tpl, "x", 1)["latent"]["inputs"]["seconds"] == 5.0
    assert music_client.build_workflow(tpl, "x", 10_000)["latent"]["inputs"]["seconds"] == 600.0
    assert music_client.build_workflow(tpl, "x", 79.3)["positive"]["inputs"]["lyrics"] == "[inst]"


def test_set_inputs_rejects_unknown_node():
    try:
        C.set_inputs({"a": {"inputs": {}}}, {"b": {"x": 1}})
        raise AssertionError("expected KeyError")
    except KeyError:
        pass


# ----------------------------------------------------------------------------- fake ComfyUI


class _Fake(BaseHTTPRequestHandler):
    mode = "ok"
    uploads: list = []

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        data = self.rfile.read(n)
        if self.path == "/prompt":
            if _Fake.mode == "reject":
                return self._json({"error": "node_errors: bad"}, 400)
            return self._json({"prompt_id": "p1"})
        if self.path == "/upload/image":
            _Fake.uploads.append(data)
            return self._json({"name": "stored.png", "subfolder": "", "type": "input"})
        return self._json({})

    def do_GET(self):
        if self.path.startswith("/history/"):
            if _Fake.mode == "error":
                return self._json({"p1": {"status": {"status_str": "error", "messages": [
                    ["execution_error", {"node_id": "sampler", "node_type": "KSampler",
                                         "exception_message": "CUDA out of memory"}]]}}})
            if _Fake.mode == "pending":
                return self._json({})
            return self._json({"p1": {"status": {"completed": True, "status_str": "success"},
                                      "outputs": {
                                          # LoadVideo lists its *input* first; it must be skipped.
                                          "load": {"images": [{"filename": "in.mp4", "subfolder": "",
                                                               "type": "input"}]},
                                          "save": {"images": [
                                          {"filename": "x.mp4", "subfolder": "aivs", "type": "output",
                                           "animated": [True]}]}}}})
        if self.path.startswith("/view"):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"VIDEO" if "filename=x.mp4" in self.path else b"WRONG FILE")
            return
        self._json({})


def _server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_client_finds_video_under_images_key_and_downloads():
    srv, url = _server()
    try:
        _Fake.mode = "ok"
        d = Path(tempfile.mkdtemp())
        out = C.ComfyClient(url).run({"a": {"class_type": "X", "inputs": {}}}, d / "o.mp4",
                                     C.VIDEO_EXT, timeout_s=10)
        assert out.read_bytes() == b"VIDEO" and not (d / "o.mp4.part").exists()
    finally:
        srv.shutdown()


def test_client_surfaces_comfy_errors_and_rejections_and_times_out():
    srv, url = _server()
    try:
        c = C.ComfyClient(url)
        _Fake.mode = "error"
        try:
            c.run({}, Path(tempfile.mkdtemp()) / "o.mp4", C.VIDEO_EXT, timeout_s=10)
            raise AssertionError("expected ComfyError")
        except C.ComfyError as e:
            assert "CUDA out of memory" in str(e) and "KSampler" in str(e)
        _Fake.mode = "reject"
        try:
            c.submit({})
            raise AssertionError("expected ComfyError")
        except C.ComfyError as e:
            assert "node_errors" in str(e)
        _Fake.mode = "pending"
        try:
            c.wait("p1", timeout_s=0.5, poll_s=0.1)
            raise AssertionError("expected TimeoutError")
        except TimeoutError:
            pass
    finally:
        srv.shutdown()


def test_upload_name_is_generated_not_taken_from_the_caller():
    srv, url = _server()
    try:
        d = Path(tempfile.mkdtemp())
        evil = d / "..%2f..%2fevil.png"
        evil.write_bytes(b"PNG")
        _Fake.uploads.clear()
        C.ComfyClient(url).upload(evil)
        body = _Fake.uploads[-1].decode("latin-1")
        assert 'filename="aivs_' in body and "evil" not in body and ".." not in body
    finally:
        srv.shutdown()


# ----------------------------------------------------------------------------- timeline


def test_timeline_adds_up_and_dissolves_land_on_line_starts():
    durs, pad, xf = [5.62, 4.47, 5.15], 0.35, 0.4
    slots = E.slots(durs, pad)
    assert slots[0] == (0.0, 5.97) and abs(slots[2][0] - (5.97 + 4.82)) < 1e-6
    segs = E.segment_lengths(durs, pad, xf)
    assert segs[-1] == round(durs[-1] + pad, 3) and segs[0] == round(durs[0] + pad + xf, 3)
    offsets = E.xfade_offsets(durs, pad)
    assert offsets == [s for s, _ in slots[1:]]
    # xfade output length = sum(segments) - n_dissolves * xfade = narration timeline length.
    assert abs((sum(segs) - xf * (len(durs) - 1)) - sum(d + pad for d in durs)) < 1e-6


def test_per_scene_transitions_cut_without_breaking_the_timeline():
    """A cut and a dissolve in one chain, and the film still ends where the voice does.

    xfade cannot take duration=0, so a cut is a concat instead. The two filters consume
    their inputs differently -- xfade eats the previous segment's tail, concat appends --
    which is exactly why a cut segment is not extended in the first place.
    """
    durs, pad, xf = [5.62, 4.47, 5.15], 0.35, 0.4
    xfades = [xf, 0.0]                      # scene 2 cuts into scene 3
    segs = E.segment_lengths(durs, pad, xfades)
    assert segs == [5.97 + xf, 4.82, 5.5], segs
    assert segs[1] == round(durs[1] + pad, 3), "a segment before a cut was given a tail"
    # One dissolve of xf is the only overlap, so the total is still the narration timeline.
    assert abs((sum(segs) - xf) - sum(d + pad for d in durs)) < 1e-6
    graph, label = E.xfade_graph(3, E.xfade_offsets(durs, pad), xfades)
    assert "xfade=transition=fade:duration=0.400" in graph
    assert "concat=n=2:v=1:a=0[vout]" in graph and label == "[vout]"
    # A scalar still means "dissolve everywhere", which every pre-v2.1 caller passes.
    assert "concat" not in E.xfade_graph(3, E.xfade_offsets(durs, pad), xf)[0]
    # And the wrong number of boundaries is refused rather than silently padded.
    try:
        E.xfade_graph(3, E.xfade_offsets(durs, pad), [xf])
    except ValueError:
        pass
    else:
        raise AssertionError("a short transition list was accepted")
    if not shutil.which("ffmpeg"):
        print("    (no ffmpeg on PATH; the mixed chain was not rendered)")
        return
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = str(Path(tmp) / "mixed.mp4")
        ins = []
        for length in segs:
            ins += ["-f", "lavfi", "-t", f"{length:.3f}",
                    "-i", f"testsrc2=s=160x288:r=24"]
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex", graph,
                            "-map", label, "-pix_fmt", "yuv420p", out],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "csv=p=0", out], capture_output=True, text=True)
        total = float(probe.stdout.strip())
        want = sum(d + pad for d in durs)
        assert abs(total - want) < 0.1, f"mixed chain ran {total:.3f}s, wanted {want:.3f}s"


def test_align_words_keeps_script_text_with_whisper_timing():
    heard = [{"word": "Long", "start": 0.1, "end": 0.4}, {"word": "ago,", "start": 0.45, "end": 0.8},
             {"word": "peeple", "start": 0.9, "end": 1.2}, {"word": "forgot", "start": 1.3, "end": 1.7}]
    out = E.align_words("Long ago, people forgot God.", heard, 10.0, 2.2)
    assert [w["word"] for w in out] == ["Long", "ago,", "people", "forgot", "God."]
    assert out[0]["start"] == 10.1 and out[3]["end"] == 11.7
    assert all(a["end"] <= b["start"] + 1e-6 for a, b in zip(out, out[1:]))
    assert 11.7 <= out[4]["start"] < out[4]["end"] <= 12.2 + 1e-6
    blind = E.align_words("one two three", [], 0.0, 3.0)
    assert blind[0]["start"] == 0.0 and abs(blind[-1]["end"] - 3.0) < 1e-6


def test_chunks_never_leave_a_lone_word_and_break_on_sentences():
    ws = [{"word": w, "start": i, "end": i + 1} for i, w in
          enumerate("The rain fell. For forty days and nights".split())]
    chunks = E.chunk_words(ws, 3)
    assert all(len(c) > 1 for c in chunks), [[w["word"] for w in c] for c in chunks]
    assert chunks[0][-1]["word"] == "fell."
    # "...the great door closed." -> "door" + "closed." must not leave "closed." alone.
    ws = [{"word": w, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, w in
          enumerate("and every creature went inside, and the great door closed.".split())]
    chunks = E.chunk_words(ws, 3)
    assert all(len(c) > 1 for c in chunks), [[w["word"] for w in c] for c in chunks]
    assert [w["word"] for c in chunks for w in c] == [w["word"] for w in ws]


def test_ass_escaping_makes_hostile_text_literal():
    s = E.ass_escape("a{\\pos(0,0)}b\\N c}")
    assert "{" not in s.replace("\\{", "") and "}" not in s.replace("\\}", "")
    ass = E.build_ass([[{"word": "{\\an8}x", "start": 0, "end": 1}, {"word": "y", "start": 1, "end": 2}]],
                      1080, 1920)
    assert "\\{\\\\AN8\\}X" in ass, ass.splitlines()[-1]


def test_filters_parse_in_ffmpeg():
    if not shutil.which("ffmpeg"):
        return
    vf = E.segment_filter(5.04, 6.37, 1080, 1920, 48)
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=480x832:r=24:d=1",
                        "-vf", vf, "-frames:v", "3", "-f", "null", "-"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    graph = E.mix_filter(3.0)
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=3",
                        "-f", "lavfi", "-i", "sine=f=440:d=5", "-filter_complex", graph,
                        "-map", "[aout]", "-f", "null", "-"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_prompts_without_llm():
    from app.backend.pipeline.gemma_client import GemmaClient, narration_prompts
    text = "One. Two is here! Three? Four. Five."
    p = narration_prompts(text, 2)
    assert len(p) == 2 and p[0].startswith("One. Two is here,") and p[1].startswith("Three? Four. Five,"), p
    assert len(narration_prompts("Only one sentence.", 3)) == 3
    # an unreachable Ollama must not stop a render: prompts come from the narration
    g = GemmaClient(model="none", ollama_url="http://127.0.0.1:9")
    assert g.generate_video_prompts(text, 5)[4].startswith("Five")


def test_mix_is_stereo():
    if not shutil.which("ffmpeg"):
        return
    graph = E.mix_filter(3.0)
    # mono voice + stereo music must come out stereo (amix follows its first input's layout)
    r = subprocess.run(["ffmpeg", "-hide_banner", "-f", "lavfi", "-i", "sine=f=220:d=3",
                        "-f", "lavfi", "-i", "sine=f=440:d=5", "-filter_complex", graph,
                        "-map", "[aout]", "-f", "null", "-"], capture_output=True, text=True)
    assert "stereo" in r.stderr.split("Output #0")[-1], r.stderr[-600:]


# ----------------------------------------------------------------------------- safety


def _py_files():
    for d in ("app/backend/pipeline", "app/backend/services", "scripts"):
        yield from (ROOT / d).glob("*.py")


def test_no_shell_true_anywhere_in_the_pipeline():
    for f in _py_files():
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                assert not (isinstance(node.value, ast.Constant) and node.value.value), f"shell=True in {f}"


def test_no_trust_remote_code_and_comfy_is_local_only():
    for f in _py_files():
        assert "trust_remote_code=True" not in f.read_text(encoding="utf-8"), f
    assert C.COMFYUI_URL.startswith("http://127.0.0.1")
    src = (ROOT / "app/backend/services/comfyui_manager.py").read_text(encoding="utf-8")
    assert '"--listen", "127.0.0.1"' in src


# ----------------------------------------------- opt-in remote compute (v2.1)
#
# This program talks to 127.0.0.1 and that is the promise. Remote rendering exists, and
# must stay something a person switches on deliberately, in writing, having said in the
# file itself that they understand their prompts and images leave the machine. These tests
# are about the *default*, which no later change may quietly move.


def test_remote_backend_is_off_unless_explicitly_configured():
    from app.backend.services import compute_backend as CB
    missing = Path(tempfile.mkdtemp()) / "remote.json"

    assert CB.local().kind == "local"
    assert CB.local().comfyui_url.startswith("http://127.0.0.1")
    assert CB.resolve(None, missing).kind == "local"
    assert CB.resolve("local", missing).kind == "local"
    for absent in (None, "local"):
        assert CB.resolve(absent, missing).comfyui_url == C.COMFYUI_URL

    # No file at all: remote is unavailable, and asking for it raises rather than
    # falling back to this machine.
    for bad, why in (
        (None, "no file"),
        ({}, "empty object"),
        ({"url": "https://gpu.example"}, "not enabled"),
        ({"enabled": True, "url": "https://gpu.example"}, "no acknowledgement"),
        ({"enabled": True, CB.ACK: True}, "no url"),
        ({"enabled": True, CB.ACK: True, "url": "http://gpu.example:8188"}, "plain http"),
        ({"enabled": True, CB.ACK: True, "url": "https://gpu.example"}, "https, no auth"),
        ({"enabled": True, CB.ACK: "yes", "url": "http://127.0.0.1:8188"}, "ack not True"),
    ):
        if bad is None:
            missing.unlink(missing_ok=True)
        else:
            missing.write_text(json.dumps(bad), encoding="utf-8")
        try:
            CB.remote(missing)
            raise AssertionError(f"remote accepted a config with {why}: {bad}")
        except CB.BackendError:
            pass
        try:
            CB.resolve("remote", missing)
            raise AssertionError(f"resolve('remote') fell through with {why}")
        except CB.BackendError:
            pass
        row = [b for b in CB.status(missing)["backends"] if b["kind"] == "remote"][0]
        assert row["available"] is False and row["reason"], why

    # The one shape that works: a loopback SSH forward, enabled, acknowledged.
    missing.write_text(json.dumps({
        "enabled": True, "url": "http://127.0.0.1:8188", "label": "4090 over SSH",
        CB.ACK: True}), encoding="utf-8")
    spec = CB.remote(missing)
    assert spec.kind == "remote" and spec.label == "4090 over SSH"
    assert CB.resolve("remote", missing) == spec
    # Still no token, so no session is built for it.
    assert CB.session_for(spec, missing) is None
    assert CB.session_for(CB.local(), missing) is None

    # https with an auth header is the other shape, and the token stays off the spec.
    missing.write_text(json.dumps({
        "enabled": True, "url": "https://gpu.example", CB.ACK: True,
        "auth_header": {"name": "Authorization", "value": "Bearer s3cret"}}),
        encoding="utf-8")
    spec = CB.remote(missing)
    assert spec.kind == "remote"
    assert "s3cret" not in repr(spec), "a token reached the RenderSpec's backend"
    session = CB.session_for(spec, missing)
    assert session is not None and session.headers["Authorization"] == "Bearer s3cret"


def test_remote_url_rules():
    from app.backend.services import compute_backend as CB
    for ok in ("http://127.0.0.1:8188", "http://localhost:8188", "https://gpu.example",
               "https://gpu.example:8443", "http://127.0.0.1:8188/"):
        assert CB.check_remote_url(ok) == ok.strip()
    for bad in ("", "   ", "ftp://host", "gpu.example:8188",
                "http://evil.example:8188", "http://10.0.0.5:8188",
                "http://gpu.example", "https://gpu.example/prompt",
                "https://gpu.example?x=1", "http://"):
        try:
            CB.check_remote_url(bad)
            raise AssertionError(f"check_remote_url accepted {bad!r}")
        except ValueError:
            pass
    # The refusal has to say what to do instead, since this is the error a user will hit.
    try:
        CB.check_remote_url("http://evil.example:8188")
    except ValueError as e:
        assert "ssh" in str(e).lower() and "https" in str(e).lower(), str(e)


def test_only_compute_backend_reads_the_remote_config():
    """One module may open remote.json, so the opt-in cannot leak into a default later.

    Naming the file in a docstring or a --help string is fine and useful; what must not
    spread is the *reading* of it. So any other module that mentions it has to reach it
    through compute_backend, and only compute_backend may build the path itself.
    """
    mentions = [f for f in _py_files() if "remote.json" in f.read_text(encoding="utf-8")]
    for f in mentions:
        if f.name == "compute_backend.py":
            continue
        src = f.read_text(encoding="utf-8")
        assert "compute_backend" in src, (
            f"{f.name} names remote.json without going through compute_backend")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            # Building the path itself is how a second reader would start.
            if isinstance(node, ast.Constant) and isinstance(node.value, str)                     and node.value.endswith("remote.json") and "/" not in node.value                     and chr(92) not in node.value:
                raise AssertionError(f"{f.name} builds its own path to remote.json")
    assert any(f.name == "compute_backend.py" for f in mentions), (
        "compute_backend stopped mentioning the file it exists to read")
    # And it is gitignored, so it can never arrive with a checkout.
    assert "app/config/remote.json" in (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert not (ROOT / "app" / "config" / "remote.json").exists(), (
        "a real remote.json is in the working tree; it must never be committed")
    # pipeline/ must not reach into services to find a backend behind the stages' back.
    for f in (ROOT / "app/backend/pipeline").glob("*.py"):
        src = f.read_text(encoding="utf-8")
        if "compute_backend" in src:
            assert f.name == "stages.py", f"{f.name} imports compute_backend"


def test_a_warning_reaches_the_app_without_clobbering_its_progress_bar():
    """The two ends of the warning channel agree on one string, and on what it is not.

    The queue emits a cast warning with the stage ``warning``; the store must route that
    into its own list and return, because ``progress`` holds only the latest message per
    project. Written there, a warning would blank the bar to 0% and leave it reading
    "warning" until the next real event -- during a keyframe render, a minute later.

    Both halves are pinned because the string is the whole contract. Rename it on either
    side and nothing fails: the daemon keeps logging, the app keeps rendering, and the
    warning silently stops arriving, which is the failure mode it exists to end.
    """
    queue = (ROOT / "app/backend/services/generation_queue.py").read_text(encoding="utf-8")
    assert '_emit(project_id, "warning"' in queue, (
        "the queue no longer emits warnings on the stage the app listens for")
    assert "warn=_warn" in queue, "Hooks.warn is not wired, so warnings fall back to stdout"

    store = (ROOT / "app/frontend/src/stores/queueStore.ts").read_text(encoding="utf-8")
    assert "msg.stage === 'warning'" in store, "the store no longer recognises a warning"
    assert "warnings: Record<string, string[]>" in store, "the warnings list is gone"
    # The invariant is an ordering, not a shape: the warning is recognised, and the
    # function leaves, before anything writes to `progress`.
    at_warning = store.index("msg.stage === 'warning'")
    at_progress = store.index("progress: { ...s.progress")
    assert at_warning < at_progress, (
        "the progress write comes first, so a warning reaches the bar before the branch "
        "that was meant to catch it")
    # A bare `return` on its own line, not any return: the branch also contains
    # `return had.includes(text)` inside a set() callback, and substring-matching
    # "return" passes on code with the guard deleted. Checked by deleting it.
    between = [ln.strip() for ln in store[at_warning:at_progress].splitlines()]
    assert "return" in between, (
        "no bare return between recognising a warning and writing to `progress`: the "
        "warning falls through and blanks the bar")

    # And a surface that sets no `warn` still sees warnings, rather than losing them.
    from app.backend.pipeline import stages as ST
    said = []
    assert ST.Hooks(log=said.append).warn is None
    ST.Hooks(log=said.append).warning("fell back")
    assert said == ["fell back"], said
    loud = []
    ST.Hooks(log=said.append, warn=loud.append).warning("own channel")
    assert loud == ["own channel"] and said == ["fell back"], (loud, said)


def test_render_opts_models_do_not_diverge():
    """/generation and /batch take the same options object, because they used not to."""
    from app.backend.routes import batch as B
    from app.backend.routes import generation as G
    assert B.RenderOpts is G.RenderOpts
    assert not hasattr(B, "BatchRenderOpts"), "the divergent batch model came back"
    defaults = G.RenderOpts().model_dump()
    assert defaults["compute"] == "local", "the default moved off this machine"
    assert defaults["interpolation"] is True and defaults["upscaling"] is False
    assert defaults["consistency"] is None
    for field in ("subtitles", "music", "interpolation", "upscaling", "consistency",
                  "compute"):
        assert field in defaults
    # The frontend's own copy of the type has to carry the same fields, or the UI can
    # silently stop sending one.
    ts = (ROOT / "app/frontend/src/api/backend.ts").read_text(encoding="utf-8")
    block = ts.split("export interface RenderOpts {", 1)[1].split("}", 1)[0]
    for field in defaults:
        assert field in block, f"RenderOpts in backend.ts is missing {field}"


def test_setup_models_refuses_foreign_hosts_and_escaping_paths():
    sys.path.insert(0, str(ROOT / "scripts"))
    import setup_models as S
    for bad in ("http://huggingface.co/x", "https://evil.example/x.gguf", "file:///etc/passwd"):
        try:
            S.check_url(bad)
            raise AssertionError(f"accepted {bad}")
        except ValueError:
            pass
    S.check_url("https://huggingface.co/city96/FLUX.1-schnell-gguf/resolve/main/x.gguf")
    try:
        S.safe_dest({"install_path": "../../outside", "file": "x.bin"})
        raise AssertionError("path escape accepted")
    except ValueError:
        pass
    catalog = json.loads((ROOT / "installer/catalog.json").read_text(encoding="utf-8"))
    for m in catalog["models"]:
        for f in m.get("files", []):
            S.check_url(S.file_url(f))
            S.safe_dest(f)


def test_setup_nodes_refuses_foreign_hosts_and_escaping_dirs():
    sys.path.insert(0, str(ROOT / "scripts"))
    import setup_nodes as N
    for bad in ("http://github.com/x/y", "https://evil.example/x/y", "git@github.com:x/y",
                "file:///etc/passwd", "https://github.com.evil.example/x/y"):
        try:
            N.check_url(bad)
            raise AssertionError(f"accepted {bad}")
        except ValueError:
            pass
    N.check_url("https://github.com/city96/ComfyUI-GGUF")
    for bad in ("", "main", "HEAD", "6ea2651", "--upload-pack=calc.exe",
                "6ea2651e7df66d7585f6ffee804b20e92fb38b8", "Z" * 40):
        try:
            N.check_commit(bad)
            raise AssertionError(f"accepted commit {bad!r}")
        except ValueError:
            pass
    N.check_commit("6ea2651e7df66d7585f6ffee804b20e92fb38b8a")
    for bad in ("../../outside", "..", "a/b", "", "/abs"):
        try:
            N.safe_dest({"dir": bad})
            raise AssertionError(f"dir escape accepted: {bad!r}")
        except ValueError:
            pass
    assert N.safe_dest({"dir": "ComfyUI-GGUF"}).parent == N.NODES_DIR.resolve()
    for n in N.catalog_nodes():
        N.check_url(n["repo"])
        N.check_commit(n["commit"])
        N.safe_dest(n)


def test_every_catalog_node_entry_has_a_pinned_commit():
    sys.path.insert(0, str(ROOT / "scripts"))
    import setup_nodes as N
    catalog = json.loads((ROOT / "installer/catalog.json").read_text(encoding="utf-8"))
    seen = {}
    for m in catalog["models"]:
        for n in m.get("requires_custom_nodes", []):
            assert isinstance(n, dict), f"{m['id']}: node entry is still a bare URL: {n!r}"
            keys = set(n)
            assert {"repo", "commit", "dir"} <= keys, f"{m['id']}: missing keys: {sorted(keys)}"
            assert keys <= {"repo", "commit", "dir", "requirements"}, f"{m['id']}: {sorted(keys)}"
            N.safe_requirements(n, N.safe_dest(n))
            N.check_commit(n["commit"])
            # the same node must be pinned to the same commit wherever it is named
            assert seen.setdefault(n["dir"], n) == n, f"{n['dir']} pinned twice differently"
    nodes = N.catalog_nodes(catalog)
    assert {n["dir"] for n in nodes} == set(seen)
    assert nodes, "the catalog declares no custom nodes"
    for n in nodes:
        assert n["models"], n["dir"]


def test_doctor_node_list_comes_from_the_catalog():
    src = (ROOT / "scripts/doctor.py").read_text(encoding="utf-8")
    assert "ComfyUI-GGUF" not in src, "doctor.py still hardcodes a node directory name"
    assert "ComfyUI-Frame-Interpolation" not in src
    assert "catalog_nodes" in src, "doctor.py does not read the catalog's nodes"
    tree = ast.parse(src)
    names = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "NODES"]
    assert not names, "doctor.py still has a NODES list"


def test_story_character_keys_cannot_become_paths():
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_story as R
    d = Path(tempfile.mkdtemp())
    p = d / "s.json"
    p.write_text(json.dumps({"style": "x", "scenes": [{"narration": "a", "prompt": "b"}],
                             "characters": {"../../x": {"description": "y"}}}))
    try:
        R.load_story(p)
        raise AssertionError("path-like character key accepted")
    except SystemExit:
        pass


def test_sample_story_loads():
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_story as R
    s = R.load_story(ROOT / "stories" / "noahs_ark.json")
    assert s["characters"] and len(s["scenes"]) >= 10
    for sc in s["scenes"]:
        assert "{" not in R.fill(sc["prompt"], s), sc["prompt"]


def test_dialogue_story_loads_with_two_voices_and_silent_beats():
    """A two-hander needs a voice per scene; a deadpan beat needs a slot with no words.

    Asserted through the spec rather than the raw story dict, because the spec is what
    both surfaces render from and where the validation lives.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_story as R
    from app.backend.pipeline import render_spec as RS
    story = R.load_story(ROOT / "stories" / "notes_of_panic.json")
    spec = RS.story_to_spec(story)

    speaking = [sc for sc in spec.scenes if sc.narration.strip()]
    silent = [sc for sc in spec.scenes if not sc.narration.strip()]
    assert len(({RS.scene_voice(sc, spec)[0] for sc in speaking})) >= 2
    assert silent, "the fixture is meant to carry deadpan beats"
    for sc in silent:
        assert RS.MIN_SILENCE_S <= sc.silence <= RS.MAX_SILENCE_S, sc.silence
    for sc in speaking:
        assert sc.silence == 0.0, f"scene {sc.index} both speaks and holds a silence"
    # Every placeholder resolves, and every named castmate exists.
    for sc in spec.scenes:
        assert "{" not in RS.fill(sc.motion, spec.characters), sc.motion
        for key in sc.cast:
            assert key in spec.characters, key


def test_story_scene_must_say_something_or_hold_a_silence():
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_story as R
    with tempfile.TemporaryDirectory() as d:
        bad = Path(d) / "bad.json"
        bad.write_text(json.dumps({"scenes": [{"prompt": "a shot"}]}))
        try:
            R.load_story(bad)
            raise AssertionError("a scene with neither narration nor silence was accepted")
        except SystemExit:
            pass
        bad.write_text(json.dumps({"scenes": [{"narration": "hello", "prompt": ""}]}))
        try:
            R.load_story(bad)
            raise AssertionError("a scene with no prompt was accepted")
        except SystemExit:
            pass


def test_captions_can_keep_sentence_case():
    words = [{"word": "Bright", "start": 0.0, "end": 0.4},
             {"word": "fruit.", "start": 0.4, "end": 0.9}]
    chunks = E.chunk_words(words, 3)
    assert "BRIGHT" in E.build_ass(chunks, 1080, 1920)
    sentence = E.build_ass(chunks, 1080, 1920, uppercase=False, margin_v=1360)
    # The highlight colour tag sits between the words, so check each word on its own.
    assert "Bright" in sentence and "fruit." in sentence
    assert "BRIGHT" not in sentence and "FRUIT" not in sentence
    assert ",60,60,1360,1" in sentence  # the style line carries the story's caption height


def test_a_silent_beat_contributes_no_caption_words():
    # The bug this pins: a silent scene carries no "narration" key at all, and the
    # edit stage used to index it directly and die after three hours of rendering.
    scenes = [{"narration": "Say no more."}, {"silence": 2.4, "prompt": "a bottle"},
              {"narration": "Notes of wet pavement."}]
    durs = [1.2, 2.4, 1.8]
    heard = [[{"word": "Say", "start": 0.0, "end": 0.4}], [],
             [{"word": "Notes", "start": 0.0, "end": 0.5}]]
    words = E.caption_words(scenes, durs, heard, 0.35)
    assert [w["word"] for w in words] == ["Say", "no", "more.", "Notes", "of", "wet", "pavement."]
    # The silent beat still owns its slot, so the next line starts after it.
    assert words[3]["start"] >= sum(durs[:2]) + 2 * 0.35
    # And a story that is nothing but silence yields no captions rather than crashing.
    assert E.caption_words([{"silence": 3.0}], [3.0], [[]], 0.35) == []


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as e:  # noqa: BLE001
            failed.append(name)
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - len(failed)} passed, {len(failed)} failed")
    raise SystemExit(1 if failed else 0)
