<div align="center">

# Hardware and model runtimes

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · **Hardware** · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

Start with the desktop app or the default Docker image. Try a different model or enable GPU acceleration if your cameras are too slow.

- [How much hardware you need](#how-much-hardware-you-need)
- [Image variants](#image-variants)
- [Choosing a variant](#choosing-a-variant)
- [Detection models](#detection-models)
- [Model runtimes](#model-runtimes)
- [Execution providers by platform](#execution-providers-by-platform)
- [Intel GPU](#intel-gpu)
- [NVIDIA GPU](#nvidia-gpu)
- [Reading and pinning the runtime](#reading-and-pinning-the-runtime)

## How much hardware you need

I start with Standard and check the frame rate with all my cameras running. On a smaller computer like a Raspberry Pi, try Light if the feeds are slow. The new Standard uses 49.1 MiB of ONNX weights. Its memory use also depends on the runtime, number of workers, video resolution and camera adjustments. I haven't measured this version on a Pi yet.

PrintGuard shares processing time across active cameras. Adding a camera can lower the detection rate on the others. The [scheduler](architecture.md#scheduling-inference) takes the latest available frame each time.

> [!TIP]
> Check Capacity and Latency in the top bar or under Detection in Settings. To see if you can add another camera, compare Capacity with the combined frame rate of all your cameras.

## Image variants

The three Docker images run the same app. Choose one based on the hardware you want to use for detection.

| Tag | Architectures | Extra runtime | When to use it |
|---|---|---|---|
| `latest` | `amd64`, `arm64` | None (smallest image) | Almost everyone, including Raspberry Pi 4 and 5 |
| `latest-intel` | `amd64` | Intel's current GPU compute runtime | When passing `--device /dev/dri` for an Intel Arc card or an 11th-gen (Tiger Lake) or newer iGPU |
| `latest-nvidia` | `amd64` | TensorRT RTX execution provider and CUDA 12 runtime | When you have an NVIDIA RTX 30 series (or newer) GPU with the NVIDIA Container Toolkit installed |

Every variant also gets versioned tags like `X.Y.Z` and `X.Y` (e.g. `3.0.0-intel` or `3.0-nvidia`). Pin `X.Y` if you want bugfix patches without jumping major versions unexpectedly.

> [!NOTE]
> Intel's GPU compute runtime adds roughly 370 MB of drivers and compilers that sit unused unless you pass a GPU device into the container, which is why it lives on its own tag. Intel CPU acceleration through OpenVINO is already built into the standard `amd64` image with no special tag needed.

## Choosing a variant

```mermaid
flowchart TD
    start["Which image?"] --> arch{"Host architecture"}
    arch -- "arm64, e.g. Raspberry Pi" --> std["latest"]
    arch -- "amd64" --> gpu{"Passing a GPU to the container?"}
    gpu -- "No" --> std2["latest<br/>OpenVINO uses the Intel CPU path"]
    gpu -- "Intel Arc, or an iGPU from Tiger Lake on, /dev/dri" --> intel["latest-intel"]
    gpu -- "NVIDIA RTX 30+ with Container Toolkit" --> nvidia["latest-nvidia"]
```

The macOS and Windows apps include the runtimes for your computer.

## Detection models

I recommend Standard. It's the default for new installs. [Upgrading](monitoring.md#after-an-upgrade) keeps your monitor settings, so check them before comparing your results with mine.

I replayed 4,691 saved frames from 268 prints on 52 test hubs. I counted a failure as caught if the alert came on a picture that showed the failure. A good print with several alerts counts as one false alarm.

In Settings, open Detection and choose Progress to compare versions. Both lines start at Legacy. Light changed in 3.1 and Standard in 3.2. The horizontal lines show Obico's 2023 and 2025 models. Choose Bars to compare individual models. Latency uses a logarithmic scale.

| Model | ONNX size | Mean per frame | Caught out of 47 failures | Flagged out of 221 good prints |
|---|---:|---:|---:|---:|
| Legacy | 4.8 MiB | 8.4 ms | 0 | 4 |
| Light 3.0 | 9.5 MiB | 14.4 ms | 13 | 17 |
| Light 3.1 and 3.2 | 9.5 MiB | 13.7 ms | 17 | 13 |
| Standard 3.0 and 3.1 | 12.9 MiB | 30.3 ms | 18 | 25 |
| Standard 3.2 | 49.1 MiB | 26.1 ms | 26 | 7 |
| Obico 2023 | 193 MiB | 375.9 ms | 13 | 2 |
| Obico 2025 | 193 MiB | 377.4 ms | 7 | 0 |

I used [Two out of three](monitoring.md#how-a-defect-becomes-an-alert) at 0.85 for Standard 3.2. For the other PrintGuard models I used three consecutive scores of at least 0.75. I chose Obico's thresholds on a separate validation set.

I checked accuracy on all the frames for every model. The gaps between saved frames vary, so these results can't tell you how quickly you'd get an alert during a live print.

### Time per frame

I timed each model with ONNX Runtime on one M1 Max CPU thread. The timings include image preparation after decoding and, for Obico, filtering the boxes it found.

- For PrintGuard I timed all 4,691 frames. Standard 3.2 skips work on quiet frames and does more when it suspects a failure. Its 95th percentile was 61.4 ms and its slowest frame took 95.5 ms.
- For Obico I timed the middle frame of each of the 268 prints.

### Which failures the models picked up

This table counts individual frames over the threshold before confirmation. A skipped frame scores zero. I used the labels on the pictures to group them by fault. The detector itself returns a risk score.

| Model | Spaghetti frames flagged (287) | First-layer frames flagged (68) | Detachment frames flagged (21) |
|---|---:|---:|---:|
| Standard 3.2 | 68% | 19% | 57% |
| Standard 3.1 | 62% | 31% | 29% |
| Light 3.2 | 49% | 10% | 38% |
| Legacy | 4% | 0% | 0% |

Standard 3.2 flagged fewer first-layer frames than 3.1, but caught 3 of the 12 prints with first-layer failures, up from 2. It caught 4 of 8 prints that came loose, up from 0. There were only 21 frames showing a detachment.

![Model progression and benchmarks in Detection settings](assets/settings-detection.png)

### How the models work

Standard uses MobileNetV4 to decide when to run a TinyViT detector. A second TinyViT checks the whole view before an alert. Light uses MobileNetV4 alone. Legacy uses ShuffleNetV2.

When you switch models, PrintGuard finishes checking the current frames, loads the new weights and benchmarks the main detector. Check Latency while printing to see how long all the steps take on your own cameras.

The **Standard** and **Light** weights are dual-licensed under `AGPL-3.0-only` and a commercial licence (see [models/LICENSE.md](../models/LICENSE.md)), with an exception allowing self-hosted PrintGuard to bundle and run them under `GPL-2.0-only`. **Legacy** remains under PrintGuard's root `GPL-2.0-only` licence ([LICENSE.md](../LICENSE.md)).

## Model runtimes

Every model comes in two formats, one for each runtime.

| Runtime | What it is | Hardware path |
|---|---|---|
| [LiteRT](https://github.com/google-ai-edge/LiteRT) | Google's on-device runtime (formerly TensorFlow Lite) | Optimised CPU |
| [ONNX Runtime](https://onnxruntime.ai) | Cross-platform runtime with pluggable accelerators | Best available execution provider on the host |

With Automatic selected, PrintGuard tests both runtimes at startup and uses the one that processes more frames per second. It repeats the test when you change models or runtime settings. Here's an example from the logs on an M1 Max.

```
inference benchmark of the Standard model: Apple Core ML 173.2 fps across 1 workers, LiteRT CPU 195.4 fps across 8 workers
inference ready: the Standard model on LiteRT CPU via litert (8 workers, 195 fps)
```

PrintGuard also checks how many frames it can process at once. It doubles the number of workers until the next step adds less than 10% to the frame rate. A GPU that processes one request at a time, Python's GIL or a Docker CPU limit can all affect the result.

The scheduler divides the measured worker count by latency to estimate [capacity](architecture.md#scheduling-inference).

## Execution providers by platform

ONNX Runtime tries a GPU first, then an NPU and finally the CPU. To use an NPU, install the driver for your device.

| Platform | Provider | Notes |
|---|---|---|
| macOS (desktop app) | Core ML | Automatically splits work across CPU, GPU and Neural Engine |
| Windows 11 24H2+ (desktop app) | Windows ML | Downloads the certified Intel, NVIDIA, AMD or Qualcomm provider on first launch. Requires [Windows App Runtime](https://learn.microsoft.com/en-us/windows/apps/windows-app-sdk/downloads) 2.x; falls back to DirectML without it |
| Older Windows (desktop app) | DirectML | Uses DirectX 12 GPU drivers with no extra install (shows as `microsoft gpu`), falling back to CPU if no driver is available |
| Linux `amd64` (standard image) | OpenVINO | Uses the OpenVINO CPU path out of the box; GPU needs `latest-intel` plus `/dev/dri` |
| Linux `amd64` (`latest-nvidia`) | TensorRT RTX | Requires the NVIDIA Container Toolkit on the host |
| Linux `arm64` (standard image) | ONNX Runtime CPU | CPU only (Raspberry Pi 4/5 and similar ARM boards) |

Check Compute to see which device is running the model. If an accelerator can't load or run it, the dashboard shows a warning until restart and the logs give the reason.

ONNX Runtime can still use the CPU, even if you selected it manually. On `amd64` Docker images it uses OpenVINO for this, including on `latest-nvidia`. Elsewhere it uses its built-in CPU provider. On Automatic you may see `litert cpu` if LiteRT was faster.

## Intel GPU

Pull the `-intel` tag and pass through `/dev/dri`:

```bash
docker run -d --name printguard --restart unless-stopped \
  --device /dev/dri \
  -p 8000:8000 -p 8554:8554 \
  --add-host host.docker.internal:host-gateway \
  -v printguard:/data \
  ghcr.io/oliverbravery/printguard:latest-intel
```

Or in Docker Compose:

```yaml
    image: ghcr.io/oliverbravery/printguard:latest-intel
    devices:
      - /dev/dri:/dev/dri
```

On Unraid, change the repository to `ghcr.io/oliverbravery/printguard:latest-intel` and enable the **Intel GPU** device under the template's advanced view.

The image bundles Intel's current upstream compute runtime rather than Debian's older packages, covering Arc and Battlemage cards plus every iGPU from 11th-gen (Tiger Lake) onwards. Intel no longer provides current compute drivers for older Gen8 to Gen11 integrated graphics, so pre-Tiger-Lake iGPUs stay on OpenVINO's CPU path.

Check the **Compute** readout to confirm it's active: it reads `intel gpu` when using the GPU and `intel cpu` when running on the processor. At startup, the logs also print every device the providers detected:

```
execution providers offer: Intel GPU, Intel CPU
```

If your GPU is missing from that line, the container didn't get access to the driver. Double-check `--device /dev/dri` and make sure you're running the `-intel` tag.

## NVIDIA GPU

Requires an RTX 30 series (or newer) GPU and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) installed on your host:

```bash
docker run -d --name printguard --restart unless-stopped \
  --gpus all \
  -p 8000:8000 -p 8554:8554 \
  --add-host host.docker.internal:host-gateway \
  -v printguard:/data \
  ghcr.io/oliverbravery/printguard:latest-nvidia
```

Or in Docker Compose:

```yaml
    image: ghcr.io/oliverbravery/printguard:latest-nvidia
    runtime: nvidia
```

On Unraid, set the repository to the `-nvidia` tag and put `--runtime=nvidia --gpus all` in **Extra Parameters**.

The image already bundles the CUDA 12 runtime, so the Container Toolkit on the host is the only prerequisite. If you have multiple cards and want to pin one, set `NVIDIA_VISIBLE_DEVICES` to its UUID or index. If the toolkit can't hand the GPU to the container, PrintGuard logs the reason and falls back cleanly to CPU.

## Reading and pinning the runtime

Look under Detection in Settings for the Compute readout. It also appears in the top bar on screens at least 1600 pixels wide.

| Readout | Meaning |
|---|---|
| `intel gpu`, `intel npu` | OpenVINO running on an Intel GPU or NPU |
| `intel cpu` | OpenVINO running on the CPU (even on AMD chips) |
| `litert cpu` | LiteRT running on the CPU |
| `apple core ml` | Core ML on macOS (manages CPU, GPU and Neural Engine automatically) |
| `onnx cpu` | ONNX Runtime's generic CPU provider, when no other provider was available or able to run the model |

Windows ML and TensorRT devices follow the same `<vendor> <device>` naming style.

Choose a Runtime under Detection in Settings.

| Option | Behaviour |
|---|---|
| **Automatic** | Benchmark both runtimes on startup and stick with the faster one |
| **LiteRT** | Force LiteRT |
| **ONNX Runtime** | Force ONNX Runtime with its best available provider |

Pinning a runtime skips the head-to-head comparison, though PrintGuard still benchmarks your chosen runtime to pick the best worker count. Pin a runtime if the automatic benchmark gives a surprising result on your machine. If a GPU you expect isn't being picked up, check [Troubleshooting](troubleshooting.md).
