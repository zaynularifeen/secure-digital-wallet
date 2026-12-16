// CUDA preprocessing kernel for SecureDigitalWallet (CS426 Assignment 3).
//
// Two kernels run per image batch:
//   1) bilinear_resize_kernel: uint8 NCHW -> float NCHW, bilinear resize to 224x224
//   2) normalize_kernel: model processor channel mean/std normalisation
//
// Grid/block configuration (used by app/gpu_detect.py for documentation and evidence):
//   resize:   block = (16, 16) threads; grid = (ceil(224*224 / 256), batch * channels)
//             one thread writes one output pixel of one (batch, channel) plane.
//   normalize: block = 256 threads; grid = ceil(batch * channels * 224 * 224 / 256)
// Host-to-device transfer: uint8 input tensor copied with .to(device, non_blocking=True).
// Device-to-host transfer: only the scalar logit/score is copied back.
// Synchronisation: CUDA events around kernels plus torch.cuda.synchronize() before timing reads.

#include <torch/extension.h>
#include <ATen/cuda/CUDAContext.h>
#include <cuda_runtime.h>

__global__ void bilinear_resize_kernel(const uint8_t* __restrict__ input,
                                       float* __restrict__ output,
                                       int in_width, int in_height,
                                       int out_width, int out_height,
                                       int channels) {
    const int out_pixels = out_width * out_height;
    int index = blockIdx.x * blockDim.x + threadIdx.x;
    int plane = blockIdx.y;  // encodes (batch, channel)
    if (index >= out_pixels) return;

    const int channel = plane % channels;
    const int batch = plane / channels;
    const int ox = index % out_width;
    const int oy = index / out_width;

    float sx = (static_cast<float>(ox) + 0.5f) * in_width / out_width - 0.5f;
    float sy = (static_cast<float>(oy) + 0.5f) * in_height / out_height - 0.5f;
    int x0 = max(0, static_cast<int>(floorf(sx)));
    int y0 = max(0, static_cast<int>(floorf(sy)));
    int x1 = min(in_width - 1, x0 + 1);
    int y1 = min(in_height - 1, y0 + 1);
    float dx = fminf(fmaxf(sx - x0, 0.0f), 1.0f);
    float dy = fminf(fmaxf(sy - y0, 0.0f), 1.0f);

    const int plane_stride = in_width * in_height;
    const uint8_t* src = input + batch * channels * plane_stride + channel * plane_stride;
    float top = src[y0 * in_width + x0] * (1.0f - dx) + src[y0 * in_width + x1] * dx;
    float bottom = src[y1 * in_width + x0] * (1.0f - dx) + src[y1 * in_width + x1] * dx;
    float value = (top * (1.0f - dy) + bottom * dy) / 255.0f;

    output[(batch * channels + channel) * out_pixels + oy * out_width + ox] = value;
}

__global__ void normalize_kernel(float* __restrict__ data, int total, int spatial, int channels,
                                 float mean0, float mean1, float mean2,
                                 float std0, float std1, float std2) {
    int index = blockIdx.x * blockDim.x + threadIdx.x;
    if (index >= total) return;
    int channel = (index / spatial) % channels;
    float mean[3] = {mean0, mean1, mean2};
    float stdev[3] = {std0, std1, std2};
    data[index] = (data[index] - mean[channel]) / stdev[channel];
}

torch::Tensor cuda_resize_normalize(torch::Tensor input, int64_t out_size,
                                   double mean0, double mean1, double mean2,
                                   double std0, double std1, double std2) {
    const at::cuda::OptionalCUDAGuard device_guard(input.device());
    auto stream = at::cuda::getCurrentCUDAStream();

    const int batch = static_cast<int>(input.size(0));
    const int channels = static_cast<int>(input.size(1));
    const int in_height = static_cast<int>(input.size(2));
    const int in_width = static_cast<int>(input.size(3));
    const int out_pixels = static_cast<int>(out_size * out_size);

    auto output = torch::empty({batch, channels, out_size, out_size},
                               input.options().dtype(torch::kFloat32));

    dim3 resize_block(16, 16);
    dim3 resize_grid((out_pixels + 255) / 256, batch * channels);
    bilinear_resize_kernel<<<resize_grid, resize_block, 0, stream>>>(
        input.data_ptr<uint8_t>(), output.data_ptr<float>(),
        in_width, in_height, static_cast<int>(out_size), static_cast<int>(out_size),
        channels);

    const int total = batch * channels * out_pixels;
    const int norm_block = 256;
    const int norm_grid = (total + norm_block - 1) / norm_block;
    normalize_kernel<<<norm_grid, norm_block, 0, stream>>>(
        output.data_ptr<float>(), total, out_pixels, channels,
        static_cast<float>(mean0), static_cast<float>(mean1), static_cast<float>(mean2),
        static_cast<float>(std0), static_cast<float>(std1), static_cast<float>(std2));

    return output;
}

PYBIND11_MODULE(TORCH_EXTENSION_NAME, m) {
    m.def("cuda_resize_normalize", &cuda_resize_normalize,
          "Bilinear resize + configured channel normalization on GPU (uint8 NCHW -> float NCHW)");
}
