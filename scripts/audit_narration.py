#!/usr/bin/env python3
"""
audit_narration.py — Diagnóstico de audio para videos NewsViral PRO.

Uso:
    python scripts/audit_narration.py video_viral.mp4
    python scripts/audit_narration.py video_viral.mp4 --segment-secs 8

Reporta:
    - LUFS integrado del video completo
    - LUFS por segmento (default: 5s)
    - Peak diff entre segmentos consecutivos
    - Silencios > 200ms (posibles cortes entre escenas)
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


def run_ffmpeg(args: list[str], capture_stderr: bool = True) -> str:
    """Corre ffmpeg y devuelve stderr (donde ffmpeg escribe sus métricas)."""
    result = subprocess.run(
        ["ffmpeg"] + args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    return result.stderr


def get_duration(path: str) -> float:
    """Duración del archivo en segundos via ffprobe."""
    out = subprocess.run(
        [
            "ffprobe", "-v", "quiet",
            "-show_entries", "format=duration",
            "-of", "csv=p=0",
            path,
        ],
        capture_output=True,
        text=True,
    )
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def measure_lufs_integrated(path: str, start: float = 0.0, duration=None) -> dict:
    """Mide LUFS integrado y true peak de un segmento de audio."""
    args = ["-i", path]
    if start > 0:
        args = ["-ss", str(start)] + args
    if duration is not None:
        args += ["-t", str(duration)]
    args += ["-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]

    stderr = run_ffmpeg(args)

    integrated = None
    true_peak = None
    for line in stderr.splitlines():
        if "I:" in line and "LUFS" in line:
            m = re.search(r"I:\s+([-\d.]+)\s+LUFS", line)
            if m:
                integrated = float(m.group(1))
        if "True peak:" in line:
            m = re.search(r"True peak:\s+([-\d.]+)\s+dBFS", line)
            if m:
                true_peak = float(m.group(1))

    return {"lufs": integrated, "true_peak_dbfs": true_peak}


def detect_silences(path: str, threshold_db: float = -40.0, min_duration: float = 0.2) -> list[dict]:
    """Detecta silencios usando silencedetect. Devuelve lista de {start, end, duration}."""
    args = [
        "-i", path,
        "-af", f"silencedetect=n={threshold_db}dB:d={min_duration}",
        "-f", "null", "-",
    ]
    stderr = run_ffmpeg(args)

    silences = []
    current: dict = {}
    for line in stderr.splitlines():
        if "silence_start" in line:
            m = re.search(r"silence_start: ([\d.]+)", line)
            if m:
                current = {"start": float(m.group(1))}
        if "silence_end" in line:
            m = re.search(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", line)
            if m:
                current["end"] = float(m.group(1))
                current["duration"] = float(m.group(2))
                silences.append(current)
                current = {}
    return silences


def loudnorm_measure(path: str) -> dict:
    """Ejecuta loudnorm pasada 1 (medición) y devuelve los valores medidos para pasada 2."""
    args = [
        "-i", path,
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-",
    ]
    stderr = run_ffmpeg(args)

    # loudnorm imprime el JSON al final del stderr
    json_match = re.search(r"\{[^}]+\}", stderr, re.DOTALL)
    if json_match:
        try:
            return json.loads(json_match.group(0))
        except json.JSONDecodeError:
            pass
    return {}


def main():
    parser = argparse.ArgumentParser(description="Diagnóstico de audio NewsViral PRO")
    parser.add_argument("video", help="Ruta al archivo .mp4")
    parser.add_argument(
        "--segment-secs",
        type=float,
        default=5.0,
        help="Duración de cada segmento de análisis (default: 5s)",
    )
    parser.add_argument(
        "--silence-threshold",
        type=float,
        default=-40.0,
        help="Umbral de detección de silencio en dB (default: -40)",
    )
    args = parser.parse_args()

    path = args.video
    if not Path(path).exists():
        print(f"ERROR: no se encontró el archivo '{path}'", file=sys.stderr)
        sys.exit(1)

    duration = get_duration(path)
    if duration == 0:
        print("ERROR: no se pudo determinar la duración del video.", file=sys.stderr)
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  NewsViral PRO — Auditoría de Audio")
    print(f"  Archivo : {path}")
    print(f"  Duración: {duration:.2f}s")
    print(f"{'='*60}\n")

    # ── 1. LUFS integrado global ──────────────────────────────────
    print("1. LUFS integrado global")
    print("   (target: -16 LUFS ± 0.5)")
    global_stats = measure_lufs_integrated(path)
    lufs = global_stats.get("lufs")
    peak = global_stats.get("true_peak_dbfs")
    status = "✅" if lufs is not None and abs(lufs - (-16)) <= 0.5 else "⚠️"
    print(f"   {status} LUFS integrado : {lufs} LUFS")
    print(f"      True peak        : {peak} dBFS\n")

    # ── 2. LUFS por segmento ──────────────────────────────────────
    seg = args.segment_secs
    n_segments = int(duration / seg)
    print(f"2. LUFS por segmento de {seg:.0f}s")
    print("   (diferencias > 1.5 LUFS entre segmentos consecutivos son problemáticas)")
    segment_lufs = []
    for i in range(n_segments):
        start = i * seg
        stats = measure_lufs_integrated(path, start=start, duration=seg)
        l = stats.get("lufs")
        segment_lufs.append(l)
        marker = ""
        if i > 0 and l is not None and segment_lufs[i - 1] is not None:
            diff = abs(l - segment_lufs[i - 1])
            marker = f"  ← Δ{diff:.1f} LUFS {'⚠️' if diff > 1.5 else '✅'}"
        print(f"   Segmento {i+1:2d} ({start:.0f}s–{start+seg:.0f}s): {l} LUFS{marker}")
    print()

    # ── 3. Peak diff entre segmentos ──────────────────────────────
    print("3. Peak diff entre segmentos consecutivos")
    print("   (objetivo: < 3 dB entre segmentos adyacentes)")
    prev_peak = None
    for i in range(n_segments):
        start = i * seg
        stats = measure_lufs_integrated(path, start=start, duration=seg)
        p = stats.get("true_peak_dbfs")
        if prev_peak is not None and p is not None:
            diff = abs(p - prev_peak)
            status = "✅" if diff < 3 else "⚠️"
            print(f"   {status} Seg {i} → {i+1}: Δ{diff:.1f} dBFS (seg{i}={prev_peak}, seg{i+1}={p})")
        prev_peak = p
    print()

    # ── 4. Silencios > 200ms ──────────────────────────────────────
    print("4. Silencios detectados > 200ms")
    print("   (transiciones entre escenas deberían tener 0 silencios > 200ms)")
    silences = detect_silences(path, threshold_db=args.silence_threshold, min_duration=0.2)
    if not silences:
        print("   ✅ No se detectaron silencios > 200ms\n")
    else:
        for s in silences:
            status = "⚠️" if s["duration"] > 0.3 else "ℹ️"
            print(f"   {status} {s['start']:.2f}s → {s['end']:.2f}s  ({s['duration']*1000:.0f}ms)")
        print()

    # ── 5. Loudnorm two-pass (valores para corrección) ────────────
    print("5. Loudnorm — valores medidos (para two-pass)")
    print("   (usar estos valores en la pasada 2 con linear=true para corrección precisa)")
    ln = loudnorm_measure(path)
    if ln:
        keys = ["input_i", "input_tp", "input_lra", "input_thresh", "target_offset"]
        for k in keys:
            print(f"   {k:20s}: {ln.get(k, 'N/A')}")
    else:
        print("   (no se pudieron extraer valores — el audio puede ser muy corto)")
    print()

    print("─" * 60)
    print("Comandos manuales útiles:")
    print(f"  # Detectar silencios con umbral ajustable:")
    print(f"  ffmpeg -i {path} -af silencedetect=n=-40dB:d=0.2 -f null - 2>&1 | grep silence_")
    print(f"  # LUFS integrado completo:")
    print(f"  ffmpeg -i {path} -af ebur128=peak=true -f null - 2>&1 | tail -10")
    print()


if __name__ == "__main__":
    main()
