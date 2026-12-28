FROM ubuntu:26.04 AS mcraw-builder

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    curl \
    git \
    libasound2-dev \
    libfuse3-dev \
    libsdl2-dev \
    libvulkan-dev \
    pkg-config \
    python3 \
    && rm -rf /var/lib/apt/lists/*

RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable --profile minimal
ENV PATH="/root/.cargo/bin:${PATH}"

WORKDIR /src
RUN git clone --depth 1 https://github.com/nate808-gh/mcraw4vulkan.git .

# Patch mcraw4vulkan container parser to skip 32-bit float audio chunks (item type 7) and their AUDIO_INDEX entries
RUN python3 -c ' \
p = "crates/mcraw4vulkan-mcrawcontainer/src/parser.rs"; \
s = open(p).read(); \
old1 = """Some(ContainerItemType::AudioDataF32) => {\n                return Err(DecodeError::UnsupportedFormat(format!(\n                    "unsupported floating-point audio (item type 7) at offset {cursor}; only 16-bit PCM audio is supported"\n                )));\n            }"""; \
old2 = """return Err(invalid(\n                    "offset does not target a walked AUDIO_DATA boundary",\n                ));"""; \
assert old1 in s, "AudioDataF32 arm not found in parser.rs"; \
assert old2 in s, "AUDIO_INDEX check not found in parser.rs"; \
s = s.replace(old1, "Some(ContainerItemType::AudioDataF32) => {}").replace(old2, "continue;"); \
open(p, "w").write(s)'

# Patch GPU shader to add smooth highlight desaturation/reconstruction when sensor channels clip (fixes magenta highlights)
RUN python3 -c ' \
p = "crates/mcraw4vulkan-render/src/shaders/direct_yuv12_terminal.wgsl"; \
s = open(p).read(); \
old = """    var rgb = vec3<f32>(rgb0.value, rgb1.value, rgb2.value);"""; \
new = """    var rgb = vec3<f32>(rgb0.value, rgb1.value, rgb2.value);\n    let cam_max = max(camera.x, max(camera.y, camera.z));\n    if (cam_max > 0.92) {\n        let hl_blend = smoothstep(0.92, 1.0, cam_max);\n        let hl_target = max(dot(rgb, vec3<f32>(0.2627, 0.6780, 0.0593)), max(rgb.x, max(rgb.y, rgb.z)));\n        rgb = mix(rgb, vec3<f32>(hl_target), hl_blend);\n    }"""; \
assert old in s, "rgb assignment not found in direct_yuv12_terminal.wgsl"; \
open(p, "w").write(s.replace(old, new, 1))'

RUN RUSTFLAGS="-C target-cpu=x86-64-v3" cargo build --release -p mcraw4vulkan

FROM ubuntu:26.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AMD_VULKAN_ICD=RADV \
    LIBVA_DRIVER_NAME=radeonsi

# Install Mesa Vulkan (RADV), VAAPI (radeonsi), FFmpeg, FUSE, and Python
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    ffmpeg \
    fuse3 \
    libasound2t64 \
    libsdl2-2.0-0 \
    libvulkan1 \
    mesa-va-drivers \
    mesa-vulkan-drivers \
    python3 \
    python3-pip \
    python3-venv \
    vainfo \
    vulkan-tools \
    && rm -rf /var/lib/apt/lists/*

COPY --from=mcraw-builder /src/target/release/mcraw4vulkan /usr/local/bin/mcraw4vulkan

WORKDIR /app

COPY app/requirements.txt /app/requirements.txt
RUN python3 -m venv /opt/venv && \
    /opt/venv/bin/pip install --upgrade pip && \
    /opt/venv/bin/pip install -r /app/requirements.txt

ENV PATH="/opt/venv/bin:${PATH}"

COPY app /app

RUN mkdir -p /input /output /data

EXPOSE 8080

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
