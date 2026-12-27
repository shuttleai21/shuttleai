#!/usr/bin/env bash
# Collect model weights on your Mac and upload them to the Hugging Face repo
# the RunPod image pulls from. Run from Terminal:
#   bash scripts/publish_weights.sh            (repo defaults to shuttleai21/shuttleai-weights)
#   HF_REPO=you/other-name bash scripts/publish_weights.sh
#
# Before running, download the two TrackNetV3 checkpoints from the links in
# https://github.com/qaz812345/TrackNetV3 (README > "Pretrained weights") and put
#   TrackNet_best.pt  InpaintNet_best.pt
# into ~/shuttleAI/weights-staging/tracknetv3/
set -euo pipefail

HF_REPO="${HF_REPO:-}"   # default: <your HF username>/shuttleai-weights
STAGE="$HOME/shuttleAI/weights-staging"
mkdir -p "$STAGE/rtmlib" "$STAGE/tracknetv3"

for f in TrackNet_best.pt InpaintNet_best.pt; do
  [ -f "$STAGE/tracknetv3/$f" ] || { echo "Missing $STAGE/tracknetv3/$f (see header)"; exit 1; }
done

python3 -m venv "$STAGE/.venv" && . "$STAGE/.venv/bin/activate"
pip install -q --upgrade pip "huggingface_hub>=0.24" rtmlib onnxruntime opencv-python-headless

# rtmlib downloads its ONNX models (YOLOX person detector + RTMPose body, Apache-2.0)
# on first use; instantiate once on CPU to fetch them, then copy them in.
python - <<'PY'
from rtmlib import Body
Body(mode="balanced", backend="onnxruntime", device="cpu")
print("rtmlib models fetched")
PY
find "$HOME/.cache/rtmlib" -name '*.onnx' -exec cp {} "$STAGE/rtmlib/" \;
ls "$STAGE/rtmlib"/*.onnx >/dev/null

cat > "$STAGE/README.md" <<'MD'
---
license: mit
tags:
- badminton
- shuttlecock-tracking
- pose-estimation
- onnx
library_name: onnxruntime
---
# shuttleAI model weights (mirror)
Openly licensed third-party weights, mirrored unchanged for reproducible builds.
- rtmlib/: YOLOX + RTMPose ONNX exports from OpenMMLab via rtmlib (Apache-2.0; repo-level tag says MIT for the TrackNetV3 files)
- tracknetv3/: TrackNetV3 + InpaintNet checkpoints (MIT, qaz812345/TrackNetV3)
MD

( cd "$STAGE" && find rtmlib tracknetv3 -type f ! -name .DS_Store | sort | xargs shasum -a 256 > MANIFEST.sha256 )
cat "$STAGE/MANIFEST.sha256"

# Interactive login: paste a WRITE token from huggingface.co/settings/tokens here,
# in Terminal only. It is stored in your HF cache, not in the repo.
# Login runs with the terminal as stdin (a heredoc would feed it EOF and abort).
python -c "from huggingface_hub import HfApi, login
try: HfApi().whoami()
except Exception: login(add_to_git_credential=False)" </dev/tty
HF_REPO="$HF_REPO" STAGE="$STAGE" python - <<'PY'
import os
from huggingface_hub import HfApi
api = HfApi()
repo = os.environ.get("HF_REPO") or f"{api.whoami()['name']}/shuttleai-weights"
# Public on purpose: all weights are MIT/Apache, and the RunPod build then needs no token.
api.create_repo(repo, repo_type="model", private=False, exist_ok=True)
print("Uploading to", repo)
api.upload_folder(repo_id=repo, folder_path=os.environ["STAGE"],
                  ignore_patterns=[".venv/*", "**/.DS_Store", ".DS_Store"], commit_message="Mirror rtmlib + TrackNetV3 weights")
print(f"Done: https://huggingface.co/{repo}  (Dockerfile HF_REPO must match this)")
PY

