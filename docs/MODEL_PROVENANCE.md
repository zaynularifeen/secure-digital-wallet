# Deepfake model provenance and limitations

## Active detector

| Item | Value |
| --- | --- |
| Model | [`shivani1511/deepfake-image-detector-new-latest-v2`](https://huggingface.co/shivani1511/deepfake-image-detector-new-latest-v2) |
| Architecture | Fine-tuned ViT encoder with the repository's saved Dropout + Linear binary classifier head |
| Weights | `model.safetensors`, fetched from Hugging Face Hub on first use; the full checkpoint is loaded with strict key matching |
| License | MIT, as declared by the publisher |
| Training evidence | The model card describes real/fake face training; 1,367 train, 170 validation, and 172 test images |
| Input | RGB, resized bilinearly to 224×224; channel mean `(0.5, 0.5, 0.5)` and std `(0.5, 0.5, 0.5)` |
| Output | Fake-class softmax confidence (0–100); default decision threshold 55% (configurable) |
| Device | CUDA when PyTorch sees an NVIDIA GPU; otherwise explicitly labelled `cpu-fallback` |

The CUDA preprocessing kernel uses the loaded processor's mean/std values. The detector identifies fake class index 1 as documented by the model card. If the checkpoint cannot be downloaded, its processor is incompatible, or any checkpoint tensor fails strict loading, inference returns an explicit analysis error rather than a score from random weights. `SDW_DEEPFAKE_MODEL_ID` can select another compatible public repository.

## Limits

- The publisher's test set is small and its reported metrics are self-reported; they have not been independently reproduced here.
- The model is face-oriented. Performance on landscapes, documents, or other non-face images is not established.
- The score is a model confidence, not a calibrated probability, pixel-level manipulation ratio, or proof of authenticity.
- Human review is required. Do not rely on this model alone for legal or operational decisions.
- `models/deepfake_head.pt` and `scripts/train_detector.py` are retained as historical assignment artifacts; the active detector does not load the synthetic head.

## CUDA benchmark

Re-run `python scripts/benchmark_gpu.py` after changing the model. The report must use the same model/checkpoint for CPU and GPU, record processor settings and class mapping, and include synchronized H2D, inference, and D2H timings. Local development may use CPU; Colab/Kaggle can provide the NVIDIA GPU runtime.
