"""WeSpeaker ResNet34-LM ONNX speaker diarization on clean vocals or speech audio.

Architecture:
1. Extract 256-dim speaker embeddings using WeSpeaker ResNet34-LM ONNX over Kaldi 80-dim Fbank + CMN.
2. Perform duration-weighted spherical k-means clustering (2 or N speakers) in cosine space.
3. Deterministically order clusters either by median fundamental frequency (YIN F0 + low-frequency energy,
   useful for low-vs-high voice duos) or by first appearance time.
4. Flag short (<0.45s) or low-margin (<0.08 cosine gap) segments with ``uncertain=True`` for human/QA review.

All heavy dependencies (``numpy``, ``onnxruntime``) are lazy-imported inside runtime functions so importing
this module stays zero-dependency and instant.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.request
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

SR = 16000
FRAME_LEN = 512
HOP_LEN = 160
MIN_LAG = 38
MAX_LAG = 214

WESPEAKER_MODEL_FILENAME = "voxceleb_resnet34_LM.onnx"
WESPEAKER_HF_REPO = "Wespeaker/wespeaker-voxceleb-resnet34-LM"
WESPEAKER_HF_PATH = f"resolve/main/{WESPEAKER_MODEL_FILENAME}"


def default_model_path() -> Path:
    """Resolve the default WeSpeaker ONNX cache location."""
    env_path = os.environ.get("FANSUBKIT_WESPEAKER_ONNX")
    if env_path:
        return Path(env_path).expanduser()
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return cache_home / "fansubkit" / "models" / "wespeaker" / WESPEAKER_MODEL_FILENAME


def model_download_url(hf_endpoint: str | None = None) -> str:
    base = (hf_endpoint or os.environ.get("HF_ENDPOINT") or "https://huggingface.co").rstrip("/")
    return f"{base}/{WESPEAKER_HF_REPO}/{WESPEAKER_HF_PATH}"


def download_wespeaker_model(target_path: Path, hf_endpoint: str | None = None) -> Path:
    """Download the WeSpeaker ResNet34-LM ONNX model atomically."""
    url = model_download_url(hf_endpoint)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + ".part")
    print(f"[fansubkit-diarize] Downloading WeSpeaker ONNX from {url} -> {target_path}", flush=True)
    try:
        urllib.request.urlretrieve(url, tmp_path)
        tmp_path.replace(target_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target_path


def resolve_speaker_names(speakers: str | None, num_speakers: int | None) -> list[str]:
    """Parse ``--speakers`` and ``--num-speakers`` into an ordered list of speaker labels."""
    if speakers:
        names = [s.strip() for s in speakers.split(",") if s.strip()]
        if not names:
            raise ValueError("--speakers must contain at least one non-empty speaker label.")
        if num_speakers is not None and num_speakers != len(names):
            raise ValueError(
                f"--num-speakers ({num_speakers}) does not match count of --speakers ({len(names)})."
            )
        return names

    count = num_speakers if num_speakers is not None else 2
    if count < 1:
        raise ValueError("--num-speakers must be >= 1.")
    if count == 2:
        return ["SPEAKER_A", "SPEAKER_B"]
    return [f"SPEAKER_{i + 1}" for i in range(count)]


def decode_audio_f32(media_path: Path) -> Any:
    """Decode input audio/video to 16 kHz mono float32 waveform via ffmpeg."""
    import numpy as np

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(media_path),
        "-ac",
        "1",
        "-ar",
        str(SR),
        "-f",
        "f32le",
        "-",
    ]
    raw = subprocess.check_output(cmd)
    return np.frombuffer(raw, dtype=np.float32).copy()


def _kaldi_mel_fb(
    sr: int = 16000,
    n_fft: int = 512,
    n_mels: int = 80,
    fmin: float = 20.0,
    fmax: float = 7600.0,
) -> Any:
    import numpy as np

    def hz_to_mel(hz: Any) -> Any:
        return 1127.0 * np.log(1.0 + hz / 700.0)

    mels = np.linspace(hz_to_mel(fmin), hz_to_mel(fmax), n_mels + 2)
    freqs_bins = np.fft.rfftfreq(n_fft, 1.0 / sr)
    mel_bins = hz_to_mel(freqs_bins)

    fb = np.zeros((n_mels, len(freqs_bins)), dtype=np.float32)
    for m in range(n_mels):
        left, center, right = mels[m], mels[m + 1], mels[m + 2]
        up = (mel_bins - left) / max(1e-6, center - left)
        down = (right - mel_bins) / max(1e-6, right - center)
        fb[m] = np.maximum(0.0, np.minimum(up, down))
    return fb


_FBANK_CACHE: dict[str, Any] = {}


def extract_kaldi_fbank(wav: Any) -> Any:
    """Compute Kaldi-compatible 80-dim log Mel filterbank with utterance-level CMN."""
    import numpy as np

    if "mel80" not in _FBANK_CACHE:
        _FBANK_CACHE["mel80"] = _kaldi_mel_fb()
        _FBANK_CACHE["povey"] = (np.hanning(400) ** 0.85).astype(np.float32)
    mel_80 = _FBANK_CACHE["mel80"]
    povey_win = _FBANK_CACHE["povey"]

    if len(wav) < 400:
        wav = np.pad(wav, (0, 400 - len(wav)))
    x = wav.astype(np.float32)
    n_frames = 1 + (len(x) - 400) // 160
    idx = np.arange(400)[None, :] + np.arange(n_frames)[:, None] * 160
    frames = x[idx]
    frames = frames - np.mean(frames, axis=1, keepdims=True)
    pe = np.empty_like(frames)
    pe[:, 0] = frames[:, 0] * (1.0 - 0.97)
    pe[:, 1:] = frames[:, 1:] - 0.97 * frames[:, :-1]
    pe = pe * povey_win[None, :]
    spec = np.abs(np.fft.rfft(pe, n=512, axis=1)) ** 2
    mel_e = np.log(np.maximum(1e-10, np.dot(spec, mel_80.T)))
    mel_e = mel_e - np.mean(mel_e, axis=0, keepdims=True)
    return mel_e.astype(np.float32)


def extract_acoustic_stats(samples: Any) -> tuple[Any, Any]:
    """Extract chunked YIN F0 estimates (keeps peak RAM low even on multi-hour broadcasts)."""
    import numpy as np

    n_samples = len(samples)
    if n_samples < FRAME_LEN + MAX_LAG:
        return np.zeros(0), np.zeros(0)

    n_frames = 1 + (n_samples - FRAME_LEN) // HOP_LEN
    frame_offsets = np.arange(FRAME_LEN)[None, :]

    rms = np.empty(n_frames, dtype=np.float64)
    rms_chunk = 20000
    for f0_i in range(0, n_frames, rms_chunk):
        f1_i = min(n_frames, f0_i + rms_chunk)
        idx = frame_offsets + np.arange(f0_i, f1_i)[:, None] * HOP_LEN
        chunk_frames = samples[idx].astype(np.float64)
        rms[f0_i:f1_i] = np.sqrt(np.mean(chunk_frames * chunk_frames, axis=1) + 1e-12)

    noise_floor = max(float(np.percentile(rms, 15)) * 2.5, 0.008)
    active_idx = np.where(rms > noise_floor)[0]

    f0 = np.zeros(n_frames, dtype=np.float64)
    times = (np.arange(n_frames) * HOP_LEN + FRAME_LEN / 2) / SR
    if len(active_idx) == 0:
        return times, f0

    w_yin = FRAME_LEN - MAX_LAG
    taus = np.arange(1, MAX_LAG + 1, dtype=np.float64)[None, :]
    yin_chunk = 10000
    for a0 in range(0, len(active_idx), yin_chunk):
        sub_idx = active_idx[a0 : a0 + yin_chunk]
        idx = frame_offsets + sub_idx[:, None] * HOP_LEN
        act_frames = samples[idx].astype(np.float64)

        diff = np.zeros((len(sub_idx), MAX_LAG + 1), dtype=np.float64)
        x0 = act_frames[:, :w_yin]
        for tau in range(1, MAX_LAG + 1):
            d = x0 - act_frames[:, tau : tau + w_yin]
            diff[:, tau] = np.sum(d * d, axis=1)

        cumsum = np.cumsum(diff[:, 1:], axis=1)
        cmndf = np.ones_like(diff)
        cmndf[:, 1:] = diff[:, 1:] / (cumsum / taus + 1e-12)

        sub = cmndf[:, MIN_LAG : MAX_LAG + 1]
        act_f0 = np.zeros(len(sub_idx), dtype=np.float64)
        for k in range(len(sub_idx)):
            row = sub[k]
            picked_rel = -1
            for r in range(1, len(row) - 1):
                if row[r] < 0.18 and row[r] <= row[r - 1] and row[r] <= row[r + 1]:
                    picked_rel = r
                    break
            if picked_rel == -1:
                r_min = int(np.argmin(row))
                if row[r_min] < 0.25:
                    picked_rel = r_min
            if picked_rel != -1:
                tau = picked_rel + MIN_LAG
                if 1 <= tau < MAX_LAG:
                    s0, s1, s2 = cmndf[k, tau - 1], cmndf[k, tau], cmndf[k, tau + 1]
                    denom = 2.0 * (s0 - 2.0 * s1 + s2)
                    adj = (s0 - s2) / denom if abs(denom) > 1e-12 else 0.0
                    tau_f = max(float(MIN_LAG), min(float(MAX_LAG), tau + adj))
                else:
                    tau_f = float(tau)
                act_f0[k] = SR / tau_f

        f0[sub_idx] = act_f0

    return times, f0


def _segment_low_ratio(wav: Any, t0: float, t1: float) -> float:
    import numpy as np

    i0 = max(0, int(t0 * SR))
    i1 = min(len(wav), int(t1 * SR))
    chunk = wav[i0:i1]
    if len(chunk) < 256:
        return 0.0
    spec = np.abs(np.fft.rfft(chunk)) ** 2
    freqs = np.fft.rfftfreq(len(chunk), 1.0 / SR)
    e_low = float(np.sum(spec[(freqs >= 80) & (freqs <= 185)]))
    e_tot = float(np.sum(spec[(freqs >= 80) & (freqs <= 4000)])) + 1e-9
    return e_low / e_tot


def _cluster_embeddings(embeddings: Any, durations: Any, k: int) -> Any:
    """Duration-weighted spherical k-means in unit cosine space; returns (k, D) centroids."""
    import numpy as np

    n_samples = len(embeddings)
    if k == 1 or n_samples == 1:
        c = (embeddings * durations[:, None]).sum(axis=0) / max(float(durations.sum()), 1e-9)
        c = c / (np.linalg.norm(c) + 1e-9)
        return c[None, :]

    long_mask = durations >= min(1.2, float(np.median(durations)))
    fit_e = embeddings[long_mask] if int(np.sum(long_mask)) >= max(4, k * 2) else embeddings

    if k == 2:
        # Deterministic SVD/PCA initialization along the primary speaker variance axis
        xc = fit_e - fit_e.mean(axis=0, keepdims=True)
        _, _, vt = np.linalg.svd(xc, full_matrices=False)
        pc1 = xc @ vt[0]
        c0 = fit_e[pc1 >= np.percentile(pc1, 75)].mean(axis=0)
        c1 = fit_e[pc1 <= np.percentile(pc1, 25)].mean(axis=0)
        centroids = np.stack([c0, c1], axis=0)
    else:
        # Deterministic farthest-first (cosine k-means++) initialization starting from longest segment
        fit_dur = durations[long_mask] if len(fit_e) < len(embeddings) else durations
        first_idx = int(np.argmax(fit_dur))
        chosen = [fit_e[first_idx]]
        for _ in range(1, k):
            sims = fit_e @ np.stack(chosen, axis=0).T
            max_sim = sims.max(axis=1)
            next_idx = int(np.argmin(max_sim))
            chosen.append(fit_e[next_idx])
        centroids = np.stack(chosen, axis=0)

    centroids = centroids / (np.linalg.norm(centroids, axis=1, keepdims=True) + 1e-9)

    for _ in range(16):
        sims = embeddings @ centroids.T
        labels = np.argmax(sims, axis=1)
        new_centroids = centroids.copy()
        for ci in range(k):
            mask = labels == ci
            if int(np.sum(mask)) >= 1:
                w = durations[mask][:, None]
                c = (embeddings[mask] * w).sum(axis=0) / max(float(w.sum()), 1e-9)
                new_centroids[ci] = c / (np.linalg.norm(c) + 1e-9)
        if np.allclose(centroids, new_centroids, atol=1e-4):
            centroids = new_centroids
            break
        centroids = new_centroids

    return centroids


def diarize_segments(
    wav: Any,
    segs: list[dict[str, Any]],
    *,
    model_path: Path | None = None,
    speaker_names: list[str] | None = None,
    order_by: str = "auto",
    margin_threshold: float = 0.08,
    min_certain_duration: float = 0.45,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run WeSpeaker ONNX diarization over pre-segmented speech intervals.

    Parameters
    ----------
    wav:
        16 kHz mono float32 numpy waveform.
    segs:
        List of segment dicts with ``start`` and ``end`` (and optional ``id``, ``text``).
    model_path:
        Path to ``voxceleb_resnet34_LM.onnx``. Defaults to ``default_model_path()``.
    speaker_names:
        Ordered speaker labels (length determines cluster count ``k``). Defaults to ``["SPEAKER_A", "SPEAKER_B"]``.
    order_by:
        Cluster-to-label ordering strategy: ``"pitch"`` (ascending F0: lowest voice -> first label),
        ``"appearance"`` (first occurrence time), or ``"auto"`` (``"pitch"`` for 2 speakers, ``"appearance"`` for >2).
    """
    import numpy as np

    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise RuntimeError(
            "Speaker diarization requires onnxruntime. Install with: pip install 'fansubkit[diarize]'"
        ) from exc

    names = speaker_names or ["SPEAKER_A", "SPEAKER_B"]
    k = len(names)
    if not segs:
        return [], {"engine": "wespeaker_resnet34_lm_onnx", "num_speakers": k, "speakers": names}

    if k == 1 or len(segs) < k:
        only_name = names[0]
        results = [
            {
                **seg,
                "speaker": only_name,
                "scores": {only_name: 1.0},
                "margin": 1.0,
                "uncertain": False,
            }
            for seg in segs
        ]
        return results, {
            "engine": "wespeaker_resnet34_lm_onnx",
            "num_speakers": 1,
            "speakers": [only_name],
        }

    onnx_path = (model_path or default_model_path()).expanduser()
    if not onnx_path.exists():
        raise FileNotFoundError(
            f"WeSpeaker ONNX model not found at: {onnx_path}\n"
            f"Download it from:\n  {model_download_url()}\n"
            f"Or pass --download-model / --model-path <path-to-{WESPEAKER_MODEL_FILENAME}>."
        )

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name

    embs = []
    for seg in segs:
        t0, t1 = float(seg["start"]), float(seg["end"])
        i0 = max(0, int((t0 - 0.05) * SR))
        i1 = min(len(wav), int((t1 + 0.05) * SR))
        if i1 - i0 < int(0.6 * SR):
            mid = (i0 + i1) // 2
            i0 = max(0, mid - int(0.3 * SR))
            i1 = min(len(wav), mid + int(0.3 * SR))
        fb = extract_kaldi_fbank(wav[i0:i1])[None, :, :]
        emb = sess.run(None, {input_name: fb})[0][0]
        emb = emb / (np.linalg.norm(emb) + 1e-9)
        embs.append(emb)

    emb_mat = np.array(embs, dtype=np.float32)
    durations = np.array([max(0.1, float(s["end"]) - float(s["start"])) for s in segs], dtype=np.float32)
    centroids = _cluster_embeddings(emb_mat, durations, k)

    raw_sims = emb_mat @ centroids.T
    raw_labels = np.argmax(raw_sims, axis=1)

    effective_order = ("pitch" if k == 2 else "appearance") if order_by == "auto" else order_by

    cluster_f0: list[float] = []
    cluster_low: list[float] = []
    if effective_order == "pitch":
        times, f0 = extract_acoustic_stats(wav)
        for ci in range(k):
            mask = raw_labels == ci
            f_vals: list[float] = []
            low_vals: list[float] = []
            for idx_seg in np.where(mask)[0]:
                seg = segs[idx_seg]
                t0, t1 = float(seg["start"]), float(seg["end"])
                mm = (times >= t0) & (times <= t1) & (f0 > 0)
                if int(mm.sum()) >= 3:
                    f_vals.append(float(np.percentile(f0[mm], 25)))
                low_vals.append(_segment_low_ratio(wav, t0, t1))
            cluster_f0.append(float(np.median(f_vals)) if f_vals else 175.0)
            cluster_low.append(float(np.median(low_vals)) if low_vals else 0.01)

        # Lower voice score = lower F0 & higher 80-185 Hz energy
        pitch_rank_key = [cluster_f0[ci] / 30.0 - cluster_low[ci] * 80.0 for ci in range(k)]
        order = sorted(range(k), key=lambda ci: pitch_rank_key[ci])
    else:
        first_seen: list[float] = []
        for ci in range(k):
            idxs = np.where(raw_labels == ci)[0]
            first_seen.append(float(segs[int(idxs[0])]["start"]) if len(idxs) else 1e18)
        order = sorted(range(k), key=lambda ci: first_seen[ci])

    ordered_centroids = centroids[order]
    sims = emb_mat @ ordered_centroids.T

    results: list[dict[str, Any]] = []
    for i, seg in enumerate(segs):
        dur = float(seg["end"]) - float(seg["start"])
        row = sims[i]
        top_idx = int(np.argmax(row))
        sorted_vals = np.sort(row)[::-1]
        margin = float(sorted_vals[0] - sorted_vals[1]) if k >= 2 else 1.0
        speaker = names[top_idx]
        uncertain = (margin < margin_threshold) or (dur < min_certain_duration)
        results.append(
            {
                **seg,
                "speaker": speaker,
                "scores": {names[ci]: round(float(row[ci]), 3) for ci in range(k)},
                "margin": round(margin, 3),
                "uncertain": bool(uncertain),
            }
        )

    # Inter-cluster maximum cosine similarity diagnostic
    cos_mat = ordered_centroids @ ordered_centroids.T
    off_diag = [float(cos_mat[i, j]) for i in range(k) for j in range(i + 1, k)]
    meta: dict[str, Any] = {
        "engine": "wespeaker_resnet34_lm_onnx",
        "num_speakers": k,
        "speakers": names,
        "order_by": effective_order,
        "cluster_cosine_max": round(max(off_diag), 3) if off_diag else 0.0,
    }
    if effective_order == "pitch" and cluster_f0:
        meta["cluster_f0_p25"] = {names[new_i]: round(cluster_f0[old_i], 1) for new_i, old_i in enumerate(order)}
    return results, meta


