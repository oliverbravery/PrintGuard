<div align="center">

# Hardware and model runtimes

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · **Hardware** · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

Start with the desktop app or the default Docker image. Try a different model or enable GPU acceleration if your cameras are too slow.

- [How much hardware you need](#how-much-hardware-you-need)
- [Benchmarking your hub](#benchmarking-your-hub)
- [Live speed](#live-speed)
- [Image variants](#image-variants)
- [Choosing a variant](#choosing-a-variant)
- [Detection models](#detection-models)
- [Model runtimes](#model-runtimes)
- [Execution providers by platform](#execution-providers-by-platform)
- [Intel GPU](#intel-gpu)
- [NVIDIA GPU](#nvidia-gpu)
- [Reading and pinning the runtime](#reading-and-pinning-the-runtime)

## How much hardware you need

I'd start with Standard. If you're watching several printers on a Raspberry Pi, try Light. On my Pi 5 it checked 36.6 frames a second against Standard's 14.4.

PrintGuard [shares processing time](architecture.md#scheduling-inference) across active cameras, so adding a camera can slow down checks on the others. The live feed can run faster than detection.

### Benchmarking your hub

Open Detection in Settings and choose Benchmark. You can also run it during setup or from What's new.

Wait for any prints to finish and stop detection first. If you only use a camera and haven't loaded a model yet, you can leave the monitor on.

1. Pick a priority. You can change it afterwards without running the test again.
2. Tick any models you want to download. PrintGuard tests the 3.3 models you've already installed. Include Standard to test Heavy.
3. Click Run benchmark, then Use recommendation if you want to switch.

The figure on each model estimates how many checks a second the whole hub can run. You can test it before adding a camera. I use the same 848×480 test images for every model and include the time to rotate, crop and adjust them. I weight the time for a second check by how often the model needed one on my [saved prints](#how-i-tested-them).

Under Compare results you can see how the hub did with different settings. Running several checks at once can give you more checks a second but take longer on a single frame. The recommended setup can be slower overall for that reason.

| Priority | What PrintGuard looks for |
|---|---|
| Faster checks | The most checks a second. If the speeds tie, the model that caught more failures wins |
| Balanced | At least five checks a second, with frames checked twice taking under half a second on average |
| Catch more failures | At least one check a second, with frames checked twice taking under 2.5 seconds on average |

Balanced and Catch more failures leave 20% spare and pick the model that caught the most failures within those limits. I use each model's default sensitivity and leave out any that flagged 5% or more of good prints.

### Live speed

Under Detection in Settings, Live shows how many frames a second your hub checked over the last three seconds. Last minute averages the last 60 seconds, including time spent idle. If the hub just started, both use the time it's been running.

A frame counts once, even if two monitors share the camera or the model checks it twice. You'll see Live drop when more frames need that second check, even on a good print.

While the dashboard reconnects, the speeds disappear from the header. A dash in Settings means there's no reading.

The benchmark measures how much work the hub can handle. Live speed also depends on each camera's frame rate and [detection limit](monitoring.md#tuning-the-camera).

If only one frame needs checking, PrintGuard can use spare CPU cores to finish it sooner. This takes extra memory. The hub checks that both setups give the same results on test images first.

If you cancel or the test fails, you keep your last completed results. Look under Not tested to see why the hub skipped a model or device.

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

On a new hub, downloading or testing a model leaves detection off. To start with Standard, open Detection in Settings, download it and click Use Standard. The hub saves it in [your data folder](deployment.md#your-data-and-backups) so you can run it offline.

If you're [updating from 3.2](monitoring.md#after-an-upgrade), you'll find Light and Standard 3.2 under Previous models.

| Model | Download on an empty hub |
|---|---:|
| Light | 40 MB |
| Standard | 71 MB |
| Heavy | 354 MB |
| Light 3.2 | 20 MB |
| Standard 3.2 | 112 MB |

Heavy starts with Standard's second check. If you already have Standard, Heavy only needs another 310 MB. Downloading both takes 381 MB. You can use Heavy on its own, but the benchmark uses Standard's timings to decide which accelerators to try.

Heavy's Fewer checks setting sends fewer frames to the second model. A frame that needs both checks takes just as long.

Built with DINOv3. See [the licence for each file](../models/LICENSE.md#the-33-models).

On the same saved prints, Standard 3.3 caught 39.6% more failures than Standard 3.2 and flagged 42.1% fewer good prints. I measured speed separately on my Raspberry Pi 5.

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
| Legacy (removed) | 2.2% | 1.6% | 68.2 | 14.7 ms | 18.5 ms |
| Obico 2023 | 23.7% | 0.5% | 2.86 | 350.1 ms | 419.6 ms |
| Obico 2025 | 12.9% | 0.0% | 2.74 | 364.6 ms | 384.6 ms |

### How I tested them

I replayed the same saved prints on my Mac for each model. I also used these prints during development. I counted a failure if the model raised an alert while the fault was visible. I counted a good print once if it got any alerts.

The gaps between saved frames vary. This test can't tell you how soon a live camera would spot a failure or how often PrintGuard would pause a good print.

- I used Balanced for Light and Standard 3.3 and More sensitive for Heavy.
- I used [Two out of three](monitoring.md#previous-models) at 0.85 for Standard 3.2 and three consecutive detections at 0.75 for the other earlier models.
- I ran Obico's 2023 ONNX and 2025 Darknet detectors locally. I replayed their scores with a three-frame rule and chose separate cut-offs on validation prints. I didn't test the hosted service.

I timed each detector on its own on an 8 GB Raspberry Pi 5 with four CPU threads and ONNX Runtime 1.32.0. I used the same synthetic 848 × 480 images, varied the order and let the Pi cool between checks.

Timing starts with a decoded image and includes preparing it for the model. I timed each path separately and weighted the average by how often it ran on the saved frames. The [hub benchmark](#benchmarking-your-hub) includes image adjustments and tests several frames at once.

![Detection settings and hardware test](assets/settings-detection.png)

## Model runtimes

The 3.3 models use ONNX Runtime. Light and Standard 3.2 also support LiteRT.

| Runtime | What it is | Hardware path |
|---|---|---|
| [LiteRT](https://github.com/google-ai-edge/LiteRT) | Google's on-device runtime (formerly TensorFlow Lite) | Optimised CPU |
| [ONNX Runtime](https://onnxruntime.ai) | Cross-platform runtime with pluggable accelerators | Best available execution provider on the host |

The 3.3 models start on the CPU. The [benchmark](#benchmarking-your-hub) tries different thread counts, simultaneous checks and any supported accelerators. Select a result to use those settings. With an accelerator, the DINOv3 encoders run on it and their classifiers stay on the CPU.

If your saved settings fail at startup, PrintGuard tries the CPU. If that works, it warns you and saves the CPU settings. Heavy keeps Fewer checks if selected. Run the benchmark again after reconnecting a GPU.

If your model won't load at startup, detection stays off until you [fix it or choose another model](troubleshooting.md#detection-and-alerts).

On the 3.2 models, Automatic tests both runtimes when the model loads and keeps the faster one.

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

On the 3.2 models, ONNX Runtime tries the GPU, then the NPU and finally the CPU. Every `amd64` Docker image has OpenVINO for the CPU, even `latest-nvidia`. On Automatic you'll see `litert cpu` if LiteRT was faster.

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
| `onnx cpu` | ONNX Runtime's CPU provider, the default for the 3.3 models |

Windows ML and TensorRT devices follow the same `<vendor> <device>` naming style.

For Light and Standard 3.2, choose a Runtime under Detection in Settings.

| Option | Behaviour |
|---|---|
| **Automatic** | Benchmark both runtimes on startup and stick with the faster one |
| **LiteRT** | Force LiteRT |
| **ONNX Runtime** | Force ONNX Runtime with its best available provider |

Pinning a runtime skips the head-to-head comparison, though PrintGuard still benchmarks your chosen runtime to pick the best worker count. Pin a runtime if the automatic benchmark gives a surprising result on your machine. If a GPU you expect isn't being picked up, check [Troubleshooting](troubleshooting.md).
