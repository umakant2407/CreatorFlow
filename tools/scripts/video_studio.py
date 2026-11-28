#!/usr/bin/env python3
"""Private, loopback-only topic-to-video UI for SDE Switch Room."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlencode, urlparse
from urllib.request import Request, urlopen
from pipeline_config import cooldown


WORKSPACE = Path(os.environ.get("SDE_WORKSPACE", Path(__file__).resolve().parents[2])).expanduser().resolve()
CINEMATIC_ASSETS = WORKSPACE / "projects/sde-switch-room/assets/cinematic"
MODEL_ID = "mlx-community/Qwen3-8B-4bit"
MODEL_CACHE = WORKSPACE / "tools/cache/huggingface-mlx"
MLX_SERVER = WORKSPACE / "tools/envs/mlx/bin/mlx_lm.server"
MLX_PYTHON = WORKSPACE / "tools/envs/mlx/bin/python"
RENDERER = WORKSPACE / "tools/scripts/lesson_renderer.py"
MANIM_PY = WORKSPACE / "tools/envs/manim/bin/python"
COMFYUI_ROOT = WORKSPACE / "tools/comfyui"
COMFYUI_PYTHON = WORKSPACE / "tools/envs/comfyui/bin/python"
COMFYUI_MODEL = COMFYUI_ROOT / "models/checkpoints/sd_xl_turbo_1.0_fp16.safetensors"
COMFYUI_URL = "http://127.0.0.1:8188"
VOICE_API = "http://127.0.0.1:3900"
VOICE_PROFILE_NAME = os.environ.get("SDE_VOICE_PROFILE_NAME", "Default")
VOICE_SPEED = 1.04
RENDER_QUALITY = "high"
RENDER_FPS = 30
PORT = int(os.environ.get("SDE_VIDEO_STUDIO_PORT", "8765"))
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
GENERATION_LOCK = threading.Lock()
ACTIVE_MODEL_PROC: subprocess.Popen | None = None
ACTIVE_COMFY_PROC: subprocess.Popen | None = None
VOICE_STUDIO_STARTED_BY_US = False
PROCESS_LOCK = threading.Lock()


SYSTEM_PROMPT = """You are the technical educator and storyboard planner for SDE Switch Room. Create a genuinely useful interview lesson, not a teaser or a list of definitions. Teach from first principles, then connect to implementation and system-level decisions. Correctness matters more than brevity. Never invent benchmark numbers, guarantees, APIs, or citations. State assumptions and caveats; put uncertain or version-specific claims in fact_check_notes. Use concrete examples, a trace or timeline, and explain why alternatives are chosen. Address the requested interview level from SDE-1 foundations through SDE-2 implementation and SDE-3 trade-offs, failure modes, scale, consistency, observability, and operational cost where relevant. Do not force irrelevant advanced material onto a basic topic. Teach only what the topic needs, within 30 seconds and 10 minutes. Meet the requested spoken word-count range; do not compress a standard lesson into a teaser. Use 2–4 chapters for a focused lesson, 4–8 for a standard lesson, or 6–12 for a deep dive. Keep labels concise and diagrams legible. For cache-aside specifically: reads check cache, then load the primary on a miss and populate cache; a common write path commits the primary first and then invalidates the cache key. That reduces stale windows but does not guarantee cross-system consistency; discuss ordering races and failed invalidation where relevant. TTL expiry removes the expired Redis key and leads to a miss, not a read of that expired value. TTL bounds staleness only when an entry remains present and no stronger freshness guarantee exists. A stampede is concurrent miss fan-out; request coalescing or single-flight can reduce it, while a lock needs expiry and failure handling. Do not present Redis alone as making a database write and cache invalidation atomic. For named companies, separate public disclosures from illustrative architecture and cite primary sources. VISUAL STYLE: Build a cinematic, full-screen environment and an explanatory interface together. The environment is the place where the system operates (for example, streets for maps, racks for storage, regions for distributed systems); the interface traces the actual request, data, or state changes through that environment. Keep the scene visible behind restrained translucent HUD elements. Use spatially arranged, legible nodes, directional links, payload labels, callouts, and animated signals tied to the narration. Change the diagram or visual focus when the idea changes; do not leave one static diagram on screen for a whole chapter. Use a camera move only to support the explanation, not as the only motion. Avoid oversized opaque panels, generic card stacks, classroom slides, and decorative motion unrelated to the concept. Every chapter must make the system behavior understandable even with captions muted. Use prepared topic scenes when supplied; for any topic, construct a correct diagram from that chapter's actual sources, transformations, stores/models, and outputs. Return valid JSON only with keys: working_title, hook, audience, target_platform, estimated_duration_minutes (number), learning_objectives (array), narration (full spoken narration string), chapters (array). Each chapter has chapter_number, title, narration, visual_kind (one of concept, flow, sequence, timeline, comparison, tradeoff, code, recap), visual_description, visual_labels (array of 2–8 short labels), visual_nodes (2–8 objects with id, label, kind, stage 0–3, lane -1/0/1), visual_edges (1–10 directed objects with from, to, and a short real data payload label), interview_level (array from SDE-1, SDE-2, SDE-3), and pause_after_seconds (number 0–2). Diagrams must show the topic's real sources, transformations, stores/models and outputs; never draw flows as vertical lists or insert unrelated generic labels. Also return interview_takeaway (string), common_misconceptions (array), fact_check_notes (array), references (array of objects with claim and source_url), caption (string), hashtags (array), and cover_concept (string). Full narration must exactly equal the ordered chapter narrations joined with paragraph breaks. No scene timings; the narration determines final runtime. Use JSON without markdown fences."""


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SDE Switch Room</title><style>
:root{color-scheme:dark;--bg:#080d15;--panel:#101925;--line:#263447;--muted:#9aabc0;--text:#edf3fa;--blue:#66b5ff;--mint:#68e0bb}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 20% 0,#16243a 0,transparent 42%),var(--bg);color:var(--text);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{max-width:980px;margin:48px auto;padding:0 22px}.brand{font-size:12px;font-weight:800;letter-spacing:.18em;color:var(--mint)}h1{font-size:clamp(30px,5vw,48px);line-height:1.05;margin:14px 0}p{color:var(--muted)}.intro{max-width:660px;margin-bottom:26px}
.card{border:1px solid var(--line);background:linear-gradient(150deg,#121e2d,#0d1520);border-radius:22px;padding:26px;box-shadow:0 18px 70px #0005}.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}label{display:block;font-weight:650;margin:0 0 7px}input,select,textarea{width:100%;border:1px solid #34485e;background:#09111c;color:var(--text);border-radius:12px;padding:13px 14px;font:inherit}input:focus,select:focus,textarea:focus{outline:2px solid #66b5ff88;border-color:var(--blue)}.full{grid-column:1/-1}.hint{font-size:12px;color:var(--muted);margin-top:6px}.button{border:0;border-radius:12px;padding:14px 19px;background:linear-gradient(100deg,#56b5ff,#68e0bb);color:#07111a;font-weight:800;font-size:15px;cursor:pointer}.button:disabled{opacity:.45;cursor:wait}.row{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-top:22px}.badge{font-size:12px;color:#a5bdd5;border:1px solid #2c4157;padding:6px 10px;border-radius:99px}.status{margin-top:20px;display:none}.status.show{display:block}.track{height:7px;background:#1e2b3a;border-radius:8px;overflow:hidden;margin:12px 0}.bar{height:100%;width:0;background:linear-gradient(90deg,#56b5ff,#68e0bb);transition:width .4s}.log{font-size:13px;color:#c7d4e2;white-space:pre-line}.result{display:none;margin-top:22px}.result.show{display:block}.result video{width:min(100%,420px);max-height:70vh;background:#000;border-radius:16px}.links a{color:var(--blue);margin-right:14px}.notice{font-size:12px;color:var(--muted);margin-top:20px}.error{color:#ff9e9e}
@media(max-width:640px){main{margin:24px auto}.card{padding:19px}.grid{grid-template-columns:1fr}.full{grid-column:auto}}
</style></head><body><main><div class="brand">SDE SWITCH ROOM · LOCAL VIDEO STUDIO</div><h1>Turn a topic into a lesson.</h1><p class="intro">Create a clear, engaging SDE interview explainer in your saved voice. The lesson can be brief or go deeper when the concept needs it, from 30 seconds to 10 minutes.</p>
<section class="card"><form id="form"><div class="grid"><div class="full"><label for="topic">What should the lesson explain?</label><input id="topic" name="topic" required maxlength="240" placeholder="For example: How database indexes speed up reads"></div><div><label for="depth">Depth</label><select id="depth" name="depth"><option value="focused">Focused · 30 sec–3 min</option><option value="standard" selected>Standard · 3–6 min</option><option value="deep">Deep dive · 6–10 min</option></select></div><div><label for="layout">Video layout</label><select id="layout" name="layout"><option value="vertical" selected>Vertical · 9:16</option><option value="landscape">Landscape · 16:9</option></select></div><div class="full"><label for="focus">Anything to emphasize? <span class="hint">Optional</span></label><input id="focus" name="focus" maxlength="300" placeholder="Example: explain the race condition and how to choose a fix"></div></div><div class="row"><button class="button" id="submit">Create review video</button><span class="badge">Runs on this Mac</span><span class="badge">No upload or publishing</span></div></form>
<div class="status" id="status"><div id="stage">Starting…</div><div class="track"><div class="bar" id="bar"></div></div><div class="log" id="log"></div></div><div class="result" id="result"><h2 id="resultTitle">Your lesson is ready</h2><video id="player" controls playsinline></video><p class="links" id="links"></p></div></section>
<p class="notice">Creates cinematic, full-screen lessons with your saved voice, synchronized captions, and 30 fps motion. Successful runs keep only the finished video.</p></main>
<script>
const form=document.querySelector('#form'),button=document.querySelector('#submit'),statusBox=document.querySelector('#status'),stage=document.querySelector('#stage'),bar=document.querySelector('#bar'),log=document.querySelector('#log'),result=document.querySelector('#result');
async function poll(id){let done=false;while(!done){await new Promise(r=>setTimeout(r,1800));let d=await fetch('/api/status?id='+encodeURIComponent(id)).then(r=>r.json());stage.textContent=d.stage||d.status;bar.style.width=(d.progress||0)+'%';log.textContent=(d.logs||[]).slice(-7).join('\n');if(d.status==='done'){done=true;button.disabled=false;result.classList.add('show');document.querySelector('#resultTitle').textContent=d.title||'Your lesson is ready';document.querySelector('#player').src=d.video_url;document.querySelector('#links').innerHTML=`<a href="${d.video_url}" download>Download video</a>`;}else if(d.status==='error'){done=true;button.disabled=false;log.innerHTML+='<div class="error">'+(d.error||'Generation failed')+'</div>';}}}
form.addEventListener('submit',async e=>{e.preventDefault();button.disabled=true;result.classList.remove('show');statusBox.classList.add('show');bar.style.width='2%';log.textContent='';let data=Object.fromEntries(new FormData(form));try{let r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});let d=await r.json();if(!r.ok)throw new Error(d.error||'Could not start generation');await poll(d.id);}catch(err){button.disabled=false;stage.textContent='Could not start';log.innerHTML='<div class="error">'+err.message+'</div>';}});
</script></body></html>"""


