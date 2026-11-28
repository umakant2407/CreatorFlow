# CreatorFlow architecture

## Runtime modules

### 1. Local studio and coordinator

`tools/scripts/video_studio.py` hosts a small standard-library HTTP server on loopback. It accepts a topic, depth, layout, and focus, creates a job workspace, and runs the lesson stages in order. It calls a local MLX-LM server for a structured lesson package, then hands narration to the installed VoiceStudio service. The same module requests speech alignment, invokes the renderer, and muxes final output with FFmpeg. It also tracks progress and handles cancellation and cleanup.

The studio is an orchestration layer rather than a cloud service. Its model and voice endpoints are local machine services. The web interface does not publish files.

### 2. Lesson package and timing data

The draft is saved as JSON in the job workspace. It contains lesson chapters, narration text, visual instructions, and fact-check notes. Voice generation creates chapter audio; speech alignment supplies timestamped segments. The package and timing data are passed to the renderer as files and environment variables.

### 3. Renderer

`tools/scripts/lesson_renderer.py` provides command-line preparation plus Manim scene classes. It reads the lesson package and timing data, creates chapter visuals, writes caption tracks, renders the scenes, and assembles chapter media. It also contains a prototype scene for a specific Uber database-history lesson, alongside the generic renderer. The prototype is specialized and should not be treated as a general lesson path.

The example Redis scenes under `projects/sde-switch-room/scenes/` are standalone Manim examples and are not automatically selected by the generic job flow.

### 4. Resource configuration

`tools/scripts/pipeline_config.py` queries macOS memory pressure and waits at configured stage boundaries. `SDE_COOLDOWN_<STAGE>` environment variables can adjust each pause. This is a macOS-specific guardrail; on other systems, memory status may be unavailable and the module falls back to the configured pause.

### 5. Legacy workflow

`projects/sde-switch-room/workflows/sde-switch-room-local-script-pipeline.json` is an n8n export using Ollama for script drafting. It is separate from the current Python studio, which uses MLX-LM. Treat it as a legacy alternative and inspect its nodes and local endpoints before importing it into n8n.

## Dependencies and external programs

- Python 3.12
- `mlx-lm==0.32.2`
- `manim==0.22.1`
- FFmpeg
- VoiceStudio installed separately and configured with a local voice profile
- Optional ComfyUI and local SDXL Turbo weights
- Optional Ollama and n8n only for the legacy workflow

The renderer invokes FFmpeg and Manim as subprocesses. The studio launches the MLX model server and communicates with local VoiceStudio/ComfyUI endpoints. Model weights, voice data, and generated lesson media are intentionally outside the source tree.

## Boundaries and known constraints

- The launcher and memory helper assume macOS and Apple Silicon tooling.
- Model-generated technical claims need human review.
- Port binding is restricted to loopback (`127.0.0.1`). Keep it that way unless authentication and network exposure are designed deliberately.
- The included dependency file pins only the two Python packages; system applications and model assets must be installed separately.
- The source archive includes a Git history and local metadata. CreatorFlow is prepared as a clean new repository without the embedded history, cache bytecode, or macOS metadata.