def _parse_srt_time(t: str) -> float:
    h, m, s_ms = t.split(":")
    s, ms = s_ms.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def load_segments(seg_path: Path) -> list[dict[str, Any]]:
    """Load speech segments from ``.json``, ``.toml``, or ``.srt``."""
    suf = seg_path.suffix.lower()
    if suf == ".json":
        data = json.loads(seg_path.read_text(encoding="utf-8"))
        return data["segments"] if isinstance(data, dict) and "segments" in data else data
    if suf == ".toml":
        data = tomllib.loads(seg_path.read_text(encoding="utf-8"))
        return [
            {
                "id": s.get("id"),
                "start": float(s["start"]),
                "end": float(s["end"]),
                "text": s.get("text") or s.get("ja", ""),
                **({"speaker": s["speaker"]} if "speaker" in s else {}),
            }
            for s in data.get("segments", [])
        ]
    if suf == ".srt":
        raw = seg_path.read_text(encoding="utf-8-sig").strip()
        out: list[dict[str, Any]] = []
        for idx, block in enumerate(re.split(r"\r?\n\r?\n", raw), start=1):
            parts = [p.strip() for p in block.splitlines() if p.strip()]
            if len(parts) < 3:
                continue
            m = re.match(r"(\d\d:\d\d:\d\d,\d\d\d)\s*-->\s*(\d\d:\d\d:\d\d,\d\d\d)", parts[1])
            if not m:
                continue
            out.append(
                {
                    "id": idx,
                    "start": _parse_srt_time(m.group(1)),
                    "end": _parse_srt_time(m.group(2)),
                    "text": " ".join(parts[2:]),
                }
            )
        return out
    raise ValueError(f"Unsupported segments file format: {seg_path}")