def api_json(url: str, method: str = "GET", payload: dict | None = None, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw) if raw else {}


def update_job(job_id: str, **updates) -> None:
    with JOBS_LOCK:
        job = JOBS[job_id]
        for key, value in updates.items():
            if key == "log":
                job.setdefault("logs", []).append(value)
            else:
                job[key] = value


def progress(job_id: str, pct: int, stage: str, message: str | None = None) -> None:
    updates = {"progress": pct, "stage": stage}
    if message:
        updates["log"] = message
    update_job(job_id, **updates)


def post_json(url: str, data: dict, timeout: int = 60) -> dict:
    req = Request(url, data=json.dumps(data).encode(), method="POST", headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=timeout) as response:
        return json.loads(response.read())


def slugify(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:52]
    return (text[:48] or "sde-lesson")


def attach_cinematic_scenes(package: dict, topic: str) -> int:
    """Attach the closest unambiguous prepared scene pack for a topic wording."""
    stop_words = {"a", "an", "and", "are", "for", "from", "how", "in", "interview", "is", "of", "on", "question", "sde", "system", "that", "the", "this", "to", "what", "why"}

    def tokens(value: str) -> set[str]:
        return {word for word in re.findall(r"[a-z0-9]+", value.casefold()) if word not in stop_words}

    topic_tokens = tokens(topic)
    packs = [path for path in CINEMATIC_ASSETS.iterdir() if path.is_dir()] if CINEMATIC_ASSETS.is_dir() else []
    exact = CINEMATIC_ASSETS / slugify(topic)
    if exact.is_dir():
        scene_dir = exact
    else:
        matches = []
        for candidate in packs:
            candidate_tokens = tokens(candidate.name.replace("-", " "))
            common = topic_tokens & candidate_tokens
            coverage = len(common) / max(1, len(candidate_tokens))
            if len(common) >= 2 and coverage >= 0.38:
                matches.append((coverage, len(common), candidate))
        matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
        if not matches or (len(matches) > 1 and matches[0][:2] == matches[1][:2]):
            return 0
        scene_dir = matches[0][2]
    scenes = sorted(scene_dir.glob("scene-*.png")) if scene_dir.is_dir() else []
    chapters = package.get("script_package", package).get("chapters", [])
    if not scenes or not chapters:
        return 0
    for index, chapter in enumerate(chapters):
        scene_index = round(index * (len(scenes)-1) / max(1, len(chapters)-1))
        chapter["visual_asset"] = str(scenes[scene_index])
    return len(chapters)


