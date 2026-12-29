"""GPU-adaptive BS-RoFormer vocal separation + faster-whisper word-level ASR pipeline.

Designed for both **Free Google Colab T4 (~15 GB VRAM)** and high-VRAM GPUs (**Colab L4 / A100 >= 22 GB**):
- Auto-detects GPU VRAM via ``torch.cuda.get_device_properties(0).total_memory`` and chooses safe batch sizes,
  chunk lengths, and default Whisper model profiles with automatic garbage collection between stages.
- Supports ``--drive-dir`` checkpointing so free Colab VM disconnects never lose finished vocals or transcripts,
  and automatically skips already completed jobs on resume.
- Supports ``--skip-separation`` for clean speech/podcasts or rapid T4 runs.
- Works in both single-file CLI mode (``--input``) and batch manifest mode (``--jobs jobs.json``).

All GPU/audio dependencies (``torch``, ``audio_separator``, ``faster_whisper``, ``soundfile``, ``numpy``)
are lazy-imported inside runtime functions so importing this module stays fast and zero-dependency.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import gc
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

DEFAULT_BS_ROFORMER_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"


@dataclass
class GpuProfile:
    """Auto-selected hardware profile derived from detected GPU VRAM."""

    tier: str
    gpu_name: str
    vram_gb: float
    device: str
    compute_type: str
    mdxc_batch_size: int
    whisper_batch_size: int
    chunk_seconds: int
    default_whisper_model: str


def detect_gpu_profile() -> GpuProfile:
    """Inspect CUDA GPU VRAM and return a safe execution profile (Free T4 vs L4/A100 vs CPU)."""
    gpu_name = "CPU"
    vram_gb = 0.0
    cuda_ok = False

    try:
        import torch

        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            gpu_name = str(props.name)
            vram_gb = round(props.total_memory / (1024**3), 2)
            cuda_ok = True
    except Exception:
        pass

    if not cuda_ok:
        # Lightweight nvidia-smi fallback when torch is not installed yet
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).strip()
            if out:
                first = out.splitlines()[0]
                parts = [p.strip() for p in first.split(",")]
                if len(parts) >= 2:
                    gpu_name = parts[0]
                    vram_gb = round(float(parts[1]) / 1024.0, 2)
                    cuda_ok = True
        except Exception:
            pass

    if not cuda_ok:
        return GpuProfile(
            tier="cpu",
            gpu_name="CPU",
            vram_gb=0.0,
            device="cpu",
            compute_type="int8",
            mdxc_batch_size=1,
            whisper_batch_size=4,
            chunk_seconds=600,
            default_whisper_model="large-v3-turbo",
        )

    if vram_gb >= 22.0:
        # Colab L4 (22.5 GB), A100 (40/80 GB), RTX 3090/4090 (24 GB)
        return GpuProfile(
            tier="high-vram",
            gpu_name=gpu_name,
            vram_gb=vram_gb,
            device="cuda",
            compute_type="float16",
            mdxc_batch_size=8,
            whisper_batch_size=16,
            chunk_seconds=900,
            default_whisper_model="large-v3",
        )

    if vram_gb >= 12.0:
        # Free Colab T4 (~15 GB) or 16 GB consumer GPUs
        return GpuProfile(
            tier="t4-free",
            gpu_name=gpu_name,
            vram_gb=vram_gb,
            device="cuda",
            compute_type="float16",
            mdxc_batch_size=4,
            whisper_batch_size=8,
            chunk_seconds=600,
            default_whisper_model="large-v3-turbo",
        )

    # 8–12 GB GPUs (e.g. RTX 4060 / 5060 8 GB)
    return GpuProfile(
        tier="low-vram",
        gpu_name=gpu_name,
        vram_gb=vram_gb,
        device="cuda",
        compute_type="float16",
        mdxc_batch_size=2,
        whisper_batch_size=4,
        chunk_seconds=450,
        default_whisper_model="large-v3-turbo",
    )


def get_notebook_path() -> Path:
    """Return the path to the bundled ``notebooks/colab_asr.ipynb`` file."""
    pkg_dir = Path(__file__).resolve().parent
    candidates = [
        pkg_dir.parents[1] / "notebooks" / "colab_asr.ipynb",
        pkg_dir / "notebooks" / "colab_asr.ipynb",
        Path.cwd() / "notebooks" / "colab_asr.ipynb",
    ]
    for cand in candidates:
        if cand.exists():
            return cand
    return candidates[0]


def _log(msg: str, log_file: Path | None = None) -> None:
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    if log_file is not None:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def _run_cmd(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def _probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def _preload_linux_cudnn() -> None:
    """Expose pip-installed cuDNN/cuBLAS shared libs to CTranslate2 on Linux/Colab."""
    if sys.platform == "win32":
        return
    import ctypes
    import site

    lib_dirs: list[str] = []
    for sp in site.getsitepackages():
        for sub in ("nvidia/cudnn/lib", "nvidia/cublas/lib"):
            p = Path(sp) / sub
            if p.is_dir():
                lib_dirs.append(str(p))
    if not lib_dirs:
        return
    cur = os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["LD_LIBRARY_PATH"] = ":".join(lib_dirs + ([cur] if cur else []))
    for d in lib_dirs:
        for so in sorted(Path(d).glob("libcudnn*.so*")):
            if so.is_file() and not so.is_symlink():
                try:
                    ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def _release_gpu_memory() -> None:
    gc.collect()
    if "torch" in sys.modules:
        try:
            torch_mod = sys.modules["torch"]
            if torch_mod.cuda.is_available():
                torch_mod.cuda.empty_cache()
        except Exception:
            pass


def _sync_to_drive(local_file: Path, drive_dir: Path | None, log_file: Path | None) -> None:
    """Atomically copy a completed artifact to the Google Drive checkpoint directory."""
    if drive_dir is None or not local_file.exists():
        return
    drive_dir.mkdir(parents=True, exist_ok=True)
    dst = drive_dir / local_file.name
    if local_file.resolve() == dst.resolve():
        return
    tmp = drive_dir / f".{local_file.name}.tmp"
    shutil.copy2(local_file, tmp)
    tmp.replace(dst)
    _log(f"Checkpointed to Drive: {dst}", log_file)


def _restore_from_drive(name: str, drive_dir: Path | None, target_path: Path, log_file: Path | None) -> bool:
    """Restore an existing artifact from Drive if present and missing locally."""
    if target_path.exists():
        return True
    if drive_dir is None:
        return False
    src = drive_dir / name
    if src.exists():
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target_path)
        _log(f"Restored checkpoint from Drive: {src.name}", log_file)
        return True
    return False


def _prepare_direct_16k(
    input_audio: Path,
    job_name: str,
    work_root: Path,
    log_file: Path | None,
) -> Path:
    """Convert raw audio directly to 16 kHz mono WAV when ``--skip-separation`` is set."""
    job_work = work_root / job_name
    job_work.mkdir(parents=True, exist_ok=True)
    wav_16k = job_work / f"{job_name}_direct_16k.wav"
    if wav_16k.exists():
        return wav_16k
    tmp = job_work / f"{job_name}_direct_16k.tmp.wav"
    _log(f"[{job_name}] Converting input audio directly to 16 kHz mono WAV (--skip-separation)...", log_file)
    _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(input_audio),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(tmp),
        ]
    )
    tmp.replace(wav_16k)
    return wav_16k


def separate_vocals_chunked(
    separator: Any,
    input_audio: Path,
    job_name: str,
    *,
    work_root: Path,
    out_root: Path,
    drive_dir: Path | None = None,
    chunk_seconds: int = 600,
    pad_seconds: int = 3,
    log_file: Path | None = None,
) -> tuple[Path, Path, float]:
    """Run sliding-window BS-RoFormer vocal separation with zero boundary drift."""
    import numpy as np
    import soundfile as sf

    t_start = time.time()
    job_work = work_root / job_name
    chunks_dir = job_work / "chunks"
    sep_dir = job_work / "sep"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    sep_dir.mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)

    vocals_16k = job_work / f"{job_name}_vocals_16k.wav"
    vocals_opus = out_root / f"{job_name}_vocals.opus"

    # Resume from Drive if vocals_opus already survived a previous session disconnect
    if _restore_from_drive(vocals_opus.name, drive_dir, vocals_opus, log_file):
        if not vocals_16k.exists():
            _log(f"[{job_name}] Reconstructing 16 kHz WAV from checkpointed {vocals_opus.name}...", log_file)
            _run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(vocals_opus),
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(vocals_16k),
                ]
            )
        dur = _probe_duration(vocals_16k)
        _log(f"[{job_name}] Reusing existing separated vocals ({dur:.1f}s)", log_file)
        return vocals_16k, vocals_opus, 0.0

    src_wav = job_work / f"{job_name}_src_44k.wav"
    src_tmp = job_work / f"{job_name}_src_44k.tmp.wav"
    if not src_wav.exists():
        _log(f"[{job_name}] Decoding source audio to 44.1 kHz stereo WAV...", log_file)
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(input_audio),
                "-ac",
                "2",
                "-ar",
                "44100",
                "-c:a",
                "pcm_s16le",
                str(src_tmp),
            ]
        )
        src_tmp.replace(src_wav)

    info = sf.info(str(src_wav))
    sr = info.samplerate
    total_frames = info.frames
    total_sec = total_frames / sr
    chunk_frames = chunk_seconds * sr
    pad_frames = pad_seconds * sr
    n_chunks = (total_frames + chunk_frames - 1) // chunk_frames
    _log(
        f"[{job_name}] Source ready: {total_sec:.1f}s @ {sr}Hz -> {n_chunks} chunks of {chunk_seconds}s",
        log_file,
    )

    separator.output_dir = str(sep_dir)
    if getattr(separator, "model_instance", None) is not None:
        separator.model_instance.output_dir = str(sep_dir)

    vocals_full_wav = job_work / f"{job_name}_vocals_44k.wav"
    with sf.SoundFile(str(vocals_full_wav), mode="w", samplerate=sr, channels=1, subtype="PCM_16") as out_sf:
        with sf.SoundFile(str(src_wav), mode="r") as in_sf:
            for idx in range(n_chunks):
                core_start = idx * chunk_frames
                core_end = min(total_frames, (idx + 1) * chunk_frames)
                win_start = max(0, core_start - pad_frames)
                win_end = min(total_frames, core_end + pad_frames)
                trim_left = core_start - win_start
                core_len = core_end - core_start

                chunk_in = chunks_dir / f"chunk_{idx:03d}.wav"
                chunk_out_trimmed = sep_dir / f"chunk_{idx:03d}_vocals_mono.wav"

                if chunk_out_trimmed.exists():
                    audio_mono, _ = sf.read(str(chunk_out_trimmed), dtype="float32")
                    out_sf.write(audio_mono)
                    _log(f"[{job_name}] Chunk {idx + 1}/{n_chunks}: reused cached vocals", log_file)
                    continue

                t_c = time.time()
                in_sf.seek(win_start)
                seg = in_sf.read(win_end - win_start, dtype="float32", always_2d=True)
                sf.write(str(chunk_in), seg, sr, subtype="PCM_16")

                out_files = separator.separate(str(chunk_in))
                vocal_path = None
                for f in out_files:
                    p_raw = Path(f)
                    for cand in (p_raw, sep_dir / p_raw.name, work_root / p_raw.name, Path.cwd() / p_raw.name):
                        if cand.exists() and "vocals" in cand.name.lower():
                            vocal_path = cand
                            break
                    if vocal_path is not None:
                        break
                if vocal_path is None and out_files:
                    p_raw = Path(out_files[0])
                    for cand in (p_raw, sep_dir / p_raw.name, work_root / p_raw.name, Path.cwd() / p_raw.name):
                        if cand.exists():
                            vocal_path = cand
                            break
                if vocal_path is None:
                    raise FileNotFoundError(f"Could not locate separated vocals from {out_files}")

                v_data, v_sr = sf.read(str(vocal_path), dtype="float32", always_2d=True)
                if v_sr != sr:
                    raise RuntimeError(f"Unexpected vocal sample rate: {v_sr} (expected {sr})")
                v_core = v_data[trim_left : trim_left + core_len]
                if len(v_core) < core_len:
                    v_core = np.pad(v_core, ((0, core_len - len(v_core)), (0, 0)))
                v_mono = np.mean(v_core, axis=1).astype(np.float32)
                sf.write(str(chunk_out_trimmed), v_mono, sr, subtype="PCM_16")
                out_sf.write(v_mono)

                chunk_in.unlink(missing_ok=True)
                vocal_path.unlink(missing_ok=True)
                _release_gpu_memory()

                elapsed_c = time.time() - t_c
                rtf = (core_len / sr) / max(0.01, elapsed_c)
                _log(
                    f"[{job_name}] BS-RoFormer chunk {idx + 1}/{n_chunks} "
                    f"({core_start / sr:.0f}s..{core_end / sr:.0f}s) done in {elapsed_c:.1f}s ({rtf:.1f}x RT)",
                    log_file,
                )

    _log(f"[{job_name}] Exporting 16 kHz WAV + 48 kbps Opus vocals...", log_file)
    _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(vocals_full_wav),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(vocals_16k),
        ]
    )
    _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(vocals_full_wav),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "libopus",
            "-b:a",
            "48k",
            "-application",
            "voip",
            str(vocals_opus),
        ]
    )
    _sync_to_drive(vocals_opus, drive_dir, log_file)

    src_wav.unlink(missing_ok=True)
    vocals_full_wav.unlink(missing_ok=True)
    shutil.rmtree(sep_dir, ignore_errors=True)
    shutil.rmtree(chunks_dir, ignore_errors=True)

    elapsed_total = time.time() - t_start
    opus_mb = vocals_opus.stat().st_size / (1024 * 1024)
    _log(f"[{job_name}] Vocal separation done in {elapsed_total:.1f}s ({opus_mb:.1f} MB opus)", log_file)
    return vocals_16k, vocals_opus, elapsed_total


def transcribe_vocals(
    batched_model: Any,
    audio_16k: Path,
    job_name: str,
    *,
    out_root: Path,
    language: str | None,
    initial_prompt: str,
    batch_size: int,
    pipeline_tag: str,
    drive_dir: Path | None = None,
    emit_srt: bool = True,
    log_file: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Run batched word-level faster-whisper transcription and optionally emit a natural SRT."""
    import numpy as np
    import soundfile as sf

    t_start = time.time()
    out_root.mkdir(parents=True, exist_ok=True)
    out_json = out_root / f"{job_name}_transcript.json"
    out_srt = out_root / f"{job_name}.srt"

    if _restore_from_drive(out_json.name, drive_dir, out_json, log_file):
        cached = json.loads(out_json.read_text(encoding="utf-8"))
        _log(f"[{job_name}] Reusing cached transcript ({cached['stats']['segments_count']} segs)", log_file)
        if emit_srt and not out_srt.exists():
            from fansubkit.asr_import import build_srt, split_into_natural_segments

            natural = split_into_natural_segments(cached.get("segments", []))
            out_srt.write_text(build_srt(natural), encoding="utf-8")
            _sync_to_drive(out_srt, drive_dir, log_file)
        return out_json, cached["stats"]

    audio_np, sr = sf.read(str(audio_16k), dtype="float32")
    if audio_np.ndim > 1:
        audio_np = np.mean(audio_np, axis=1).astype(np.float32)
    if sr != 16000:
        raise RuntimeError(f"Expected 16 kHz WAV, got {sr} Hz")
    dur = len(audio_np) / 16000.0
    lang = None if language in (None, "", "auto") else language
    _log(f"[{job_name}] Starting Whisper transcription ({dur:.1f}s, batch_size={batch_size})...", log_file)

    seg_iter, info = batched_model.transcribe(
        audio_np,
        language=lang,
        batch_size=batch_size,
        beam_size=5,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={
            "min_silence_duration_ms": 400,
            "speech_pad_ms": 250,
            "threshold": 0.45,
        },
        initial_prompt=initial_prompt or None,
    )

    segments: list[dict[str, Any]] = []
    word_count = 0
    for seg in seg_iter:
        words = []
        if seg.words:
            for w in seg.words:
                txt = (w.word or "").strip()
                if not txt:
                    continue
                words.append(
                    {
                        "text": txt,
                        "start": round(float(w.start), 3),
                        "end": round(float(w.end), 3),
                        "probability": round(float(getattr(w, "probability", 1.0)), 4),
                    }
                )
        text = (seg.text or "").strip()
        if not text:
            continue
        word_count += len(words)
        segments.append(
            {
                "id": f"1-s{len(segments) + 1}",
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": text,
                "avg_logprob": round(float(getattr(seg, "avg_logprob", 0.0)), 4),
                "no_speech_prob": round(float(getattr(seg, "no_speech_prob", 0.0)), 4),
                "words": words,
            }
        )
        if len(segments) % 250 == 0:
            pct = min(100.0, 100.0 * float(seg.end) / max(1.0, dur))
            _log(f"[{job_name}] Whisper progress: {len(segments)} segs @ {seg.end:.1f}s / {dur:.1f}s ({pct:.1f}%)", log_file)

    elapsed = time.time() - t_start
    rtf = dur / max(0.01, elapsed)
    stats = {
        "duration_sec": round(dur, 3),
        "segments_count": len(segments),
        "words_count": word_count,
        "language": getattr(info, "language", lang or "unknown"),
        "language_probability": round(float(getattr(info, "language_probability", 1.0)), 4),
        "whisper_elapsed_sec": round(elapsed, 2),
        "whisper_rtf": round(rtf, 2),
    }
    payload = {
        "job": job_name,
        "pipeline": pipeline_tag,
        "stats": stats,
        "segments": segments,
    }
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _sync_to_drive(out_json, drive_dir, log_file)

    if emit_srt:
        from fansubkit.asr_import import build_srt, split_into_natural_segments

        natural = split_into_natural_segments(segments)
        out_srt.write_text(build_srt(natural), encoding="utf-8")
        _sync_to_drive(out_srt, drive_dir, log_file)

    _log(
        f"[{job_name}] Whisper done in {elapsed:.1f}s ({rtf:.1f}x RT): "
        f"{len(segments)} segs, {word_count} words -> {out_json.name}",
        log_file,
    )
    return out_json, stats


