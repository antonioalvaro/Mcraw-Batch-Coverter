import json
import re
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

    def _probe_mcraw_metadata(self, mcraw_path: Path) -> dict:
        cmd = ["mcraw4vulkan", "pipe", "--metadata", str(mcraw_path)]
        self._log(f"Probing metadata: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            out, err = proc.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            if err:
                self._log(f"[metadata-stderr] {err.strip()}")
            raise RuntimeError(f"mcraw4vulkan --metadata timed out after 120s. stderr: {err.strip()}")
        if proc.returncode != 0:
            raise RuntimeError(f"mcraw4vulkan --metadata failed (exit {proc.returncode}): {err.strip()}")
        self._log(f"[metadata] {out.strip()}")
        return json.loads(out)

    def _run_pipe_transcode(self, mcraw_path: Path, output_file: Path, meta: dict, settings: dict) -> None:
        enc = ENCODERS[settings["encoder"]]
        q_cfg = next(q for q in enc["qualities"] if q["id"] == settings["quality"])

        width = meta.get("frame_width") or meta.get("width") or meta.get("video_width")
        height = meta.get("frame_height") or meta.get("height") or meta.get("video_height")
        if meta.get("fps_num") and meta.get("fps_den"):
            fps = f"{meta['fps_num']}/{meta['fps_den']}"
        else:
            fps = meta.get("fps") or meta.get("framerate") or meta.get("frame_rate") or 24
        pix_fmt = meta.get("rawvideo_pixel_format") or meta.get("pixel_format") or meta.get("pix_fmt") or "yuv444p12le"
        total_frames = (
            meta.get("frame_count")
            or meta.get("frames")
            or meta.get("total_frames")
            or meta.get("num_frames")
            or 0
        )

        with self._lock:
            if self.current_job:
                self.current_job["total_frames"] = int(total_frames) if total_frames else 0
                self.current_job["current_frame"] = 0
                self.current_job["progress"] = 0.0
                self.current_job["speed"] = ""

        if not width or not height:
            raise RuntimeError(f"Could not determine width/height from mcraw4vulkan --metadata: {meta}")

        decode_cmd = ["mcraw4vulkan", "pipe", "--gpu", str(mcraw_path)]
        ffmpeg_cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-stats",
            "-stats_period",
            "0.5",
            "-threads",
            "0",
            "-thread_queue_size",
            "64",
            "-f",
            "rawvideo",
            "-pixel_format",
            str(pix_fmt),
            "-video_size",
            f"{width}x{height}",
            "-framerate",
            str(fps),
            "-i",
            "pipe:0",
            "-sws_flags",
            "fast_bilinear",
        ]

        if settings["encoder"] == "cineform":
            # Crop at most 1px on odd dimensions (no resampling) + CFR to prevent DaVinci Resolve CFHD crashes
            ffmpeg_cmd += ["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-fps_mode", "cfr"]

        ffmpeg_cmd += q_cfg["args"]
        if meta.get("color_primaries"):
            ffmpeg_cmd += ["-color_primaries", str(meta["color_primaries"])]
        if meta.get("matrix_coefficients"):
            ffmpeg_cmd += ["-colorspace", str(meta["matrix_coefficients"])]
        if meta.get("color_range"):
            ffmpeg_cmd += ["-color_range", str(meta["color_range"])]
        ffmpeg_cmd.append(str(output_file))

        self._log(f"Streaming: {' '.join(decode_cmd)} | {' '.join(ffmpeg_cmd)}")

        decode_proc = subprocess.Popen(
            decode_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        ffmpeg_proc = subprocess.Popen(
            ffmpeg_cmd,
            stdin=decode_proc.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert decode_proc.stdout is not None
        decode_proc.stdout.close()

        with self._lock:
            self._active_proc = ffmpeg_proc

        frame_re = re.compile(r"frame=\s*(\d+)")
        speed_re = re.compile(r"speed=\s*([^\s]+)")

        assert ffmpeg_proc.stdout is not None
        for line in ffmpeg_proc.stdout:
            line = line.strip()
            if not line:
                continue
            m_frame = frame_re.search(line)
            if m_frame:
                cur = int(m_frame.group(1))
                m_speed = speed_re.search(line)
                with self._lock:
                    if self.current_job:
                        self.current_job["current_frame"] = cur
                        if m_speed:
                            self.current_job["speed"] = m_speed.group(1)
                        tot = self.current_job.get("total_frames") or 0
                        if tot > 0:
                            self.current_job["progress"] = min(100.0, round((cur / tot) * 100.0, 1))
            else:
                self._log(f"[ffmpeg-main] {line}")
            if self._cancel_current.is_set():
                decode_proc.terminate()
                ffmpeg_proc.terminate()
                break

        ff_ret = ffmpeg_proc.wait()
        dec_ret = decode_proc.wait()
        with self._lock:
            self._active_proc = None

        if self._cancel_current.is_set():
            raise InterruptedError("Job cancelled by user")
        if dec_ret != 0:
            err = decode_proc.stderr.read().decode("utf-8", errors="ignore").strip() if decode_proc.stderr else ""
            raise RuntimeError(f"mcraw4vulkan pipe failed (exit {dec_ret}): {err}")
        if ff_ret != 0:
            raise RuntimeError(f"ffmpeg-main failed with exit code {ff_ret}")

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
            meta = self._probe_mcraw_metadata(mcraw_path)

            with self._lock:
                self.current_job["stage"] = "encoding"

            output_file = OUTPUT_DIR / f"{mcraw_path.stem}{enc['ext']}"
            self._run_pipe_transcode(mcraw_path, output_file, meta, settings)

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