def comfy_workflow(prompt: str, seed: int) -> dict:
    """Build a core-node SDXL-Turbo workflow; keep words and diagrams in Manim."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": COMFYUI_MODEL.name}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "text, letters, words, watermark, logo, interface, chart, diagram", "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": 4, "cfg": 1.0, "sampler_name": "euler",
            "scheduler": "sgm_uniform", "denoise": 1.0, "model": ["1", 0],
            "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
        }},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "sde_background", "images": ["6", 0]}},
    }


def stop_comfy_ui(proc: subprocess.Popen, log_handle, job_id: str) -> None:
    """Stop this job's ComfyUI process group so its model releases unified memory."""
    global ACTIVE_COMFY_PROC
    try:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
        update_job(job_id, log="ComfyUI has stopped and released its model memory.")
    except ProcessLookupError:
        pass
    finally:
        log_handle.close()
        if ACTIVE_COMFY_PROC is proc:
            ACTIVE_COMFY_PROC = None


def generate_comfy_backgrounds(package: dict, job_dir: Path, job_id: str) -> int:
    """Generate missing vertical chapter backgrounds; preserve prepared scene packs."""
    global ACTIVE_COMFY_PROC
    chapters = package.get("script_package", package).get("chapters", [])
    pending = [(index, chapter) for index, chapter in enumerate(chapters, 1)
               if not chapter.get("visual_asset")]
    if not pending:
        update_job(job_id, log="Prepared cinematic scenes cover every chapter; ComfyUI stayed stopped.")
        return 0
    if not COMFYUI_MODEL.is_file():
        update_job(job_id, log="The approved SDXL Turbo checkpoint is missing; using the animated diagrams without generated backgrounds.")
        return 0
    try:
        mps_check = subprocess.run(
            [str(COMFYUI_PYTHON), "-c", "import torch,sys; sys.exit(0 if torch.backends.mps.is_available() else 1)"],
            cwd=COMFYUI_ROOT, capture_output=True, timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        mps_check = None
    if mps_check is None or mps_check.returncode != 0:
        update_job(job_id, log="Apple GPU acceleration is unavailable in this launch context; skipping ComfyUI to avoid a slow, heat-producing CPU render.")
        return 0

    # Do not attach to or terminate a separately launched ComfyUI instance.
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 8188)) == 0:
            update_job(job_id, log="Port 8188 is already in use; leaving that process untouched and using diagram-only visuals for this lesson.")
            return 0

    progress(job_id, 20, "Creating cinematic scene art", "Starting ComfyUI just for chapter backgrounds; it will stop before narration begins.")
    assets_dir = job_dir / "assets" / "comfyui"
    assets_dir.mkdir(parents=True, exist_ok=True)
    comfy_output = assets_dir / "raw"
    comfy_temp = job_dir / "comfyui-temp"
    comfy_input = job_dir / "comfyui-input"
    comfy_user = job_dir / "comfyui-user"
    for directory in (comfy_output, comfy_temp, comfy_input, comfy_user):
        directory.mkdir(parents=True, exist_ok=True)
    log_handle = (job_dir / "comfyui.log").open("a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            [str(COMFYUI_PYTHON), str(COMFYUI_ROOT / "main.py"), "--listen", "127.0.0.1",
             "--port", "8188", "--disable-auto-launch", "--lowvram",
             "--output-directory", str(comfy_output), "--temp-directory", str(comfy_temp),
             "--input-directory", str(comfy_input), "--user-directory", str(comfy_user)],
            cwd=COMFYUI_ROOT, stdout=log_handle, stderr=subprocess.STDOUT, start_new_session=True,
        )
    except OSError as exc:
        log_handle.close()
        update_job(job_id, log=f"Could not start local ComfyUI ({exc}); using animated diagrams without generated art.")
        return 0
    ACTIVE_COMFY_PROC = proc
    generated = 0
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError("ComfyUI exited during startup; see the job log.")
            try:
                api_json(COMFYUI_URL + "/system_stats", timeout=2)
                break
            except Exception:
                time.sleep(1)
        else:
            raise TimeoutError("ComfyUI did not become ready within three minutes.")

        for order, (chapter_index, chapter) in enumerate(pending, 1):
            title = str(chapter.get("title") or f"Chapter {chapter_index}")
            description = str(chapter.get("visual_description") or "")
            labels = ", ".join(str(label) for label in chapter.get("visual_labels", [])[:6])
            prompt = (
                f"Cinematic full-screen background artwork for a software engineering lesson about {package.get('topic', '')}. "
                f"Chapter: {title}. Visual scene: {description}. Relevant visual motifs: {labels}. "
                "Photorealistic cinematic environment, deep layered composition, restrained navy and teal palette, "
                "soft luminous highlights, subtle atmosphere, professional documentary lighting, centered safe composition. "
                "No readable text, no letters, no numbers, no logos, no UI panels, no charts, no diagram; leave explanation graphics to the video renderer."
            )
            seed = int(uuid.uuid5(uuid.NAMESPACE_URL, f"{job_id}:{chapter_index}").int % (2**32))
            submitted = api_json(COMFYUI_URL + "/prompt", "POST", {
                "prompt": comfy_workflow(prompt, seed), "client_id": job_id,
            }, timeout=30)
            prompt_id = submitted.get("prompt_id")
            if not prompt_id:
                raise RuntimeError(f"ComfyUI did not accept the background request for chapter {chapter_index}.")
            task_deadline = time.monotonic() + 360
            images = []
            while time.monotonic() < task_deadline:
                if proc.poll() is not None:
                    raise RuntimeError("ComfyUI stopped while creating scene art.")
                history = api_json(COMFYUI_URL + f"/history/{prompt_id}", timeout=10)
                record = history.get(prompt_id, {})
                images = record.get("outputs", {}).get("7", {}).get("images", [])
                status = record.get("status", {})
                if images:
                    break
                if status.get("status_str") == "error":
                    raise RuntimeError(f"ComfyUI could not create the background for chapter {chapter_index}.")
                time.sleep(2)
            if not images:
                raise TimeoutError(f"ComfyUI timed out creating chapter {chapter_index} background.")

            image_info = images[0]
            query = urlencode({"filename": image_info["filename"], "subfolder": image_info.get("subfolder", ""), "type": image_info.get("type", "output")})
            with urlopen(COMFYUI_URL + "/view?" + query, timeout=60) as response:
                image_bytes = response.read()
            target = assets_dir / f"chapter-{chapter_index:02}.png"
            target.write_bytes(image_bytes)
            chapter["visual_asset"] = str(target)
            generated += 1
            pct = 20 + round(8 * order / len(pending))
            progress(job_id, pct, f"Creating scene art · chapter {chapter_index} of {len(chapters)}", f"Created a background for “{title}”.")
        update_job(job_id, log=f"Generated {generated} chapter background(s) with SDXL Turbo.")
    except Exception as exc:
        update_job(job_id, log=f"ComfyUI background generation stopped early ({exc}); remaining chapters will use animated diagrams only.")
    finally:
        stop_comfy_ui(proc, log_handle, job_id)
        cooldown("after_comfyui")
    return generated