def run_pipeline(
    jobs: list[dict[str, Any]],
    *,
    work_root: Path,
    out_root: Path,
    model_dir: Path,
    drive_dir: Path | None = None,
    bs_roformer_model: str = DEFAULT_BS_ROFORMER_MODEL,
    whisper_model: str | None = None,
    language: str = "ja",
    chunk_seconds: int | None = None,
    pad_seconds: int = 3,
    mdxc_overlap: int = 2,
    mdxc_batch_size: int | None = None,
    whisper_batch_size: int | None = None,
    skip_separation: bool = False,
    emit_srt: bool = True,
) -> dict[str, Any]:
    """Execute the full GPU-adaptive separation + transcription pipeline across one or more jobs."""
    out_root.mkdir(parents=True, exist_ok=True)
    work_root.mkdir(parents=True, exist_ok=True)
    log_file = out_root / "pipeline.log"

    _preload_linux_cudnn()
    profile = detect_gpu_profile()
    eff_mdxc_batch = mdxc_batch_size or profile.mdxc_batch_size
    eff_whisper_batch = whisper_batch_size or profile.whisper_batch_size
    eff_chunk_sec = chunk_seconds or profile.chunk_seconds
    eff_whisper_model = whisper_model if whisper_model not in (None, "", "auto") else profile.default_whisper_model

    _log(
        f"Hardware profile: tier={profile.tier} gpu='{profile.gpu_name}' vram={profile.vram_gb:.1f}GB | "
        f"mdxc_batch={eff_mdxc_batch} whisper_batch={eff_whisper_batch} "
        f"whisper_model={eff_whisper_model} skip_separation={skip_separation}",
        log_file,
    )

    t_all = time.time()
    prepared: list[tuple[dict[str, Any], Path, Path | None, float]] = []

    # Phase 1: Vocal separation (or direct 16 kHz conversion if --skip-separation)
    if skip_separation:
        _log("Skipping BS-RoFormer vocal separation (--skip-separation enabled).", log_file)
        for job in jobs:
            name = job["name"]
            in_audio = Path(job["input_audio"])
            if not in_audio.exists():
                raise FileNotFoundError(f"Input audio missing for {name}: {in_audio}")
            wav_16k = _prepare_direct_16k(in_audio, name, work_root, log_file)
            prepared.append((job, wav_16k, None, 0.0))
    else:
        need_sep = False
        for j in jobs:
            name = j["name"]
            local_opus = out_root / f"{name}_vocals.opus"
            drive_opus = (drive_dir / f"{name}_vocals.opus") if drive_dir else None
            local_json = out_root / f"{name}_transcript.json"
            drive_json = (drive_dir / f"{name}_transcript.json") if drive_dir else None
            has_vocals = local_opus.exists() or (drive_opus is not None and drive_opus.exists())
            has_transcript = local_json.exists() or (drive_json is not None and drive_json.exists())
            if not has_vocals and not has_transcript:
                need_sep = True
                break

        separator = None
        if need_sep:
            try:
                from audio_separator.separator import Separator
            except ImportError as exc:
                raise RuntimeError(
                    "Vocal separation requires audio-separator. Install with: pip install 'audio-separator[gpu]' "
                    "or pass --skip-separation."
                ) from exc

            model_dir.mkdir(parents=True, exist_ok=True)
            _log(
                f"Loading BS-RoFormer: {bs_roformer_model} (overlap={mdxc_overlap}, batch_size={eff_mdxc_batch})...",
                log_file,
            )
            separator = Separator(
                model_file_dir=str(model_dir),
                output_dir=str(work_root),
                output_format="WAV",
                output_single_stem="Vocals",
                use_autocast=(profile.device == "cuda"),
                mdxc_params={
                    "segment_size": 256,
                    "override_model_segment_size": False,
                    "batch_size": eff_mdxc_batch,
                    "overlap": mdxc_overlap,
                    "pitch_shift": 0,
                },
            )
            separator.load_model(model_filename=bs_roformer_model)
            _log("BS-RoFormer model loaded.", log_file)

        for job in jobs:
            name = job["name"]
            in_audio = Path(job["input_audio"])
            if not in_audio.exists():
                raise FileNotFoundError(f"Input audio missing for {name}: {in_audio}")

            # If transcript is already completely finished in out_root/Drive, skip separation too
            out_json = out_root / f"{name}_transcript.json"
            if _restore_from_drive(out_json.name, drive_dir, out_json, log_file):
                out_opus = out_root / f"{name}_vocals.opus"
                _restore_from_drive(out_opus.name, drive_dir, out_opus, log_file)
                _log(f"[{name}] Transcript already completed; skipping separation.", log_file)
                prepared.append((job, work_root / name / f"{name}_vocals_16k.wav", out_opus if out_opus.exists() else None, 0.0))
                continue

            vocals_16k, vocals_opus, sep_sec = separate_vocals_chunked(
                separator,
                in_audio,
                name,
                work_root=work_root,
                out_root=out_root,
                drive_dir=drive_dir,
                chunk_seconds=eff_chunk_sec,
                pad_seconds=pad_seconds,
                log_file=log_file,
            )
            prepared.append((job, vocals_16k, vocals_opus, sep_sec))

        if separator is not None:
            del separator
            _release_gpu_memory()
            _log("Released BS-RoFormer from GPU VRAM.", log_file)

    # Phase 2: Whisper word-level transcription
    need_whisper = any(
        not _restore_from_drive(f"{j['name']}_transcript.json", drive_dir, out_root / f"{j['name']}_transcript.json", log_file)
        for j, _, _, _ in prepared
    )

    batched = None
    model = None
    if need_whisper:
        try:
            from faster_whisper import BatchedInferencePipeline, WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "Transcription requires faster-whisper. Install with: pip install 'faster-whisper'"
            ) from exc

        _log(
            f"Loading faster-whisper: {eff_whisper_model} (device={profile.device}, compute_type={profile.compute_type})...",
            log_file,
        )
        model = WhisperModel(eff_whisper_model, device=profile.device, compute_type=profile.compute_type)
        batched = BatchedInferencePipeline(model=model)
        _log("Whisper model loaded.", log_file)

    pipeline_tag = f"fansubkit-{profile.tier}-{'direct' if skip_separation else 'bs-roformer'}+{eff_whisper_model}"
    summary_jobs: list[dict[str, Any]] = []
    for job, audio_16k, vocals_opus, sep_sec in prepared:
        name = job["name"]
        out_json, w_stats = transcribe_vocals(
            batched,
            audio_16k,
            name,
            out_root=out_root,
            language=job.get("language", language),
            initial_prompt=job.get("initial_prompt", ""),
            batch_size=eff_whisper_batch,
            pipeline_tag=pipeline_tag,
            drive_dir=drive_dir,
            emit_srt=emit_srt,
            log_file=log_file,
        )
        summary_jobs.append(
            {
                "name": name,
                "vocals_opus": str(vocals_opus) if vocals_opus else None,
                "transcript_json": str(out_json),
                "srt": str(out_root / f"{name}.srt") if emit_srt else None,
                "sep_elapsed_sec": round(sep_sec, 2),
                **w_stats,
            }
        )
        _release_gpu_memory()

    if batched is not None:
        del batched
    if model is not None:
        del model
    _release_gpu_memory()

    total_sec = round(time.time() - t_all, 2)
    summary = {
        "profile": asdict(profile),
        "total_elapsed_sec": total_sec,
        "jobs": summary_jobs,
    }
    summary_path = out_root / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    _sync_to_drive(summary_path, drive_dir, log_file)
    _log(f"ALL JOBS COMPLETE in {total_sec:.1f}s! Summary saved to {summary_path}", log_file)
    return summary


