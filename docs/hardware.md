<div align="center">

# Hardware and model runtimes

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · **Hardware** · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

Start with the desktop app or the default Docker image. Try a different model or enable GPU acceleration if your cameras are too slow.

- [How much hardware you need](#how-much-hardware-you-need)
- [Benchmarking your hub](#benchmarking-your-hub)
- [Image variants](#image-variants)
- [Choosing a variant](#choosing-a-variant)
- [Detection models](#detection-models)
- [Model runtimes](#model-runtimes)
- [Execution providers by platform](#execution-providers-by-platform)
- [Intel GPU](#intel-gpu)
- [NVIDIA GPU](#nvidia-gpu)
- [Reading and pinning the runtime](#reading-and-pinning-the-runtime)

## How much hardware you need

I use Standard as a starting point. Light checks more frames a second. Heavy caught more failures in my tests, but it can spend a couple of seconds on one frame on a Raspberry Pi 5.

PrintGuard shares processing time across active cameras. Adding a camera can lower the detection rate on the others. The [scheduler](architecture.md#scheduling-inference) takes the latest available frame each time.

### Benchmarking your hub

Open Detection in Settings and choose Benchmark while your printers are idle. You can also run it during setup or from What's new after an update.

1. Choose how many cameras you want to check at once. PrintGuard starts with the cameras you've added, or one if you haven't added any. Changing this number only affects the test.
2. Light and Standard are included. To try Heavy, tick Download and test Heavy. It's a 271 MB download and needs 648 MB free to install. Once it's installed, the next test includes it automatically.
3. Pick a priority. You can change your mind without repeating the test. Choose Use recommendation to switch, or keep your current model.

| Priority | How I pick a model |
|---|---|
| Faster checks | Check each camera as often as possible. If two models can keep up, pick the one that caught more failures |
| Balanced | Aim for five checks a second per camera. A frame that needs a second look should take less than half a second on average |
| Catch more failures | Allow one check a second per camera and up to two and a half seconds for a frame that needs a second look |

For the last two I pick the model that caught the most failures within those limits. I use each model's recommended sensitivity and leave out settings that flagged 5% or more of good prints. If the camera or your detection cap limits the rate, I use the speed the camera can manage at that cap.

PrintGuard times synthetic pictures on your hub. It includes rotation, crop, brightness, contrast and sharpness. The estimate leaves 20% spare capacity and uses how often each model needed a second look on my saved prints.

The slowest frame is the longest check during your test. If you limit a camera to one check a second and a frame takes two seconds, you miss a check. PrintGuard allows for that in the estimate. A run of suspicious frames can slow detection down further.

If the hub ran hot, let it cool and repeat the test. Cancelling a test keeps your last completed results. If you change the cameras or their settings, PrintGuard may ask you to run it again.

Your live video can run faster than detection. Changing [Sensitivity](monitoring.md#how-a-defect-becomes-an-alert) changes when you get an alert. It leaves the camera rate alone.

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

Light and Standard use 38.1 MiB and 67.7 MiB of weights. Heavy reuses part of Standard and adds 295.5 MiB. Its two settings use the same files. Fewer checks saves time by sending fewer pictures to the second model. It still takes just as long when a picture needs both.

Built with DINOv3. [models/LICENSE.md](../models/LICENSE.md#the-33-models) says which licence covers each file.

| Model | Failures caught | Good prints flagged | Checks/s on Pi 5 | Average | Slowest frame |
|---|---:|---:|---:|---:|---:|
| Light 3.3 | 50.5% | 3.7% | 36.6 | 27.3 ms | 75.3 ms |
| Standard 3.3 | 72.0% | 2.6% | 14.4 | 69.5 ms | 201.8 ms |
| Heavy | 79.6% | 3.0% | 1.60 | 624.0 ms | 2.28 s |
| Heavy with fewer checks | 78.5% | 3.7% | 2.62 | 381.2 ms | 2.36 s |
| Light 3.1 and 3.2 | 43.0% | 9.1% | 47.3 | 21.2 ms | 24.9 ms |
| Standard 3.2 | 51.6% | 4.4% | 22.7 | 44.0 ms | 170.9 ms |
| Light 3.0 | 30.1% | 7.9% | 48.5 | 20.6 ms | 25.2 ms |
| Standard 3.0 and 3.1 | 41.9% | 11.2% | 25.5 | 39.1 ms | 48.5 ms |
| Legacy | 2.2% | 1.6% | 68.2 | 14.7 ms | 18.5 ms |
| Obico 2023 | 23.7% | 0.5% | 2.86 | 350.1 ms | 419.6 ms |
| Obico 2025 | 12.9% | 0.0% | 2.74 | 364.6 ms | 384.6 ms |

### How I tested them

I replayed the same saved prints on my Mac. A failure counts as caught if the model alerted on a frame where the fault was visible. A good print counts once if it got any alerts. I used these prints to compare different models during development. The gaps between pictures vary, so I can't tell you from this test how soon a live camera would spot a failure or how often PrintGuard would pause a good print.

- For Light and Standard I used Balanced. For Heavy I used More sensitive.
- For Standard 3.2 I used [Two out of three](monitoring.md#previous-models) at 0.85. For the other previous models I used three consecutive detections at 0.75.
- I ran Obico's 2023 ONNX and 2025 Darknet detectors locally. I replayed their saved scores with a three-frame rule and separate cut-offs picked on validation prints. I didn't test the hosted service.

I timed the detectors on an 8 GB Raspberry Pi 5 with four CPU threads and ONNX Runtime 1.32.0. I used the same synthetic 848 × 480 pictures, varied the order and let the Pi cool between checks. Timing starts with a decoded picture and includes preparing it for the model. I timed each path separately and weighted the average by how often it ran on the saved frames.

The table shows the detector running on its own. The benchmark in PrintGuard includes your camera adjustments, allows time for the rest of the hub and shares the work between your cameras. A hot Pi can slow down.

![Detection settings and hardware test](assets/settings-detection.png)

## Model runtimes

The 3.3 models use ONNX Runtime. The previous models come in both formats.

| Runtime | What it is | Hardware path |
|---|---|---|
| [LiteRT](https://github.com/google-ai-edge/LiteRT) | Google's on-device runtime (formerly TensorFlow Lite) | Optimised CPU |
| [ONNX Runtime](https://onnxruntime.ai) | Cross-platform runtime with pluggable accelerators | Best available execution provider on the host |

Light, Standard and Heavy start on the CPU. The [benchmark](#benchmarking-your-hub) tries different numbers of CPU threads and simultaneous checks. It also tests supported accelerators it finds on your hub. Choose a result to use those settings. An accelerator runs the image encoders and their small classifiers stay on the CPU.

If the saved settings stop working, PrintGuard warns you and tries the CPU. Heavy keeps Fewer checks if you were using it. If Heavy itself won't load, PrintGuard uses Standard. Run the benchmark again to use a GPU you've reconnected.

For previous models, Automatic tests both runtimes when the model loads and keeps the faster one.

The scheduler divides the measured worker count by latency to estimate [capacity](architecture.md#scheduling-inference).

## Execution providers by platform

These are the options available to ONNX Runtime. To use an NPU, install the driver for your device.

| Platform | Provider | Notes |
|---|---|---|
| macOS (desktop app) | Core ML | Automatically splits work across CPU, GPU and Neural Engine |
| Windows 11 24H2+ (desktop app) | Windows ML | Downloads the certified Intel, NVIDIA, AMD or Qualcomm provider on first launch. Requires [Windows App Runtime](https://learn.microsoft.com/en-us/windows/apps/windows-app-sdk/downloads) 2.x; falls back to DirectML without it |
| Older Windows (desktop app) | DirectML | Uses DirectX 12 GPU drivers with no extra install (shows as `microsoft gpu`), falling back to CPU if no driver is available |
| Linux `amd64` (standard image) | OpenVINO | Uses the OpenVINO CPU path out of the box; GPU needs `latest-intel` plus `/dev/dri` |
| Linux `amd64` (`latest-nvidia`) | TensorRT RTX | Requires the NVIDIA Container Toolkit on the host |
| Linux `arm64` (standard image) | ONNX Runtime CPU | CPU only (Raspberry Pi 4/5 and similar ARM boards) |

Check Active compute in Detection to see which device is running the model. A GPU can be slower than the CPU, especially with small models.

For previous models, ONNX Runtime tries a GPU first, then an NPU and finally the CPU. On `amd64` Docker images it can use OpenVINO on the CPU, including on `latest-nvidia`. On Automatic you may see `litert cpu` if LiteRT was faster.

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
| `onnx cpu` | ONNX Runtime's CPU provider, the default for the new models |

Windows ML and TensorRT devices follow the same `<vendor> <device>` naming style.

For previous models you can choose a Runtime under Detection in Settings.

| Option | Behaviour |
|---|---|
| **Automatic** | Benchmark both runtimes on startup and stick with the faster one |
| **LiteRT** | Force LiteRT |
| **ONNX Runtime** | Force ONNX Runtime with its best available provider |

Pinning a runtime skips the head-to-head comparison, though PrintGuard still benchmarks your chosen runtime to pick the best worker count. Pin a runtime if the automatic benchmark gives a surprising result on your machine. If a GPU you expect isn't being picked up, check [Troubleshooting](troubleshooting.md).
