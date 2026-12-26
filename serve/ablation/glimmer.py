"""Opt-in Glimmer 1.5 30B output projection edit for EXL3, independent of bit width."""
from functools import wraps
from hashlib import sha256
from pathlib import Path

DIGEST = "75909a1e314cd9b379fbf9a9a6973b78fcfb25455551cf2d1df31442dc670888"
LAYERS = 52
WIDTH = 6656


def read_edit(path):
    from safetensors.torch import load

    data = Path(path).read_bytes()
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("Glimmer edit failed SHA-256 verification")
    tensors = load(data)
    result = {}
    for i in range(LAYERS):
        for site in ("attn", "mlp"):
            key = f"V.layers.{i}.{site}"
            v, strength = tensors[key + ".V"], tensors[key + ".s"]
            if v.shape != (WIDTH, 1) or strength.shape != (1,):
                raise ValueError(f"Unexpected Glimmer projection shape for {key}")
            result[i, site] = (v, strength.item())
    return result


def projected(forward, vector, strength):
    """Apply (I - s V V^T) to the writer output before the fused sandwich norm."""
    v = vector

    @wraps(forward)
    def run(*args, **kwargs):
        nonlocal v
        y = forward(*args, **kwargs)
        if y is None:  # Final attention can have a KV-only prefill.
            return None
        if v.device != y.device:
            v = vector.to(y.device)
        x = y.float()
        return (x - ((x * v.T).sum(-1, keepdim=True) * strength) * v.T).to(y.dtype)

    return run


def attach(model, edit):
    from exllamav3.modules import TransformerBlock

    blocks = [m for m in model.modules if isinstance(m, TransformerBlock)]
    if (model.config.hidden_size != WIDTH or [b.layer_idx for b in blocks] != list(range(LAYERS))
            or any(b.attn_post_norm is None or b.mlp_post_norm is None for b in blocks)):
        raise ValueError("Ablation requires Muse-Glimmer 1.5 30B text blocks")
    for block in blocks:
        for site in ("attn", "mlp"):
            writer = getattr(block, site)
            writer.forward = projected(writer.forward, *edit[block.layer_idx, site])
    print(f"Glimmer ablation enabled on {len(blocks)} text layers (edit {DIGEST[:12]})", flush=True)


def install(path):
    # Only this text model class is changed. Both the vision encoder and DFlash2
    # have their own constructors, even when they share the target's hidden size.
    from exllamav3.architecture.muse_glimmer import MuseGlimmerTextModel

    edit = read_edit(path)
    init = MuseGlimmerTextModel.__init__

    @wraps(init)
    def initialize(self, *args, **kwargs):
        init(self, *args, **kwargs)
        attach(self, edit)

    MuseGlimmerTextModel.__init__ = initialize
