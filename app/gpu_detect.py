"""GPU-accelerated inference with a pretrained deepfake image classifier.

Preprocessing uses the custom CUDA C++ kernel when nvcc is available, otherwise
equivalent PyTorch operations. The detector loads a fine-tuned Hugging Face ViT
checkpoint; it does not fall back to random weights or the legacy synthetic head.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, UnidentifiedImageError

from . import config

MODEL_ID = os.environ.get("SDW_DEEPFAKE_MODEL_ID", "shivani1511/deepfake-image-detector-new-latest-v2")
MODEL_NAME = f"Deepfake Image Detector (ViT, {MODEL_ID})"
MODEL_PROVENANCE = {
    "architecture": "Vision Transformer (ViT), fine-tuned for real vs deepfake image classification",
    "model_id": MODEL_ID,
    "weights_url": f"https://huggingface.co/{MODEL_ID}",
    "license": "MIT (as declared by the model publisher)",
    "input": "RGB image; 224x224 resize; processor-defined mean/std normalization",
    "labels": {"0": "real", "1": "fake"},
    "reference": f"https://huggingface.co/{MODEL_ID}",
    "validation_note": "Publisher reports a 1,367-image train split, 170-image validation split, and 172-image test split; validate independently before operational use.",
}
INPUT_SIZE = 224
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)

_lock = threading.Lock()
_cache: dict = {"model": None, "processor": None, "fake_index": None,
                "threshold": None, "module": None,
                "backend": None, "provenance": dict(MODEL_PROVENANCE)}


def device_info() -> dict:
    cuda = bool(torch.cuda.is_available())
    nvcc = shutil.which("nvcc") is not None
    if cuda and nvcc:
        backend = "cuda-cpp-extension (custom kernels)"
    elif cuda:
        backend = "cuda-torch-ops (custom kernel not compiled: nvcc unavailable)"
    else:
        backend = "cpu-fallback (no NVIDIA GPU visible to PyTorch)"
    return {
        "torch": torch.__version__,
        "cuda_available": cuda,
        "cuda_compiled": torch.version.cuda,
        "device_count": torch.cuda.device_count(),
        "device_name": torch.cuda.get_device_name(0) if cuda else "CPU only",
        "nvcc_available": nvcc,
        "kernel_backend": backend,
        "grid_block": {
            "resize_block": [16, 16],
            "resize_grid": [((INPUT_SIZE * INPUT_SIZE + 255) // 256), "batch * channels"],
            "normalize_block": 256,
            "normalize_grid": "ceil(batch * channels * 224 * 224 / 256)",
        },
    }


def _load_extension():
    """Compile cuda/preprocess_kernel.cu on first use. Returns None when nvcc is absent."""
    if not (torch.cuda.is_available() and shutil.which("nvcc")):
        return None
    if _cache["module"] is not None:
        return _cache["module"]
    from torch.utils.cpp_extension import load_inline

    cpp = """
#include <torch/extension.h>
torch::Tensor cuda_resize_normalize(torch::Tensor input, int64_t out_size,
                                    double mean0, double mean1, double mean2,
                                    double std0, double std1, double std2);