def diarize_file(
    audio_path: Path,
    segments: list[dict[str, Any]] | Path,
    *,
    model_path: Path | None = None,
    speakers: str | None = None,
    num_speakers: int | None = None,
    order_by: str = "auto",
    download_model: bool = False,
    hf_endpoint: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """High-level helper to decode audio, optionally download the ONNX model, and diarize segments."""
    names = resolve_speaker_names(speakers, num_speakers)
    resolved_model = (model_path or default_model_path()).expanduser()
    if download_model and not resolved_model.exists():
        download_wespeaker_model(resolved_model, hf_endpoint=hf_endpoint)
    segs = load_segments(segments) if isinstance(segments, Path) else segments
    wav = decode_audio_f32(audio_path)
    return diarize_segments(wav, segs, model_path=resolved_model, speaker_names=names, order_by=order_by)


def add_diarize_args(parser: argparse.ArgumentParser) -> None:
    """Register CLI arguments for ``fansubkit asr diarize``."""
    parser.add_argument("--audio", required=True, type=Path, help="Input audio/video path (vocals track recommended)")
    parser.add_argument("--segments", required=True, type=Path, help="Input segments (.json, .toml, or .srt)")
    parser.add_argument("--out", type=Path, default=None, help="Output diarization JSON path")
    parser.add_argument(
        "--speakers",
        default=None,
        help="Comma-separated speaker labels (e.g. 'SPEAKER_A,SPEAKER_B'; ordered low-to-high pitch when --order-by pitch)",
    )
    parser.add_argument(
        "--num-speakers",
        type=int,
        default=None,
        help="Number of speakers (default: len(--speakers) or 2)",
    )
    parser.add_argument(
        "--model-path",
        type=Path,
        default=None,
        help=f"Path to {WESPEAKER_MODEL_FILENAME} (defaults to FANSUBKIT_WESPEAKER_ONNX or ~/.cache/fansubkit/models/wespeaker/)",
    )
    parser.add_argument(
        "--download-model",
        action="store_true",
        help="Automatically download WeSpeaker ResNet34-LM ONNX model if missing",
    )
    parser.add_argument(
        "--hf-endpoint",
        default=None,
        help="Optional HuggingFace mirror endpoint for --download-model",
    )
    parser.add_argument(
        "--order-by",
        choices=["auto", "pitch", "appearance"],
        default="auto",
        help="Cluster label ordering: 'pitch' (lowest voice first), 'appearance' (first seen), or 'auto' (default)",
    )
    parser.add_argument(
        "--eval-gt",
        action="store_true",
        help="Evaluate accuracy against existing 'speaker' labels in input segments",
    )


def run_from_args(args: argparse.Namespace) -> None:
    segs = load_segments(args.segments)
    results, meta = diarize_file(
        args.audio,
        segs,
        model_path=args.model_path,
        speakers=args.speakers,
        num_speakers=args.num_speakers,
        order_by=args.order_by,
        download_model=args.download_model,
        hf_endpoint=args.hf_endpoint,
    )
    print(f"[fansubkit-diarize] {meta}")

    if args.eval_gt:
        valid_names = set(meta.get("speakers", []))
        gt_vals = [s.get("speaker") for s in segs]
        correct = sum(1 for i, r in enumerate(results) if gt_vals[i] in valid_names and r["speaker"] == gt_vals[i])
        total = sum(1 for g in gt_vals if g in valid_names)
        unc = sum(1 for r in results if r["uncertain"])
        print(f"[eval] Accuracy: {correct}/{total} ({100.0 * correct / max(1, total):.1f}%), uncertain={unc}/{len(results)}")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps({"meta": meta, "segments": results}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Wrote diarization JSON: {args.out}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="WeSpeaker ResNet34-LM ONNX speaker diarizer")
    add_diarize_args(parser)
    args = parser.parse_args(argv)
    run_from_args(args)


if __name__ == "__main__":
    main()
