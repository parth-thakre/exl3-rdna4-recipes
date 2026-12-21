"""Checks relative Markdown links and anchors, and that host and container configs differ only where they should."""
import re
import subprocess
import sys
from pathlib import Path

import yaml

errors = []


def prose(path):
    return re.sub(r"^```.*?^```", "", path.read_text(), flags=re.M | re.S)


def anchors(path):
    return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in re.findall(r"^#+ (.*)$", prose(path), re.M)}


for name in subprocess.check_output(["git", "ls-files", "*.md"], text=True).splitlines():
    md = Path(name)
    for link in re.findall(r"\]\(([^)\s]+)\)", prose(md)):
        if re.match(r"[a-z]+:", link):
            continue
        target, _, anchor = link.partition("#")
        path = md.parent / target if target else md
        if not path.exists():
            errors.append(f"{md}: {link} doesn't exist")
        elif anchor and path.suffix == ".md" and anchor not in anchors(path):
            errors.append(f"{md}: {link} has no such heading")

# Settings the container changes on purpose: paths, and a server without a key that is only published on 127.0.0.1
EXPECTED = {"network.host", "network.disable_auth", "network.allowed_origins", "network.disable_fetch_requests",
            "logging.log_auth_keys", "model.model_dir", "draft_model.draft_model_dir"}


def settings(path):
    return {f"{section}.{key}": value for section, keys in yaml.safe_load(Path(path).read_text()).items()
            for key, value in (keys or {}).items()}


for container in sorted(Path("container").glob("config*.yml")):
    host = Path("serve") / ("config.example.yml" if container.name == "config.yml" else container.name)
    a, b = settings(host), settings(container)
    for key in sorted((a.keys() | b.keys()) - EXPECTED):
        if a.get(key) != b.get(key):
            errors.append(f"{key}: {a.get(key)!r} in {host}, {b.get(key)!r} in {container}")

print("\n".join(errors) or "links and configs are consistent")
sys.exit(bool(errors))