def add_colab_args(parser: argparse.ArgumentParser) -> None:
    """Register CLI arguments for ``fansubkit asr colab``."""
    parser.add_argument(
        "--print-notebook-path",
        action="store_true",
        help="Print the path to the ready-to-use Google Colab notebook (notebooks/colab_asr.ipynb) and exit",
    )
    parser.add_argument(
        "--print-profile",
        action="store_true",
        help="Print the auto-detected GPU VRAM profile as JSON and exit",
    )
    parser.add_argument("--input", type=Path, default=None, help="Single input audio/video file")
    parser.add_argument("--name", default=None, help="Job name for --input (defaults to input file stem)")
    parser.add_argument("--initial-prompt", default="", help="Whisper initial prompt (paste glossary terms here)")
    parser.add_argument("--jobs", type=Path, default=None, help="Batch jobs manifest JSON path")
    parser.add_argument("--work-dir", type=Path, default=Path("./work"), help="Temporary working directory")
    parser.add_argument("--out-dir", type=Path, default=Path("./out"), help="Output artifacts directory")
    parser.add_argument("--model-dir", type=Path, default=Path("./models/audio-separator"), help="BS-RoFormer model cache dir")
    parser.add_argument(
        "--drive-dir",
        type=Path,
        default=None,
        help="Optional Google Drive checkpoint/output directory (survives Free Colab disconnects)",
    )
    parser.add_argument(
        "--bs-roformer-model",
        default=DEFAULT_BS_ROFORMER_MODEL,
        help=f"BS-RoFormer checkpoint name (default: {DEFAULT_BS_ROFORMER_MODEL})",
    )
    parser.add_argument(
        "--whisper-model",
        default="auto",
        help="Whisper model: 'auto' (T4 -> large-v3-turbo, L4/A100 -> large-v3), 'large-v3-turbo', or 'large-v3'",
    )
    parser.add_argument("--language", default="ja", help="Audio language code or 'auto' (default: ja)")
    parser.add_argument("--chunk-seconds", type=int, default=None, help="Override vocal separation chunk duration")
    parser.add_argument("--pad-seconds", type=int, default=3, help="Chunk overlap padding in seconds (default: 3)")
    parser.add_argument("--mdxc-overlap", type=int, default=2, help="MDX-C overlap factor (default: 2)")
    parser.add_argument("--mdxc-batch-size", type=int, default=None, help="Override BS-RoFormer batch size")
    parser.add_argument("--whisper-batch-size", type=int, default=None, help="Override faster-whisper batch size")
    parser.add_argument(
        "--skip-separation",
        action="store_true",
        help="Skip BS-RoFormer vocal separation (faster on clean speech / Free T4)",
    )
    parser.add_argument("--no-srt", action="store_true", help="Do not emit .srt alongside _transcript.json")