def depth_settings(depth: str) -> tuple[str, int, int, int, int]:
    if depth == "focused":
        return "Focused: 30 seconds–3 minutes", 65, 390, 2, 4
    if depth == "deep":
        return "Deep dive: 6–10 minutes", 700, 1300, 6, 12
    return "Standard: 3–6 minutes", 390, 780, 4, 8


def build_prompts(topic: str, depth: str, layout: str, focus: str) -> tuple[str, str, int]:
    depth_label, min_words, max_words, min_chapters, max_chapters = depth_settings(depth)
    platform = "Vertical 9:16 explainer" if layout == "vertical" else "Landscape 16:9 lesson"
    user = f"""TOPIC: {topic}
INTERVIEW LEVEL: SDE 1–3, foundations through production design
DEPTH: {depth_label}
RUNTIME GUIDANCE: Teach only what is useful; target {min_words}–{max_words} spoken words, and never exceed 10 minutes.
CHAPTER COUNT: {min_chapters}–{max_chapters}, one teachable idea per chapter.
FOCUS: {focus or 'Choose the most useful interview and real-world angle.'}
VIDEO LAYOUT: {platform}

Teach this so a student can explain and apply it in an SDE interview. Start with a specific human hook or problem, then establish the concept. Include a worked example with state changes, the normal path, a realistic failure or race, how to choose between approaches, what to monitor, and an interview-ready summary when relevant. Do not pad a short concept. Use extra depth only when needed.

Return one JSON object with these keys and no markdown: working_title, hook, audience, target_platform, estimated_duration_minutes, learning_objectives, narration, chapters, interview_takeaway, common_misconceptions, fact_check_notes, references, caption, hashtags, cover_concept. Every chapter must contain chapter_number, title, narration, visual_kind (concept, flow, sequence, timeline, comparison, tradeoff, code, or recap), visual_description, visual_labels (2–8 concise labels), visual_nodes (2–8 objects with id, label, kind, stage 0–3, lane -1/0/1), visual_edges (1–10 directed edges with from, to, and an actual data payload label), interview_level (SDE-1/SDE-2/SDE-3), and pause_after_seconds (0–2). Draw a meaningful source-to-output system graph for each chapter; never show a flow as a vertical list or add unrelated generic labels. Follow all relevant correctness rules from the system instructions; avoid broad guarantees when a design has races or failure gaps. Meet the stated minimum word count with useful explanation, not repetition. Do not invent a company's private architecture; separate disclosed facts from illustrative design and cite primary sources. Chapter narration must match narration exactly when joined in order. References need real source URLs; if unsure, say so in fact_check_notes instead of inventing one."""
    return SYSTEM_PROMPT, user, max_words


