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
    git \
    libfuse3-3 \
    libvulkan1 \
    mesa-va-drivers \
    mesa-vulkan-drivers \
    python3 \
    python3-pip \
    python3-venv \
    vainfo \
    vulkan-tools \
    && rm -rf /var/lib/apt/lists/*

# Install mcraw4vulkan from the latest Ubuntu .deb release (can be overridden via build arg)
ARG MCRAW4VULKAN_DEB_URL="https://github.com/nate808-gh/mcraw4vulkan/releases/download/v0.9.8/mcraw4vulkan_0.9.8-1_amd64.deb"
RUN curl -fSL "$MCRAW4VULKAN_DEB_URL" -o /tmp/mcraw4vulkan.deb && \
    apt-get update && \
    apt-get install -y --no-install-recommends /tmp/mcraw4vulkan.deb && \
    rm -f /tmp/mcraw4vulkan.deb && \
    rm -rf /var/lib/apt/lists/*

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
