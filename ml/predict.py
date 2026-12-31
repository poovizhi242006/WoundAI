"""Inference wrapper used by the web app (and usable from the CLI).

    python -m ml.predict photo.jpg --out mask.png
"""
import argparse

import cv2
import numpy as np
import torch

from .dataset import preprocess
from .unet import UNet


class UNetPredictor:
    def __init__(self, weights_path, device=None):
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        ckpt = torch.load(weights_path, map_location=self.device, weights_only=True)
        self.size = int(ckpt.get("size", 256))
        self.model = UNet(base=int(ckpt.get("base", 32)))
        self.model.load_state_dict(ckpt["state_dict"])
        self.model.to(self.device).eval()

    @torch.no_grad()
    def predict(self, bgr, threshold=0.5):
        """Return (mask uint8 {0,255} at input resolution, confidence 0-1)."""
        H, W = bgr.shape[:2]
        x = preprocess(bgr, self.size)[None].to(self.device)
        prob = torch.sigmoid(self.model(x))[0, 0]
        # light test-time augmentation: horizontal flip
        prob = (prob + torch.sigmoid(self.model(torch.flip(x, dims=[3])))[0, 0].flip(dims=[1])) / 2
        prob = prob.cpu().numpy()
        prob_full = cv2.resize(prob, (W, H), interpolation=cv2.INTER_LINEAR)
        mask = (prob_full > threshold).astype(np.uint8) * 255
        fg = prob[prob > threshold]
        conf = float(fg.mean()) if fg.size else 0.0
        return mask, round(conf, 3)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--weights", default="ml/weights/unet_wound.pt")
    ap.add_argument("--out", default="mask.png")
    a = ap.parse_args()
    m, c = UNetPredictor(a.weights).predict(cv2.imread(a.image))
    cv2.imwrite(a.out, m)
    print(f"saved {a.out} (confidence {c})")
