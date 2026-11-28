# CreatorFlow

CreatorFlow is a local-first video lesson pipeline for software engineering topics. It turns a lesson brief into a structured script, narration, captions, animated diagrams, and a review video. It does not publish videos; a person reviews each draft before sharing it.

## How a lesson is made

```mermaid
flowchart LR
    A[Brief] --> B[Local language model drafts lesson]
    B --> C[Optional scene artwork]
    C --> D[VoiceStudio narration]
    D --> E[Speech alignment and captions]
    E --> F[Manim diagrams]
    F --> G[FFmpeg review video]
```

The studio runs on `127.0.0.1` and processes heavy stages in sequence to limit memory pressure. Generated jobs, model weights, voice profiles, and media remain local and are not included in this repository.

## Project map

- `tools/scripts/video_studio.py` — local web interface, job tracking, orchestration, local model calls, voice generation, transcription, and final muxing.
- `tools/scripts/lesson_renderer.py` — command-line renderer that converts a lesson package and timing data into captioned Manim scenes, then assembles chapter output.
- `tools/scripts/pipeline_config.py` — macOS memory-pressure checks and configurable pauses between resource-heavy stages.
- `projects/sde-switch-room/scenes/` — two example Redis lesson scenes.
- `projects/sde-switch-room/workflows/` — legacy n8n/Ollama script-drafting workflow; it is separate from the current studio.
- `ARCHITECTURE.md` — module responsibilities, data flow, runtime boundaries, and known constraints.

## Runtime requirements

The implementation targets Apple Silicon macOS. It expects Python 3.12, Manim Community 0.22.1, MLX-LM 0.32.2, FFmpeg, and locally installed model files. VoiceStudio is a separate local application. ComfyUI and its SDXL Turbo checkpoint are optional for generated backgrounds. The original setup used separate environments for MLX, Manim, and ComfyUI; keep those environments and downloaded weights outside Git.

Install the pinned Python packages into an isolated Python 3.12 environment:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-macos.txt
```

Install Qwen3 8B 4-bit in the local MLX model cache, install VoiceStudio, and configure a local voice profile. Set `SDE_VOICE_PROFILE_NAME` to its profile name. Set `SDE_WORKSPACE` if the project folder should not be used as the runtime root. Configure ComfyUI only when optional generated backgrounds are wanted.

Start the studio:

```sh
python tools/scripts/video_studio.py
```

It uses port `8765` by default; set `SDE_VIDEO_STUDIO_PORT` to change it. Stop the server with Control-C. Ollama and n8n are only needed for the legacy workflow, not the current studio.

## Privacy and review

Keep the runtime workspace private. Do not commit `.env` files, voice profiles or samples, generated videos, job folders, caches, model checkpoints, or private lesson material. `.gitignore` excludes common local artifacts. The sample scenes contain code only.

Generated lessons can contain factual mistakes. Review claims, citations, captions, narration, and visuals before using or sharing the result. Optional generated artwork can be rough; use diagrams and code for technical detail.

## License

MIT. See [LICENSE](LICENSE).
