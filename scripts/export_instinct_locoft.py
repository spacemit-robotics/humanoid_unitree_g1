#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Export LoCoFT actor, encoder and normalization into the SDK's verified graph."""
import argparse
from pathlib import Path

import numpy as np
import onnx
from onnx import numpy_helper
import onnxruntime as ort
import torch
from torch.nn import functional as F


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("checkpoint", "template", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    state = ckpt["model_state_dict"]
    stats = ckpt["policy_normalizer_state_dict"]
    mean = stats["_mean"]
    divisor = stats["_std"] + 0.01  # Instinct release policy_normalizer.npz eps
    visual = "encoders._parallel_blocks.depth_image."
    params = {"mean": mean, "denominator": divisor}
    for key, value in state.items():
        if key.startswith(visual):
            params["enc/" + key[len(visual):]] = value
        elif key.startswith("actor."):
            params["actor/" + key[6:]] = value
    model = onnx.load(args.template)
    for init in model.graph.initializer:
        if init.name in ("sizes", "shape", "enc/val_3"):
            continue
        value = params.pop(init.name)
        if list(value.shape) != list(init.dims) or not value.isfinite().all():
            raise ValueError(init.name)
        init.CopyFrom(numpy_helper.from_array(value.numpy(), init.name))
    if params:
        raise ValueError(f"Unused policy parameters: {list(params)}")
    model.graph.name = f"InstinctMJ_G1_{ckpt['iter']}"
    onnx.checker.check_model(model)
    session = ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])
    torch.manual_seed(10750)
    worst = 0
    for _ in range(32):
        raw = mean + torch.randn_like(mean) * divisor
        obs = (raw - mean) / divisor
        z = obs[:, 670:1246].reshape(1, 1, 18, 32)
        for layer in ("conv.conv.0", "conv.conv.2"):
            z = F.conv2d(z, state[visual + layer + ".weight"], state[visual + layer + ".bias"], padding=1).relu()
        z = z.flatten(1)
        for layer in ("head.model.0", "head.model.2"):
            z = F.linear(z, state[visual + layer + ".weight"], state[visual + layer + ".bias"]).relu()
        action = torch.cat((obs[:, :670], obs[:, 1246:], z), dim=1)
        for layer in ("actor.0", "actor.2", "actor.4", "actor.6"):
            action = F.linear(action, state[layer + ".weight"], state[layer + ".bias"])
            if layer != "actor.6":
                action = F.elu(action)
        actual = session.run(None, {"input": raw.numpy()})[0]
        np.testing.assert_allclose(actual, action.numpy(), atol=2e-5, rtol=1e-5)
        worst = max(worst, np.abs(actual - action.numpy()).max())
    onnx.save(model, args.output)
    print(f"iteration {ckpt['iter']}, max absolute action difference {worst:.3g}")


if __name__ == "__main__":
    main()
