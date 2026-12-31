"""Image/mask pairs for wound segmentation.

Layout:
    data/
      train/images/xxx.png   train/masks/xxx.png   (mask: wound = white, background = black)
      val/images/...         val/masks/...
Mask files must share the image's file stem (any image extension).
Public datasets that fit this layout include the Foot Ulcer Segmentation (FUSeg)
challenge data and the AZH chronic-wound dataset.
"""
import os
import random

import cv2
import numpy as np
import torch
from torch.utils.data import Dataset

EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def preprocess(bgr, size):
    rgb = cv2.cvtColor(cv2.resize(bgr, (size, size), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
    x = (rgb.astype(np.float32) / 255.0 - MEAN) / STD
    return torch.from_numpy(x.transpose(2, 0, 1).copy())


class WoundDataset(Dataset):
    def __init__(self, root, size=256, augment=False):
        img_dir, mask_dir = os.path.join(root, "images"), os.path.join(root, "masks")
        masks = {os.path.splitext(f)[0]: os.path.join(mask_dir, f) for f in os.listdir(mask_dir) if f.lower().endswith(EXTS)}
        self.items = [
            (os.path.join(img_dir, f), masks[os.path.splitext(f)[0]])
            for f in sorted(os.listdir(img_dir))
            if f.lower().endswith(EXTS) and os.path.splitext(f)[0] in masks
        ]
        if not self.items:
            raise RuntimeError(f"No image/mask pairs found under {root}")
        self.size, self.augment = size, augment

    def __len__(self):
        return len(self.items)

    def _augment(self, img, mask):
        if random.random() < 0.5:
            img, mask = cv2.flip(img, 1), cv2.flip(mask, 1)
        if random.random() < 0.5:
            img, mask = cv2.flip(img, 0), cv2.flip(mask, 0)
        if random.random() < 0.7:
            h, w = img.shape[:2]
            M = cv2.getRotationMatrix2D((w / 2, h / 2), random.uniform(-30, 30), random.uniform(0.85, 1.2))
            img = cv2.warpAffine(img, M, (w, h), borderMode=cv2.BORDER_REFLECT)
            mask = cv2.warpAffine(mask, M, (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_REFLECT)
        if random.random() < 0.8:  # lighting / white-balance variation
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
            hsv[..., 0] = (hsv[..., 0] + random.uniform(-5, 5)) % 180
            hsv[..., 1] *= random.uniform(0.8, 1.2)
            hsv[..., 2] *= random.uniform(0.75, 1.25)
            img = cv2.cvtColor(np.clip(hsv, 0, 255).astype(np.uint8), cv2.COLOR_HSV2BGR)
        return img, mask

    def __getitem__(self, i):
        ip, mp = self.items[i]
        img = cv2.imread(ip, cv2.IMREAD_COLOR)
        mask = cv2.imread(mp, cv2.IMREAD_GRAYSCALE)
        if self.augment:
            img, mask = self._augment(img, mask)
        x = preprocess(img, self.size)
        m = cv2.resize(mask, (self.size, self.size), interpolation=cv2.INTER_NEAREST)
        y = torch.from_numpy((m > 127).astype(np.float32))[None]
        return x, y
