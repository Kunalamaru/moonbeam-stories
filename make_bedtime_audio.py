#!/usr/bin/env python3
"""
Moonbeam Tales V2 — 100% Studio-Grade Bedtime Audio Generator
Generates warm, bedtime-mastered Indian English MP3s using Microsoft Edge Neural TTS
(en-IN-NeerjaExpressiveNeural) + FFmpeg mastering for:
  1. Full-length stories (audio/01.mp3 ... audio/25.mp3, ~5-6 min each)
  2. Personalized child ritual packs (audio/profiles/<slug>/: 45s breathing, 20 affirmations, goodnight)
  3. Generic Boy & Girl studio fallback packs (audio/generic_boy/, audio/generic_girl/)
  4. audio/audio-index.json (for instant auto-detection in index.html on GitHub Pages)

Usage examples:
  python make_bedtime_audio.py --test
  python make_bedtime_audio.py
  python make_bedtime_audio.py --profiles "Tanish:boy"
  python make_bedtime_audio.py --add-profile "Aanya:girl"
  python make_bedtime_audio.py --stories-only
  python make_bedtime_audio.py --ritual-only
  python make_bedtime_audio.py --overwrite
"""

import argparse
import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import edge_tts
except ImportError:
    print("Missing package: edge-tts. Install with: pip install edge-tts imageio-ffmpeg")
    sys.exit(1)

try:
    import imageio_ffmpeg
except ImportError:
    imageio_ffmpeg = None


PRIMARY_VOICE = "en-IN-NeerjaExpressiveNeural"
FALLBACK_VOICE = "en-IN-NeerjaNeural"

STORY_RATE = "-11%"
STORY_PITCH = "-2Hz"

RITUAL_RATE = "-14%"
RITUAL_PITCH = "-3Hz"

AFFIRMATION_RATE = "-12%"
AFFIRMATION_PITCH = "-2Hz"

AUDIO_DIR = Path("audio")
MANIFEST_FILE = Path("stories_v2.json")


def find_ffmpeg() -> str:
    if imageio_ffmpeg is not None:
        try:
            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).exists():
                return exe
        except Exception:
            pass
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    raise RuntimeError("FFmpeg not found. Install with: pip install imageio-ffmpeg")


