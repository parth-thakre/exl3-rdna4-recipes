"""Run the real launcher offline against tiny .rad fixtures, a fake Podman and a fake curl."""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROFILES = json.loads((REPO / "serve/companion/profiles.json").read_text())["profiles"]
WAVE3 = dict(line.split("=", 1) for line in (REPO / "container/wave3/version.sh").read_text().splitlines()
             if line.startswith("WAVE3_"))

PODMAN = r"""
case "$1" in
    info) echo crun ;;
    image) echo "$IMAGE_TREE" ;;
    inspect) printf '%064d %s ["radiance"]\n' 1 "${OWNER:-1}" ;;
    run) if [[ " $* " == *" --check "* ]]; then exit "${CHECK_RC:-0}"; fi
         printf '%064d\n' 2 ;;
esac
"""

CURL = r"""
case "$*" in
    */metrics*) printf 'radiance:kv_cache_max_tokens{model_name="%s",engine="0"} %s\n' "$EXPECTED" "${CACHE:-524288}" ;;
    */health*) printf '{"status":"ok","models":{"%s":"resident"}}' "${RESIDENT:-$EXPECTED}" ;;
    */v1/models*) printf '{"data":[{"id":"%s"},{"id":"exl3-local"},{"id":"%s:edited"}]}' "${SERVED:-$EXPECTED}" "${VARIANT:-$EXPECTED}" ;;
    *huggingface.co/*)
        while [[ $# -gt 0 && $1 != -o && $1 != --output ]]; do shift; done
        printf %s "${PAYLOAD:-$MODEL}" > "$2" ;;
    *) exit 1 ;;
esac
"""


class RadianceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, body in (("podman", PODMAN), ("curl", CURL)):
            exe = self.root / name
            exe.write_text(f'#!/bin/bash\necho "{name} $*" >> "$HOME/calls"\n' + body)
            exe.chmod(0o755)

        # Substitute ordinary files for the render nodes, and tiny known payloads for the downloads.
        container = shutil.copytree(REPO / "container", self.root / "container")
        (self.root / "setup").mkdir()
        shutil.copy(REPO / "setup/gpu_check.sh", self.root / "setup")
        (self.root / "serve/templates").mkdir(parents=True)
        shutil.copy(REPO / "serve/templates/LICENSE.nemochonk-mistral5", self.root / "serve/templates")
        (self.root / "dri").mkdir()
        (self.root / "dri/renderD128").touch()
        (self.root / "kfd").touch()
        run = container / "run.sh"
        run.write_text(run.read_text().replace("/dev/kfd", "./kfd").replace("/dev/dri", "./dri"))
        script = container / "radiance.sh"
        source = script.read_text()
        self.files = {}
        self.expected = {}
        for profile in PROFILES:
            if profile.get("backend") != "radiance":
                continue
            name = profile["env"]["MODEL"]
            self.expected[name] = profile["served_model"]
            artifact, = profile["files"]
            pin, sha = artifact["marker"].split()
            weights = name.removesuffix("-wave3")
            digest = hashlib.sha256(weights.encode()).hexdigest()
            source = source.replace(str(artifact["bytes"]), str(len(weights))).replace(sha, digest)
            self.files[name] = (self.root / "models" / artifact["dir"] / artifact["needs"][0], pin, digest)
        script.write_text(source)

    def launch(self, action="serve", model="radiance-iq4r", *, ok=True, **env):
        calls = self.root / "calls"
        calls.write_text("")
        result = subprocess.run(
            ["bash", "container/run.sh", action], cwd=self.root, text=True, capture_output=True, timeout=10,
            env={"PATH": f"{self.root}:/usr/bin:/bin", "HOME": str(self.root), "CT": "podman", "MODEL": model,
                 "MODELS": str(self.root / "models"), "PORT": "18296", "EXPECTED": self.expected[model],
                 "PAYLOAD": model.removesuffix("-wave3"), "IMAGE_TREE": WAVE3["WAVE3_TREE"], **env},
        )
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr + calls.read_text())
        return calls.read_text()

    def test_control_vector_is_explicit_and_qwen_only(self):
        self.assertNotIn("podman rm", self.launch(RADIANCE_CONTROL_VECTOR="1", ok=False))
        base = self.root / "models/ablation"
        base.mkdir(parents=True, exist_ok=True)
        (base / "qwen4-35b-a3b.gguf").write_bytes(b"fixture")
        (base / "qwen4-35b-a3b.json").write_text("{}")
        for model in ("radiance-iq4r", "radiance-iq3r"):
            self.assertNotIn("/models/profile.", self.launch(model=model))
            calls = self.launch(model=model, RADIANCE_CONTROL_VECTOR="1")
            self.assertIn("/models/profile.gguf:ro", calls)
            self.assertIn("/models/profile.json:ro", calls)
        self.assertNotIn("podman rm", self.launch(model="radiance-glimmer", RADIANCE_CONTROL_VECTOR="1", ok=False))
        self.assertIn(f"podman rm -f {2:064d}", self.launch(RADIANCE_CONTROL_VECTOR="1", VARIANT="other", ok=False))

    def test_download_and_cached_launch(self):
        for model in self.files:
            with self.subTest(model=model):
                file, pin, digest = self.files[model]
                wave3 = model.endswith("-wave3")
                if wave3:
                    self.launch("download", model.removesuffix("-wave3"))
                calls = self.launch("download", model)
                if wave3:
                    self.assertNotIn("huggingface.co", calls)
                else:
                    self.assertIn(pin.replace("@", "/resolve/") + "/" + file.name, calls)
                self.assertEqual((file.parent / ".download-complete").read_text().strip(), f"{pin} {digest}")
                self.assertNotIn("podman rm", calls)
                self.assertNotIn("podman run -d", calls)
                calls = self.launch(model=model)
                self.assertNotIn("huggingface.co", calls)
                self.assertIn(f"podman rm -f {1:064d}", calls)
                if wave3:
                    self.assertIn("podman image inspect", calls)
                    self.assertNotIn("podman pull", calls)
                    self.assertRegex(calls, r"podman run -d .*--pull=never .*" + re.escape(WAVE3["WAVE3_IMAGE"]))
                    if "glimmer" in model:
                        self.assertIn("RADIANCE_GLIMMER_SELECTOR_GTT=1", calls)
                    else:
                        self.assertIn("RADIANCE_TOWER_DISK_HOLD_MS=0", calls)
                else:
                    self.assertRegex(calls, r"podman run -d .*docker\.io/stilldeadcode/radiance@sha256:[0-9a-f]{64}")
                path = Path(re.search(r"-v (\S+):/radiance.yaml:ro", calls)[1])
                self.assertFalse(path.is_relative_to(self.root / "container"))
                config = path.read_text()
                self.assertIn(f"  {self.expected[model]}:\n", config)
                mount = re.search(r"^    model: (\S+)$", config, re.M)[1]
                self.assertIn(f"{file}:{mount}:ro", calls)
                self.assertIn("    aliases: [exl3-local, x]", config)
                self.assertIn("  no-cors: true", config)
                if model.startswith("radiance-breadchonk"):
                    self.assertIn("-e RADIANCE_CPU_TAIL=0", calls)
                    self.assertEqual((file.parent / "LICENSE.nemochonk-mistral5").read_bytes(),
                                     (REPO / "serve/templates/LICENSE.nemochonk-mistral5").read_bytes())
                self.assertIn("MODEL=" + model, calls)
                self.assertIn("127.0.0.1:18296:8096", calls)
                self.assertIn("127.0.0.1:18296/v1/models", calls)

    def test_wave3_requires_matching_image_before_replacing_server(self):
        for tree in ("", "other"):
            calls = self.launch(model="radiance-breadchonk-wave3", IMAGE_TREE=tree, ok=False)
            self.assertIn("podman image inspect", calls)
            for op in ("podman pull", "podman run", "podman rm", "huggingface.co"):
                self.assertNotIn(op, calls)

    def test_wave3_rejects_short_cache(self):
        calls = self.launch(model="radiance-glimmer-wave3", CACHE="516752", ok=False)
        self.assertIn("127.0.0.1:18296/metrics", calls)
        self.assertIn(f"podman rm -f {2:064d}", calls)

    def test_bad_download_cannot_replace_server(self):
        file, _, _ = self.files["radiance-iq4r"]
        for data in ("short", "radiance-iq3r"):  # truncated, then correct length but wrong SHA
            calls = self.launch(PAYLOAD=data, ok=False)
            self.assertIn("huggingface.co", calls)
            self.assertFalse((file.parent / ".download-complete").exists())
            self.assertNotIn("podman rm", calls)

    def test_preflight_and_readiness(self):
        self.assertEqual(self.launch(SPLIT="160", ok=False), "")
        calls = self.launch(CHECK_RC="1", ok=False)
        self.assertIn("--check", calls)
        self.assertNotIn("podman rm", calls)
        self.assertNotIn("podman rm", self.launch(OWNER="0", ok=False))
        self.assertIn("/v1/models", self.launch(SERVED="other", ok=False))
        self.assertNotIn("/v1/models", self.launch(model="radiance-glimmer", RESIDENT="qwen4-35b-a3b", ok=False))


if __name__ == "__main__":
    unittest.main()
