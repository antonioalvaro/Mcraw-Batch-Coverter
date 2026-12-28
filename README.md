# MCRAW Vulkan Transcoder

Docker container for converting MotionCam RAW (`.mcraw`) files on an **AMD Ryzen 7 3750H / Radeon RX Vega 10** homelab server using **mcraw4vulkan** (Vulkan decode/debayer via Mesa RADV) and **FFmpeg** for:

- **HEVC 10-bit 4:2:2** (`libx265`)
- **HEVC 10-bit 4:2:0** (`libx265`)
- **CineForm** (`cfhd`)
- **Apple ProRes** (`prores_ks`: 422, 422 HQ, 4444)
- **Fast HW Proxy** (optional): Vega 10 hardware-accelerated 1080p 8-bit HEVC via VAAPI (`hevc_vaapi`)

## Quick Start

1. Copy `.env.example` to `.env` and adjust your host port, folder paths, and GPU group IDs:
   ```bash
   cp .env.example .env
   getent group video render
   ```
2. Optionally set `MCRAW4VULKAN_DEB_URL` in `.env` to the latest Ubuntu `.deb` release from [nate808-gh/mcraw4vulkan](https://github.com/nate808-gh/mcraw4vulkan/releases).
3. Build and start the container:
   ```bash
   docker compose up -d --build
   ```
4. Open the web UI at `http://<homelab-ip>:<PORT>` (default `8080`).

## Folder Structure

- `/input` — Drop `.mcraw` files here.
- `/input/processed` — Successfully transcoded `.mcraw` files are moved here (unless auto-delete is enabled; can also be deleted individually from the UI).
- `/input/failed` — `.mcraw` files that failed to transcode.
- `/output` — Final transcoded master files.
- `/output/proxies` — Fast VAAPI hardware-encoded 1080p proxies (when enabled).

## Customizing the `mcraw4vulkan` Command

If your version of `mcraw4vulkan` uses different CLI flags, override `MCRAW_DECODE_CMD` in `docker-compose.yml` or `.env`:

```env
MCRAW_DECODE_CMD=mcraw4vulkan --input "{input}" --color-space "{color_profile}" --gamma "{gamma}" --export-dng "{pipe_dir}"
```
