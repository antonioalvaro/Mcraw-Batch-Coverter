import os
from pathlib import Path
from typing import Dict, List

INPUT_DIR = Path(os.getenv("INPUT_DIR", "/input"))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "/output"))
DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
PROCESSED_DIR = INPUT_DIR / "processed"
FAILED_DIR = INPUT_DIR / "failed"
PROXY_DIR = OUTPUT_DIR / "proxies"
SETTINGS_FILE = DATA_DIR / "settings.json"

STABILITY_SECONDS = float(os.getenv("STABILITY_SECONDS", "5"))
POLL_INTERVAL_SECONDS = float(os.getenv("POLL_INTERVAL_SECONDS", "3"))
VAAPI_DEVICE = os.getenv("VAAPI_DEVICE", "/dev/dri/renderD128")
MCRAW_DECODE_CMD = os.getenv(
    "MCRAW_DECODE_CMD",
    'mcraw4vulkan --input "{input}" --color-space "{color_profile}" --gamma "{gamma}" --export-dng "{pipe_dir}"',
)

ENCODERS: Dict[str, dict] = {
    "hevc_10bit_422": {
        "label": "HEVC 10-bit 4:2:2 (x265)",
        "ext": ".mp4",
        "qualities": [
            {"id": "crf16", "label": "Master (CRF 16, slow)", "args": ["-c:v", "libx265", "-pix_fmt", "yuv422p10le", "-preset", "slow", "-crf", "16", "-tag:v", "hvc1"]},
            {"id": "crf18", "label": "High (CRF 18, medium)", "args": ["-c:v", "libx265", "-pix_fmt", "yuv422p10le", "-preset", "medium", "-crf", "18", "-tag:v", "hvc1"]},
            {"id": "crf20", "label": "Balanced (CRF 20, fast)", "args": ["-c:v", "libx265", "-pix_fmt", "yuv422p10le", "-preset", "fast", "-crf", "20", "-tag:v", "hvc1"]},
        ],
    },
    "hevc_10bit_420": {
        "label": "HEVC 10-bit 4:2:0 (x265)",
        "ext": ".mp4",
        "qualities": [
            {"id": "crf16", "label": "Master (CRF 16, slow)", "args": ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-preset", "slow", "-crf", "16", "-tag:v", "hvc1"]},
            {"id": "crf18", "label": "High (CRF 18, medium)", "args": ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-preset", "medium", "-crf", "18", "-tag:v", "hvc1"]},
            {"id": "crf20", "label": "Balanced (CRF 20, fast)", "args": ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-preset", "fast", "-crf", "20", "-tag:v", "hvc1"]},
        ],
    },
    "cineform": {
        "label": "CineForm (CFHD — DaVinci Resolve Safe)",
        "ext": ".mov",
        "qualities": [
            {"id": "film3", "label": "Film Scan 3 (10-bit 4:2:2)", "args": ["-c:v", "cfhd", "-quality", "film3", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "film2", "label": "Film Scan 2 (10-bit 4:2:2)", "args": ["-c:v", "cfhd", "-quality", "film2", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "film1", "label": "Film Scan 1 (10-bit 4:2:2)", "args": ["-c:v", "cfhd", "-quality", "film1", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "high", "label": "High (10-bit 4:2:2)", "args": ["-c:v", "cfhd", "-quality", "high", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "medium", "label": "Medium (10-bit 4:2:2)", "args": ["-c:v", "cfhd", "-quality", "medium", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "low", "label": "Low (10-bit 4:2:2)", "args": ["-c:v", "cfhd", "-quality", "low", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
        ],
    },
    "prores": {
        "label": "Apple ProRes (prores_ks)",
        "ext": ".mov",
        "qualities": [
            {"id": "422_hq", "label": "ProRes 422 HQ (10-bit)", "args": ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "422", "label": "ProRes 422 (10-bit)", "args": ["-c:v", "prores_ks", "-profile:v", "2", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "422_lt", "label": "ProRes 422 LT (10-bit)", "args": ["-c:v", "prores_ks", "-profile:v", "1", "-pix_fmt", "yuv422p10le", "-movflags", "+faststart"]},
            {"id": "4444", "label": "ProRes 4444 (12-bit)", "args": ["-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-movflags", "+faststart"]},
        ],
    },
}

COLOR_PROFILES: List[dict] = [
    {"id": "rec709", "label": "Rec.709 (SDR)", "color_space": "rec709", "gamma": "rec709"},
    {"id": "slog3", "label": "Sony S-Gamut3.Cine / S-Log3", "color_space": "sgamut3cine", "gamma": "slog3"},
    {"id": "dwg", "label": "DaVinci Wide Gamut / Intermediate", "color_space": "dwg", "gamma": "davinci_intermediate"},
    {"id": "rec2020_hlg", "label": "Rec.2020 / HLG (HDR)", "color_space": "rec2020", "gamma": "hlg"},
    {"id": "rec2020_pq", "label": "Rec.2020 / PQ (HDR)", "color_space": "rec2020", "gamma": "pq"},
    {"id": "arri_logc3", "label": "ARRI LogC3", "color_space": "arri_wide_gamut3", "gamma": "logc3"},
    {"id": "arri_logc4", "label": "ARRI LogC4", "color_space": "arri_wide_gamut4", "gamma": "logc4"},
    {"id": "apple_log", "label": "Apple Log", "color_space": "rec2020", "gamma": "apple_log"},
    {"id": "vlog", "label": "Panasonic V-Log", "color_space": "vgamut", "gamma": "vlog"},
    {"id": "cineon", "label": "Cineon", "color_space": "rec709", "gamma": "cineon"},
]

DEFAULT_SETTINGS = {
    "encoder": "hevc_10bit_422",
    "quality": "crf18",
    "color_profile": "rec709",
    "hw_proxy": True,
    "auto_delete": False,
    "mode": "stopped",  # "stopped" | "running" | "auto"
}
