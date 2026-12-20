<div align="center">

# Hardware and model runtimes

[Docs](README.md) · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · **Hardware** · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

What hardware you actually need, which Docker image to pull, how the three detection models compare, and how PrintGuard picks a runtime or uses a GPU.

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

PrintGuard doesn't require a fixed frame rate. The scheduler measures how fast your machine can actually run inference and splits that budget fairly across active cameras, so adding another camera just lowers each camera's detection rate smoothly instead of letting a queue pile up. See [scheduling inference](architecture.md#scheduling-inference) for how that works.

> [!TIP]
> Keep an eye on the **Capacity** and **Latency** readouts in the top bar (or **Settings** -> **Detection**). If capacity is well above the combined frame rate of your cameras, you've got plenty of headroom to add more.

## Image variants

Every release builds three Docker image variants. They all run the exact same PrintGuard engine and dashboard; the only difference is the GPU runtime bundled inside.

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

If you're using the macOS or Windows desktop app, you don't need to pick a variant: the app already ships with the right runtimes for your OS.

## Detection models

I recommend Standard. New installs start on it. An upgrade keeps your model selection and monitor settings. If you're already using Standard, 3.2.0 loads the new weights. To use the settings I tested, choose Standard in **Settings** → **Detection**, leave the 10 second window off, then choose **Use 0.85 and two out of three** in each monitor's **Tune** tab if those settings differ.

I replayed 4,691 saved frames from 268 prints on 52 test hubs. A catch needs an alert on a frame showing a verified failure. A good print counts once if it triggered any alert. In **Progress**, both lines start on Legacy. Light changed in 3.1 and Standard in 3.2. I drew Obico 2023 and 2025 as horizontal lines so you can see where Light and Standard overtook each one. **Bars** shows each model separately. **Latency** uses a logarithmic scale to fit them all.

| Model | ONNX size | Mean per frame | Caught out of 47 failures | Flagged out of 221 good prints |
|---|---:|---:|---:|---:|
| Legacy | 4.8 MiB | 8.4 ms | 0 | 4 |
| Light 3.0 | 9.5 MiB | 14.4 ms | 13 | 17 |
| Light 3.1 and 3.2 | 9.5 MiB | 13.7 ms | 17 | 13 |
| Standard 3.0 and 3.1 | 12.9 MiB | 30.3 ms | 18 | 25 |
| Standard 3.2 | 49.1 MiB | 26.1 ms | 26 | 7 |
| Obico 2023 | 193 MiB | 375.9 ms | 13 | 2 |
| Obico 2025 | 193 MiB | 377.4 ms | 7 | 0 |

I timed each model on one M1 Max CPU thread with ONNX Runtime. I included preprocessing after decoding and, for Obico, box filtering. I timed all 4,691 frames for PrintGuard and the middle frame of each of the 268 prints for Obico. The accuracy figures use all the frames for both. Standard 3.2 skips work on quiet frames and does more when it suspects a failure. Its 95th percentile was 61.4 ms and its slowest frame took 95.5 ms. The other PrintGuard models need three consecutive scores of at least 0.75. I used separate validation thresholds for Obico. Saved frames can be far apart, so these figures don't measure live alert times or the [10 second window](monitoring.md#the-10-second-alert-window-beta).

| Model | Spaghetti frames flagged (287) | First-layer frames flagged (68) | Detachment frames flagged (21) |
|---|---:|---:|---:|
| Standard 3.2 | 68% | 19% | 57% |
| Standard 3.1 | 62% | 31% | 29% |
| Light 3.2 | 49% | 10% | 38% |
| Legacy | 4% | 0% | 0% |

These percentages count frames over the threshold before confirmation. A skipped frame scores zero. For example, the new Standard flagged fewer first-layer frames but caught 3 of 12 first-layer prints, up from 2. It caught 4 of 8 detachments, up from 0. The samples are small. The labels tell me which faults were visible. The detector itself returns a risk score.

![Model progression and benchmarks in Detection settings](assets/settings-detection.png)

Standard uses MobileNetV4 to decide when to run a TinyViT detector. A second TinyViT checks the whole view before an alert. Light uses MobileNetV4 alone. Legacy uses ShuffleNetV2. Switching models finishes frames in flight, loads the new weights and benchmarks the main detector again. Check **Latency** while printing to see the cost of all the stages your cameras actually use.

The **Standard** and **Light** weights are dual-licensed under `AGPL-3.0-only` and a commercial licence (see [models/LICENSE.md](../models/LICENSE.md)), with an exception allowing self-hosted PrintGuard to bundle and run them under `GPL-2.0-only`. **Legacy** remains under PrintGuard's root `GPL-2.0-only` licence ([LICENSE.md](../LICENSE.md)).

## Model runtimes

PrintGuard bundles every model in two formats, one for each inference engine, and lets your hardware decide which is quicker:

| Runtime | What it is | Hardware path |
|---|---|---|
| [LiteRT](https://github.com/google-ai-edge/LiteRT) | Google's on-device runtime (formerly TensorFlow Lite) | Optimised CPU |
| [ONNX Runtime](https://onnxruntime.ai) | Cross-platform runtime with pluggable accelerators | Best available execution provider on the host |

**Automatic** is the default. On startup (and whenever you change models or runtime settings), PrintGuard benchmarks both runtimes on your actual machine for concurrent throughput and sticks with the winner. You can see the benchmark result in the logs, for example on an M1 Max:

```
inference benchmark of the Standard model: Apple Core ML 173.2 fps across 1 workers, LiteRT CPU 195.4 fps across 8 workers
inference ready: the Standard model on LiteRT CPU via litert (8 workers, 195 fps)
```

That same benchmark also works out how many inference workers to run in parallel. It doubles the worker count as long as each step adds at least 10% more throughput, stopping at your machine's real ceiling (which is often lower than the raw core count because GPUs serialise work, Python bindings can contend on the GIL, or Docker CPU quotas cap you). That measured worker count is what the scheduler divides by latency to compute [capacity](architecture.md#scheduling-inference).

## Execution providers by platform

ONNX Runtime picks the first device offered by its providers that can actually run the model, preferring GPU -> NPU -> CPU. PrintGuard doesn't install NPU drivers for you, so NPUs are used only where the OS provider exposes them.

| Platform | Provider | Notes |
|---|---|---|
| macOS (desktop app) | Core ML | Automatically splits work across CPU, GPU and Neural Engine |
| Windows 11 24H2+ (desktop app) | Windows ML | Downloads the certified Intel, NVIDIA, AMD or Qualcomm provider on first launch. Requires [Windows App Runtime](https://learn.microsoft.com/en-us/windows/apps/windows-app-sdk/downloads) 2.x; falls back to DirectML without it |
| Older Windows (desktop app) | DirectML | Uses DirectX 12 GPU drivers with no extra install (shows as `microsoft gpu`), falling back to CPU if no driver is available |
| Linux `amd64` (standard image) | OpenVINO | Uses the OpenVINO CPU path out of the box; GPU needs `latest-intel` plus `/dev/dri` |
| Linux `amd64` (`latest-nvidia`) | TensorRT RTX | Requires the NVIDIA Container Toolkit on the host |
| Linux `arm64` (standard image) | ONNX Runtime CPU | CPU only (Raspberry Pi 4/5 and similar ARM boards) |

If no accelerator works, PrintGuard keeps running on CPU without crashing. On `amd64` images that means OpenVINO's CPU path (even on `latest-nvidia`); elsewhere it's ONNX Runtime's built-in CPU provider. That also covers accelerators that show up but fail to compile or run the model (for example a GPU out of memory or an incompatible driver). When that happens, PrintGuard logs `<device> cannot run the model, so detection is not using it` with the reason, displays a startup warning on the dashboard until restart, and reports the fallback device under **Compute**. Even when ONNX Runtime is pinned, that fallback applies; on **Automatic**, the CPU path still has to beat LiteRT, so **Compute** may show `litert cpu` instead.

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

The **Compute** readout tells you what hardware is actually running inference (shown in the top bar on wide screens 1600px and up, and always under **Settings** -> **Detection** as **Active compute**):

| Readout | Meaning |
|---|---|
| `intel gpu`, `intel npu` | OpenVINO running on an Intel GPU or NPU |
| `intel cpu` | OpenVINO running on the CPU (even on AMD chips) |
| `litert cpu` | LiteRT running on the CPU |
| `apple core ml` | Core ML on macOS (manages CPU, GPU and Neural Engine automatically) |
| `onnx cpu` | ONNX Runtime's generic CPU provider, when no other provider was available or able to run the model |

Windows ML and TensorRT devices follow the same `<vendor> <device>` naming style.

Under **Settings** -> **Detection**, **Runtime** lets you choose:

| Option | Behaviour |
|---|---|
| **Automatic** | Benchmark both runtimes on startup and stick with the faster one |
| **LiteRT** | Force LiteRT |
| **ONNX Runtime** | Force ONNX Runtime with its best available provider |

Pinning a runtime skips the head-to-head comparison, though PrintGuard still benchmarks your chosen runtime to pick the best worker count. Pin a runtime if the automatic benchmark gives a surprising result on your machine. If a GPU you expect isn't being picked up, check [Troubleshooting](troubleshooting.md).
