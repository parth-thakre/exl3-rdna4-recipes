"""Run one PR #17 arm on a fresh server. Long prompts are reconstructions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import re
import threading
import time

from ablation_eval import completion

CODE = ("Write a complete Python module implementing an LRU cache with TTL expiry, thread safety, "
        "and hit/miss statistics, followed by pytest unit tests. Code only.")
SECOND = ("Write a complete Python module implementing a token bucket rate limiter with thread safety, "
          "monotonic timing, configurable burst and refill rate, followed by pytest unit tests. Code only.")
PROSE = "Explain to a new homeowner how a heat pump works and how to choose the right size. About 400 words."
CITIES = "Lisbon Oslo Quito Nairobi Perth Kyoto Austin Tallinn".split()
COUNTS = [65594, 80520, 63663, 20650, 26594, 21680, 34658, 23940]


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def corpus(root, tokenizer):
    paths = [root / "README.md", *sorted(root.glob("docs/**/*.md")), *sorted(root.glob("src/**/*.rs"))]
    text = ""
    for path in paths:
        text += f"\nFile {path.relative_to(root)}\n" + path.read_text(encoding="utf-8")
        if len(text) >= 850_000:
            break
    return tokenizer.encode(text, add_special_tokens=False).ids


def archive(size, run, overhead, tokenizer, tokens):
    # Distinct first pages prevent cross-run prefix hits, including concurrent runs.
    rng = random.Random(run)
    counts = COUNTS if run == 1462 else rng.sample(range(10000, 100000), 8)
    text = f"Run {run}. Read the following project files and look for eight depot notes.\n"
    tail = ("\nList the shelf counts in this order: " + ", ".join(CITIES)
            + ". Then summarize the project in about 300 words.")
    width = (size - overhead - 600) // 8
    if len(tokens) < width * 8:
        raise ValueError("The source corpus is too short")
    for i, (city, count) in enumerate(zip(CITIES, counts)):
        start = width * i
        cut = start + rng.randrange(width // 8, width * 7 // 8)
        text += tokenizer.decode(tokens[start:cut], skip_special_tokens=False)
        text += f"\nDepot note: the {city} depot has shelf count {count}.\n"
        text += tokenizer.decode(tokens[cut:start + width], skip_special_tokens=False)
    text += "\nEnd of project. dock dock"
    padding = size - overhead - len(tokenizer.encode(text + tail, add_special_tokens=False).ids)
    if not 0 <= padding < 2048:
        raise ValueError("Unexpected tokenizer round-trip length")
    prompt = text + " dock" * padding + tail
    if len(tokenizer.encode(prompt, add_special_tokens=False).ids) + overhead != size:
        raise ValueError("Tokenizer could not align the prompt to the requested size")
    return prompt, [str(n) for n in counts]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8096/v1")
    parser.add_argument("--model", required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(args.tokenizer))
    tokens = corpus(args.corpus, tok)

    def ask(prompt, counts=None, *, sampled=False, gate=None, limit=600):
        if gate:
            gate.wait(timeout=15)
        settings = dict(temperature=1., top_k=64, top_p=.95) if sampled else dict(temperature=0, top_k=1)
        start = time.monotonic()
        answer, finish, usage = completion(args.url, args.model, prompt, limit=limit, timeout=600, **settings)
        result = dict(usage=usage, finish=finish, seconds=round(time.monotonic() - start, 4),
                      prompt_sha=digest(prompt), answer_sha=digest(answer), chars=len(answer), **settings)
        if counts:
            numbers = re.findall(r"(?<![0-9])[0-9]{5}(?![0-9])", re.sub(r"(?<=\d),(?=\d{3}\b)", "", answer))
            result.update(recall=sum(c in numbers for c in counts), ordered=numbers[:8] == counts)
        return result

    with args.out.open("x") as out, ThreadPoolExecutor(2) as pool:
        def save(case, repeat, **values):
            print(json.dumps(dict(case=case, repeat=repeat, model=args.model, **values)), file=out, flush=True)
            print(case, repeat, values.get("aggregate_tps", values.get("finish")), values.get("recall"), flush=True)

        def check(row, size, cold):
            usage = row["usage"]
            cached = usage["prompt_tokens_details"]["cached_tokens"]
            if usage["prompt_tokens"] != size or (cached == 0) != cold:
                raise ValueError(f"Unexpected prompt depth or cache state: {usage}")

        def pair(case, repeat, prompts, limit):
            gate = threading.Barrier(3)
            jobs = [pool.submit(ask, *p, gate=gate, limit=limit) for p in prompts]
            start = time.monotonic()
            gate.wait(timeout=15)
            streams = [job.result() for job in jobs]
            elapsed = time.monotonic() - start
            count = sum(j["usage"]["completion_tokens"] for j in streams)
            save(case, repeat, seconds=elapsed, streams=streams, aggregate_tps=round(count / elapsed, 2))
            return streams

        ask("Reply with just the word Ready.")
        for case, prompt in [("code1", CODE), ("prose", PROSE), ("sampled", PROSE)]:
            for repeat in range(2):
                result = ask(prompt, sampled=case == "sampled")
                save(case, repeat, **result)
                if case == "prose":
                    overhead = result["usage"]["prompt_tokens"] - len(tok.encode(prompt, add_special_tokens=False).ids)
        for repeat in range(3):
            pair("parallel", repeat, [(CODE,), (SECOND,)], 600)
        prompts = [archive(67797, run, overhead, tok, tokens) for run in (9001, 9002)]
        for row in pair("parallel-67797", 0, prompts, 128):
            check(row, 67797, True)
        for size, run in [(67797, 9003), (154207, 1462)]:
            prompt, counts = archive(size, run, overhead, tok, tokens)
            for repeat in range(2):
                result = ask(prompt, counts)
                save(f"recall-{size}", repeat, **result)
                check(result, size, repeat == 0)


if __name__ == "__main__":
    main()
