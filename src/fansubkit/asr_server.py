"""Local OpenAI-compatible Whisper ASR server for free GPU/CPU transcription.

Exposes:
- ``GET  /health``
- ``GET  /v1/models``
- ``POST /unload``
- ``POST /v1/audio/transcriptions``

Designed to work out-of-the-box on Windows + NVIDIA RTX 50-series (Blackwell ``sm_120``):
- Automatically registers NVIDIA CUDA/cuDNN DLL directories inside virtual environments on Windows.
- Defaults to ``compute_type="float16"`` on CUDA (and protects Blackwell GPUs against ``int8`` CUBLAS errors).
- Decodes audio via ``ffmpeg`` to 16 kHz mono float32 PCM, bypassing PyAV 19 compatibility issues.
- Automatically disables ``word_timestamps`` on distilled 2-layer models (``kotoba`` / ``distil``).

All heavy dependencies (``fastapi``, ``uvicorn``, ``faster_whisper``, ``numpy``) are lazy-imported
so importing this module remains fast and zero-dependency.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import gc
import os
from pathlib import Path
import site
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from typing import Any

MODEL_PRESETS: dict[str, str] = {
    "kotoba": "kotoba-tech/kotoba-whisper-v2.0-faster",
    "turbo": "deepdml/faster-whisper-large-v3-turbo-ct2",
    "large-v3": "Systran/faster-whisper-large-v3",
}


@dataclass
class ServerConfig:
    """Runtime configuration for the local Whisper ASR server."""

    model: str = "kotoba"
    host: str = "127.0.0.1"
    port: int = 8123
    cache_dir: str | None = None
    hf_endpoint: str | None = None
    device: str = "cuda"
    compute_type: str = "float16"
    vad_filter: bool = True
    default_language: str | None = "ja"
    beam_size: int = 5
    allow_unsafe_compute_type: bool = False


def register_nvidia_dll_dirs() -> list[str]:
    """Register ``nvidia/{cublas,cudnn,cuda_runtime}/bin`` from venvs on Windows."""
    added: list[str] = []
    if sys.platform != "win32":
        return added

    candidate_roots: list[Path] = []
    try:
        for sp in site.getsitepackages():
            candidate_roots.append(Path(sp))
    except Exception:
        pass
    try:
        usp = site.getusersitepackages()
        if usp:
            candidate_roots.append(Path(usp))
    except Exception:
        pass
    venv = os.environ.get("VIRTUAL_ENV")
    if venv:
        candidate_roots.append(Path(venv) / "Lib" / "site-packages")
    candidate_roots.append(Path(sys.prefix) / "Lib" / "site-packages")

    seen: set[str] = set()
    for root in candidate_roots:
        nvidia_dir = root / "nvidia"
        if not nvidia_dir.is_dir():
            continue
        for sub in ("cublas", "cudnn", "cuda_runtime"):
            bin_dir = nvidia_dir / sub / "bin"
            if bin_dir.is_dir():
                resolved = str(bin_dir.resolve())
                if resolved not in seen:
                    seen.add(resolved)
                    try:
                        os.add_dll_directory(resolved)
                    except (AttributeError, OSError):
                        pass
                    os.environ["PATH"] = resolved + os.pathsep + os.environ.get("PATH", "")
                    added.append(resolved)
    return added


def _detect_cuda_compute_capability() -> tuple[int, int] | None:
    """Query the primary NVIDIA GPU compute capability via ``nvidia-smi`` without importing torch."""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).strip()
        first_line = out.splitlines()[0].strip() if out else ""
        if "." in first_line:
            major, minor = first_line.split(".", 1)
            return int(major), int(minor)
    except Exception:
        return None
    return None


def resolve_safe_compute_type(
    device: str,
    requested: str,
    *,
    allow_unsafe: bool = False,
) -> str:
    """Return a safe CTranslate2 compute_type, guarding Blackwell (``sm_120+``) against ``int8`` failures."""
    req = (requested or "float16").strip().lower()
    dev = (device or "cuda").strip().lower()

    if req == "auto":
        return "float16" if dev == "cuda" else "int8"

    if dev == "cuda" and req.startswith("int8") and not allow_unsafe:
        cap = _detect_cuda_compute_capability()
        if cap is not None and cap[0] >= 12:
            print(
                f"[fansubkit-asr] Detected Blackwell GPU (sm_{cap[0]}{cap[1]}): "
                f"overriding compute_type={req!r} -> 'float16' to avoid CUBLAS_STATUS_NOT_SUPPORTED. "
                "(Pass --allow-unsafe-compute-type to force.)",
                flush=True,
            )
            return "float16"
    return req


def resolve_model_id(requested: str | None, default_model: str) -> str:
    """Map preset names or OpenAI ``whisper-1`` alias to a concrete HuggingFace/CTranslate2 model ID."""
    if requested and requested in MODEL_PRESETS:
        return MODEL_PRESETS[requested]
    if not requested or requested == "whisper-1":
        return MODEL_PRESETS.get(default_model, default_model)
    return requested


def supports_word_timestamps(model_id: str) -> bool:
    """Distilled 2-layer Whisper models (kotoba/distil) crash in CTranslate2 when word_timestamps=True."""
    lowered = model_id.lower()
    return not any(tag in lowered for tag in ("kotoba", "distil"))


def decode_audio_ffmpeg(path: str, sr: int = 16000) -> Any:
    """Decode arbitrary media to 16 kHz mono float32 numpy waveform via ffmpeg (bypasses PyAV)."""
    import numpy as np

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-threads",
        "0",
        "-i",
        path,
        "-f",
        "s16le",
        "-ac",
        "1",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sr),
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")[-400:]
        raise RuntimeError(f"ffmpeg decode failed ({proc.returncode}): {err}")
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def _format_srt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _segments_to_srt(segments: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start_ts = _format_srt_timestamp(float(seg["start"]))
        end_ts = _format_srt_timestamp(float(seg["end"]))
        blocks.append(f"{idx}\n{start_ts} --> {end_ts}\n{seg['text']}\n")
    return "\n".join(blocks)


def create_app(config: ServerConfig | None = None) -> Any:
    """Build and return the FastAPI ASGI application (lazy-importing FastAPI & faster-whisper)."""
    cfg = config or ServerConfig()

    if cfg.cache_dir:
        cache_path = Path(cfg.cache_dir).expanduser().resolve()
        cache_path.mkdir(parents=True, exist_ok=True)
        os.environ["HF_HOME"] = str(cache_path)
    if cfg.hf_endpoint:
        os.environ["HF_ENDPOINT"] = cfg.hf_endpoint

    dll_dirs = register_nvidia_dll_dirs()
    effective_compute_type = resolve_safe_compute_type(
        cfg.device,
        cfg.compute_type,
        allow_unsafe=cfg.allow_unsafe_compute_type,
    )

    try:
        from fastapi import FastAPI, File, Form, HTTPException, UploadFile
        from fastapi.responses import PlainTextResponse
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "Local ASR server requires optional dependencies. "
            "Install with: pip install 'fansubkit[asr]'"
        ) from exc

    app = FastAPI(title="fansubkit Local OpenAI-Compatible Whisper ASR")

    state: dict[str, Any] = {
        "lock": threading.Lock(),
        "model": None,
        "model_id": None,
    }

    def _get_model(model_id: str) -> Any:
        if state["model"] is not None and state["model_id"] == model_id:
            return state["model"]
        if state["model"] is not None:
            state["model"] = None
            state["model_id"] = None
            gc.collect()
        print(
            f"[fansubkit-asr] Loading model={model_id} device={cfg.device} "
            f"compute_type={effective_compute_type} (HF_HOME={os.environ.get('HF_HOME', '<default>')})",
            flush=True,
        )
        state["model"] = WhisperModel(
            model_id,
            device=cfg.device,
            compute_type=effective_compute_type,
        )
        state["model_id"] = model_id
        return state["model"]

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "default_model": resolve_model_id(None, cfg.model),
            "loaded_model": state["model_id"],
            "device": cfg.device,
            "compute_type": effective_compute_type,
            "vad_filter": cfg.vad_filter,
            "hf_home": os.environ.get("HF_HOME"),
            "hf_endpoint": os.environ.get("HF_ENDPOINT"),
            "nvidia_dll_dirs": dll_dirs,
        }

    @app.get("/v1/models")
    def list_models() -> dict[str, Any]:
        ids = ["whisper-1", *MODEL_PRESETS.keys()]
        return {
            "object": "list",
            "data": [{"id": mid, "object": "model", "owned_by": "fansubkit-local-asr"} for mid in ids],
        }

    @app.post("/unload")
    def unload() -> dict[str, Any]:
        with state["lock"]:
            was_loaded = state["model_id"]
            state["model"] = None
            state["model_id"] = None
            gc.collect()
            if "torch" in sys.modules:
                try:
                    torch_mod = sys.modules["torch"]
                    if torch_mod.cuda.is_available():
                        torch_mod.cuda.empty_cache()
                except Exception:
                    pass
        return {"status": "unloaded", "previous_model": was_loaded}

    @app.post("/v1/audio/transcriptions")
    async def create_transcription(
        file: UploadFile = File(...),
        model: str = Form("whisper-1"),
        language: str | None = Form(None),
        prompt: str | None = Form(None),
        response_format: str = Form("verbose_json"),
        temperature: float = Form(0.0),
    ) -> Any:
        suffix = Path(file.filename or "audio.wav").suffix or ".wav"
        tmp_path: str | None = None
        t0 = time.perf_counter()

        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp_path = tmp.name
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    tmp.write(chunk)

            audio = decode_audio_ffmpeg(tmp_path)
            target_model_id = resolve_model_id(model, cfg.model)
            use_word_ts = supports_word_timestamps(target_model_id)
            lang = language if language not in (None, "", "auto") else cfg.default_language
            if lang == "auto":
                lang = None

            with state["lock"]:
                asr = _get_model(target_model_id)
                segments_iter, info = asr.transcribe(
                    audio,
                    language=lang,
                    initial_prompt=prompt or None,
                    temperature=temperature,
                    beam_size=cfg.beam_size,
                    vad_filter=cfg.vad_filter,
                    vad_parameters={"min_silence_duration_ms": 400},
                    word_timestamps=use_word_ts,
                    # Disable previous-text conditioning to prevent repetition hallucinations over BGM
                    condition_on_previous_text=False,
                )
                segments_list = list(segments_iter)

                segments_out: list[dict[str, Any]] = []
                words_out: list[dict[str, Any]] = []
                full_text_parts: list[str] = []

                for idx, seg in enumerate(segments_list):
                    seg_text = (seg.text or "").strip()
                    if not seg_text:
                        continue
                    full_text_parts.append(seg_text)
                    seg_words: list[dict[str, Any]] = []
                    if seg.words:
                        for w in seg.words:
                            w_text = (w.word or "").strip()
                            if not w_text:
                                continue
                            w_entry = {
                                "word": w_text,
                                "start": round(float(w.start), 3),
                                "end": round(float(w.end), 3),
                            }
                            words_out.append(w_entry)
                            seg_words.append(w_entry)
                    seg_entry: dict[str, Any] = {
                        "id": idx,
                        "start": round(float(seg.start), 3),
                        "end": round(float(seg.end), 3),
                        "text": seg_text,
                    }
                    if seg_words:
                        seg_entry["words"] = seg_words
                    segments_out.append(seg_entry)

            elapsed = time.perf_counter() - t0
            duration = float(getattr(info, "duration", 0.0) or (len(audio) / 16000.0))
            print(
                f"[fansubkit-asr] Done {file.filename}: audio={duration:.1f}s, "
                f"segments={len(segments_out)}, words={len(words_out)}, elapsed={elapsed:.1f}s",
                flush=True,
            )

            full_text = "".join(full_text_parts)
            fmt = (response_format or "verbose_json").strip().lower()
            if fmt == "text":
                return PlainTextResponse(full_text)
            if fmt == "srt":
                return PlainTextResponse(_segments_to_srt(segments_out))
            if fmt == "json":
                return {"text": full_text}

            return {
                "task": "transcribe",
                "language": getattr(info, "language", lang or "unknown"),
                "duration": round(duration, 3),
                "text": full_text,
                "words": words_out,
                "segments": segments_out,
            }
        except Exception as exc:
            traceback.print_exc()
            raise HTTPException(status_code=500, detail=f"Local ASR failed: {exc}") from exc
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    return app


def run_server(config: ServerConfig) -> None:
    """Create the ASGI app and launch Uvicorn."""
    try:
        import uvicorn
    except ImportError as exc:
        raise RuntimeError(
            "Local ASR server requires uvicorn. Install with: pip install 'fansubkit[asr]'"
        ) from exc

    app = create_app(config)
    uvicorn.run(app, host=config.host, port=config.port)


def add_serve_args(parser: argparse.ArgumentParser) -> None:
    """Register CLI arguments for ``fansubkit asr serve``."""
    parser.add_argument(
        "--model",
        default=os.environ.get("FANSUBKIT_ASR_MODEL") or os.environ.get("ASR_MODEL") or "kotoba",
        help="Model preset (kotoba, turbo, large-v3) or HuggingFace/CTranslate2 model ID (default: kotoba)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("FANSUBKIT_ASR_HOST") or os.environ.get("ASR_HOST") or "127.0.0.1",
        help="Bind host (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("FANSUBKIT_ASR_PORT") or os.environ.get("ASR_PORT") or "8123"),
        help="Bind port (default: 8123)",
    )
    parser.add_argument(
        "--cache-dir",
        default=os.environ.get("FANSUBKIT_ASR_CACHE_DIR") or os.environ.get("HF_HOME"),
        help="HuggingFace model cache directory (sets HF_HOME)",
    )
    parser.add_argument(
        "--hf-endpoint",
        default=os.environ.get("FANSUBKIT_HF_ENDPOINT") or os.environ.get("HF_ENDPOINT"),
        help="Optional HuggingFace mirror endpoint (e.g. https://hf-mirror.com)",
    )
    parser.add_argument(
        "--device",
        default=os.environ.get("FANSUBKIT_ASR_DEVICE") or os.environ.get("ASR_DEVICE") or "cuda",
        help="Inference device: cuda or cpu (default: cuda)",
    )
    parser.add_argument(
        "--compute-type",
        default=os.environ.get("FANSUBKIT_ASR_COMPUTE_TYPE")
        or os.environ.get("ASR_COMPUTE_TYPE")
        or "float16",
        help="CTranslate2 compute_type (default: float16; safe for RTX 50-series Blackwell)",
    )
    parser.add_argument(
        "--language",
        default=os.environ.get("FANSUBKIT_ASR_LANGUAGE", "ja"),
        help="Default transcription language when client omits it ('auto' for detection, default: ja)",
    )
    parser.add_argument(
        "--beam-size",
        type=int,
        default=5,
        help="Whisper beam search size (default: 5)",
    )
    parser.add_argument(
        "--no-vad",
        action="store_true",
        help="Disable Silero VAD filter",
    )
    parser.add_argument(
        "--allow-unsafe-compute-type",
        action="store_true",
        help="Allow int8 compute types even on Blackwell (sm_120+) GPUs",
    )


def run_from_args(args: argparse.Namespace) -> None:
    cfg = ServerConfig(
        model=args.model,
        host=args.host,
        port=args.port,
        cache_dir=args.cache_dir,
        hf_endpoint=args.hf_endpoint,
        device=args.device,
        compute_type=args.compute_type,
        vad_filter=not args.no_vad,
        default_language=args.language,
        beam_size=args.beam_size,
        allow_unsafe_compute_type=args.allow_unsafe_compute_type,
    )
    run_server(cfg)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Run a local OpenAI-compatible Whisper ASR server (Windows/RTX 50-series safe)."
    )
    add_serve_args(parser)
    args = parser.parse_args(argv)
    run_from_args(args)


if __name__ == "__main__":
    main()
