from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import COLOR_PROFILES, ENCODERS
from transcoder import TranscodeManager, probe_gpu

app = FastAPI(title="MCRAW Vulkan Transcoder")
manager = TranscodeManager()

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class SettingsUpdate(BaseModel):
    encoder: Optional[str] = None
    quality: Optional[str] = None
    color_profile: Optional[str] = None
    hw_proxy: Optional[bool] = None
    auto_delete: Optional[bool] = None


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/options")
def get_options():
    return {
        "encoders": ENCODERS,
        "color_profiles": COLOR_PROFILES,
    }


@app.get("/api/status")
def get_status():
    return manager.get_status()


@app.get("/api/gpu")
def get_gpu():
    return probe_gpu()


@app.post("/api/settings")
def update_settings(payload: SettingsUpdate):
    updates = payload.model_dump(exclude_none=True)
    return manager.save_settings(updates)


@app.post("/api/control/{action}")
def control(action: str):
    mapping = {
        "start": "running",
        "stop": "stopped",
        "auto": "auto",
    }
    if action not in mapping:
        raise HTTPException(status_code=400, detail="Action must be start, stop, or auto")
    return manager.set_mode(mapping[action])


@app.delete("/api/files/processed/{filename}")
def delete_processed(filename: str):
    if not manager.delete_processed_file(filename):
        raise HTTPException(status_code=404, detail="File not found")
    return {"deleted": filename}


@app.post("/api/files/failed/retry-all")
def retry_all_failed():
    return {"requeued": manager.retry_all_failed()}


@app.post("/api/files/failed/{filename}/retry")
def retry_failed(filename: str):
    if not manager.retry_failed_file(filename):
        raise HTTPException(status_code=404, detail="File not found")
    return {"requeued": filename}
