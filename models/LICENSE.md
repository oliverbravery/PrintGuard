# PrintGuard Detection Model Weights Licence

Copyright (C) 2026 Oliver Bravery

## Scope

This file says which terms each PrintGuard detection model file is under.

| Files | What they are | Terms |
|---|---|---|
| `legacy/` | The Legacy model | The repository's root `GPL-2.0-only` licence ([../LICENSE.md](../LICENSE.md)) |
| `standard/` and `light/` | The earlier Standard and Light weights, including their `.onnx` and `.tflite` exports and `metadata.json` files | The [dual licence](#dual-licence) below, with its attribution requirement and its permission for self-hosted PrintGuard |
| `light-3.3/mini-standalone.onnx`, `standard-3.3/first-middle-standalone.onnx` and `standard-3.3/check-standalone.onnx` | PrintGuard's classifiers for the 3.3 models | The dual licence below with the same requirement and permission, within [the limits for 3.3](#the-33-models) |
| `light-3.3/mini-features.onnx`, `standard-3.3/first-middle-features.onnx` and `standard-3.3/check-features.onnx` | DINOv3 image encoders | Meta's DINOv3 License only ([DINOv3-LICENSE.md](DINOv3-LICENSE.md)) |
| `light-3.3/fast-deep.onnx` | FasterNet-T0 with PrintGuard's changes | `Apache-2.0` ([Apache-2.0.txt](Apache-2.0.txt)) for the upstream weights. The dual licence for PrintGuard's changes, within the limits for 3.3 |
| `heavy-3.3/d2dense8.onnx`, which PrintGuard downloads for Heavy | DINOv2 ViT-L/14 with PrintGuard's changes | The same as `light-3.3/fast-deep.onnx` |

The files under the dual licence are **not** licensed under the repository's root `GPL-2.0-only` licence.

Until 3.3 this file said the dual licence would also govern any future PrintGuard v3+ weights published in this directory. The table replaces that sentence for 3.3, because the dual licence can't cover Meta's encoders. Weights already published under the dual licence stay under it, with the same permissions.

## Dual licence

The covered model weights are dual-licensed. You may use them under **either**:

1. **Open-source licence: `AGPL-3.0-only`** (GNU Affero General Public License, version 3 only), whose verbatim text is in [AGPL-3.0.txt](AGPL-3.0.txt), together with the attribution requirement and PrintGuard exception below; **or**
2. **Commercial licence**, granted separately in writing by Oliver Bravery.

## Attribution requirement (`AGPL-3.0-only`, Section 7(b))

Pursuant to Section 7(b) of the GNU Affero General Public License version 3, any redistribution, derivative model or network service using these weights under `AGPL-3.0-only` must preserve reasonable legal notices and author attributions crediting **PrintGuard** and **Oliver Bravery**. That includes keeping this licence notice and copyright line in source repositories, `NOTICE` or component-licence files, distributed packages or container images, and any legal notices or credits screen displayed by the software.

## Additional permission for self-hosted PrintGuard (`AGPL-3.0-only`, Section 7)

As an additional permission under Section 7 of the GNU Affero General Public License version 3, Oliver Bravery grants permission to combine, bundle, distribute and run unmodified copies of these model weights with PrintGuard (licensed under `GPL-2.0-only`) solely for local or self-hosted operation by an end user on their own hardware or private network (including internal use by businesses and print farms on their own printers).

This additional permission:

- Does **not** grant `GPL-2.0-only` rights to these weights outside PrintGuard.
- Does **not** apply to operating PrintGuard or these weights as a hosted, managed or remote network service made available to third parties. Any hosted or remote network service offered to third parties, whether built on PrintGuard or on other software, falls outside this permission and must either comply in full with `AGPL-3.0-only` (including Section 13) or obtain a commercial licence.
- Does **not** apply if you modify or fine-tune these weights, or extract them for use in software other than PrintGuard; those uses require full compliance with `AGPL-3.0-only` or a commercial licence.

## Commercial licensing

A separate commercial licence is available if you want to:

- Embed or distribute these weights inside closed-source applications, proprietary hardware or printer firmware.
- Run these weights as part of a closed-source hosted service, SaaS platform or remote API for third parties.
- Use these weights in software whose licence is incompatible with `AGPL-3.0-only` without releasing the combined work under `AGPL-3.0-only`.

Commercial licences can be tailored to your deployment, including custom attribution terms and optional opt-in training-frame sharing terms.

To request a commercial licence, contact Oliver Bravery at `dev@oliverbravery.uk` (or via [oliverbravery.uk](https://oliverbravery.uk)).

## The 3.3 models

Light, Standard and Heavy 3.3 are **built with DINOv3**. Each stage that uses DINOv3 is two files. A `-features.onnx` file is Meta's encoder, which turns a picture into feature maps. The `-standalone.onnx` file beside it is PrintGuard's classifier, which scores those maps and holds none of the encoder's weights.

### What the dual licence covers

For 3.3 the dual licence covers PrintGuard's own contributions, and only as far as Oliver Bravery can license them independently:

- The three `-standalone.onnx` classifiers.
- PrintGuard's changes to `light-3.3/fast-deep.onnx` and `heavy-3.3/d2dense8.onnx`. Section 4 of [Apache-2.0](Apache-2.0.txt) allows separate terms for them while its conditions are met.

It covers no DINOv3 encoder, including the encoder blocks I trained further for Light. A commercial licence from Oliver Bravery covers the same contributions and no more. It can't grant rights in Meta's encoders or in the upstream FasterNet and DINOv2 weights.

`AGPL-3.0-only` allows commercial use by anyone who meets its conditions, so the commercial licence is an alternative I offer, not something every business needs.

### DINOv3 encoders

The three `-features.onnx` files are DINO Materials, or derivative works of them, under Meta's DINOv3 License. They're distributed only under that agreement, which is copied in full in [DINOv3-LICENSE.md](DINOv3-LICENSE.md), and I add no terms of my own to them. Meta's agreement says that using or distributing them binds you to its terms, including the limits on use in its section 1(b).

All three come from Meta's DINOv3 ViT-S/16 weights as [published in timm](https://huggingface.co/timm/vit_small_patch16_dinov3.lvd1689m). I changed them as follows.

| File | Changes |
|---|---|
| `standard-3.3/check-features.onnx` | All twelve blocks with Meta's weights as trained. Converted to ONNX with PrintGuard's input scaling, with the weights of its linear layers stored as 8-bit integers and three feature maps as its output |
| `standard-3.3/first-middle-features.onnx` | The first nine blocks with Meta's weights as trained. Converted the same way, with one feature map as its output |
| `light-3.3/mini-features.onnx` | The first ten blocks, the last four of which I trained further on pictures of prints. Converted the same way, with three feature maps as its output |

### FasterNet and DINOv2

These two files hold upstream weights under `Apache-2.0`, whose text is in [Apache-2.0.txt](Apache-2.0.txt), together with PrintGuard's changes.

| File | Upstream weights | Changes |
|---|---|---|
| `light-3.3/fast-deep.onnx` | [FasterNet-T0](https://huggingface.co/timm/fasternet_t0.in1k), trained by [the paper's authors](https://github.com/JierunChen/FasterNet) and marked `Apache-2.0` on its timm model card | I trained the whole network further on pictures of prints with PrintGuard's classifier on top, converted it to ONNX and stored its weights as 8-bit integers |
| `heavy-3.3/d2dense8.onnx` | [DINOv2 ViT-L/14 with registers](https://huggingface.co/timm/vit_large_patch14_reg4_dinov2.lvd142m), Copyright (c) Meta Platforms, Inc. and affiliates, [`Apache-2.0`](https://github.com/facebookresearch/dinov2/blob/main/LICENSE) | Meta's weights as trained, joined to PrintGuard's classifier. Converted to ONNX with PrintGuard's input scaling, with the weights of its linear layers stored as 8-bit integers |

Both came through [timm](https://github.com/huggingface/pytorch-image-models), Copyright 2019 Ross Wightman, `Apache-2.0`.

### What isn't settled

I haven't had legal advice on the 3.3 models, and nothing in this file says any of the following is resolved. The 3.3 files aren't in this repository or in any release.

- **Classifiers trained on DINOv3 features.** I trained Standard's two classifiers, one of which Heavy also uses, on features from encoders I left as Meta trained them. I trained Light's together with the last four blocks of its encoder. I found no statement from Meta on whether its licence reaches a classifier trained that way. If it does, Meta's terms apply to that classifier whatever this file says.
- **Training on DINOv3 predictions.** The compact models, including Light's FasterNet stage, learnt partly from DINOv3 predictions. A [question to Meta](https://github.com/facebookresearch/dinov3/issues/388) on whether its licence covers a model trained that way had no answer on 31 December 2026.
- **FasterNet's licence.** The timm model card says `Apache-2.0`. The authors' own repository had no licence file when I checked on the same day.
- **Which DINOv3 text applies.** Meta's website asks for a prominent "Built with DINOv3" and the copy in its repository doesn't. I follow the website.
- **Packaging with PrintGuard.** PrintGuard is `GPL-2.0-only`. Whether these files stay separate works when they're in the same image or installer hasn't been reviewed.
- **People who sent pictures.** From 3.1.0 to 3.2.0 the review screen said PrintGuard's detection models are open source under AGPL-3.0. Pictures sent from those versions were used to train the 3.3 models, whose encoders are under Meta's licence. [What I've told contributors](../docs/feedback.md#where-your-pictures-go) is written down, and whether it allows this split hasn't been reviewed.
- **Source under AGPL.** What `AGPL-3.0-only` asks someone to publish for a classifier file hasn't been reviewed.

## Upstream notices for the earlier Standard and Light

The weights in `standard/` and `light/` are fine-tuned from Apache-2.0 weights published in `timm` (`tiny_vit_5m_224.dist_in22k_ft_in1k` and `mobilenetv4_conv_small.e3600_r256_in1k`). See [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md#detection-model-weights) for full third-party notices. The Apache-2.0 licence text is in [Apache-2.0.txt](Apache-2.0.txt).
