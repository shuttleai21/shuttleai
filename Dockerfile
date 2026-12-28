# shuttleAI analysis worker for RunPod Serverless.
# Build context = repo root:  docker build .
# torch 2.7 + CUDA 12.8: needed for Blackwell (sm_120) GPUs RunPod may assign; still runs on Ampere/Ada.
FROM pytorch/pytorch:2.7.1-cuda12.8-cudnn9-runtime

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY worker/requirements-gpu.txt /tmp/requirements-gpu.txt
# rtmlib may pull CPU onnxruntime; remove it so the GPU build owns the namespace.
RUN pip install -r /tmp/requirements-gpu.txt \
 && { pip uninstall -y onnxruntime || true; } \
 && pip install --force-reinstall --no-deps "onnxruntime-gpu>=1.19"

# Model weights, baked in so cold starts never download. Public HF repo (all
# weights are MIT/Apache); pin WEIGHTS_REV to a commit hash once stable.
ARG HF_REPO=Karthikinnovate17/shuttleai-weights
ARG WEIGHTS_REV=main
ENV HF_REPO=$HF_REPO WEIGHTS_REV=$WEIGHTS_REV
RUN python -c "import os; from huggingface_hub import snapshot_download as d; d(os.environ['HF_REPO'], revision=os.environ['WEIGHTS_REV'], local_dir='/models')" \
 && rm -rf /models/.cache \
 && cd /models && sha256sum -c MANIFEST.sha256

# TrackNetV3 model code (MIT). Pin to a commit once the shuttle stage is wired.
ARG TRACKNET_REF=HEAD
RUN git clone https://github.com/qaz812345/TrackNetV3 /opt/TrackNetV3 \
 && cd /opt/TrackNetV3 && git checkout "$TRACKNET_REF" \
 && (head -3 LICENSE* 2>/dev/null || echo "WARNING: no LICENSE file in TrackNetV3; confirm licence before launch")

COPY VERSION /app/VERSION
COPY contract /app/contract
COPY worker /app/worker
ENV SHUTTLEAI_MODELS=/models PYTHONPATH=/app/worker:/opt/TrackNetV3

CMD ["python", "-u", "/app/worker/handler.py"]
