"""Train the small deepfake head on authorized synthetic images.

Backbone: torchvision ResNet-18 with ImageNet-1K pretrained weights (documented
provenance). Head: one linear layer trained locally on synthetic genuine vs
locally-manipulated images. This is a teaching baseline, not a validated detector.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from torchvision import models

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from scripts.generate_dataset import base_image, manipulated, near_copy, unrelated  # noqa: E402


def make_training_set(count_per_class: int = 48) -> tuple[torch.Tensor, torch.Tensor]:
    images, labels = [], []
    for i in range(count_per_class):
        seed = 5000 + i
        genuine = base_image(seed)
        fake = manipulated(genuine, seed)
        for img, label in ((genuine, 0.0), (fake, 1.0), (near_copy(genuine, seed), 0.0)):
            arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
            arr = (arr - np.array([0.485, 0.456, 0.406], dtype=np.float32)) / np.array(
                [0.229, 0.224, 0.225], dtype=np.float32
            )
            images.append(torch.from_numpy(arr).permute(2, 0, 1))
            labels.append(label)
        # Structurally different negative examples reduce trivial background bias.
        arr = np.asarray(unrelated(seed).convert("RGB"), dtype=np.float32) / 255.0
        arr = (arr - np.array([0.485, 0.456, 0.406], dtype=np.float32)) / np.array(
            [0.229, 0.224, 0.225], dtype=np.float32
        )
        images.append(torch.from_numpy(arr).permute(2, 0, 1))
        labels.append(0.0)
    return torch.stack(images), torch.tensor(labels).unsqueeze(1)


def main() -> None:
    started = time.perf_counter()
    weights = models.ResNet18_Weights.IMAGENET1K_V1
    backbone = models.resnet18(weights=weights)
    backbone.fc = torch.nn.Identity()
    backbone.eval()

    x, y = make_training_set()
    print(f"Training tensors: {tuple(x.shape)} positives={int(y.sum())}")
    with torch.no_grad():
        features = torch.cat([backbone(batch) for batch in x.split(16)])

    head = torch.nn.Linear(512, 1)
    optimiser = torch.optim.Adam(head.parameters(), lr=0.01, weight_decay=1e-4)
    loss_fn = torch.nn.BCEWithLogitsLoss()
    for epoch in range(20):
        head.train()
        optimiser.zero_grad()
        logits = head(features)
        loss = loss_fn(logits, y)
        loss.backward()
        optimiser.step()
        accuracy = ((torch.sigmoid(logits) >= 0.5).float() == y).float().mean().item()
        if epoch % 5 == 0 or epoch == 19:
            print(f"epoch {epoch:02d} loss={loss.item():.4f} accuracy={accuracy:.3f}")
    head.eval()

    checkpoint = {
        "state_dict": head.state_dict(),
        "threshold": 0.5,
        "backbone": "torchvision.resnet18(ResNet18_Weights.IMAGENET1K_V1)",
        "weights_url": "https://download.pytorch.org/models/resnet18-f37072fd.pth",
        "samples": int(len(y)),
        "epochs": 20,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_note": (
            "Synthetic, consented test images only. Local artifacts (pasted patch, blur) "
            "are not representative of real deepfakes. Scores are not proof of authenticity."
        ),
    }
    target = config.MODEL_DIR / "deepfake_head.pt"
    torch.save(checkpoint, target)
    print(f"Saved {target} in {time.perf_counter() - started:.1f}s")


if __name__ == "__main__":
    main()
