#!/usr/bin/env python3
"""Render any approved chaptered SDE lesson with Manim and FFmpeg.

Expected inputs: a lesson package JSON and one VoiceStudio WAV per chapter,
named chapter-01.wav, chapter-02.wav, ... . Audio length sets chapter timing.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from pipeline_config import cooldown


WORKSPACE = Path.home() / "Documents/Codex/AI-Workspace"
MANIM_PY = WORKSPACE / "tools/envs/manim/bin/python"
FFMPEG = WORKSPACE / "tools/envs/main/bin/ffmpeg"
FFPROBE = WORKSPACE / "tools/envs/main/bin/ffprobe"


def run(args: list[str], env: dict[str, str] | None = None) -> None:
    print("+", " ".join(map(str, args)), flush=True)
    started = time.monotonic()
    subprocess.run(args, check=True, env=env)
    print(f"[resources] stage completed in {time.monotonic() - started:.1f}s", flush=True)


def duration(path: Path) -> float:
    raw = subprocess.check_output([
        str(FFPROBE), "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], text=True)
    return float(raw.strip())


def slugify(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return value[:48] or "sde-lesson"


def timestamp(value: float) -> str:
    millis = max(0, round(value * 1000))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, ms = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def caption_markup(text: str) -> str:
    """Emphasize one or two useful technical terms in the on-screen captions."""
    terms = re.compile(
        r"\b(cache-aside|source of truth|Pub/Sub|time-to-live|invalidation|"
        r"database|Redis|TTL|stale|miss|hit|outbox|version|stampede|race|"
        r"idempotent|checkout)\b", re.IGNORECASE
    )
    safe = text.replace("{", r"\{").replace("}", r"\}")
    matches = list(terms.finditer(safe))[:2]
    if not matches:
        return safe
    pieces: list[str] = []
    cursor = 0
    for match in matches:
        pieces.append(safe[cursor:match.start()])
        color = "&H001F7AF4&" if match.group().lower() in {"stale", "race", "stampede"} else "&H00B0D674&"
        pieces.append(r"{\c" + color + r"\b1}" + match.group() + r"{\r}")
        cursor = match.end()
    pieces.append(safe[cursor:])
    return "".join(pieces)


def write_captions(chapters: list[dict], durations: list[float], path: Path, margin_v: int = 150) -> None:
    """Write a sentence-level SRT; an ASR aligner can polish timings later."""
    cues: list[str] = []
    ass_cues: list[str] = []
    counter = 1
    offset = 0.0
    for chapter, chapter_seconds in zip(chapters, durations):
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(chapter.get("narration", "")).strip()) if s.strip()]
        weights = [max(1, len(sentence.split())) for sentence in sentences]
        total = sum(weights) or 1
        cursor = offset
        for sentence, weight in zip(sentences, weights):
            sentence_start = cursor
            sentence_end = cursor + chapter_seconds * weight / total
            lines = textwrap.wrap(sentence, width=42, break_long_words=False, break_on_hyphens=False)
            chunks = [lines[i:i+2] for i in range(0, len(lines), 2)]
            chunk_weights = [max(1, len(" ".join(chunk).split())) for chunk in chunks]
            chunk_total = sum(chunk_weights) or 1
            chunk_elapsed = 0
            for chunk, chunk_weight in zip(chunks, chunk_weights):
                chunk_elapsed += chunk_weight
                end = sentence_start + (sentence_end - sentence_start) * chunk_elapsed / chunk_total
                caption = "\n".join(chunk)
                ass_caption = r"\N".join(caption_markup(line) for line in chunk)
                cues.extend([str(counter), f"{timestamp(cursor)} --> {timestamp(end)}", caption, ""])
                ass_start = f"{int(cursor//3600)}:{int(cursor%3600//60):02}:{cursor%60:05.2f}"
                ass_end = f"{int(end//3600)}:{int(end%3600//60):02}:{end%60:05.2f}"
                ass_cues.append(f"Dialogue: 0,{ass_start},{ass_end},Default,,0,0,0,,{ass_caption}")
                counter += 1
                cursor = end
        offset += chapter_seconds
    path.write_text("\n".join(cues), encoding="utf-8")
    ass = path.with_suffix(".ass")
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,26,&H00FFFFFF,&H0000FFFF,&HBB08121E,&HCC081420,0,0,0,0,100,100,0,0,3,7,0,2,48,48,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass.write_text(header + "\n".join(ass_cues) + "\n", encoding="utf-8")


def write_aligned_captions(chapters: list[dict], segments: list[dict], path: Path,
                           durations: list[float], margin_v: int = 150) -> None:
    """Align approved wording to ASR phrases without letting captions drift across chapters."""
    if not segments or not chapters or len(chapters) != len(durations):
        raise ValueError("Alignment needs chapters, durations, and timestamped segments.")
    cues: list[str] = []
    ass_cues: list[str] = []
    counter = 1
    chapter_start = 0.0
    for chapter, chapter_duration in zip(chapters, durations):
        chapter_end = chapter_start + chapter_duration
        words = str(chapter.get("narration", "")).strip().split()
        local_segments = []
        for segment in segments:
            start, end = float(segment["start"]), float(segment["end"])
            clipped_start, clipped_end = max(start, chapter_start), min(end, chapter_end)
            if clipped_end > clipped_start:
                local_segments.append((segment, clipped_start, clipped_end,
                                       max(1, len(str(segment.get("text", "")).split()))))
        total_weight = sum(item[3] for item in local_segments)
        if not words or not total_weight:
            chapter_start = chapter_end
            continue
        word_cursor = 0
        elapsed_weight = 0
        for index, (segment, start, end, weight) in enumerate(local_segments):
            elapsed_weight += weight
            next_cursor = len(words) if index == len(local_segments)-1 else round(len(words)*elapsed_weight/total_weight)
            phrase_words = words[word_cursor:next_cursor]
            word_cursor = next_cursor
            if not phrase_words:
                continue
            groups = [phrase_words[i:i+10] for i in range(0, len(phrase_words), 10)]
            group_total = sum(len(group) for group in groups)
            cursor = start
            consumed = 0
            for group in groups:
                consumed += len(group)
                cue_end = end if consumed == group_total else start + (end-start)*consumed/group_total
                lines = textwrap.wrap(" ".join(group), width=42, break_long_words=False, break_on_hyphens=False)
                caption = "\n".join(lines[:2])
                ass_caption = r"\N".join(caption_markup(line) for line in lines[:2])
                cues.extend([str(counter), f"{timestamp(cursor)} --> {timestamp(cue_end)}", caption, ""])
                ass_start = f"{int(cursor//3600)}:{int(cursor%3600//60):02}:{cursor%60:05.2f}"
                ass_end = f"{int(cue_end//3600)}:{int(cue_end%3600//60):02}:{cue_end%60:05.2f}"
                ass_cues.append(f"Dialogue: 0,{ass_start},{ass_end},Default,,0,0,0,,{ass_caption}")
                counter += 1
                cursor = cue_end
        chapter_start = chapter_end
    path.write_text("\n".join(cues), encoding="utf-8")
    ass = path.with_suffix(".ass")
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,26,&H00FFFFFF,&H0000FFFF,&HBB08121E,&HCC081420,0,0,0,0,100,100,0,0,3,7,0,2,48,48,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass.write_text(header + "\n".join(ass_cues) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Approved lesson package JSON")
    parser.add_argument("audio_dir", type=Path, help="Folder of per-chapter VoiceStudio WAV files")
    parser.add_argument("--output-dir", type=Path, help="Output folder (default: package folder/rendered)")
    parser.add_argument("--quality", choices=("low", "medium", "high"), default="medium")
    parser.add_argument("--fps", type=int, choices=(30, 60), default=30)
    parser.add_argument("--alignment-json", type=Path, help="Local ASR JSON containing phrase-level start/end/text segments")
    args = parser.parse_args()

    package_path = args.package.expanduser().resolve()
    audio_dir = args.audio_dir.expanduser().resolve()
    package = json.loads(package_path.read_text(encoding="utf-8"))
    lesson = package.get("script_package", package)
    chapters = lesson.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        raise SystemExit("Package must include a non-empty chapters array.")
    if not MANIM_PY.is_file() or not FFMPEG.is_file() or not FFPROBE.is_file():
        raise SystemExit("Workspace Manim/FFmpeg tools were not found. See the SDE Switch Room setup notes.")

    output_dir = (args.output_dir or package_path.parent / "rendered").expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    title = str(lesson.get("working_title") or package.get("topic") or "SDE Lesson")
    slug = slugify(title)
    chapter_audio: list[Path] = []
    durations: list[float] = []
    per_chapter = [next((p for p in (audio_dir / f"chapter-{i:02}.wav", audio_dir / f"chapter-{i:02}.mp3") if p.is_file()), None)
                   for i in range(1, len(chapters)+1)]
    if all(per_chapter):
        chapter_audio = [p for p in per_chapter if p]
        durations = [duration(p) for p in chapter_audio]
    else:
        single = next((p for p in (audio_dir / "voiceover.wav", audio_dir / "voiceover.mp3") if p.is_file()), None)
        if single is not None:
            chapter_audio = [single]
            total = duration(single)
            weights = [max(1, len(str(c.get("narration", "")).split())) for c in chapters]
            durations = [total * w / sum(weights) for w in weights]
        else:
            raise SystemExit(f"Expected one voiceover.wav or one chapter-NN.wav per chapter in {audio_dir}.")

    runtime = sum(durations)
    if runtime < 30 or runtime > 600:
        raise SystemExit(f"Lesson narration must be between 30 seconds and 10 minutes; found {runtime/60:.1f} minutes.")

    captions = output_dir / f"{slug}-captions.srt"
    is_vertical = "9:16" in str(lesson.get("target_platform", package.get("target_platform", "9:16")))
    cinematic = is_vertical and all(bool(chapter.get("visual_asset")) for chapter in chapters)
    caption_margin = 260 if cinematic else 150
    if args.alignment_json:
        aligned = json.loads(args.alignment_json.expanduser().read_text(encoding="utf-8"))
        write_aligned_captions(chapters, aligned["segments"] if isinstance(aligned, dict) else aligned, captions, durations, caption_margin)
    else:
        write_captions(chapters, durations, captions, caption_margin)

    media_dir = output_dir / "manim-media"
    media_dir.mkdir(exist_ok=True)
    env = os.environ.copy()
    env["SDE_LESSON_PACKAGE"] = str(package_path)
    env["SDE_LESSON_DURATIONS"] = json.dumps(durations)
    env["SDE_LESSON_ASPECT"] = "vertical" if "9:16" in str(lesson.get("target_platform", package.get("target_platform", "9:16"))) else "landscape"
    env["SDE_LESSON_FPS"] = str(args.fps)
    env["SDE_LESSON_QUALITY"] = args.quality
    env["SDE_LESSON_ALIGNMENT"] = str(args.alignment_json.expanduser().resolve()) if args.alignment_json else ""
    renderer_file = Path(__file__).resolve()
    manim_name = f"{slug}-visuals.mp4"
    animation_template = str(lesson.get("animation_template", "generic"))
    scene_name = {"generic": "GenericSDELesson", "uber-postgres-mysql": "UberPostgresMySQLPrototype"}.get(animation_template)
    if scene_name is None:
        raise SystemExit(f"Unknown animation template: {animation_template}")
    run([str(MANIM_PY), "-m", "manim", f"-q{ {'low':'l','medium':'m','high':'h'}[args.quality] }", "--fps", str(args.fps),
         "--disable_caching", "--media_dir", str(media_dir), "-o", manim_name,
         str(renderer_file), scene_name], env=env)
    cooldown("after_manim")
    expected_height = 960 if args.quality == "low" else 1280 if args.quality == "medium" else 1920
    visual = media_dir / "videos" / renderer_file.stem / f"{expected_height}p{args.fps}" / manim_name
    if not visual.is_file():
        matches = list(media_dir.rglob(manim_name))
        if not matches:
            raise SystemExit(f"Manim completed but output was not found below {media_dir}.")
        visual = matches[0]

    voice = output_dir / f"{slug}-voice.wav"
    if len(chapter_audio) == 1:
        voice_input = chapter_audio[0]
    else:
        concat_file = output_dir / f"{slug}-audio-concat.txt"
        concat_file.write_text("\n".join("file '" + p.as_posix().replace("'", "'\\''") + "'" for p in chapter_audio) + "\n", encoding="utf-8")
        voice_input = concat_file
    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y"]
    cmd += ["-f", "concat", "-safe", "0", "-i", str(voice_input)] if len(chapter_audio) > 1 else ["-i", str(voice_input)]
    cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=7", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice)]
    run(cmd)
    final = output_dir / f"{slug}-review.mp4"
    ass_captions = captions.with_suffix(".ass")
    cooldown("before_ffmpeg")
    run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", "-i", str(visual), "-i", str(voice),
         "-vf", f"subtitles={ass_captions}",
         "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "fast", "-crf", "19",
         "-r", str(args.fps), "-fps_mode", "cfr", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(final)])
    print(f"Review draft: {final}")
    print(f"Caption sidecar ({'timestamp-aligned' if args.alignment_json else 'estimated'}): {captions}")
    print(f"Runtime: {duration(final):.1f} seconds ({duration(final)/60:.1f} minutes)")
    print(f"Voice track: {voice}")


# Manim scene: visual templates adapt to chapter metadata and labels.
from manim import *

config.frame_rate = int(os.environ.get("SDE_LESSON_FPS", "30"))

if os.environ.get("SDE_LESSON_ASPECT", "vertical") == "vertical":
    config.frame_width, config.frame_height = 9, 16
    if os.environ.get("SDE_LESSON_QUALITY", "medium") == "high":
        config.pixel_width, config.pixel_height = 1080, 1920
    elif os.environ.get("SDE_LESSON_QUALITY", "medium") == "low":
        config.pixel_width, config.pixel_height = 540, 960
    else:
        config.pixel_width, config.pixel_height = 720, 1280
else:
    config.frame_width, config.frame_height = 16, 9
    if os.environ.get("SDE_LESSON_QUALITY", "medium") == "high":
        config.pixel_width, config.pixel_height = 1920, 1080
    elif os.environ.get("SDE_LESSON_QUALITY", "medium") == "low":
        config.pixel_width, config.pixel_height = 960, 540
    else:
        config.pixel_width, config.pixel_height = 1280, 720


def visual_event_schedule(chapter, segments, chapter_start, chapter_duration, edge_refs=None):
    """Place diagram reveals near matching spoken phrases, with even fallbacks."""
    import re

    ignored = {"and", "are", "for", "from", "how", "into", "the", "this", "then", "with"}

    def words(value):
        result = set()
        for word in re.findall(r"[a-z0-9]+", str(value).casefold()):
            if len(word) > 2 and word not in ignored:
                result.add(word[:-1] if word.endswith("s") and len(word) > 4 else word)
        return result

    entries = []
    for index, node in enumerate(chapter.get("visual_nodes", [])[:8]):
        entries.append({"kind": "node", "index": index, "anchor": str(node.get("label", "")), "order": len(entries)})
    source_edges = edge_refs if edge_refs is not None else chapter.get("visual_edges", [])[:10]
    for index, edge in enumerate(source_edges):
        entries.append({"kind": "edge", "index": index, "anchor": str(edge.get("label", "")), "order": len(entries)})

    usable = []
    for segment in segments:
        try:
            start = float(segment["start"])
            end = float(segment["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > chapter_start and start < chapter_start + chapter_duration:
            usable.append((max(0.0, start - chapter_start), min(chapter_duration, end - chapter_start), words(segment.get("text", ""))))

    for entry in entries:
        query = words(entry["anchor"])
        best = None
        for start, end, phrase in usable:
            overlap = len(query & phrase)
            score = overlap / max(1, len(query))
            if overlap and score >= 0.75 and (best is None or score > best[0]):
                best = (score, start, end)
        if best is not None:
            entry["time"] = min(chapter_duration * 0.96, max(0.0, (best[1] + best[2]) / 2))
        else:
            entry["time"] = chapter_duration * (entry["order"] + 0.5) / max(1, len(entries))
    return sorted(entries, key=lambda entry: (entry["time"], entry["order"]))


class GenericSDELesson(Scene):
    def construct(self):
        package = json.loads(Path(os.environ["SDE_LESSON_PACKAGE"]).read_text(encoding="utf-8"))
        lesson = package.get("script_package", package)
        chapters = lesson["chapters"]
        durations = json.loads(os.environ["SDE_LESSON_DURATIONS"])
        alignment_path = os.environ.get("SDE_LESSON_ALIGNMENT", "")
        if alignment_path and Path(alignment_path).is_file():
            alignment_data = json.loads(Path(alignment_path).read_text(encoding="utf-8"))
            alignment_segments = alignment_data.get("segments", []) if isinstance(alignment_data, dict) else alignment_data
        else:
            alignment_segments = []
        vertical = os.environ.get("SDE_LESSON_ASPECT", "vertical") == "vertical"
        self.camera.background_color = "#0B1420"
        cinematic = vertical and any(chapter.get("visual_asset") for chapter in chapters)
        package_dir = Path(os.environ["SDE_LESSON_PACKAGE"]).resolve().parent
        brand = Text("SDE SWITCH ROOM", font="Arial", font_size=16, weight=BOLD, color="#F2F0EA")
        brand.to_corner(UL, buff=0.48)
        level = Text("SDE 1–3", font="Arial", font_size=12, weight=BOLD, color="#0B1420")
        pill = RoundedRectangle(width=1.35, height=0.38, corner_radius=0.16, stroke_width=0, fill_color="#F47A1F", fill_opacity=1)
        level.move_to(pill)
        level_badge = VGroup(pill, level).to_corner(UR, buff=0.48)
        title = str(lesson.get("working_title") or package.get("topic") or "SDE Lesson")
        title_mob = Text(title, font="Arial", font_size=18 if vertical else 22, weight=BOLD, color="#CAD5E2")
        title_mob.scale_to_fit_width(config.frame_width - 0.95).move_to([0, config.frame_height/2 - 1.42, 0])
        divider = Line(LEFT * (config.frame_width/2-0.48), RIGHT * (config.frame_width/2-0.48), color="#34465B", stroke_width=1.5)
        divider.move_to([0, config.frame_height/2 - 1.92, 0])
        if cinematic:
            # Cinematic scene packs have their own top telemetry strip. Keep the
            # brand there, then put the lesson's chapter title below that strip.
            self.add(brand, level_badge)
            header_bottom = config.frame_height/2 - 2.55
        else:
            self.add(brand, level_badge, title_mob, divider)
            header_bottom = divider.get_bottom()[1]
        footer_y = -config.frame_height/2 + 0.58
        chapter_start = 0.0
        for index, (chapter, seconds) in enumerate(zip(chapters, durations), start=1):
            chapter_accent = ["#F47A1F", "#74D6B0", "#9CB8FF", "#C2A3F6"][index % 4]
            background = None
            scrim = None
            if cinematic and chapter.get("visual_asset"):
                asset = Path(str(chapter["visual_asset"]))
                if not asset.is_absolute():
                    asset = package_dir / asset
                if not asset.is_file():
                    raise FileNotFoundError(f"Cinematic scene image is missing: {asset}")
                background = ImageMobject(str(asset)).set_height(config.frame_height).move_to(ORIGIN)
                if background.width < config.frame_width:
                    background.set_width(config.frame_width)
                background.set_z_index(-10)
                scrim = Rectangle(width=config.frame_width, height=config.frame_height)
                scrim.set_fill("#050A12", opacity=0.18).set_stroke(width=0).set_z_index(-9)
                direction = RIGHT if index % 2 else LEFT
                base_width = background.width
                base_center = background.get_center().copy()
                elapsed = [0.0]

                def drift(mobject, dt, *, _base_width=base_width, _base_center=base_center,
                          _direction=direction, _elapsed=elapsed, _duration=max(1.0, seconds)):
                    _elapsed[0] += dt
                    amount = min(1.0, _elapsed[0] / _duration)
                    mobject.set_width(_base_width * (1.0 + 0.035 * amount))
                    mobject.move_to(_base_center + _direction * (0.12 * amount) + UP * (0.05 * amount))

                background.add_updater(drift)
            group = self.chapter_visual(chapter, index, len(chapters), vertical, header_bottom, footer_y,
                                        cinematic=bool(background))
            kind = str(chapter.get("visual_kind", "concept")).lower()
            has_graph = bool(getattr(group[2], "graph_node_ids", [])) and bool(getattr(group[3], "graph_edge_refs", []))
            intro = [FadeIn(group[0], shift=UP*0.08), FadeIn(group[1]), FadeIn(group[4]), FadeIn(group[5])]
            if not has_graph:
                intro.extend([FadeIn(group[2]), FadeIn(group[3])])
            if background is not None and scrim is not None:
                intro = [FadeIn(background), FadeIn(scrim), *intro]
            self.play(*intro, run_time=0.35)
            cards = group[2]
            intro_time = 0.35
            if not has_graph:
                item_time = min(0.22, max(0.12, seconds / max(8, len(cards)*3)))
                for card in cards:
                    self.play(FadeIn(card, shift=UP*0.06), run_time=item_time)
                arrow_time = 0
                if len(group[3]):
                    arrow_time = min(0.55, max(0.25, len(group[3])*0.12))
                    self.play(LaggedStart(*[Create(arrow) for arrow in group[3]], lag_ratio=0.18), run_time=arrow_time)
                intro_time += item_time*len(cards) + arrow_time
            hold = max(0.05, seconds - intro_time - 0.22)
            progress_bar = group[5][0][index-1]
            progress_start = progress_bar.get_left() + RIGHT*0.07
            progress_end = progress_bar.get_right() + LEFT*0.07
            progress_dot = Dot(radius=0.07, color="#F5F1E8").move_to(progress_start)
            self.add(progress_dot)
            elapsed = 0.0
            flow_dot = None
            timeline_dot = None
            if has_graph:
                graph_ids = list(cards.graph_node_ids)
                edge_refs = list(group[3].graph_edge_refs)
                node_map = {node_id: card for node_id, card in zip(graph_ids, list(cards))}
                events = visual_event_schedule(chapter, alignment_segments, chapter_start, seconds, edge_refs)
                pulse_count = max(2, min(8, int(hold / 5)))
                for pulse_index in range(pulse_count):
                    events.append({"kind": "pulse", "index": pulse_index,
                                   "time": hold * (pulse_index + 1) / (pulse_count + 1),
                                   "order": len(events) + pulse_index})
                events.sort(key=lambda event: (event["time"], event["order"]))
                animation_time = min(0.34, max(0.08, hold / max(12, 2 * len(events))))
                visible_nodes = set()
                visible_edges = set()
                last_edge = None
                for event in events:
                    scheduled = min(max(0.0, event["time"]), max(0.0, hold-animation_time))
                    if scheduled > elapsed:
                        self.wait(scheduled-elapsed)
                        elapsed = scheduled
                    progress_target = progress_start + (progress_end-progress_start) * min(1.0, scheduled/max(0.01, hold))
                    event_kind = event["kind"]
                    if event_kind == "node":
                        node_index = event["index"]
                        if node_index < len(graph_ids):
                            node_id = graph_ids[node_index]
                            card = node_map.get(node_id)
                            if card is not None and node_id not in visible_nodes:
                                self.play(FadeIn(card, shift=UP*0.11), progress_dot.animate.move_to(progress_target),
                                          run_time=animation_time)
                                elapsed += animation_time
                                visible_nodes.add(node_id)
                    elif event_kind == "edge":
                        edge_index = event["index"]
                        if edge_index < len(edge_refs) and edge_index < len(group[3]):
                            edge = edge_refs[edge_index]
                            arrow = group[3][edge_index]
                            source, target_id = str(edge["from"]), str(edge["to"])
                            missing = [node_map[n] for n in (source, target_id)
                                       if n in node_map and n not in visible_nodes]
                            self.play(*[FadeIn(card, shift=UP*0.11) for card in missing], Create(arrow),
                                      progress_dot.animate.move_to(progress_target), run_time=animation_time)
                            elapsed += animation_time
                            visible_nodes.update(n for n in (source, target_id) if n in node_map)
                            visible_edges.add(edge_index)
                            last_edge = edge_index
                            packet = Dot(radius=0.12, color="#F5F1E8", stroke_color=chapter_accent,
                                         stroke_width=2.5).move_to(arrow.get_start())
                            self.add(packet)
                            focus_card = node_map.get(target_id)
                            animations = [MoveAlongPath(packet, arrow), progress_dot.animate.move_to(progress_target)]
                            if focus_card is not None:
                                animations.append(Circumscribe(focus_card[0], color=chapter_accent, time_width=0.5))
                            self.play(*animations, run_time=animation_time, rate_func=linear)
                            self.remove(packet)
                            elapsed += animation_time
                    else:
                        active_ids = [node_id for node_id in graph_ids if node_id in visible_nodes]
                        if active_ids:
                            active_id = active_ids[event["index"] % len(active_ids)]
                            active_card = node_map[active_id]
                            animations = [Circumscribe(active_card[0], color=chapter_accent, time_width=0.5),
                                          progress_dot.animate.move_to(progress_target)]
                            if visible_edges:
                                edge_index = sorted(visible_edges)[event["index"] % len(visible_edges)]
                                arrow = group[3][edge_index]
                                packet = Dot(radius=0.10, color="#F5F1E8", stroke_color=chapter_accent,
                                             stroke_width=2.0).move_to(arrow.get_start())
                                self.add(packet)
                                animations.append(MoveAlongPath(packet, arrow))
                                self.play(*animations, run_time=animation_time, rate_func=linear)
                                self.remove(packet)
                            else:
                                self.play(*animations, run_time=animation_time)
                            elapsed += animation_time
                if hold-elapsed > 0.001:
                    self.wait(hold-elapsed)
            else:
                beat_items = [item for item in cards if not isinstance(item, Dot)]
                interval = min(4.7, max(3.2, hold / max(1, len(beat_items)*1.5)))
                beats = max(1, int((hold + interval - 1e-6) / interval))
                if kind == "timeline" and len(group[3]):
                    timeline_dot = Dot(radius=0.12, color="#F5F1E8", stroke_color=chapter_accent,
                                       stroke_width=2.5).move_to(group[3][0].get_start())
                    self.add(timeline_dot)
                for beat in range(beats):
                    beat_duration = min(interval, hold-elapsed)
                    pulse = min(0.55, max(0.02, beat_duration))
                    x = (beat+1) / beats
                    target = progress_start + (progress_end-progress_start)*x
                    animations = [progress_dot.animate.move_to(target)]
                    if beat_items:
                        animations.append(Indicate(beat_items[beat % len(beat_items)], color=chapter_accent, scale_factor=1.07))
                    if timeline_dot is not None:
                        animations.append(timeline_dot.animate.move_to(group[3][0].point_from_proportion(x)))
                    self.play(*animations, run_time=pulse, rate_func=linear)
                    elapsed += pulse
                    pause = min(max(0.0, hold-elapsed), beat_duration-pulse)
                    if pause:
                        self.wait(pause)
                        elapsed += pause
                if hold-elapsed > 0.001:
                    self.wait(hold-elapsed)
            self.remove(progress_dot)
            if flow_dot is not None:
                self.remove(flow_dot)
            if timeline_dot is not None:
                self.remove(timeline_dot)
            if index < len(chapters):
                outro = [FadeOut(group)]
                if background is not None and scrim is not None:
                    background.clear_updaters()
                    outro.extend([FadeOut(background), FadeOut(scrim)])
                self.play(*outro, run_time=0.22)
            chapter_start += seconds

    def chapter_visual(self, chapter, index, total, vertical, header_bottom, footer_y, cinematic=False):
        title = Text(str(chapter.get("title", f"Chapter {index}")), font="Arial", font_size=23 if vertical else 27, weight=BOLD, color="#F5F1E8")
        title_y = header_bottom - (0.84 if cinematic else 0.58)
        title.scale_to_fit_width(config.frame_width-0.95).move_to([0, title_y, 0])
        kind = str(chapter.get("visual_kind", "concept")).lower()
        labels = [str(x) for x in (chapter.get("visual_labels") or [])[:8]]
        tracks = chapter.get("visual_tracks") or []
        if len(labels) < 2:
            labels = [str(chapter.get("visual_description", "Key idea"))[:28], "Trade-off"]
        visual_desc = textwrap.fill(str(chapter.get("visual_description", "")), width=52 if vertical else 92, break_long_words=False)[:240]
        accent = ["#F47A1F", "#74D6B0", "#9CB8FF", "#C2A3F6"][index % 4]
        panel_width = config.frame_width - 0.72
        panel_height = 7.35 if vertical else 4.65
        panel_y = -0.05 if vertical else -0.08
        panel = RoundedRectangle(width=panel_width, height=panel_height, corner_radius=0.22, stroke_color="#2A3D53", stroke_width=1.2)
        # On cinematic scenes, let the artwork remain the main canvas. The
        # diagram reads as a translucent HUD over the scene rather than a
        # full-screen classroom card; node labels stay opaque for legibility.
        panel.set_fill("#111E2D", opacity=0.24 if cinematic else 0.98).move_to([0, panel_y, 0])
        if cinematic:
            panel.set_stroke(opacity=0.34, width=1.0)
        # A low contrast angled layer echoes the route and product UI from the reference.
        motif = Polygon([-panel_width/2+0.2, -2.15, 0], [-0.3, panel_y-0.28, 0], [panel_width/2-0.15, 1.72, 0], [1.8, panel_y+1.55, 0], color="#263B53")
        motif.set_fill("#1A2B40", opacity=0.08 if cinematic else 0.42).set_stroke(width=0)
        panel_group = VGroup(motif, panel)
        cards = VGroup()
        arrows = VGroup()
        graph_node_ids = []
        edge_refs = []
        desc = Paragraph(*visual_desc.splitlines(), font="Arial", font_size=12 if vertical else 13, color="#AFBBC8", alignment="center", line_spacing=0.82)
        desc.scale_to_fit_width(panel_width-0.7).move_to([0, panel_y-panel_height/2+0.48, 0])
        content_y = panel_y + (0.45 if vertical else 0.32)
        content_limit = panel_height - 1.65

        def make_card(label, number, width, height=0.76, font_size=15):
            box = RoundedRectangle(width=width, height=height, corner_radius=0.16, stroke_color="#435A70", stroke_width=1.2)
            box.set_fill("#17283A", opacity=1)
            accent_bar = RoundedRectangle(width=0.07, height=height*0.58, corner_radius=0.035, stroke_width=0, fill_color=accent, fill_opacity=1)
            accent_bar.move_to(box.get_left()+RIGHT*0.18)
            no = Text(str(number).zfill(2), font="Arial", font_size=11, weight=BOLD, color=accent)
            no.move_to(box.get_left()+RIGHT*0.5)
            text = Text(label, font="Arial", font_size=font_size, weight=MEDIUM, color="#F5F1E8")
            # Fit labels inside the card on both axes. Applying width and height
            # fits sequentially can enlarge text after the first fit and cause
            # long labels to spill outside their cards.
            fit_scale = min((width-2.1) / text.width, (height*0.50) / text.height)
            text.scale(fit_scale)
            text.move_to(box.get_center()+RIGHT*0.45)
            return VGroup(box, accent_bar, no, text)

        graph_nodes = chapter.get("visual_nodes") or []
        graph_edges = chapter.get("visual_edges") or []
        if kind in ("concept", "flow", "sequence", "hook", "tradeoff"):
            # Fallback diagrams are generated from the chapter labels, never from
            # topic-specific assumptions embedded in the renderer.
            if len(graph_nodes) < 2:
                graph_nodes = [
                    {"id": f"n{j}", "label": label, "kind": "component",
                     "stage": min(3, round(j * 3 / max(1, len(labels)-1))),
                     "lane": (-1 if j % 3 == 0 else 0 if j % 3 == 1 else 1)}
                    for j, label in enumerate(labels[:6])
                ]
                graph_edges = [{"from": a["id"], "to": b["id"], "label": "data"}
                               for a, b in zip(graph_nodes, graph_nodes[1:])]
        if kind in ("concept", "flow", "sequence", "hook", "tradeoff") and len(graph_nodes) >= 2:
            graph_nodes = graph_nodes[:8]
            graph_node_ids = [str(node.get("id")) for node in graph_nodes]
            node_map = {str(node.get("id")): node for node in graph_nodes}
            stage_levels = sorted({max(0, min(3, int(node.get("stage", 0)))) for node in graph_nodes})
            lane_gap = 1.85 if vertical else 1.0
            node_width = min(2.62, max(1.78, (panel_width-1.0)/max(1, len(stage_levels))-0.38))
            node_height = 1.22 if vertical else 1.0
            x_extent = min(3.0, (panel_width-node_width)/2-0.12)
            x_values = np.linspace(-x_extent, x_extent, len(stage_levels)) if len(stage_levels) > 1 else [0.0]
            stage_x = {stage: float(value) for stage, value in zip(stage_levels, x_values)}
            duplicate_groups = {}
            for node in graph_nodes:
                stage = max(0, min(3, int(node.get("stage", 0))))
                lane = max(-1, min(1, int(node.get("lane", 0))))
                duplicate_groups.setdefault((stage, lane), []).append(str(node.get("id")))
            positions = {}
            for node in graph_nodes:
                stage = max(0, min(3, int(node.get("stage", 0))))
                lane = max(-1, min(1, int(node.get("lane", 0))))
                same_slot = duplicate_groups[(stage, lane)]
                duplicate_offset = (same_slot.index(str(node.get("id"))) - (len(same_slot)-1)/2) * 0.56
                x = stage_x[stage]
                y = content_y + lane*lane_gap + duplicate_offset
                positions[str(node.get("id"))] = [x, y, 0]
            for edge_index, edge in enumerate(graph_edges[:10]):
                source, target = str(edge.get("from", "")), str(edge.get("to", ""))
                if source not in positions or target not in positions:
                    continue
                start, end = positions[source], positions[target]
                vector = np.array(end) - np.array(start)
                if np.linalg.norm(vector) < 0.1:
                    continue
                arrow = Arrow(start, end, buff=node_width*0.48, color="#6FC9E8",
                              stroke_width=2.6, max_tip_length_to_length_ratio=0.12)
                arrows.add(arrow)
                edge_refs.append({"from": source, "to": target, "label": str(edge.get("label", ""))})
                payload = str(edge.get("label", ""))[:24].strip()
                if payload:
                    mid = (np.array(start)+np.array(end))/2
                    offset = (0.78 if edge_index % 2 == 0 else -0.78) if abs(start[1]-end[1]) < 0.2 else (0.34 if edge_index % 2 == 0 else -0.34)
                    tag = Text(payload[:16], font="Arial", font_size=9 if vertical else 10,
                               weight=BOLD, color="#BDE7F4")
                    tag.scale_to_fit_width(1.18 if vertical else 1.45)
                    tag_box = RoundedRectangle(width=tag.width+0.12, height=tag.height+0.08,
                                               corner_radius=0.05, stroke_width=0,
                                               fill_color="#102235", fill_opacity=0.96)
                    tag_box.move_to(mid+UP*offset)
                    tag.move_to(tag_box)
                    panel_group.add(VGroup(tag_box, tag))
            node_cards = []
            for node in graph_nodes[:8]:
                node_id = str(node.get("id"))
                kind_label = str(node.get("kind", "component")).replace("_", " ").upper()[:11]
                pos = positions[node_id]
                shell = RoundedRectangle(width=node_width, height=node_height, corner_radius=0.15,
                                         stroke_color="#5A7793", stroke_width=1.25)
                shell.set_fill("#172A3E", opacity=1).move_to(pos)
                kind_text = Text(kind_label, font="Arial", font_size=10 if vertical else 11,
                                 weight=BOLD, color=accent).move_to(np.array(pos)+UP*0.29)
                label_text = Text(textwrap.fill(str(node.get("label", "Component")), width=16 if vertical else 22,
                                                break_long_words=False), font="Arial",
                                  font_size=14 if vertical else 15, weight=MEDIUM, color="#F5F1E8",
                                  line_spacing=0.82)
                fit = min((node_width-0.34)/label_text.width, 0.72/label_text.height)
                label_text.scale(fit).move_to(np.array(pos)+DOWN*0.22)
                node_cards.append(VGroup(shell, kind_text, label_text))
            cards = VGroup(*node_cards)
        elif kind == "sequence" and tracks:
            x_positions = [-2.1, -0.5, 1.1, 2.7]
            lane_positions = [content_y+0.9, content_y-0.9]
            for lane_index, lane_y in enumerate(lane_positions):
                lane_name = str(tracks[lane_index].get("lane", f"LANE {lane_index+1}"))
                lane_text = Text(lane_name, font="Arial", font_size=9, weight=BOLD, color="#9AABBC")
                lane_text.scale_to_fit_width(0.82).move_to([-3.48, lane_y, 0])
                panel_group.add(lane_text)
                lane_line = Line([-2.9, lane_y, 0], [3.52, lane_y, 0], color="#294054", stroke_width=1.2)
                panel_group.add(lane_line)
            for tick, x in enumerate(x_positions, start=1):
                panel_group.add(Line([x, content_y-1.38, 0], [x, content_y+1.38, 0], color="#23384C", stroke_width=0.9))
                tick_label = Text(f"T{tick}", font="Arial", font_size=9, weight=BOLD, color="#7F93A8")
                tick_label.move_to([x, content_y+1.62, 0])
                panel_group.add(tick_label)
            time_arrow = Arrow([-2.7, content_y, 0], [3.45, content_y, 0], buff=0,
                               color=accent, stroke_width=1.8, max_tip_length_to_length_ratio=0.04)
            arrows.add(time_arrow)
            event_cards = []
            events = []
            for lane_index, track in enumerate(tracks[:2]):
                for event in track.get("events", []):
                    events.append((int(event.get("step", 0)), lane_index, str(event.get("label", "Event"))))
            for step, lane_index, label in sorted(events):
                step = max(0, min(step, len(x_positions)-1))
                lane_y = lane_positions[lane_index]
                box = RoundedRectangle(width=1.47, height=0.72, corner_radius=0.12,
                                       stroke_color="#435A70", stroke_width=1.1).set_fill("#17283A", opacity=1)
                bar = RoundedRectangle(width=0.055, height=0.42, corner_radius=0.025,
                                       stroke_width=0, fill_color=accent, fill_opacity=1)
                bar.move_to(box.get_left()+RIGHT*0.13)
                event_text = Text(textwrap.fill(label, width=13, break_long_words=False),
                                  font="Arial", font_size=10, weight=MEDIUM, color="#F5F1E8", line_spacing=0.78)
                event_scale = min(0.86/event_text.width, 0.48/event_text.height)
                event_text.scale(event_scale).move_to([0.13, 0, 0])
                event_card = VGroup(box, bar, event_text).move_to([x_positions[step], lane_y, 0])
                event_cards.append(event_card)
            cards = VGroup(*event_cards)
        elif kind in ("flow", "sequence", "hook"):
            nodes = [make_card(label, j+1, panel_width-1.0, 0.78 if vertical else 0.7, 14 if vertical else 16) for j,label in enumerate(labels[:5])]
            cards = VGroup(*nodes).arrange(DOWN, buff=0.18).move_to([0, content_y, 0])
            for a, b in zip(nodes, nodes[1:]):
                arrow = Arrow(a.get_bottom()+DOWN*0.01, b.get_top()+UP*0.01, buff=0.02, color=accent, stroke_width=2.1, max_tip_length_to_length_ratio=0.2)
                arrows.add(arrow)
        elif kind == "comparison" and len(labels) >= 4:
            tile_width = (panel_width - 1.45) / 2
            tile_height = 0.98 if vertical else 0.88
            positions = [(-tile_width/2-0.18, content_y+0.85),
                         (tile_width/2+0.18, content_y+0.85),
                         (-tile_width/2-0.18, content_y-0.72),
                         (tile_width/2+0.18, content_y-0.72)]
            tiles = []
            for j, label in enumerate(labels[:4]):
                tile = RoundedRectangle(width=tile_width, height=tile_height, corner_radius=0.16,
                                        stroke_color="#435A70", stroke_width=1.2).set_fill("#17283A", opacity=1)
                stripe = RoundedRectangle(width=0.07, height=tile_height*0.58, corner_radius=0.035,
                                          stroke_width=0, fill_color=accent, fill_opacity=1)
                stripe.move_to(tile.get_left()+RIGHT*0.2)
                tile_label = Text(textwrap.fill(label, width=17, break_long_words=False),
                                  font="Arial", font_size=12 if vertical else 14,
                                  weight=MEDIUM, color="#F5F1E8", line_spacing=0.78)
                scale = min((tile_width-0.72)/tile_label.width, (tile_height*0.68)/tile_label.height)
                tile_label.scale(scale).move_to(tile.get_center()+RIGHT*0.18)
                tile = VGroup(tile, stripe, tile_label)
                tile.move_to([positions[j][0], positions[j][1], 0])
                tiles.append(tile)
            cards = VGroup(*tiles)
        elif kind in ("comparison", "tradeoff"):
            rows = [make_card(label, j+1, panel_width-1.0, 0.73 if vertical else 0.66, 13 if vertical else 15) for j,label in enumerate(labels[:5])]
            cards = VGroup(*rows).arrange(DOWN, buff=0.14).move_to([0, content_y, 0])
        elif kind == "timeline":
            rows = [make_card(label, j+1, panel_width-1.25, 0.72 if vertical else 0.64, 13 if vertical else 15) for j,label in enumerate(labels[:5])]
            cards = VGroup(*rows).arrange(DOWN, buff=0.15).move_to([0.18, content_y, 0])
            spine_x = cards.get_left()[0]-0.28
            spine = Line([spine_x, cards.get_top()[1]-0.08, 0], [spine_x, cards.get_bottom()[1]+0.08, 0], color="#385269", stroke_width=2)
            arrows.add(spine)
            for row in rows:
                dot = Dot(radius=0.07, color=accent).move_to([spine_x, row.get_center()[1], 0])
                cards.add(dot)
        elif kind == "code":
            snippet = visual_desc if "\n" in visual_desc else "\n".join(labels[:5])
            code = Code(code=snippet, language="python", font="Monospace", font_size=15 if vertical else 18, background="window", insert_line_no=True, line_no_from=1, style="monokai")
            code.scale_to_fit_width(panel_width-0.8).move_to([0,content_y,0])
            cards=VGroup(code)
        elif kind == "concept":
            nodes = [make_card(label, j+1, panel_width-1.0, 0.78, 14) for j,label in enumerate(labels[:5])]
            cards = VGroup(*nodes).arrange(DOWN, buff=0.18).move_to([0, content_y, 0])
        elif kind == "recap":
            rows = []
            for j,label in enumerate(labels[:6]):
                check = RoundedRectangle(width=0.34, height=0.34, corner_radius=0.08, stroke_color=accent, stroke_width=1.3).set_fill("#17283A", opacity=1)
                text = Text(label, font="Arial", font_size=14 if vertical else 17, color="#F5F1E8").scale_to_fit_width(panel_width-1.75)
                rows.append(VGroup(check, text).arrange(RIGHT, buff=0.28))
            cards = VGroup(*rows).arrange(DOWN, aligned_edge=LEFT, buff=0.24).move_to([0, content_y, 0])
        else:
            rows = [make_card(label, j+1, panel_width-1.0, 0.76 if vertical else 0.68, 14 if vertical else 16) for j,label in enumerate(labels[:5])]
            cards = VGroup(*rows).arrange(DOWN, buff=0.17).move_to([0, content_y, 0])

        if cards.height > content_limit and not graph_node_ids:
            cards.scale_to_fit_height(content_limit)
            cards.move_to([0, content_y, 0])
        if desc.height > 0.7:
            desc.scale_to_fit_height(0.62).move_to([0, panel_y-panel_height/2+0.48, 0])
        if kind in ("concept", "flow", "sequence", "hook", "tradeoff") and len(graph_nodes) >= 2:
            # Captions already carry the explanation; keep the diagram clear of
            # redundant template text so the moving system map owns the frame.
            desc = Text("", font="Arial", font_size=1)
        progress = VGroup()
        segment_width = (config.frame_width-1.1)/total
        for j in range(total):
            color = "#F47A1F" if j == index-1 else "#73D4B1" if j < index-1 else "#29394C"
            segment = RoundedRectangle(width=segment_width-0.06, height=0.07, corner_radius=0.03, stroke_width=0, fill_color=color, fill_opacity=1)
            segment.move_to([-config.frame_width/2+0.55+segment_width*(j+0.5), footer_y+0.3, 0])
            progress.add(segment)
        chapter_no = Text(f"FIELD NOTES  /  {index:02d}", font="Arial", font_size=10, weight=BOLD, color="#9AABBC").move_to([0, footer_y+0.05, 0])
        footer = VGroup(progress, chapter_no)
        if graph_node_ids:
            cards.graph_node_ids = graph_node_ids
            arrows.graph_edge_refs = edge_refs
        return VGroup(title, panel_group, cards, arrows, desc, footer)


class UberPostgresMySQLPrototype(MovingCameraScene):
    """Narration-led, animated database migration explainer prototype.

    The five scene beats are intentionally authored for one review prototype;
    the reusable visual primitives (row, index, link, packet, activation) are
    suitable for later topic templates after the user approves this direction.
    """

    BG = "#07111F"
    PANEL = "#0D1B2B"
    PANEL_HI = "#13283D"
    CYAN = "#4FE2F5"
    BLUE = "#73A7FF"
    AMBER = "#FFB454"
    MUTED = "#8198B0"
    WHITE = "#F3F7FB"
    RED = "#FF657A"

    def construct(self):
        package = json.loads(Path(os.environ["SDE_LESSON_PACKAGE"]).read_text(encoding="utf-8"))
        lesson = package.get("script_package", package)
        chapters = lesson["chapters"]
        durations = json.loads(os.environ["SDE_LESSON_DURATIONS"])
        self.camera.background_color = self.BG
        self.camera.frame.save_state()
        self._add_ambient_grid()
        brand = Text("SDE SWITCH ROOM", font="Arial", font_size=13, weight=BOLD, color=self.MUTED)
        brand.to_corner(UL, buff=0.42)
        mark = Circle(radius=0.055, stroke_width=0, fill_color=self.CYAN, fill_opacity=1).next_to(brand, LEFT, buff=0.12)
        self.add(brand, mark)
        active = []
        phases = ["hook", "postgres", "replication", "innodb", "tradeoff"]
        loops = []
        for i, (chapter, seconds) in enumerate(zip(chapters, durations)):
            if active:
                self.play(*[FadeOut(m) for m in active], Restore(self.camera.frame), run_time=0.42)
                active = []
            start = self.time
            phase = str(chapter.get("prototype_phase", phases[min(i, len(phases)-1)]))
            title = Text(str(chapter.get("title", "System design")), font="Arial", font_size=24,
                         weight=BOLD, color=self.WHITE)
            title.scale(min(1.0, 8.05/title.width)).move_to([0, 6.55, 0])
            rule = Line([-4.0, 5.96, 0], [4.0, 5.96, 0], color="#1E3851", stroke_width=1.25)
            section = Text(f"{i+1:02d}  /  {len(chapters):02d}", font="Arial", font_size=11,
                           weight=BOLD, color=self.CYAN).to_corner(UR, buff=0.42)
            self.play(FadeIn(title, shift=DOWN*0.12), Create(rule), FadeIn(section), run_time=0.42)
            active.extend([title, rule, section])
            if phase == "hook":
                loops = self._scene_hook(active)
            elif phase == "postgres":
                loops = self._scene_postgres(active)
            elif phase == "replication":
                loops = self._scene_replication(active)
            elif phase == "innodb":
                loops = self._scene_innodb(active)
            else:
                loops = self._scene_tradeoff(active)
            # Keep a purposeful signal moving while its point is being narrated.
            loop_index = 0
            while self.time - start < seconds - 1.45 and loops:
                path, target, color = loops[loop_index % len(loops)]
                self._send(path, target, color, active, run_time=1.25)
                loop_index += 1
            remaining = seconds - (self.time - start)
            if remaining > 0.02:
                self.wait(remaining)
        if active:
            self.play(*[FadeOut(m) for m in active], run_time=0.35)

    def _add_ambient_grid(self):
        grid = VGroup()
        for x in np.arange(-4.4, 4.5, 0.72):
            grid.add(Line([x, -7.7, 0], [x, 7.7, 0], color="#142439", stroke_width=0.45))
        for y in np.arange(-7.2, 7.3, 0.72):
            grid.add(Line([-4.4, y, 0], [4.4, y, 0], color="#142439", stroke_width=0.45))
        grid.set_opacity(0.24)
        self.add(grid)
        # A fine edge glow gives the dark scene a consistent frame without a card.
        frame = RoundedRectangle(width=8.66, height=15.55, corner_radius=0.22,
                                 stroke_color="#23405B", stroke_width=1.0).set_fill(opacity=0)
        self.add(frame)

    def _keep(self, group, mob, run_time=0.35, shift=UP*0.05):
        self.play(FadeIn(mob, shift=shift), run_time=run_time)
        group.append(mob)
        return mob

    def _chip(self, text, x, y, color=None, width=2.0, font_size=13):
        color = color or self.CYAN
        box = RoundedRectangle(width=width, height=0.48, corner_radius=0.16,
                               stroke_color=color, stroke_width=1.0).set_fill(self.PANEL, opacity=0.94)
        label = Text(text, font="Arial", font_size=font_size, weight=BOLD, color=color)
        label.scale(min(1.0, (width-0.24)/label.width)).move_to(box)
        return VGroup(box, label).move_to([x, y, 0])

    def _card(self, title, body, x, y, width=2.55, height=1.12,
              accent=None, icon=None, body_size=17):
        accent = accent or self.BLUE
        shell = RoundedRectangle(width=width, height=height, corner_radius=0.16,
                                 stroke_color="#41617C", stroke_width=1.15)
        shell.set_fill(self.PANEL_HI, opacity=0.97).move_to([x, y, 0])
        bar = RoundedRectangle(width=0.055, height=height*0.68, corner_radius=0.025,
                               stroke_width=0, fill_color=accent, fill_opacity=1)
        bar.move_to(shell.get_left()+RIGHT*0.15)
        head = Text(title.upper(), font="Arial", font_size=10, weight=BOLD, color=accent)
        head.scale(min(1.0, (width-0.44)/head.width)).move_to([x+0.10, y+0.23, 0])
        text = Text(body, font="Arial", font_size=body_size, weight=MEDIUM, color=self.WHITE,
                    line_spacing=0.84)
        text.scale(min(1.0, (width-0.38)/text.width, (height*0.52)/text.height))
        text.move_to([x+0.07, y-0.13, 0])
        g = VGroup(shell, bar, head, text)
        if icon:
            icon.move_to([x-width/2+0.34, y+height/2-0.24, 0])
            g.add(icon)
        return g

    def _row(self, values, x, y, width=5.8, height=0.76, accent=None, label="USER 42"):
        accent = accent or self.CYAN
        box = RoundedRectangle(width=width, height=height, corner_radius=0.14,
                               stroke_color="#52718D", stroke_width=1.15).set_fill(self.PANEL_HI, opacity=0.98)
        box.move_to([x, y, 0])
        label_mob = Text(label, font="Arial", font_size=10, weight=BOLD, color=self.MUTED)
        label_mob.move_to([x, y+height/2+0.12, 0])
        cells = VGroup()
        value_mobs = []
        col_width = (width-0.4)/len(values)
        for j, (field, value) in enumerate(values):
            cx = x-width/2+0.2+col_width*(j+0.5)
            if j:
                cells.add(Line([cx-col_width/2, y-height/2+0.08, 0], [cx-col_width/2, y+height/2-0.06, 0],
                               color="#2C465F", stroke_width=1))
            field_m = Text(field.upper(), font="Arial", font_size=8, weight=BOLD, color=self.MUTED)
            field_m.move_to([cx, y+0.1, 0])
            val_m = Text(str(value), font="Arial", font_size=15, weight=BOLD, color=self.WHITE)
            val_m.scale(min(1.0, (col_width-0.1)/val_m.width)).move_to([cx, y-0.15, 0])
            cells.add(field_m, val_m)
            value_mobs.append(val_m)
        group = VGroup(box, label_mob, cells)
        return group, value_mobs

    def _edge(self, start, end, color=None, curve=0.0):
        color = color or self.CYAN
        if curve:
            path = CurvedArrow(start, end, angle=curve, color=color, stroke_width=2.1,
                               tip_length=0.15)
        else:
            path = Arrow(start, end, buff=0.06, color=color, stroke_width=2.1,
                         max_tip_length_to_length_ratio=0.12, tip_length=0.15)
        return path

    def _send(self, path, target, color=None, active=None, run_time=1.1):
        color = color or self.CYAN
        glow = Dot(radius=0.17, color=color).set_opacity(0.22).move_to(path.get_start())
        packet = Dot(radius=0.065, color=self.WHITE).move_to(path.get_start())
        ring = SurroundingRectangle(target, color=color, buff=0.09, corner_radius=0.12,
                                    stroke_width=2.4).set_fill(opacity=0)
        self.add(glow, packet)
        self.play(MoveAlongPath(glow, path), MoveAlongPath(packet, path),
                  Create(ring),
                  run_time=run_time, rate_func=smooth)
        self.play(FadeOut(ring), run_time=0.18)
        self.remove(glow, packet, ring)

    def _tree(self, name, x, y, accent=None, scale=1.0):
        accent = accent or self.BLUE
        root = RoundedRectangle(width=1.10*scale, height=0.38*scale, corner_radius=0.08,
                                stroke_color=accent, stroke_width=1.25).set_fill(self.PANEL_HI, opacity=1)
        root.move_to([x, y+0.60*scale, 0])
        left = RoundedRectangle(width=1.00*scale, height=0.42*scale, corner_radius=0.08,
                                stroke_color="#40617F", stroke_width=1.1).set_fill(self.PANEL, opacity=1)
        right = left.copy()
        left.move_to([x-0.62*scale, y-0.10*scale, 0])
        right.move_to([x+0.62*scale, y-0.10*scale, 0])
        branches = VGroup(
            Line(root.get_bottom()+LEFT*0.16*scale, left.get_top()+RIGHT*0.20*scale, color=accent, stroke_width=1.4),
            Line(root.get_bottom()+RIGHT*0.16*scale, right.get_top()+LEFT*0.20*scale, color=accent, stroke_width=1.4),
        )
        key = Text(name, font="Arial", font_size=9*scale, weight=BOLD, color=self.WHITE)
        key.scale(min(1.0, (0.90*scale)/key.width)).move_to(root)
        leaf1 = Text("key →", font="Arial", font_size=7.5*scale, color=self.MUTED).move_to(left)
        leaf2 = Text("value", font="Arial", font_size=7.5*scale, color=self.MUTED).move_to(right)
        return VGroup(branches, root, left, right, key, leaf1, leaf2), (left, right)

    def _badge(self, text, x, y, color=None, width=3.0):
        color = color or self.AMBER
        box = RoundedRectangle(width=width, height=0.52, corner_radius=0.17,
                               stroke_color=color, stroke_width=1.0).set_fill("#101D2B", opacity=0.98)
        txt = Text(text, font="Arial", font_size=12, weight=BOLD, color=color)
        txt.scale(min(1.0, (width-0.24)/txt.width)).move_to(box)
        return VGroup(box, txt).move_to([x, y, 0])

    def _scene_hook(self, active):
        prompt = self._chip("ONE LOGICAL UPDATE", 0, 4.72, self.AMBER, width=3.15, font_size=13)
        self._keep(active, prompt)
        row, vals = self._row([("id", "42"), ("name", "Ada"), ("birth_year", "1815"), ("city", "Delhi")],
                              0, 2.55, width=7.25, height=1.0, accent=self.CYAN)
        self._keep(active, row, run_time=0.55, shift=UP*0.12)
        highlight = SurroundingRectangle(vals[2], color=self.AMBER, buff=0.08, corner_radius=0.05, stroke_width=2)
        self._keep(active, highlight, run_time=0.25, shift=ORIGIN)
        edit = self._badge("1815  →  1816", 0, 0.92, self.AMBER, width=3.4)
        self._keep(active, edit)
        spark = VGroup(*[Line([0, 0, 0], [0, 0.24, 0], color=self.AMBER, stroke_width=2).rotate(k*TAU/8).shift(vals[2].get_center()) for k in range(8)])
        self._keep(active, spark, run_time=0.2, shift=ORIGIN)
        self.play(Circumscribe(edit, color=self.AMBER, time_width=0.45), run_time=0.8)
        result = self._card("Storage work", "row + index records + WAL", 0, -1.45,
                            width=5.0, height=1.0, accent=self.RED, body_size=16)
        self._keep(active, result, run_time=0.35)
        path = self._edge(vals[2].get_bottom(), result.get_top(), self.RED, curve=0.2)
        self.play(Create(path), run_time=0.5)
        active.append(path)
        self._send(path, result, self.RED, active, run_time=0.8)
        return [(path, result, self.RED)]

    def _scene_postgres(self, active):
        tag = self._chip("POSTGRES  ·  MVCC HEAP", 0, 4.62, self.BLUE, width=4.0)
        self._keep(active, tag)
        heap_shell = RoundedRectangle(width=7.0, height=2.34, corner_radius=0.18,
                                      stroke_color="#41617C", stroke_width=1.2).set_fill("#0B1928", opacity=0.94)
        heap_shell.move_to([0, 2.55, 0])
        heap_label = Text("HEAP PAGE  /  TUPLE VERSIONS", font="Arial", font_size=11, weight=BOLD, color=self.MUTED)
        heap_label.move_to([0, 3.48, 0])
        self._keep(active, VGroup(heap_shell, heap_label), run_time=0.4)
        old_row, _ = self._row([("id", "42"), ("name", "Ada"), ("year", "1815")], 0, 2.72, width=6.1, height=0.62, accent=self.MUTED, label="OLD VERSION · TID A")
        old_row.set_opacity(0.45)
        self._keep(active, old_row, run_time=0.35)
        new_row, _ = self._row([("id", "42"), ("name", "Ada"), ("year", "1816")], 0, 1.73, width=6.1, height=0.62, accent=self.CYAN, label="NEW VERSION · TID B")
        self._keep(active, new_row, run_time=0.45)
        root = Dot(radius=0.08, color=self.CYAN).move_to([0, 1.2, 0])
        self._keep(active, root, run_time=0.2, shift=ORIGIN)
        specs = [(-2.55, "PRIMARY KEY"), (0, "NAME INDEX"), (2.55, "YEAR INDEX")]
        paths, cards = [], []
        for x, name in specs:
            tree, leaves = self._tree(name, x, -0.12, self.BLUE, scale=0.9)
            path = self._edge(root.get_center(), tree[1].get_center()+UP*0.12, self.CYAN, curve=0.1 if x < 0 else -0.1)
            card = VGroup(tree, self._chip("TID B", x, -1.12, self.CYAN, width=1.1, font_size=10))
            cards.append(tree[1])
            self._keep(active, card, run_time=0.32)
            self.play(Create(path), run_time=0.42)
            active.append(path)
            paths.append(path)
        hot = self._badge("HOT can skip index entries when eligible", 0, -2.42, self.AMBER, width=6.3)
        hot2 = Text("No indexed column changed + page has room", font="Arial", font_size=11, color=self.MUTED)
        hot2.move_to([0, -2.86, 0])
        self._keep(active, VGroup(hot, hot2), run_time=0.32, shift=UP*0.04)
        # The indexed birth-year update follows the non-HOT path in this example.
        loop_pairs = []
        for path, card in zip(paths, cards):
            loop_pairs.append((path, card, self.CYAN))
        for path, card, color in loop_pairs:
            self._send(path, card, color, active, run_time=0.75)
        self.play(self.camera.frame.animate.scale(0.94).move_to([0, 0.55, 0]),
                  run_time=0.85, rate_func=smooth)
        return loop_pairs

    def _scene_replication(self, active):
        tag = self._chip("REPLICATION  ·  WAL", 0, 4.62, self.AMBER, width=3.4)
        self._keep(active, tag)
        source = self._card("Primary", "one row update", 0, 3.25, width=3.7, height=0.95,
                            accent=self.CYAN, body_size=16)
        self._keep(active, source, run_time=0.4)
        log_shell = RoundedRectangle(width=6.2, height=2.65, corner_radius=0.18,
                                     stroke_color="#46566E", stroke_width=1.15).set_fill(self.PANEL, opacity=0.9)
        log_shell.move_to([0, 0.65, 0])
        log_title = Text("WRITE-AHEAD LOG", font="Arial", font_size=11, weight=BOLD, color=self.MUTED).move_to([0, 1.55, 0])
        self._keep(active, VGroup(log_shell, log_title), run_time=0.35)
        entries = ["new heap tuple", "primary index entry", "name index entry", "year index entry"]
        blocks = []
        for i, entry in enumerate(entries):
            y = 1.05 - i*0.58
            block = self._card(f"LOG 0{i+1}", entry, -0.32, y, width=4.85, height=0.48,
                               accent=self.AMBER if i else self.BLUE, body_size=11)
            blocks.append(block)
            self._keep(active, block, run_time=0.22, shift=RIGHT*0.12)
        replica = self._card("Replica", "replay the log", 0, -2.15, width=3.7, height=0.95,
                             accent=self.CYAN, body_size=16)
        self._keep(active, replica, run_time=0.38)
        spine = Line([0, 2.74, 0], [0, -1.52, 0], color=self.CYAN, stroke_width=2.1)
        self.play(Create(spine), run_time=0.45)
        active.append(spine)
        for block in blocks:
            path = Arrow(block.get_bottom(), replica.get_top(), color=self.CYAN,
                         stroke_width=1.4, buff=0.08, tip_length=0.12)
            self.play(Create(path), run_time=0.18)
            active.append(path)
            self._send(path, replica, self.CYAN, active, run_time=0.58)
        note = Text("Physical change stream can amplify one logical edit", font="Arial", font_size=14,
                    color=self.WHITE)
        note.scale(min(1.0, 7.3/note.width)).move_to([0, -3.22, 0])
        self._keep(active, note, run_time=0.3)
        return [(spine, replica, self.CYAN)]

    def _scene_innodb(self, active):
        tag = self._chip("MYSQL  ·  INNODB", 0, 4.62, self.CYAN, width=3.3)
        self._keep(active, tag)
        cluster, leaves = self._tree("PRIMARY KEY", 0, 2.75, self.CYAN, scale=1.55)
        self._keep(active, cluster, run_time=0.55)
        row, vals = self._row([("id", "42"), ("name", "Ada"), ("year", "1816")], 0, 1.25,
                              width=4.4, height=0.7, accent=self.CYAN, label="CLUSTERED ROW")
        self._keep(active, row, run_time=0.38)
        secondary = []
        for x, name, key in [(-2.25, "NAME INDEX", "Ada"), (2.25, "YEAR INDEX", "1816")]:
            card = self._card(name, f"{key}  →  PK 42", x, -0.48, width=3.2, height=0.9,
                              accent=self.BLUE if "NAME" in name else self.AMBER, body_size=14)
            self._keep(active, card, run_time=0.32)
            path = self._edge(card.get_top(), row.get_bottom(), self.CYAN, curve=0.25 if x < 0 else -0.25)
            self.play(Create(path), run_time=0.42)
            active.append(path)
            secondary.append((card, path))
        focus = SurroundingRectangle(vals[2], color=self.AMBER, buff=0.07, stroke_width=2)
        self._keep(active, focus, run_time=0.22, shift=ORIGIN)
        changed = self._badge("update row + YEAR index", 0, -2.15, self.AMBER, width=4.5)
        self._keep(active, changed, run_time=0.3)
        extra = Text("Other secondary indexes keep their PK reference", font="Arial", font_size=13,
                     color=self.MUTED)
        extra.scale(min(1.0, 7.5/extra.width)).move_to([0, -2.8, 0])
        self._keep(active, extra, run_time=0.28)
        self._send(secondary[0][1], vals[0], self.BLUE, active, run_time=0.9)
        return [(secondary[0][1], vals[0], self.BLUE), (secondary[1][1], vals[2], self.AMBER)]

    def _scene_tradeoff(self, active):
        tag = self._chip("THE TRADE-OFF", 0, 4.62, self.AMBER, width=2.9)
        self._keep(active, tag)
        left = RoundedRectangle(width=3.65, height=5.55, corner_radius=0.22,
                                stroke_color="#39618B", stroke_width=1.35).set_fill(self.PANEL, opacity=0.91).move_to([-2.02, 0.65, 0])
        right = RoundedRectangle(width=3.65, height=5.55, corner_radius=0.22,
                                 stroke_color="#287E8B", stroke_width=1.35).set_fill(self.PANEL, opacity=0.91).move_to([2.02, 0.65, 0])
        self._keep(active, VGroup(left, right), run_time=0.42, shift=UP*0.03)
        pg = Text("POSTGRES", font="Arial", font_size=16, weight=BOLD, color=self.BLUE).move_to([-2.02, 2.8, 0])
        my = Text("INNODB", font="Arial", font_size=16, weight=BOLD, color=self.CYAN).move_to([2.02, 2.8, 0])
        self._keep(active, VGroup(pg, my), run_time=0.32)
        a1 = self._card("Write path", "new tuple; index work may fan out", -2.02, 1.5, width=2.95, height=1.18,
                        accent=self.BLUE, body_size=13)
        a2 = self._card("Read path", "index can point to tuple location", -2.02, -0.45, width=2.95, height=1.18,
                        accent=self.BLUE, body_size=13)
        b1 = self._card("Write path", "update changed row/index records", 2.02, 1.5, width=2.95, height=1.18,
                        accent=self.CYAN, body_size=13)
        b2 = self._card("Read path", "secondary key → PK → row", 2.02, -0.45, width=2.95, height=1.18,
                        accent=self.CYAN, body_size=13)
        for c in (a1, a2, b1, b2):
            self._keep(active, c, run_time=0.3)
        left_path = Arrow(a1.get_bottom(), a2.get_top(), color=self.BLUE, stroke_width=2.0,
                          buff=0.04, tip_length=0.13)
        right_path = Arrow(b1.get_bottom(), b2.get_top(), color=self.CYAN, stroke_width=2.0,
                           buff=0.04, tip_length=0.13)
        self.play(Create(left_path), Create(right_path), run_time=0.55)
        active.extend([left_path, right_path])
        caveat = self._badge("HOT reduces some Postgres update work", 0, -1.75, self.AMBER, width=6.0)
        caveat2 = Text("Uber's 2016 workload drove this choice — not a universal winner", font="Arial",
                       font_size=12, color=self.WHITE)
        caveat2.scale(min(1.0, 7.4/caveat2.width)).move_to([0, -2.4, 0])
        self._keep(active, VGroup(caveat, caveat2), run_time=0.35)
        source = Text("SOURCE  ·  UBER ENGINEERING  ·  2016", font="Arial", font_size=9,
                      weight=BOLD, color=self.MUTED).move_to([0, -3.12, 0])
        self._keep(active, source, run_time=0.24)
        # A subtle camera push focuses attention on the decision, then eases back.
        self.play(self.camera.frame.animate.scale(0.94).move_to([0, 0.3, 0]), run_time=1.1, rate_func=smooth)
        return [(left_path, a2, self.BLUE), (right_path, b2, self.CYAN)]


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] != "render":
    main()