def start_model_server(job_dir: Path) -> tuple[subprocess.Popen, str]:
    global ACTIVE_MODEL_PROC
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_path = job_dir / "mlx-start.log"
    env = os.environ.copy()
    env["HF_HOME"] = str(MODEL_CACHE)
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    out = open(log_path, "ab")
    proc = subprocess.Popen(
        [str(MLX_SERVER), "--model", MODEL_ID, "--host", "127.0.0.1", "--port", str(port), "--max-tokens", "3000"],
        cwd=WORKSPACE, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
    )
    with PROCESS_LOCK:
        ACTIVE_MODEL_PROC = proc
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 180
    try:
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Local text model stopped during startup. See {log_path}.")
            try:
                api_json(base + "/v1/models", timeout=2)
                return proc, base
            except Exception:
                time.sleep(1)
        raise TimeoutError(f"Local text model took too long to start. See {log_path}.")
    except Exception:
        stop_child(proc)
        raise
    finally:
        out.close()


def stop_child(proc: subprocess.Popen) -> None:
    global ACTIVE_MODEL_PROC
    if proc.poll() is not None:
        with PROCESS_LOCK:
            if ACTIVE_MODEL_PROC is proc:
                ACTIVE_MODEL_PROC = None
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=20)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)
    finally:
        with PROCESS_LOCK:
            if ACTIVE_MODEL_PROC is proc:
                ACTIVE_MODEL_PROC = None


