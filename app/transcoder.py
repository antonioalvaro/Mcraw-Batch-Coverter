import json
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from config import (
    COLOR_PROFILES,
    DATA_DIR,
    DEFAULT_SETTINGS,
    ENCODERS,
    FAILED_DIR,
    INPUT_DIR,
    MCRAW_DECODE_CMD,
    OUTPUT_DIR,
    POLL_INTERVAL_SECONDS,
    PROCESSED_DIR,
    PROXY_DIR,
    SETTINGS_FILE,
    STABILITY_SECONDS,
    VAAPI_DEVICE,
)


class TranscodeManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._cancel_current = threading.Event()
        self._active_proc: Optional[subprocess.Popen] = None

        self.settings: dict = self._load_settings()
        self.current_job: Optional[dict] = None
        self.history: deque = deque(maxlen=50)
        self.logs: deque = deque(maxlen=200)
        self._seen_sizes: Dict[str, tuple] = {}

        for d in (INPUT_DIR, OUTPUT_DIR, DATA_DIR, PROCESSED_DIR, FAILED_DIR, PROXY_DIR):
            d.mkdir(parents=True, exist_ok=True)

        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()

    def _log(self, msg: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        with self._lock:
            self.logs.append(line)

    def _load_settings(self) -> dict:
        if SETTINGS_FILE.exists():
            try:
                saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                return {**DEFAULT_SETTINGS, **saved}
            except Exception:
                pass
        return dict(DEFAULT_SETTINGS)

    def save_settings(self, updates: dict) -> dict:
        with self._lock:
            for key in ("encoder", "quality", "color_profile", "hw_proxy", "auto_delete", "mode"):
                if key in updates:
                    self.settings[key] = updates[key]
            # Validate quality belongs to selected encoder
            enc = ENCODERS.get(self.settings["encoder"], ENCODERS["hevc_10bit_422"])
            valid_q = [q["id"] for q in enc["qualities"]]
            if self.settings["quality"] not in valid_q:
                self.settings["quality"] = valid_q[0]
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            SETTINGS_FILE.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
            return dict(self.settings)

    def set_mode(self, mode: str) -> dict:
        if mode not in ("stopped", "running", "auto"):
            raise ValueError(f"Invalid mode: {mode}")
        if mode == "stopped":
            self._cancel_current.set()
            with self._lock:
                if self._active_proc and self._active_proc.poll() is None:
                    self._active_proc.terminate()
            self._log("Stop requested by user.")
        else:
            self._cancel_current.clear()
            self._log(f"Mode changed to: {mode}")
        return self.save_settings({"mode": mode})

    def list_pending_files(self) -> List[dict]:
        files = []
        if not INPUT_DIR.exists():
            return files
        for p in sorted(INPUT_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() == ".mcraw":
                stat = p.stat()
                files.append({
                    "name": p.name,
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                })
        return files

    def list_processed_files(self) -> List[dict]:
        files = []
        if not PROCESSED_DIR.exists():
            return files
        for p in sorted(PROCESSED_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file() and p.suffix.lower() == ".mcraw":
                stat = p.stat()
                files.append({
                    "name": p.name,
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                })
        return files

    def list_failed_files(self) -> List[dict]:
        files = []
        if not FAILED_DIR.exists():
            return files
        for p in sorted(FAILED_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file() and p.suffix.lower() == ".mcraw":
                stat = p.stat()
                files.append({
                    "name": p.name,
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                })
        return files

    def retry_failed_file(self, filename: str) -> bool:
        target = (FAILED_DIR / filename).resolve()
        if target.parent != FAILED_DIR.resolve() or not target.exists():
            return False
        shutil.move(str(target), str(INPUT_DIR / target.name))
        self._log(f"Re-queued failed file: {filename}")
        return True

    def retry_all_failed(self) -> int:
        count = 0
        if not FAILED_DIR.exists():
            return 0
        for p in sorted(FAILED_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() == ".mcraw":
                shutil.move(str(p), str(INPUT_DIR / p.name))
                count += 1
        if count:
            self._log(f"Re-queued {count} failed file(s) back to /input.")
        return count

    def delete_processed_file(self, filename: str) -> bool:
        target = (PROCESSED_DIR / filename).resolve()
        if target.parent != PROCESSED_DIR.resolve() or not target.exists():
            return False
        target.unlink()
        self._log(f"Deleted processed source file: {filename}")
        return True

    def get_status(self) -> dict:
        with self._lock:
            return {
                "settings": dict(self.settings),
                "current_job": dict(self.current_job) if self.current_job else None,
                "pending_files": self.list_pending_files(),
                "processed_files": self.list_processed_files(),
                "failed_files": self.list_failed_files(),
                "history": list(self.history),
                "logs": list(self.logs)[-60:],
            }

    def _is_file_stable(self, path: Path) -> bool:
        now = time.monotonic()
        size = path.stat().st_size
        key = str(path)
        prev = self._seen_sizes.get(key)
        if prev is None or prev[0] != size:
            self._seen_sizes[key] = (size, now)
            return False
        return (now - prev[1]) >= STABILITY_SECONDS

    def _run_cmd(self, cmd: List[str], step_label: str) -> None:
        self._log(f"Running ({step_label}): {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        with self._lock:
            self._active_proc = proc

        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if line:
                self._log(f"[{step_label}] {line}")
            if self._cancel_current.is_set():
                proc.terminate()
                break

        ret = proc.wait()
        with self._lock:
            self._active_proc = None

        if self._cancel_current.is_set():
            raise InterruptedError("Job cancelled by user")
        if ret != 0:
            raise RuntimeError(f"{step_label} failed with exit code {ret}")

    def _build_main_ffmpeg_cmd(self, input_pattern: Path, output_file: Path, audio_file: Optional[Path], settings: dict) -> List[str]:
        enc = ENCODERS[settings["encoder"]]
        q_cfg = next(q for q in enc["qualities"] if q["id"] == settings["quality"])

        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "warning", "-i", str(input_pattern)]
        if audio_file and audio_file.exists():
            if enc["ext"] == ".mov":
                # 48 kHz 24-bit PCM in .mov for maximum DaVinci Resolve stability
                cmd += ["-i", str(audio_file), "-c:a", "pcm_s24le", "-ar", "48000"]
            else:
                cmd += ["-i", str(audio_file), "-c:a", "aac", "-b:a", "256k", "-ar", "48000"]
        if settings["encoder"] == "cineform":
            # Crop at most 1px on odd dimensions (no resampling) + CFR to prevent DaVinci Resolve CFHD crashes
            cmd += ["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-fps_mode", "cfr"]
        cmd += q_cfg["args"]
        cmd.append(str(output_file))
        return cmd

    def _build_proxy_ffmpeg_cmd(self, source_video: Path, proxy_file: Path) -> List[str]:
        # Vega 10 (VCN 1.0) hardware 8-bit 4:2:0 HEVC 1080p proxy via VAAPI
        return [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-vaapi_device",
            VAAPI_DEVICE,
            "-i",
            str(source_video),
            "-vf",
            "scale=-2:1080,format=nv12,hwupload",
            "-c:v",
            "hevc_vaapi",
            "-qp",
            "26",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(proxy_file),
        ]

    def _process_file(self, mcraw_path: Path) -> None:
        settings = dict(self.settings)
        enc = ENCODERS[settings["encoder"]]
        color = next((c for c in COLOR_PROFILES if c["id"] == settings["color_profile"]), COLOR_PROFILES[0])

        job = {
            "file": mcraw_path.name,
            "encoder": settings["encoder"],
            "quality": settings["quality"],
            "color_profile": settings["color_profile"],
            "hw_proxy": settings["hw_proxy"],
            "stage": "decoding",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "status": "running",
            "error": None,
        }
        with self._lock:
            self.current_job = job

        self._log(f"Starting job: {mcraw_path.name} ({enc['label']}, {color['label']})")

        try:
            with tempfile.TemporaryDirectory(prefix="mcraw_") as tmpdir:
                pipe_dir = Path(tmpdir)
                decode_str = MCRAW_DECODE_CMD.format(
                    input=str(mcraw_path),
                    pipe_dir=str(pipe_dir),
                    color_profile=color["color_space"],
                    gamma=color["gamma"],
                )
                self._run_cmd(shlex.split(decode_str), "mcraw4vulkan")

                # Locate decoded output (either a video file or DNG/TIFF sequence)
                with self._lock:
                    self.current_job["stage"] = "encoding"

                output_file = OUTPUT_DIR / f"{mcraw_path.stem}{enc['ext']}"
                audio_candidates = list(pipe_dir.glob("*.wav"))
                audio_file = audio_candidates[0] if audio_candidates else None

                video_candidates = list(pipe_dir.glob("*.mov")) + list(pipe_dir.glob("*.mp4"))
                if video_candidates:
                    ffmpeg_input = video_candidates[0]
                else:
                    # Fallback to image sequence pattern
                    dng_files = sorted(pipe_dir.glob("*.dng"))
                    tif_files = sorted(pipe_dir.glob("*.tif*"))
                    seq_files = dng_files or tif_files
                    if not seq_files:
                        raise RuntimeError("mcraw4vulkan produced no video or image sequence in temp dir")
                    ext = seq_files[0].suffix
                    ffmpeg_input = pipe_dir / f"%06d{ext}"

                main_cmd = self._build_main_ffmpeg_cmd(ffmpeg_input, output_file, audio_file, settings)
                self._run_cmd(main_cmd, "ffmpeg-main")

                if settings["hw_proxy"]:
                    with self._lock:
                        self.current_job["stage"] = "proxy"
                    proxy_file = PROXY_DIR / f"{mcraw_path.stem}_proxy.mp4"
                    proxy_cmd = self._build_proxy_ffmpeg_cmd(output_file, proxy_file)
                    self._run_cmd(proxy_cmd, "ffmpeg-vaapi-proxy")

            if settings["auto_delete"]:
                mcraw_path.unlink(missing_ok=True)
                self._log(f"Auto-deleted source: {mcraw_path.name}")
            else:
                dest = PROCESSED_DIR / mcraw_path.name
                shutil.move(str(mcraw_path), str(dest))
                self._log(f"Moved source to processed: {mcraw_path.name}")

            job["status"] = "done"
            job["stage"] = "done"
        except InterruptedError as exc:
            job["status"] = "cancelled"
            job["stage"] = "cancelled"
            job["error"] = str(exc)
            self._log(f"Job cancelled: {mcraw_path.name}")
        except Exception as exc:
            job["status"] = "failed"
            job["stage"] = "failed"
            job["error"] = str(exc)
            self._log(f"Job failed ({mcraw_path.name}): {exc}")
            if mcraw_path.exists():
                shutil.move(str(mcraw_path), str(FAILED_DIR / mcraw_path.name))
        finally:
            job["finished_at"] = datetime.now(timezone.utc).isoformat()
            self._seen_sizes.pop(str(mcraw_path), None)
            with self._lock:
                self.history.appendleft(dict(job))
                self.current_job = None

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            mode = self.settings.get("mode", "stopped")
            if mode in ("running", "auto"):
                pending = [p for p in sorted(INPUT_DIR.iterdir()) if p.is_file() and p.suffix.lower() == ".mcraw"]
                ready = [p for p in pending if self._is_file_stable(p)]
                if ready:
                    self._process_file(ready[0])
                    continue
                elif mode == "running" and not pending:
                    # One-shot Start finished all queued files
                    self._log("Queue empty — returning to stopped mode.")
                    self.save_settings({"mode": "stopped"})
            time.sleep(POLL_INTERVAL_SECONDS)


def probe_gpu() -> dict:
    vulkan_ok = False
    vulkan_summary = "Unavailable"
    vaapi_ok = False
    vaapi_summary = "Unavailable"

    try:
        out = subprocess.check_output(["vulkaninfo", "--summary"], stderr=subprocess.STDOUT, text=True, timeout=5)
        vulkan_ok = True
        for line in out.splitlines():
            if "deviceName" in line:
                vulkan_summary = line.split("=", 1)[-1].strip()
                break
    except Exception as exc:
        vulkan_summary = str(exc)

    try:
        out = subprocess.check_output(
            ["vainfo", "--display", "drm", "--device", VAAPI_DEVICE],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )
        vaapi_ok = "VAProfileHEVCMain" in out
        vaapi_summary = "VAAPI HEVC Ready" if vaapi_ok else "VAAPI detected (no HEVC)"
    except Exception as exc:
        vaapi_summary = str(exc)

    return {
        "vulkan_ok": vulkan_ok,
        "vulkan_device": vulkan_summary,
        "vaapi_ok": vaapi_ok,
        "vaapi_status": vaapi_summary,
    }
