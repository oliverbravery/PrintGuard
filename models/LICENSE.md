# PrintGuard Detection Model Weights Licence

Copyright (C) 2026 Oliver Bravery

## Scope

This licence governs the **Standard** (`models/standard/`) and **Light** (`models/light/`) PrintGuard detection model weights, including their `.onnx` and `.tflite` exports and accompanying `metadata.json` files, together with any future PrintGuard v3+ detection model weights published in this directory.

These files are **not** licensed under the repository's root `GPL-2.0-only` licence ([../LICENSE.md](../LICENSE.md)). The **Legacy** model (`models/legacy/`) remains under the repository's root `GPL-2.0-only` licence.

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

## Upstream notices

The `Standard` and `Light` weights are fine-tuned from Apache-2.0 ImageNet-1k pretrained weights published in `timm` (`convnext_atto.d2_in1k` and `mobilenetv4_conv_small.e3600_r256_in1k`). See [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md#detection-model-weights) for full third-party notices and the Apache-2.0 licence text.