def run_from_args(args: argparse.Namespace) -> None:
    if args.print_notebook_path:
        print(get_notebook_path())
        return
    if args.print_profile:
        print(json.dumps(asdict(detect_gpu_profile()), ensure_ascii=False, indent=2))
        return

    cfg: dict[str, Any] = {}
    if args.jobs is not None:
        cfg = json.loads(args.jobs.read_text(encoding="utf-8"))
        jobs = cfg.get("jobs", [])
    elif args.input is not None:
        jobs = [
            {
                "name": args.name or args.input.stem,
                "input_audio": str(args.input),
                "initial_prompt": args.initial_prompt,
            }
        ]
    else:
        raise ValueError("Provide either --input <audio>, --jobs <jobs.json>, --print-notebook-path, or --print-profile.")

    run_pipeline(
        jobs,
        work_root=args.work_dir,
        out_root=args.out_dir,
        model_dir=args.model_dir,
        drive_dir=args.drive_dir,
        bs_roformer_model=cfg.get("bs_roformer_model", args.bs_roformer_model),
        whisper_model=args.whisper_model if args.whisper_model != "auto" else cfg.get("whisper_model", "auto"),
        language=cfg.get("language", args.language),
        chunk_seconds=args.chunk_seconds or cfg.get("chunk_seconds"),
        pad_seconds=int(cfg.get("pad_seconds", args.pad_seconds)),
        mdxc_overlap=int(cfg.get("mdxc_overlap", args.mdxc_overlap)),
        mdxc_batch_size=args.mdxc_batch_size or cfg.get("mdxc_batch_size"),
        whisper_batch_size=args.whisper_batch_size or cfg.get("whisper_batch_size"),
        skip_separation=args.skip_separation or bool(cfg.get("skip_separation", False)),
        emit_srt=not args.no_srt,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="GPU-adaptive BS-RoFormer + faster-whisper pipeline (Free Colab T4 & L4/A100 ready)."
    )
    add_colab_args(parser)
    args = parser.parse_args(argv)
    run_from_args(args)


if __name__ == "__main__":
    main()