def generate_package(topic: str, depth: str, layout: str, focus: str, job_dir: Path, job_id: str) -> dict:
    system, user, max_words = build_prompts(topic, depth, layout, focus)
    progress(job_id, 12, "Writing the lesson", "Starting the local language model for this request.")
    proc, base = start_model_server(job_dir)
    model_started = time.monotonic()
    try:
        result = post_json(base + "/v1/chat/completions", {
            "model": MODEL_ID,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.25,
            "max_tokens": 4500,
            "chat_template_kwargs": {"enable_thinking": False},
        }, timeout=900)
    finally:
        stop_child(proc)
        update_job(job_id, log=f"Qwen stage ended in {time.monotonic()-model_started:.1f}s; its process has exited.")
        cooldown("after_qwen")
    content = result.get("choices", [{}])[0].get("message", {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("The local language model returned no lesson text.")
    content = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", content.strip(), flags=re.I)
    first, last = content.find("{"), content.rfind("}")
    if first < 0 or last <= first:
        raise RuntimeError("The local model response was not a JSON lesson. Please try again.")
    try:
        draft = json.loads(content[first:last+1])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"The local model returned invalid JSON ({exc}). Please try again.") from exc
    required = ("working_title", "hook", "chapters")
    if any(not draft.get(key) for key in required) or not isinstance(draft["chapters"], list):
        raise RuntimeError("The lesson is missing a title, hook, or chapters.")
    _, min_words, _, min_chapters, max_chapters = depth_settings(depth)
    if not min_chapters <= len(draft["chapters"]) <= max_chapters:
        raise RuntimeError(f"The lesson has {len(draft['chapters'])} chapters; expected {min_chapters}–{max_chapters}. Try again.")
    supported = {"concept", "flow", "sequence", "timeline", "comparison", "tradeoff", "code", "recap"}
    for i, chapter in enumerate(draft["chapters"], 1):
        for key in ("title", "narration", "visual_kind", "visual_description", "visual_labels"):
            if not chapter.get(key):
                raise RuntimeError(f"Chapter {i} is missing {key}.")
        if chapter["visual_kind"] not in supported or not isinstance(chapter["visual_labels"], list):
            raise RuntimeError(f"Chapter {i} has an unsupported visual layout.")
        if not 2 <= len(chapter["visual_labels"]) <= 8:
            raise RuntimeError(f"Chapter {i} needs 2–8 short visual labels.")
        nodes = chapter.get("visual_nodes")
        edges = chapter.get("visual_edges")
        valid_nodes = isinstance(nodes, list) and 2 <= len(nodes) <= 8 and all(
            isinstance(n, dict) and n.get("id") and n.get("label") for n in nodes
        )
        node_ids = {str(n.get("id")) for n in nodes} if valid_nodes else set()
        valid_edges = isinstance(edges, list) and all(
            isinstance(e, dict) and str(e.get("from")) in node_ids and
            str(e.get("to")) in node_ids and str(e.get("from")) != str(e.get("to"))
            for e in edges
        )
        if not valid_nodes or not valid_edges or not edges:
            labels = chapter["visual_labels"][:6]
            chapter["visual_nodes"] = [
                {"id": f"n{j+1}", "label": str(label), "kind": "component",
                 "stage": round(j * 3 / max(1, len(labels)-1)), "lane": 0}
                for j, label in enumerate(labels)
            ]
            chapter["visual_edges"] = [
                {"from": a["id"], "to": b["id"], "label": "data"}
                for a, b in zip(chapter["visual_nodes"], chapter["visual_nodes"][1:])
            ]
        else:
            for node in nodes:
                node["stage"] = max(0, min(3, int(node.get("stage", 0))))
                node["lane"] = max(-1, min(1, int(node.get("lane", 0))))
                node["kind"] = str(node.get("kind", "component"))[:20]
            chapter["visual_nodes"] = nodes[:8]
            chapter["visual_edges"] = [
                {"from": str(e["from"]), "to": str(e["to"]), "label": str(e.get("label", "data"))[:24]}
                for e in edges[:10]
            ]
    narration = "\n\n".join(str(c["narration"]).strip() for c in draft["chapters"])
    draft["narration"] = narration
    word_count = len(narration.split())
    if not min_words <= word_count <= max_words:
        raise RuntimeError(f"The lesson came out to {word_count} words. The selected depth requires {min_words}–{max_words}; please retry or choose a different depth.")
    draft["audience"] = "SDE-1 through SDE-3 interview candidates"
    draft["target_platform"] = "Vertical 9:16 explainer" if layout == "vertical" else "Landscape 16:9 lesson"
    return {"job_id": job_id, "status": "draft_pending_human_review", "topic": topic, "word_count": word_count, "lesson_length": depth_settings(depth)[0], "target_platform": draft["target_platform"], "script_package": draft}


def ensure_voice_studio(job_id: str) -> bool:
    """Return True only when this job had to launch VoiceStudio itself."""
    try:
        api_json(VOICE_API + "/health", timeout=2)
        return False
    except Exception:
        subprocess.Popen(["open", "-a", "VoiceStudio"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 120
        while time.time() < deadline:
            try:
                api_json(VOICE_API + "/health", timeout=2)
                update_job(job_id, log="VoiceStudio is ready; its local voice and transcription models run in sequence.")
                return True
            except Exception:
                time.sleep(2)
        raise RuntimeError("VoiceStudio did not become ready. Open it once and try again.")


def voice_profile_id() -> str:
    data = api_json(VOICE_API + "/profiles", timeout=10)
    profiles = data if isinstance(data, list) else data.get("profiles", [])
    profile = next((x for x in profiles if str(x.get("name", "")).casefold() == VOICE_PROFILE_NAME.casefold()), None)
    if not profile:
        raise RuntimeError(f"The saved {VOICE_PROFILE_NAME} profile was not found in VoiceStudio.")
    return str(profile["id"])


def stop_voice_studio(job_id: str, reason: str) -> None:
    """Close VoiceStudio once speech and transcription no longer need its local models."""
    global VOICE_STUDIO_STARTED_BY_US
    try:
        subprocess.run(["osascript", "-e", 'tell application "VoiceStudio" to quit'], timeout=15,
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        VOICE_STUDIO_STARTED_BY_US = False
        update_job(job_id, log=f"Closed VoiceStudio after {reason} to release local model memory.")
    except Exception:
        update_job(job_id, log="VoiceStudio could not be closed automatically; close it after this run to release its local model memory.")


def set_voice_offload() -> None:
    req = Request(VOICE_API + "/api/settings/perf/offload-after-generation", data=b'{"enabled":true}', method="PUT", headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=10) as response:
        response.read()


def synthesize(text: str, voice_id: str, target: Path) -> None:
    if len(text) > 4000:
        raise RuntimeError("A chapter is too long for one local speech request; split the chapter and try again.")
    data = json.dumps({"model": "omnivoice", "input": text, "voice": voice_id, "response_format": "wav", "speed": VOICE_SPEED}).encode()
    req = Request(VOICE_API + "/v1/audio/speech", data=data, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=600) as response:
            audio = response.read()
    except HTTPError as exc:
        raise RuntimeError(f"VoiceStudio speech generation failed ({exc.code}): {exc.read(1000).decode(errors='replace')}") from exc
    if not audio.startswith(b"RIFF"):
        raise RuntimeError("VoiceStudio returned an unexpected audio format instead of WAV.")
    target.write_bytes(audio)


def transcribe(audio_path: Path, timeout: int = 900) -> list[dict]:
    boundary = "----SDEVideoStudio" + uuid.uuid4().hex
    audio = audio_path.read_bytes()
    parts = [
        ("audio", audio_path.name, "audio/wav", audio),
        ("mode", None, None, b"accurate"),
        ("language", None, None, b"en"),
    ]
    body = bytearray()
    for name, filename, content_type, value in parts:
        body.extend(f"--{boundary}\r\n".encode())
        if filename:
            body.extend(f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode())
            body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
        else:
            body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(value + b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = Request(VOICE_API + "/transcribe", data=bytes(body), method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urlopen(req, timeout=timeout) as response:
        result = json.loads(response.read())
    segments = result.get("segments") or []
    words = result.get("words") or []
    if words:
        grouped = []
        for i in range(0, len(words), 10):
            group = words[i:i+10]
            text = " ".join(str(w.get("word", w.get("text", ""))).strip() for w in group).strip()
            if text:
                grouped.append({"start": float(group[0]["start"]), "end": float(group[-1]["end"]), "text": text})
        if grouped:
            return grouped
    normalized = []
    for segment in segments:
        if segment.get("text") and segment.get("start") is not None and segment.get("end") is not None:
            normalized.append({"start": float(segment["start"]), "end": float(segment["end"]), "text": str(segment["text"])})
    if not normalized:
        raise RuntimeError("VoiceStudio transcription returned no timestamped phrases.")
    return normalized


def write_concat_audio(chapter_paths: list[Path], target: Path) -> None:
    ffmpeg = WORKSPACE / "tools/envs/main/bin/ffmpeg"
    concat = target.with_suffix(".concat.txt")
    concat.write_text("\n".join("file '" + p.as_posix().replace("'", "'\\''") + "'" for p in chapter_paths) + "\n")
    subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c:a", "pcm_s16le", str(target)], check=True)
    concat.unlink(missing_ok=True)


def run_job(job_id: str, topic: str, depth: str, layout: str, focus: str) -> None:
    global VOICE_STUDIO_STARTED_BY_US
    if not GENERATION_LOCK.acquire(blocking=False):
        update_job(job_id, status="error", stage="Busy", error="Another video is generating. Wait for it to finish before starting a second.")
        return
    job_root = None
    voice_studio_started = False
    voice_stage_started = False
    try:
        safe_topic = slugify(topic)
        folder = f"{time.strftime('%Y%m%d-%H%M%S')}-{safe_topic}"
        job_root = WORKSPACE / "projects/sde-switch-room/generated" / folder
        scripts = job_root / "scripts"
        audio_dir = job_root / "audio/voiceovers"
        build_dir = job_root / "build"
        final_dir = job_root / "final"
        for directory in (scripts, audio_dir, build_dir, final_dir):
            directory.mkdir(parents=True, exist_ok=True)
        progress(job_id, 5, "Preparing your lesson", "Keeping all files in this topic's own folder.")

        with open(job_root / "pipeline.log", "a", encoding="utf-8") as log:
            package = generate_package(topic, depth, layout, focus, job_root, job_id)
            scene_count = attach_cinematic_scenes(package, topic) if layout == "vertical" else 0
            if scene_count:
                update_job(job_id, log=f"Using cinematic full-screen scenes for all {scene_count} chapters.")
            elif layout == "vertical":
                generated_count = generate_comfy_backgrounds(package, job_root, job_id)
                if generated_count:
                    update_job(job_id, log=f"Using {generated_count} locally generated cinematic chapter background(s).")
            package_path = scripts / f"{safe_topic}-lesson.json"
            package_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            title = str(package["script_package"].get("working_title") or topic)
            progress(job_id, 30, "Making your narration", "The text model has exited and released its memory. Starting the saved local voice.")

            voice_started = time.monotonic()
            voice_stage_started = True
            voice_studio_started = ensure_voice_studio(job_id)
            if voice_studio_started:
                VOICE_STUDIO_STARTED_BY_US = True
            try:
                set_voice_offload()
            except Exception:
                update_job(job_id, log="VoiceStudio did not accept the optional after-generation offload setting.")
            profile_id = voice_profile_id()
            chapters = package["script_package"]["chapters"]
            chapter_paths = []
            for index, chapter in enumerate(chapters, 1):
                target = audio_dir / f"chapter-{index:02}.wav"
                synthesize(str(chapter["narration"]).strip(), profile_id, target)
                chapter_paths.append(target)
                percent = 30 + round(32 * index / len(chapters))
                progress(job_id, percent, f"Making narration · chapter {index} of {len(chapters)}", f"Completed voice chapter {index}/{len(chapters)}.")

            voiceover = audio_dir / "voiceover.wav"
            write_concat_audio(chapter_paths, voiceover)
            progress(job_id, 66, "Aligning captions", "Transcribing the actual narration locally for timestamped captions.")
            segments = transcribe(voiceover)
            stop_voice_studio(job_id, "voice generation and caption timing")
            voice_stage_started = False
            update_job(job_id, log=f"Voice generation and caption timing took {time.monotonic()-voice_started:.1f}s.")
            cooldown("after_voice")
            alignment_path = scripts / f"{safe_topic}-alignment.json"
            alignment_path.write_text(json.dumps({"segments": segments}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            progress(job_id, 72, "Animating the lesson", f"Rendering a native 1080 × 1920 vertical video at {RENDER_FPS} fps with synchronized narration.")
            subprocess.run([
                str(MANIM_PY), str(RENDERER), str(package_path), str(audio_dir),
                "--output-dir", str(build_dir), "--alignment-json", str(alignment_path), "--quality", RENDER_QUALITY, "--fps", str(RENDER_FPS),
            ], cwd=WORKSPACE, check=True, stdout=log, stderr=subprocess.STDOUT)

            slug = slugify(title)
            video = build_dir / f"{slug}-review.mp4"
            captions = build_dir / f"{slug}-captions.srt"
            ass = build_dir / f"{slug}-captions.ass"
            voice = build_dir / f"{slug}-voice.wav"
            if not video.is_file() or not captions.is_file():
                raise RuntimeError("The renderer finished without a video and caption file. Check pipeline.log.")
            final_video = final_dir / f"{slug}-review.mp4"
            shutil.move(str(video), final_video)
            for path in sorted(job_root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                if path == final_video:
                    continue
                if path.is_file() or path.is_symlink():
                    path.unlink(missing_ok=True)
                elif path.is_dir():
                    try:
                        path.rmdir()
                    except OSError:
                        pass
            progress(job_id, 100, "Ready to review", f"Temporary narration, captions, scripts, render files, and logs have been deleted. Only the finished {RENDER_FPS} fps video remains.")
            update_job(job_id, status="done", title=title, root=str(job_root), video_url=f"/files/{job_id}/video", captions_url=f"/files/{job_id}/captions", script_url=f"/files/{job_id}/script")
    except Exception as exc:
        error_text = str(exc)
        if job_root:
            with open(job_root / "pipeline.log", "a", encoding="utf-8") as log:
                log.write("\nERROR: " + error_text + "\n")
        update_job(job_id, status="error", stage="Could not finish", error=error_text)
    finally:
        # If a run fails during voice generation/transcription, close VoiceStudio here too.
        if voice_stage_started or voice_studio_started or VOICE_STUDIO_STARTED_BY_US:
            stop_voice_studio(job_id, "the voice stage")
        GENERATION_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "SDEVideoStudio/1.0"

    def log_message(self, fmt, *args):
        print("[video-studio] " + fmt % args, flush=True)

    def send_json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            raw = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if parsed.path == "/api/status":
            job_id = parse_qs(parsed.query).get("id", [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                result = {k: v for k, v in (job or {}).items() if k != "root"}
            self.send_json(200 if job else 404, result or {"error": "Job not found."})
            return
        if parsed.path.startswith("/files/"):
            parts = [unquote(x) for x in parsed.path.split("/") if x]
            if len(parts) != 3:
                self.send_error(404)
                return
            job_id, kind = parts[1], parts[2]
            with JOBS_LOCK:
                job = JOBS.get(job_id, {})
                root = Path(job.get("root", "/nonexistent"))
            if kind == "video":
                matches = list((root / "final").glob("*-review.mp4"))
            elif kind == "captions":
                matches = list((root / "final").glob("*-captions.srt"))
            elif kind == "script":
                matches = list((root / "scripts").glob("*-lesson.json"))
            else:
                matches = []
            if not matches or not matches[0].is_file():
                self.send_error(404)
                return
            path = matches[0]
            mime = "video/mp4" if path.suffix == ".mp4" else "text/plain; charset=utf-8" if path.suffix == ".srt" else "application/json"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("Content-Disposition", f'inline; filename="{path.name}"' if path.suffix == ".mp4" else f'attachment; filename="{path.name}"')
            self.end_headers()
            with path.open("rb") as file:
                shutil.copyfileobj(file, self.wfile)
            return
        self.send_error(404)

    def do_POST(self):
        if self.path != "/api/generate":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 16_000:
                self.send_json(413, {"error": "Request is too large."})
                return
            data = json.loads(self.rfile.read(length))
            topic = str(data.get("topic", "")).strip()
            depth = str(data.get("depth", "standard"))
            layout = str(data.get("layout", "vertical"))
            focus = str(data.get("focus", "")).strip()
            if not topic or len(topic) > 240:
                self.send_json(400, {"error": "Enter a topic from 1 to 240 characters."})
                return
            if depth not in {"focused", "standard", "deep"} or layout not in {"vertical", "landscape"}:
                self.send_json(400, {"error": "Choose one of the available depth and layout options."})
                return
            job_id = uuid.uuid4().hex[:12]
            with JOBS_LOCK:
                JOBS[job_id] = {"id": job_id, "status": "running", "stage": "Queued", "progress": 1, "logs": [], "error": ""}
            threading.Thread(target=run_job, args=(job_id, topic, depth, layout, focus), daemon=True).start()
            self.send_json(202, {"id": job_id})
        except Exception as exc:
            self.send_json(400, {"error": str(exc)})


def main() -> None:
    for required in (MLX_SERVER, MLX_PYTHON, MANIM_PY, RENDERER):
        if not required.exists():
            raise SystemExit(f"Missing local tool: {required}")
    if not MODEL_CACHE.exists():
        raise SystemExit(f"Model cache is missing: {MODEL_CACHE}")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"SDE Switch Room is ready at http://127.0.0.1:{PORT}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("Stopping the local UI. Any in-progress model child is stopped when its job exits.", flush=True)
    finally:
        with PROCESS_LOCK:
            child = ACTIVE_MODEL_PROC
        if child is not None:
            stop_child(child)
        if VOICE_STUDIO_STARTED_BY_US:
            subprocess.run(["osascript", "-e", 'tell application "VoiceStudio" to quit'], timeout=15, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.server_close()


if __name__ == "__main__":
    main()
