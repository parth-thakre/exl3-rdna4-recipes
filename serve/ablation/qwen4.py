"""Import a local Qwen4-35B-A3B one-sided residual profile, without shipping user vectors."""
from functools import wraps
from hashlib import sha256
from pathlib import Path

MODEL = "Qwen4-35B-A3B-EXL3-3.65bpw"
WIDTH = 2048


def convert(source, destination):
    import torch
    from safetensors.torch import save

    data = torch.load(source, weights_only=True, map_location="cpu")
    if data.get("model") != MODEL or data.get("mode") != "residual" or data.get("clamp_onesided") is not True:
        raise ValueError(f"Expected one-sided residual vectors for {MODEL}")
    layers = data["active_layers"]
    if not layers or len(set(layers)) != len(layers) or not set(layers) <= set(range(40)):
        raise ValueError("Invalid active layers")
    tensors = {}
    for i in layers:
        v = data["vectors"][i].float()
        tau = torch.tensor([float(data["thresholds"][i])])
        if v.shape != (1, WIDTH) or not torch.isfinite(v).all() or v.norm() < 1e-6 or not torch.isfinite(tau).all():
            raise ValueError(f"Invalid layer {i}")
        tensors[f"residual.{i}"] = torch.cat((v.flatten() / v.norm(), tau))
    payload = save(tensors, metadata={"model": MODEL, "method": "one-sided-residual-v1"})
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        output.write(payload)
    print(f"Saved {len(layers)} layers to {path} (sha256 {sha256(payload).hexdigest()})")


def load_profile(path):
    import torch
    from safetensors import safe_open
    from exllamav3.architecture.qwen4_exp import Qwen4ExpModel

    edit = {}
    with safe_open(path, framework="pt", device="cpu") as f:
        if f.metadata() != {"model": MODEL, "method": "one-sided-residual-v1"}:
            raise ValueError("Invalid Qwen4 profile metadata")
        for name in f.keys():
            idx = int(name.removeprefix("residual."))
            t = f.get_tensor(name)
            if (name != f"residual.{idx}" or not 0 <= idx < 40 or t.shape != (WIDTH + 1,)
                    or t.dtype != torch.float32 or not torch.isfinite(t).all() or abs(t[:-1].norm() - 1) > 1e-4):
                raise ValueError(f"Invalid Qwen4 vector {name}")
            edit[idx] = t[:-1], t[-1].item()
    if not edit:
        raise ValueError("Empty Qwen4 profile")
    return Qwen4ExpModel, edit, sha256(Path(path).read_bytes()).hexdigest()


def projected(forward, vector, threshold):
    v = vector

    @wraps(forward)
    def run(*args, **kwargs):
        nonlocal v
        # EXL3 flushes pending gated residual updates on instance forward overrides.
        y = forward(*args, **kwargs)
        if v.device != y.device:
            v = vector.to(y.device)
        x = y.float()
        excess = ((x * v).sum(-1, keepdim=True) - threshold).clamp_min_(0)
        return (x - excess * v).to(y.dtype)

    return run


def attach(model, edit, profile):
    from exllamav3.modules import TransformerBlock

    cfg = model.config
    blocks = {m.layer_idx: m for m in model.modules if isinstance(m, TransformerBlock)}
    if (cfg.hidden_size, cfg.num_hidden_layers, cfg.num_experts, cfg.hc_mult) != (WIDTH, 40, 256, 4):
        raise ValueError("Qwen4 profile requires 35B-A3B")
    for i, (v, threshold) in edit.items():
        block = blocks[i]
        profile.register(block, projected(block.forward, v, threshold))
    print(f"Qwen4 ablation prepared on {len(edit)} residual layers", flush=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("models", type=Path)
    args = parser.parse_args()
    convert(args.source, args.models / "ablation/qwen4-35b-a3b.safetensors")
