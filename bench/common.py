"""Paths and server settings shared by the bench scripts.

Environment overrides:
  TABBY_URL      the running server's OpenAI-compatible base URL (default http://127.0.0.1:8096/v1)
  TABBY_API_KEY  API key (default: the first api_key in $TABBY_DIR/api_tokens.yml)
  TABBY_TREE     TabbyAPI checkout (default: tabbyAPI/ in the repo root; TABBY_DIR works too)
  MODEL_DIR      main model directory (default models/Qwen3.8-27B-EXL3-SC3.0bpw-H4)
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_URL = os.environ.get("TABBY_URL", "http://127.0.0.1:8096/v1").rstrip("/")
TABBY_DIR = os.environ.get("TABBY_TREE") or os.environ.get("TABBY_DIR") or os.path.join(ROOT, "tabbyAPI")
MODEL_DIR = os.environ.get("MODEL_DIR", os.path.join(ROOT, "models", "Qwen3.8-27B-EXL3-SC3.0bpw-H4"))
TOKENIZER = os.path.join(MODEL_DIR, "tokenizer.json")
LOGS = os.path.join(ROOT, "logs")
GPQA_DIR = os.path.join(ROOT, "gpqa")

def path(*parts):
    return os.path.join(ROOT, *parts)

def log_path(name):
    os.makedirs(LOGS, exist_ok = True)
    return os.path.join(LOGS, name)

def api_key():
    key = os.environ.get("TABBY_API_KEY")
    if key:
        return key
    tokens = os.path.join(TABBY_DIR, "api_tokens.yml")
    if not os.path.exists(tokens):
        return None
    import yaml
    with open(tokens) as f:
        data = yaml.safe_load(f) or {}
    value = data.get("api_key")
    # api_key is a single key or a list of keys; use the first
    if isinstance(value, list):
        value = value[0] if value else None
    return str(value) if value else None

def auth_headers(key = None):
    key = key if key is not None else api_key()
    return {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}

def append_jsonl(path_, record):
    import json
    with open(path_, "a") as f:
        f.write(json.dumps(record) + "\n")

def walk_modules(m):
    yield m
    for c in getattr(m, "modules", []) or []:
        yield from walk_modules(c)

GPQA_TEMPLATE = (
    "Answer the following multiple choice question. The last line of your response should be of the following "
    "format: 'Answer: $LETTER' (without quotes) where LETTER is one of ABCD. Think step by step before answering.\n\n"
    "{q}\n\nA) {A}\nB) {B}\nC) {C}\nD) {D}"
)
GPQA_ANTI_SPIRAL = (
    "Think efficiently. Work through the problem once, carefully. If you notice yourself re-deriving the "
    "same result, second-guessing a conclusion you already checked, or cycling between options, stop and "
    "commit to the best-supported answer. A confident best answer beats an unfinished analysis."
)

FILLER_WORDS = "the river city market old north stone bridge winter garden light road quiet harbor field tower".split()

def filler_sections(n_sections, seed):
    import random
    rnd = random.Random(seed)
    return [f"Section {i}: " + " ".join(rnd.choice(FILLER_WORDS) for _ in range(20)) + "." for i in range(n_sections)]

def cuda_time_us(fn, iters = 50, warmup = 5):
    import torch
    for _ in range(warmup):
        fn()
    torch.cuda.synchronize()
    a, b = torch.cuda.Event(enable_timing = True), torch.cuda.Event(enable_timing = True)
    a.record()
    for _ in range(iters):
        fn()
    b.record()
    torch.cuda.synchronize()
    return a.elapsed_time(b) * 1000 / iters

def make_q4_attn_inputs(depth, q_len, scramble = False):
    import torch
    qh, kvh, hd, bits, page = 24, 4, 256, 4, 256
    pages = (depth + q_len + page - 1) // page + 1
    dev = "cuda"
    torch.manual_seed(0)
    kc = torch.randint(-2**31, 2**31 - 1, (pages, page, kvh * hd // 32 * bits), dtype = torch.int32, device = dev)
    vc = torch.randint(-2**31, 2**31 - 1, (pages, page, kvh * hd // 32 * bits), dtype = torch.int32, device = dev)
    ks = (torch.rand(pages, page, kvh * hd // 32, device = dev) * 0.5 + 0.1).half()
    vs = (torch.rand(pages, page, kvh * hd // 32, device = dev) * 0.5 + 0.1).half()
    bt = (torch.randperm(pages, dtype = torch.int32, device = dev) if scramble else torch.arange(pages, dtype = torch.int32, device = dev)).view(1, pages)
    seqlens = torch.tensor([depth], dtype = torch.int32, device = dev)
    q = torch.randn(1, q_len, qh, hd, dtype = torch.half, device = dev)
    kv_bytes = depth * (2 * kvh * hd * bits // 8 + 2 * kvh * hd // 32 * 2)
    return q, kc, vc, ks, vs, bt, seqlens, pages, kv_bytes
