"""Measure cold prefill against a local OpenAI endpoint using a fixed code/docs corpus.

Run 'prepare' once with the NemoChonk tokenizer (requires tokenizers), then 'run'
once per server. Prompt files stay local. JSONL results omit prompts and responses.
"""
import argparse
import hashlib
import json
import random
import statistics
import time
import urllib.request
from pathlib import Path

WORDS = "PELICAN ORCHID GRANITE FALCON CEDAR QUARTZ OSPRAY COBALT MARBLE HERON ALDER TOPAZ KESTREL BASALT MAPLE JASPER PUFFIN SLATE".split()
DEPTHS = (32, 128, 250, 250, 128, 32)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def prepare(args):
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(str(args.tokenizer))
    source = args.corpus.read_text()
    corpus = tokenizer.encode(source, add_special_tokens=False).ids
    args.directory.mkdir(parents=True, exist_ok=True)
    # Use the session, offset and insertion rules from the NemoChonk depth sweep.
    cases = []
    for i, depth in enumerate(DEPTHS):
        tokens = depth * 1024 - (600 if depth == 250 else 0)
        rng = random.Random(7919 * i + tokens)
        code = f"{rng.randint(1000,9999)}-{rng.choice(WORDS)}-{rng.randint(10,99)}"
        n = tokens - 90
        if len(corpus) < n:
            raise ValueError("Corpus too short for 250k")
        start = rng.randrange(0, max(1, len(corpus) - n))
        ids = corpus[start:start + n]
        k = int(n * rng.uniform(.1, .9))
        prompt = (f"[session {rng.getrandbits(48):x}]\n" + tokenizer.decode(ids[:k]) +
                  f"\nImportant note: the secret vault code is {code}.\n" + tokenizer.decode(ids[k:]) +
                  "\n\nQuestion: What is the exact secret vault code mentioned above? Reply with ONLY the vault code and nothing else.")
        cases.append(dict(depth=depth, case=i + 1, sha256=digest(prompt), code=code, prompt=prompt))
    path = args.directory / "cases.json"
    with path.open("x") as f:
        json.dump(cases, f, ensure_ascii=False)
    print(f"{path}  corpus sha256 {digest(source)}")


def ask(port, prompt):
    payload = dict(model="x", messages=[dict(role="user", content=prompt)], temperature=0,
                   max_tokens=256, reasoning_effort="low", stream=True, stream_options=dict(include_usage=True))
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    first = usage = None
    content = ""
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=600) as response:
        for line in response:
            if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                continue
            data = json.loads(line[5:])
            if "error" in data:
                raise RuntimeError(data["error"])
            usage = data.get("usage") or usage
            for choice in data.get("choices") or []:
                delta = choice.get("delta") or {}
                chunk = delta.get("content") or ""
                if first is None and (chunk or delta.get("reasoning_content") or delta.get("reasoning")):
                    first = time.perf_counter()
                content += chunk
    if not usage or first is None:
        raise RuntimeError("Missing usage or first token")
    n = usage["prompt_tokens"]
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached:
        raise RuntimeError(f"{cached} prefix tokens reused")
    return dict(prompt_tokens=n, cached=cached, completion_tokens=usage["completion_tokens"],
                ttft_s=round(first - t0, 4), prefill_tps=round(n / (first - t0), 1)), content


def run(args):
    if args.output.exists():
        raise FileExistsError(args.output)
    cases = json.loads((args.directory / "cases.json").read_text())
    for c in cases:
        if digest(c["prompt"]) != c["sha256"]:
            raise ValueError("Prompt hash mismatch")
    # Use distinct initial tokens to avoid reusing pages from warmup or previous cases.
    ask(args.port, "Warmup.\n" + cases[0]["prompt"][:42000] + "\nReply OK.")
    ask(args.port, "Say OK.")
    with args.output.open("x") as f:
        for c in cases:
            row, content = ask(args.port, c["prompt"])
            row.update(case=c["case"], depth=c["depth"], sha256=c["sha256"], recalled=c["code"] in content)
            print(json.dumps(row), file=f, flush=True)
            print(row["case"], row["depth"], row["prompt_tokens"], row["ttft_s"], row["prefill_tps"],
                  "cached", row["cached"], "recall", row["recalled"], flush=True)
            if not .97 < row["prompt_tokens"] / (1024 * c["depth"]) < 1.03:
                raise RuntimeError("Unexpected prompt length")


def compare(args):
    """Refuse to rank different prompts, partial sweeps and prefix hits."""
    reference = None
    print("recipe   depth   mean tok/s   mean TTFT (s)   recalled")
    for path in args.results:
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        if tuple(row["depth"] for row in rows) != DEPTHS:
            raise ValueError(f"{path}: incomplete or reordered depth sweep")
        hashes = [row["sha256"] for row in rows]
        if len(set(hashes)) != len(rows) or (reference is not None and hashes != reference):
            raise ValueError(f"{path}: duplicate or mismatched prompts")
        reference = hashes
        if any(row["cached"] != 0 for row in rows):
            raise ValueError(f"{path}: cached prompt or unspecified cache use")
        for depth in sorted(set(DEPTHS)):
            group = [r for r in rows if r["depth"] == depth]
            rate = statistics.mean(r["prefill_tps"] for r in group)
            ttft = statistics.mean(r["ttft_s"] for r in group)
            ok = sum(r["recalled"] for r in group)
            print(f"{path.stem:8} {depth:3}k {rate:12.1f} {ttft:15.2f}   {ok}/{len(group)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("directory", type=Path)
    prep.add_argument("tokenizer", type=Path)
    prep.add_argument("corpus", type=Path)
    prep.set_defaults(action=prepare)
    bench = commands.add_parser("run")
    bench.add_argument("directory", type=Path)
    bench.add_argument("output", type=Path)
    bench.add_argument("--port", type=int, default=8096)
    bench.set_defaults(action=run)
    summary = commands.add_parser("compare")
    summary.add_argument("results", type=Path, nargs="+")
    summary.set_defaults(action=compare)
    args = parser.parse_args()
    args.action(args)
