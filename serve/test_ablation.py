"""Offline tests for Glimmer startup, downloads and the pre-normalization edit."""
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import socket
import time
import tempfile
import unittest

from ablation import glimmer, live, qwen4
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


class GlimmerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": f"{tmp.name}:/usr/bin:/bin",
                    "MODELS_DIR": tmp.name, "MODELS": tmp.name, "CT": "podman", "NO_TRIAGE": "1"}

    def command(self, *args, ok=True, **env):
        proc = subprocess.run(args, cwd=ROOT, env={**self.env, **env}, capture_output=True, text=True)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        return proc

    def test_wrong_quant_and_invalid_flags_fail_before_any_container(self):
        for model, flag in [("glimmer35", "2"), ("radiance-glimmer", "1"), ("inkling", "1")]:
            proc = self.command("container/run.sh", "download", MODEL=model, EXL3_ABLATION=flag, ok=False)
            self.assertIn("EXL3_ABLATION", proc.stderr)

    def test_idle_switch_and_cache_namespaces(self):
        class Writer:
            def forward(self):
                return "base"
        model = Writer()
        profile = live.Profile("test", "abc", False)
        queue = SimpleNamespace(num_remaining_jobs=lambda: 1)
        profile.register(model, lambda: "edit")
        first = profile.salt("client A")
        self.assertEqual(profile.command("on", queue), "busy")
        self.assertEqual(profile.command("bogus", queue), "invalid")
        self.assertEqual(model.forward(), "base")
        queue.num_remaining_jobs = lambda: 0
        self.assertEqual(profile.command("on", queue, time.monotonic_ns() - 4_000_000_000), "busy")
        profile.idle_since = time.monotonic_ns()
        self.assertEqual(profile.command("on", queue, profile.idle_since - 1), "busy")
        self.assertEqual(profile.command("on", queue), "on")
        self.assertEqual(model.forward(), "edit")
        self.assertNotEqual(profile.salt("client A"), first)
        self.assertNotEqual(profile.salt("client A"), profile.salt("client B"))
        self.assertEqual(profile.command("off", queue), "off")
        self.assertNotIn("forward", vars(model))
        self.assertEqual(profile.salt("client A"), first)
        self.assertEqual(model.forward(), "base")

    def test_missing_qwen_vectors_are_explicit(self):
        out = self.command("container/run.sh", "download", MODEL="qwen4", EXL3_ABLATION="1", ok=False)
        self.assertIn("Import a local Qwen4", out.stderr)

    def test_download_resume_and_shared_edit(self):
        # Substitute a tiny payload for the pinned safetensors file.
        prepare = (ROOT / "serve/ablation/prepare.sh").read_text()
        script = self.folder / "prepare.sh"
        script.write_text(prepare.replace(glimmer.DIGEST, hashlib.sha256(b"sample").hexdigest()))
        curl = self.folder / "curl"
        curl.write_text('#!/bin/bash\nwhile [[ $1 != -o ]]; do shift; done\nprintf sample > "$2"\n')
        curl.chmod(0o755)
        args = ["bash", "-c", 'source "$1"; prepare_glimmer_edit "$HOME"', "_", str(script)]
        stored = Path(self.command(*args).stdout.strip())
        self.assertEqual(stored.read_bytes(), b"sample")
        curl.write_text("#!/bin/bash\nexit 1\n")
        self.assertEqual(self.command(*args).stdout.strip(), str(stored))
        stored.write_bytes(b"corrupt")
        self.assertIn("Invalid Glimmer edit", self.command(*args, ok=False).stderr)
        stored.unlink()
        self.command(*args, ok=False)
        self.assertFalse(list(stored.parent.iterdir()))

    def test_stale_socket_and_active_listener(self):
        path = str(self.folder / "control")
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(path)
        with socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as other:
            live.bind_socket(server, path)
            server.listen()
            with self.assertRaises(OSError):
                live.bind_socket(other, path)
        os.unlink(path)
        Path(path).write_text("mine")
        with socket.socket(socket.AF_UNIX) as other, self.assertRaises(OSError):
            live.bind_socket(other, path)
        self.assertEqual(Path(path).read_text(), "mine")

    def test_wsl_glimmer_wrapper(self):
        serve = self.folder / "serve"
        serve.mkdir()
        (self.folder / "setup").mkdir()
        (self.folder / "setup/wsl.sh").write_text('win_commit() { echo "60 50"; }; can_cap() { return 1; }')
        (serve / "run.sh").write_text((ROOT / "serve/run_wsl2.sh").read_text().replace("/dev/dxg", "/dev/null"))
        (serve / "glimmer.sh").write_text('#!/bin/bash\necho "$CTX $CHUNK $EXL3_ABLATION"\n')
        (serve / "glimmer.sh").chmod(0o755)
        (self.folder / "curl").write_text("#!/bin/bash\nexit 1\n")
        (self.folder / "curl").chmod(0o755)
        for model in ("glimmer", "glimmer30"):
            r = self.command("bash", serve / "run.sh", MODEL=model, EXL3_ABLATION="1")
            self.assertEqual(r.stdout.strip(), "128k 1024 1")

    def test_quant_selection_and_draft_reuse(self):
        hf = self.folder / "hf"
        hf.write_text('''#!/bin/bash
echo "$*" >> "$HOME/calls"
[[ -z $FAIL ]] || exit 1
mkdir -p "$6"
echo '{}' > "$6/config.json"
''')
        hf.chmod(0o755)
        for q in ("3.0", "3.5"):
            args = ["serve/glimmer.sh", "download"]
            self.command(*args, QUANT=q, FAIL="1", ok=False)
            model = self.folder / f"Muse-Glimmer-1.5-30B-EXL3-{q}bpw"
            self.assertFalse((model / ".download-complete").exists())
            self.command(*args, QUANT=q)
            self.command(*args, QUANT=q, FAIL="1")
            self.assertIn(f"exl3-{q}bpw@", (model / ".download-complete").read_text())
            marker = model / ".download-complete"
            pin = marker.read_text()
            self.command("setup/download_models.sh", "glimmer-main" if q == "3.0" else "glimmer35-main")
            self.assertEqual(marker.read_text(), pin)
        self.assertEqual((self.folder / "calls").read_text().count("download aktor-lab/"), 1)

    @unittest.skipUnless(importlib.util.find_spec("torch"), "requires the inference venv")
    def test_qwen4_one_sided_projection(self):
        import torch
        x = torch.tensor([[[3., 4.], [-3., 4.], [.5, -2.]]])
        f = qwen4.projected(lambda: x, torch.tensor([1., 0.]), 1.)
        torch.testing.assert_close(f(), torch.tensor([[[1., 4.], [-3., 4.], [.5, -2.]]]))
        source = self.folder / "bad.pt"
        torch.save({"model": "Other"}, source)
        with self.assertRaises(ValueError):
            qwen4.convert(source, self.folder / "bad.safetensors")

    @unittest.skipUnless(importlib.util.find_spec("torch"), "requires the inference venv")
    def test_projection_against_edited_weight(self):
        import torch

        x = torch.tensor([[[1., 0.], [3., 4.]]])
        weight = torch.tensor([[1., 2.], [2., 4.], [-1., 3.]])
        v = torch.tensor([[.6], [.8], [0.]])
        edited = (torch.eye(3) - .75 * v @ v.T) @ weight
        project = glimmer.projected(lambda x: x @ weight.T, v, .75)
        torch.testing.assert_close(project(x), x @ edited.T)
        self.assertIsNone(glimmer.projected(lambda: None, v, .75)())


if __name__ == "__main__":
    unittest.main()