PYBIND11_MODULE(TORCH_EXTENSION_NAME, m) {
    m.def("cuda_resize_normalize", &cuda_resize_normalize,
          "Bilinear resize + configured channel normalization on GPU");
}
"""
    cuda_src = (config.BASE_DIR / "cuda" / "preprocess_kernel.cu").read_text(encoding="utf-8")
    try:
        module = load_inline(
            name="sdw_preprocess_kernel_v2",
            cpp_sources=cpp,
            cuda_sources=cuda_src,
            functions=["cuda_resize_normalize"],
            verbose=False,
        )
        _cache["module"] = module
        return module
    except Exception as exc:  # compilation must not break the rest of the application
        _cache["provenance"]["extension_error"] = str(exc)[:500]
        return None


def _load_model() -> torch.nn.Module:
    """Load the published classifier and fail clearly if it cannot be fetched."""
    if _cache["model"] is not None:
        return _cache["model"]

    from huggingface_hub import hf_hub_download
    from safetensors.torch import load_file
    from transformers import ViTConfig, ViTImageProcessor, ViTModel

    model_id = MODEL_ID
    processor = ViTImageProcessor.from_pretrained(model_id)

    class DeepfakeViT(torch.nn.Module):
        """Exact published ViT layout: ViT encoder + Dropout/Linear head."""
        def __init__(self, model_config):
            super().__init__()
            self.config = model_config
            self.vit = ViTModel(model_config, add_pooling_layer=False)
            self.classifier = torch.nn.Sequential(
                torch.nn.Dropout(model_config.hidden_dropout_prob),
                torch.nn.Linear(model_config.hidden_size, model_config.num_labels),
            )

        def forward(self, pixel_values):
            output = self.vit(pixel_values=pixel_values, return_dict=True)
            logits = self.classifier(output.last_hidden_state[:, 0, :])
            return SimpleNamespace(logits=logits)

    model_config = ViTConfig.from_pretrained(model_id)
    model_config.num_labels = 2
    model_config.id2label = {0: "real", 1: "fake"}
    model = DeepfakeViT(model_config)
    weights_path = hf_hub_download(model_id, filename="model.safetensors")
    # Strict loading catches an architecture mismatch instead of leaving a
    # randomly initialized layer in a model that appears to run successfully.
    state = load_file(weights_path, device="cpu")
    if not any(key.startswith("vit.layers.") for key in state):
        # Transformers 5 renamed ViT encoder modules; convert the published
        # Transformers 4 state-dict names without changing any tensor values.
        converted = {}
        replacements = (
            (r"\.encoder\.layer\.(\d+)\.attention\.attention\.query\.", r".layers.\1.attention.q_proj."),
            (r"\.encoder\.layer\.(\d+)\.attention\.attention\.key\.", r".layers.\1.attention.k_proj."),
            (r"\.encoder\.layer\.(\d+)\.attention\.attention\.value\.", r".layers.\1.attention.v_proj."),
            (r"\.encoder\.layer\.(\d+)\.attention\.output\.dense\.", r".layers.\1.attention.o_proj."),
            (r"\.encoder\.layer\.(\d+)\.intermediate\.dense\.", r".layers.\1.mlp.fc1."),
            (r"\.encoder\.layer\.(\d+)\.output\.dense\.", r".layers.\1.mlp.fc2."),
            (r"\.encoder\.layer\.(\d+)\.", r".layers.\1."),
        )
        for key, value in state.items():
            new_key = key
            for pattern, replacement in replacements:
                new_key = re.sub(pattern, replacement, new_key)
            converted[new_key] = value
        state = converted
    model.load_state_dict(state, strict=True)
    model.eval()

    # The CUDA kernel currently implements this processor contract. Refuse to
    # silently feed differently normalized or differently sized pixels.
    size = processor.size
    if isinstance(size, int):
        height = width = size
        size_for_json: int | dict[str, int] = size
    else:
        height, width = int(size.get("height", size.get("shortest_edge", 0))), int(
            size.get("width", size.get("shortest_edge", 0)))
        size_for_json = {str(key): int(value) for key, value in dict(size).items()}
    mean = tuple(float(v) for v in processor.image_mean)
    std = tuple(float(v) for v in processor.image_std)
    if ((height, width) != (INPUT_SIZE, INPUT_SIZE) or len(mean) != 3 or len(std) != 3
            or int(processor.resample) != 2):
        raise RuntimeError(
            "Unsupported model processor contract: "
            f"size={height}x{width}, mean={mean}, std={std}, resample={processor.resample}"
        )
    # Match the model's published preprocessing configuration on CPU and CUDA.
    global MEAN, STD
    MEAN, STD = mean, std

    labels = model.config.id2label or {}
    fake_index = next((int(index) for index, label in labels.items()
                       if any(word in str(label).lower()
                              for word in ("fake", "deepfake", "manipulated"))), None)
    if fake_index is None and model.config.num_labels == 2:
        # The selected model card documents id 0 as real and id 1 as fake.
        fake_index = 1
    if fake_index is None or fake_index >= model.config.num_labels:
        raise RuntimeError(f"Could not identify fake class in model labels: {labels}")

    _cache["model"] = model
    _cache["processor"] = processor
    _cache["fake_index"] = fake_index
    _cache["provenance"].update({
        "model_id": model_id,
        "labels": {str(k): str(v) for k, v in labels.items()},
        "fake_class_index": fake_index,
        "processor": {"size": size_for_json, "mean": list(mean), "std": list(std)},
        "processor_resample": str(processor.resample),
    })
    return model


def _preprocess(tensor: torch.Tensor, device: torch.device, use_cuda_kernel: bool) -> torch.Tensor:
    """Return a normalized float NCHW 224x224 batch on the target device."""
    module = _load_extension() if use_cuda_kernel else None
    if module is not None:
        return module.cuda_resize_normalize(
            tensor.contiguous().to(device), INPUT_SIZE, *MEAN, *STD
        )
    x = tensor.to(device).float() / 255.0
    x = F.interpolate(x, size=(INPUT_SIZE, INPUT_SIZE), mode="bilinear", align_corners=False)
    mean = torch.tensor(MEAN, device=device).view(1, 3, 1, 1)
    std = torch.tensor(STD, device=device).view(1, 3, 1, 1)
    return (x - mean) / std


def detect_image(data: bytes, threshold: float | None = None) -> dict:
    """Analyse one image. Always returns a score where a model is available."""
    info = device_info()
    decision_threshold = float(threshold if threshold is not None
                               else _cache["threshold"] or config.GPU_INFERENCE_THRESHOLD)
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            rgb = image.convert("RGB")
            arr = np.array(rgb, dtype=np.uint8)  # writable copy for PyTorch
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        return {
            "status": "unsupported", "score": None, "label": "unsupported image",
            "model_name": MODEL_NAME, "model_threshold": decision_threshold,
            "uncertain": True, "error": str(exc)[:300], "device": info["device_name"],
            "preprocess_backend": info["kernel_backend"],
        }

    tensor = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).contiguous()
    device = torch.device("cuda:0" if info["cuda_available"] else "cpu")
    timings: dict[str, float] = {}
    start = time.perf_counter()
    if device.type == "cuda":
        transfer_start = time.perf_counter()
        host_input = tensor.to(device, non_blocking=True)
        torch.cuda.synchronize(device)
        timings["host_to_device_ms"] = round((time.perf_counter() - transfer_start) * 1000, 3)
        begin_event = torch.cuda.Event(enable_timing=True)
        end_event = torch.cuda.Event(enable_timing=True)
    else:
        host_input = tensor

    try:
        with _lock:
            model = _load_model()
            if device.type == "cuda":
                model = model.to(device)
            preprocess_start = time.perf_counter()
            x = _preprocess(host_input, device, use_cuda_kernel=device.type == "cuda")
            if device.type == "cuda":
                torch.cuda.synchronize(device)
                timings["preprocess_ms"] = round((time.perf_counter() - preprocess_start) * 1000, 3)
                begin_event.record()
            inference_start = time.perf_counter()
            with torch.no_grad():
                logits = model(pixel_values=x).logits
                probabilities = torch.softmax(logits, dim=-1)
                fake_probability = probabilities[0, _cache["fake_index"]]
                if device.type == "cuda":
                    end_event.record()
                    torch.cuda.synchronize(device)
                    timings["gpu_event_ms"] = round(begin_event.elapsed_time(end_event), 3)
                    timings["inference_ms"] = round((time.perf_counter() - inference_start) * 1000, 3)
                    transfer_start = time.perf_counter()
                    score = float(fake_probability.detach().cpu().item()) * 100.0
                    torch.cuda.synchronize(device)
                    timings["device_to_host_ms"] = round((time.perf_counter() - transfer_start) * 1000, 3)
                else:
                    score = float(fake_probability.item()) * 100.0
            if device.type == "cuda":
                if "inference_ms" not in timings:
                    end_event.record()
                    torch.cuda.synchronize(device)
                    timings["gpu_event_ms"] = round(begin_event.elapsed_time(end_event), 3)
                    timings["inference_ms"] = round((time.perf_counter() - inference_start) * 1000, 3)
            else:
                timings["preprocess_ms"] = round((time.perf_counter() - preprocess_start) * 1000, 3)
                timings["inference_ms"] = round((time.perf_counter() - inference_start) * 1000, 3)
                timings["device_to_host_ms"] = 0.0
    except Exception as exc:
        return {
            "status": "uncertain", "score": None, "label": "analysis failed",
            "model_name": MODEL_NAME, "model_threshold": decision_threshold,
            "uncertain": True, "error": str(exc)[:300], "device": info["device_name"],
            "preprocess_backend": info["kernel_backend"],
            "timings_ms": timings,
        }

    timings["total_ms"] = round((time.perf_counter() - start) * 1000, 3)
    status = "complete"
    label = "deepfake-likely" if score >= decision_threshold else "genuine-like"
    uncertain = score >= 45.0 and score <= 60.0  # explicitly handle borderline results
    if uncertain:
        label += " (borderline)"
    return {
        "status": status,
        "score": None if score is None else round(score, 2),
        "label": label,
        "model_name": MODEL_NAME,
        "model_threshold": decision_threshold,
        "uncertain": uncertain,
        "device": info["device_name"],
        "preprocess_backend": info["kernel_backend"],
        "grid_block": info["grid_block"],
        "timings_ms": timings,
        "provenance": _cache["provenance"],
        "analysed_at": datetime.now(timezone.utc).isoformat(),
        "limitations": (
            "Model confidence only: not the percentage of manipulated pixels and not proof of "
            "authenticity. The publisher reports a limited held-out test set; validate independently."
        ),
    }


def model_provenance() -> dict:
    info = device_info()
    return {"model_name": MODEL_NAME, "provenance": _cache["provenance"],
            "device": info, "input_requirements": MODEL_PROVENANCE["input"]}
