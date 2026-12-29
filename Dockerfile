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
RUN pip install -r /tmp/requirements-gpu.txt \
 && pip list 2>/dev/null | grep -i opencv \
 && test "$(pip list 2>/dev/null | grep -ci '^opencv')" = "1"   # exactly one OpenCV (headless)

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

# onnxruntime-gpu needs libcudnn/libcublas/libcufft...; here they live in PyTorch's pip packages
# (site-packages/nvidia/*/lib), off the default loader path. Register them so CUDA sessions load
# instead of silently falling back to the CPU (worker 0.4.1). The worker also preloads them.
RUN python -c "import glob, site; d = sorted({p for s in site.getsitepackages() for p in glob.glob(s + '/nvidia/*/lib')}); print('nvidia lib dirs:', d); open('/etc/ld.so.conf.d/nvidia-pip.conf', 'w').write(chr(10).join(d) + chr(10))" \
 && ldconfig && (ldconfig -p | grep -E "libcudnn.so.9|libcublasLt.so.12" || echo "WARNING: cuDNN/cuBLAS not found on the loader path")

COPY VERSION /app/VERSION
COPY contract /app/contract
COPY worker /app/worker
ENV SHUTTLEAI_MODELS=/models PYTHONPATH=/app/worker:/opt/TrackNetV3 SHUTTLEAI_REQUIRE_CUDA=1

# Which CUDA libraries the ORT CUDA provider links against, and which are missing (no GPU at
# build time, so libcuda.so.1 itself may show as missing; anything else missing is a real problem).
RUN python -c "import onnxruntime, os; print('ort', onnxruntime.__version__)" \
 && ldd "$(python -c 'import onnxruntime, os; print(os.path.join(os.path.dirname(onnxruntime.__file__), "capi", "libonnxruntime_providers_cuda.so"))')" \
    | grep -E "cudart|cublas|cudnn|cufft|curand|not found" || true

# Start-up check at build time: if the worker can't import (missing lib, bad dependency), the
# build fails here instead of the workers crash-looping and RunPod rolling the release back.
RUN python -c "import cv2, numpy, scipy, onnxruntime, jsonschema, runpod; import handler; \
print('worker', handler.WORKER_VERSION, 'cv2', cv2.__version__, 'ort', onnxruntime.__version__, onnxruntime.get_available_providers())"

CMD ["python", "-u", "/app/worker/handler.py"]