def detect_filter_script_flag(ffmpeg_exe: str) -> str:
    """FFmpeg 8/9+ replaced -filter_complex_script with -/filter_complex."""
    try:
        res = subprocess.run(
            [ffmpeg_exe, "-h", "full"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=10,
        )
        out = (res.stdout or "") + (res.stderr or "")
        if "-filter_complex_script" in out:
            return "-filter_complex_script"
    except Exception:
        pass
    return "-/filter_complex"


def slugify(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return cleaned or "child"


def pronouns_for(name: str | None, gender: str) -> dict:
    g = "girl" if gender.strip().lower().startswith("g") else "boy"
    if g == "girl":
        base = {"child": "girl", "he": "she", "his": "her", "him": "her", "himself": "herself"}
    else:
        base = {"child": "boy", "he": "he", "his": "his", "him": "him", "himself": "himself"}
    if name:
        n = name.strip()
        ns = f"{n}'" if n.lower().endswith("s") else f"{n}'s"
        base["N"] = n
        base["Ns"] = ns
    else:
        base["N"] = ""
        base["Ns"] = ""
    return base


def build_ritual_scripts(affirmations_cfg: list, name: str | None, gender: str) -> dict:
    p = pronouns_for(name, gender)
    is_named = bool(name and name.strip())

    if is_named:
        breathe_parts = [
            (f"Good evening, {p['N']}. Settle softly into your pillow, close your eyes gently, and let your shoulders relax.", 2.6),
            ("Take a slow, deep breath in through your nose... and breathe out gently like a quiet evening breeze.", 4.2),
            ("Once more, breathe in calm and peace... and breathe out the whole busy day.", 4.2),
            (f"One last soft breath in... and let your whole body grow warm, cozy, and still. Tonight's story is ready for you, {p['N']}.", 1.2),
        ]
        aff_intro = [
            (f"Now rest your head softly, {p['N']}, and listen to five gentle thoughts for your heart tonight.", 1.2)
        ]
        goodnight = [
            (f"You did so well today, {p['N']}.", 1.1),
            ("Tomorrow will bring bright new moments, and right now there is nothing left to do except rest.", 1.3),
            (f"Goodnight, sweet {p['N']}. Sleep peacefully, and have the gentlest dreams.", 1.8),
        ]
    else:
        breathe_parts = [
            (f"Good evening, dear {p['child']}. Settle softly into your pillow, close your eyes gently, and let your shoulders relax.", 2.6),
            ("Take a slow, deep breath in through your nose... and breathe out gently like a quiet evening breeze.", 4.2),
            ("Once more, breathe in calm and peace... and breathe out the whole busy day.", 4.2),
            ("One last soft breath in... and let your whole body grow warm, cozy, and still. Tonight's story is ready for you.", 1.2),
        ]
        aff_intro = [
            ("Now rest your head softly, and listen to five gentle thoughts for your heart tonight.", 1.2)
        ]
        goodnight = [
            (f"You did so well today, dear {p['child']}.", 1.1),
            ("Tomorrow will bring bright new moments, and right now there is nothing left to do except rest.", 1.3),
            ("Goodnight, little dreamer. Sleep peacefully, and have the gentlest dreams.", 1.8),
        ]

    aff_items = []
    for item in affirmations_cfg:
        template = item["named"] if is_named else item["generic"]
        line = template.format(**p)
        aff_items.append((item["id"], [(line, 0.8)]))

    return {
        "breathe_intro": (breathe_parts, RITUAL_RATE, RITUAL_PITCH),
        "aff_intro": (aff_intro, RITUAL_RATE, RITUAL_PITCH),
        "goodnight": (goodnight, RITUAL_RATE, RITUAL_PITCH),
        "affirmations": (aff_items, AFFIRMATION_RATE, AFFIRMATION_PITCH),
    }


async def synthesize_chunk(text: str, out_path: Path, voice: str, rate: str, pitch: str) -> str:
    """Synthesize a single chunk, retrying and falling back to standard Neerja if needed."""
    voices_to_try = [voice]
    if voice != FALLBACK_VOICE:
        voices_to_try.append(FALLBACK_VOICE)

    last_err = None
    for v in voices_to_try:
        for attempt in range(3):
            try:
                comm = edge_tts.Communicate(text=text, voice=v, rate=rate, pitch=pitch)
                await comm.save(str(out_path))
                if out_path.exists() and out_path.stat().st_size > 200:
                    return v
            except Exception as e:
                last_err = e
                await asyncio.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"Edge TTS failed for chunk: {last_err}")


def master_chunks_to_mp3(
    chunk_specs: list[tuple[Path, float]],
    out_mp3: Path,
    ffmpeg_exe: str,
    filter_flag: str,
    lead_silence: float = 0.45,
) -> None:
    """Join synthesized chunks with exact pauses and warm bedtime EQ/loudnorm."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = chunk_specs[0][0].parent

    inputs = []
    filter_lines = []
    concat_labels = []

    if lead_silence > 0:
        filter_lines.append(f"aevalsrc=0:c=mono:s=44100:d={lead_silence:.2f}[sil_lead]")
        concat_labels.append("[sil_lead]")

    for idx, (chunk_path, pause_after) in enumerate(chunk_specs):
        inputs.extend(["-i", str(chunk_path)])
        filter_lines.append(f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=mono[a{idx}]")
        concat_labels.append(f"[a{idx}]")
        if pause_after > 0:
            filter_lines.append(f"aevalsrc=0:c=mono:s=44100:d={pause_after:.2f}[s{idx}]")
            concat_labels.append(f"[s{idx}]")

    n_seg = len(concat_labels)
    joined = "".join(concat_labels)
    warm_chain = (
        "highpass=f=75,"
        "lowpass=f=6900,"
        "equalizer=f=220:t=q:w=1.2:g=1.4,"
        "equalizer=f=4300:t=q:w=1.5:g=-1.6,"
        "loudnorm=I=-18:TP=-2:LRA=11,"
        "afade=t=in:st=0:d=0.12"
    )
    filter_lines.append(f"{joined}concat=n={n_seg}:v=0:a=1,{warm_chain}[outa]")

    script_file = tmp_dir / "master_filter.txt"
    script_file.write_text(";\n".join(filter_lines), encoding="utf-8")

    cmd = [
        ffmpeg_exe,
        "-y",
        *inputs,
        filter_flag,
        str(script_file),
        "-map",
        "[outa]",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "96k",
        "-ar",
        "44100",
        "-ac",
        "1",
        str(out_mp3),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if res.returncode != 0:
        # Automatic fallback to the alternate filter flag if needed
        alt_flag = "-filter_complex_script" if filter_flag == "-/filter_complex" else "-/filter_complex"
        cmd_alt = [alt_flag if c == filter_flag else c for c in cmd]
        res2 = subprocess.run(cmd_alt, capture_output=True, text=True, encoding="utf-8", errors="ignore")
        if res2.returncode != 0:
            raise RuntimeError(f"FFmpeg mastering failed:\n{res.stderr[-600:]}\n{res2.stderr[-400:]}")


async def render_clip(
    parts: list[tuple[str, float]],
    out_mp3: Path,
    voice: str,
    rate: str,
    pitch: str,
    ffmpeg_exe: str,
    filter_flag: str,
    overwrite: bool = False,
    lead_silence: float = 0.4,
) -> str:
    if out_mp3.exists() and out_mp3.stat().st_size > 2048 and not overwrite:
        return voice

    with tempfile.TemporaryDirectory(prefix="moonbeam_") as td:
        tmp_dir = Path(td)
        chunk_specs = []
        active_voice = voice
        for idx, (text, pause_sec) in enumerate(parts):
            cpath = tmp_dir / f"part_{idx:03d}.mp3"
            active_voice = await synthesize_chunk(text, cpath, active_voice, rate, pitch)
            chunk_specs.append((cpath, pause_sec))
        master_chunks_to_mp3(chunk_specs, out_mp3, ffmpeg_exe, filter_flag, lead_silence=lead_silence)
        return active_voice


async def generate_story(story: dict, voice: str, ffmpeg_exe: str, filter_flag: str, overwrite: bool) -> str:
    sid = str(story["id"]).zfill(2)
    out_mp3 = AUDIO_DIR / f"{sid}.mp3"
    if out_mp3.exists() and out_mp3.stat().st_size > 15000 and not overwrite:
        print(f"  [Skip] audio/{sid}.mp3 already exists")
        return voice

    parts = [(f"Tonight's story is called... {story['title']}.", 1.8)]
    for para in story["paragraphs"]:
        parts.append((para.strip(), 1.15))
    if story.get("moral"):
        parts.append((f"And remember... {story['moral'].strip()}", 1.8))

    print(f"  [{sid}] Generating: {story['title']} ({len(parts)} parts)...", flush=True)
    voice = await render_clip(
        parts, out_mp3, voice, STORY_RATE, STORY_PITCH, ffmpeg_exe, filter_flag, overwrite=overwrite, lead_silence=0.6
    )
    size_mb = out_mp3.stat().st_size / (1024 * 1024)
    print(f"  [Done] Saved audio/{sid}.mp3 ({size_mb:.2f} MB)")
    return voice


async def generate_ritual_pack(
    folder: Path,
    label: str,
    affirmations_cfg: list,
    name: str | None,
    gender: str,
    voice: str,
    ffmpeg_exe: str,
    filter_flag: str,
    overwrite: bool,
) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    scripts = build_ritual_scripts(affirmations_cfg, name, gender)
    print(f"\nGenerating studio ritual pack: {label} -> {folder.as_posix()}/", flush=True)

    for key in ("breathe_intro", "aff_intro", "goodnight"):
        parts, rate, pitch = scripts[key]
        out_mp3 = folder / f"{key}.mp3"
        existed = out_mp3.exists() and out_mp3.stat().st_size > 2048 and not overwrite
        voice = await render_clip(parts, out_mp3, voice, rate, pitch, ffmpeg_exe, filter_flag, overwrite=overwrite, lead_silence=0.3)
        status = "Skip" if existed else "Done"
        print(f"  [{status}] {out_mp3.as_posix()}")

    aff_items, aff_rate, aff_pitch = scripts["affirmations"]
    built = 0
    skipped = 0
    for aid, parts in aff_items:
        out_mp3 = folder / f"aff_{aid}.mp3"
        if out_mp3.exists() and out_mp3.stat().st_size > 2048 and not overwrite:
            skipped += 1
            continue
        voice = await render_clip(parts, out_mp3, voice, aff_rate, aff_pitch, ffmpeg_exe, filter_flag, overwrite=overwrite, lead_silence=0.25)
        built += 1
    print(f"  [Done] 20 affirmations ({built} generated, {skipped} skipped)")
    return voice


def write_audio_index(manifest_profiles: dict):
    """Writes audio/audio-index.json so index.html detects all hosted stories & profiles immediately."""
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    stories_found = sorted(
        p.stem for p in AUDIO_DIR.glob("[0-9][0-9].mp3") if p.stat().st_size > 2048
    )

    profiles_dir = AUDIO_DIR / "profiles"
    profiles_found = {}
    if profiles_dir.exists():
        for sub in sorted(profiles_dir.iterdir()):
            if sub.is_dir() and (sub / "breathe_intro.mp3").exists() and (sub / "goodnight.mp3").exists():
                slug = sub.name
                meta = manifest_profiles.get(slug, {})
                profiles_found[slug] = {
                    "slug": slug,
                    "name": meta.get("name", slug.replace("-", " ").title()),
                    "gender": meta.get("gender", "boy"),
                }

    index_data = {
        "version": "2.0",
        "stories": stories_found,
        "profiles": profiles_found,
        "hasGenericBoy": (AUDIO_DIR / "generic_boy" / "breathe_intro.mp3").exists(),
        "hasGenericGirl": (AUDIO_DIR / "generic_girl" / "breathe_intro.mp3").exists(),
    }
    out_path = AUDIO_DIR / "audio-index.json"
    out_path.write_text(json.dumps(index_data, indent=2), encoding="utf-8")
    print(f"\nUpdated {out_path.as_posix()} ({len(stories_found)} stories, {len(profiles_found)} named profile(s))")


def parse_profile_specs(raw_specs: list[str]) -> list[tuple[str, str]]:
    parsed = []
    for raw in raw_specs:
        for chunk in raw.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            if ":" in chunk:
                n, g = chunk.split(":", 1)
            else:
                n, g = chunk, "boy"
            g = "girl" if g.strip().lower().startswith("g") else "boy"
            parsed.append((n.strip(), g))
    return parsed


async def main():
    parser = argparse.ArgumentParser(description="Moonbeam Tales V2 Studio Audio Generator")
    parser.add_argument("--manifest", default=str(MANIFEST_FILE), help="Path to stories_v2.json")
    parser.add_argument("--test", action="store_true", help="Quick test: Story 01 + first profile ritual only")
    parser.add_argument("--profiles", default="Tanish:boy", help='Comma-separated profiles, e.g. "Tanish:boy,Aanya:girl"')
    parser.add_argument("--add-profile", action="append", default=[], help='Generate ONLY a new child ritual pack, e.g. --add-profile "Riya:girl"')
    parser.add_argument("--stories-only", action="store_true", help="Generate story MP3s only")
    parser.add_argument("--ritual-only", action="store_true", help="Generate ritual packs only")
    parser.add_argument("--overwrite", action="store_true", help="Regenerate existing MP3 files")
    args = parser.parse_args()

    mpath = Path(args.manifest)
    if not mpath.exists():
        print(f"Error: {mpath} not found in {Path.cwd()}")
        sys.exit(1)

    data = json.loads(mpath.read_text(encoding="utf-8"))
    stories = data.get("stories", [])
    affirmations = data.get("affirmations", [])

    ffmpeg_exe = find_ffmpeg()
    filter_flag = detect_filter_script_flag(ffmpeg_exe)
    voice = PRIMARY_VOICE

    print("=" * 60)
    print("Moonbeam Tales V2 — Studio Audio Generator")
    print(f"Voice       : {voice} (fallback: {FALLBACK_VOICE})")
    print(f"FFmpeg flag : {filter_flag}")
    print(f"Stories     : {len(stories)} loaded from {mpath.name}")
    print("=" * 60)

    # Track profile metadata for audio-index.json
    existing_index = AUDIO_DIR / "audio-index.json"
    known_profiles = {}
    if existing_index.exists():
        try:
            known_profiles = json.loads(existing_index.read_text(encoding="utf-8")).get("profiles", {})
        except Exception:
            pass

    if args.add_profile:
        add_list = parse_profile_specs(args.add_profile)
        for name, gender in add_list:
            slug = slugify(name)
            known_profiles[slug] = {"slug": slug, "name": name, "gender": gender}
            voice = await generate_ritual_pack(
                AUDIO_DIR / "profiles" / slug,
                f"{name} ({gender})",
                affirmations,
                name,
                gender,
                voice,
                ffmpeg_exe,
                filter_flag,
                args.overwrite,
            )
        write_audio_index(known_profiles)
        print("\nProfile pack ready! Upload the updated audio/ folder to GitHub.")
        return

    profiles_list = parse_profile_specs([args.profiles])

    if not args.ritual_only:
        target_stories = stories[:1] if args.test else stories
        print(f"\nGenerating {len(target_stories)} story track(s)...")
        for story in target_stories:
            voice = await generate_story(story, voice, ffmpeg_exe, filter_flag, args.overwrite)

    if not args.stories_only:
        target_profiles = profiles_list[:1] if args.test else profiles_list
        for name, gender in target_profiles:
            slug = slugify(name)
            known_profiles[slug] = {"slug": slug, "name": name, "gender": gender}
            voice = await generate_ritual_pack(
                AUDIO_DIR / "profiles" / slug,
                f"{name} ({gender})",
                affirmations,
                name,
                gender,
                voice,
                ffmpeg_exe,
                filter_flag,
                args.overwrite,
            )

        if not args.test:
            voice = await generate_ritual_pack(
                AUDIO_DIR / "generic_boy",
                "Generic Boy (Offline Guest Fallback)",
                affirmations,
                None,
                "boy",
                voice,
                ffmpeg_exe,
                filter_flag,
                args.overwrite,
            )
            voice = await generate_ritual_pack(
                AUDIO_DIR / "generic_girl",
                "Generic Girl (Offline Guest Fallback)",
                affirmations,
                None,
                "girl",
                voice,
                ffmpeg_exe,
                filter_flag,
                args.overwrite,
            )

    write_audio_index(known_profiles)
    print("\nAll done! Your studio audio files are ready inside the 'audio' folder.")


if __name__ == "__main__":
    asyncio.run(main())
