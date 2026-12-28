"""Convert TrackNetV3 + InpaintNet checkpoints (PyTorch, MIT) to ONNX, once, on any machine with torch.

    cd ~/Downloads && unzip -oq TrackNetV3-master.zip
    python3 -m venv ~/shuttleAI/.venv-export && . ~/shuttleAI/.venv-export/bin/activate
    pip install torch onnx onnxruntime numpy
    python3 ~/shuttleAI/shuttleai/scripts/export_tracknet_onnx.py \
        --repo ~/Downloads/TrackNetV3-master --ckpt-dir ~/shuttleAI/weights-staging/tracknetv3

Writes tracknet.onnx, inpaintnet.onnx and tracknet_meta.json next to the checkpoints and checks that
ONNX Runtime reproduces PyTorch's output. After that the worker needs no PyTorch at all.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True, help="unzipped TrackNetV3 source (for model.py)")
ap.add_argument("--ckpt-dir", required=True)
args = ap.parse_args()
sys.path.insert(0, str(Path(args.repo).expanduser()))
from model import InpaintNet, TrackNet  # noqa: E402  (TrackNetV3/model.py, needs only torch)

d = Path(args.ckpt_dir).expanduser()
H, W = 288, 512


def load(name):
    ck = torch.load(d / name, map_location="cpu", weights_only=False)
    return ck["model"], ck.get("param_dict", {})


# --- TrackNet: same in_dim rule as TrackNetV3/utils/general.py:get_model
sd, pd = load("TrackNet_best.pt")
seq_len, bg_mode = int(pd["seq_len"]), pd.get("bg_mode", "")
in_dim = {"subtract": seq_len, "subtract_concat": seq_len * 4, "concat": (seq_len + 1) * 3}.get(bg_mode, seq_len * 3)
tn = TrackNet(in_dim=in_dim, out_dim=seq_len).eval()
tn.load_state_dict(sd)
x = torch.rand(2, in_dim, H, W)
torch.onnx.export(tn, x, d / "tracknet.onnx", input_names=["frames"], output_names=["heatmaps"],
                  dynamic_axes={"frames": {0: "batch"}, "heatmaps": {0: "batch"}}, opset_version=17)

# --- InpaintNet: (N, L, 2) coords + (N, L, 1) mask -> (N, L, 2)
isd, ipd = load("InpaintNet_best.pt")
inp_len = int(ipd.get("seq_len", 16))
ip = InpaintNet().eval()
ip.load_state_dict(isd)
c, m = torch.rand(2, inp_len, 2), torch.randint(0, 2, (2, inp_len, 1)).float()
torch.onnx.export(ip, (c, m), d / "inpaintnet.onnx", input_names=["coords", "mask"], output_names=["coords_out"],
                  dynamic_axes={"coords": {0: "batch", 1: "len"}, "mask": {0: "batch", 1: "len"}, "coords_out": {0: "batch", 1: "len"}},
                  opset_version=17)

meta = {"height": H, "width": W, "seq_len": seq_len, "bg_mode": bg_mode, "in_dim": in_dim, "inpaint_seq_len": inp_len,
        "tracknet_param_dict": {k: v for k, v in pd.items() if isinstance(v, (int, float, str, bool))},
        "source": "TrackNetV3 (MIT, qaz812345/TrackNetV3), exported unchanged"}
(d / "tracknet_meta.json").write_text(json.dumps(meta, indent=1))

# --- check ONNX Runtime matches PyTorch
import onnxruntime as ort  # noqa: E402
with torch.no_grad():
    ref = tn(x).numpy()
    iref = ip(c, m).numpy()
got = ort.InferenceSession(str(d / "tracknet.onnx"), providers=["CPUExecutionProvider"]).run(None, {"frames": x.numpy()})[0]
igot = ort.InferenceSession(str(d / "inpaintnet.onnx"), providers=["CPUExecutionProvider"]).run(None, {"coords": c.numpy(), "mask": m.numpy()})[0]
print(json.dumps({k: meta[k] for k in ("seq_len", "bg_mode", "in_dim", "inpaint_seq_len")}))
print(f"max |onnx - torch|: tracknet {np.abs(ref - got).max():.2e}, inpaintnet {np.abs(iref - igot).max():.2e}")
assert np.abs(ref - got).max() < 1e-3 and np.abs(iref - igot).max() < 1e-3, "ONNX output differs from PyTorch"
print("OK:", d / "tracknet.onnx", d / "inpaintnet.onnx")
