"""Train the wound-segmentation U-Net.

    python -m ml.train --data data --epochs 60 --size 256 --batch 8

The best checkpoint (by validation Dice) is written to ml/weights/unet_wound.pt,
which the web app picks up automatically on next start.
"""
import argparse
import os
import time

import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

from .dataset import WoundDataset
from .unet import UNet


def dice_loss(logits, target, eps=1.0):
    p = torch.sigmoid(logits)
    num = 2 * (p * target).sum(dim=(1, 2, 3)) + eps
    den = p.sum(dim=(1, 2, 3)) + target.sum(dim=(1, 2, 3)) + eps
    return 1 - (num / den).mean()


@torch.no_grad()
def evaluate(model, loader, device):
    model.eval()
    dices, ious = [], []
    for x, y in loader:
        x, y = x.to(device), y.to(device)
        pred = (torch.sigmoid(model(x)) > 0.5).float()
        inter = (pred * y).sum(dim=(1, 2, 3))
        union = pred.sum(dim=(1, 2, 3)) + y.sum(dim=(1, 2, 3))
        dices += ((2 * inter + 1) / (union + 1)).tolist()
        ious += ((inter + 1) / (union - inter + 1)).tolist()
    return sum(dices) / len(dices), sum(ious) / len(ious)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--size", type=int, default=256)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--base", type=int, default=32, help="U-Net width (channels in first block)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "weights", "unet_wound.pt"))
    args = ap.parse_args()

    device = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
    train_ds = WoundDataset(os.path.join(args.data, "train"), args.size, augment=True)
    val_ds = WoundDataset(os.path.join(args.data, "val"), args.size)
    train_dl = DataLoader(train_ds, args.batch, shuffle=True, num_workers=2, drop_last=True)
    val_dl = DataLoader(val_ds, args.batch, num_workers=2)
    print(f"device={device} train={len(train_ds)} val={len(val_ds)}")

    model = UNet(base=args.base).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs)
    best = 0.0
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    for epoch in range(1, args.epochs + 1):
        model.train()
        t0, total = time.time(), 0.0
        for x, y in train_dl:
            x, y = x.to(device), y.to(device)
            logits = model(x)
            loss = F.binary_cross_entropy_with_logits(logits, y) + dice_loss(logits, y)
            opt.zero_grad()
            loss.backward()
            opt.step()
            total += loss.item() * x.size(0)
        sched.step()
        dice, iou = evaluate(model, val_dl, device)
        print(f"epoch {epoch:3d}  loss {total / len(train_ds):.4f}  val Dice {dice:.4f}  IoU {iou:.4f}  ({time.time() - t0:.0f}s)")
        if dice > best:
            best = dice
            torch.save({"state_dict": model.state_dict(), "size": args.size, "base": args.base, "val_dice": dice}, args.out)
            print(f"  saved best -> {args.out}")
    print(f"best val Dice {best:.4f}")


if __name__ == "__main__":
    main()
