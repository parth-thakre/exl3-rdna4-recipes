"""Offline tests for Glimmer startup, downloads and the pre-normalization edit."""
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ablation import glimmer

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
        for model, flag in [("glimmer35", "2"), ("radiance-glimmer", "1"), ("qwen4", "1")]:
            proc = self.command("container/run.sh", "download", MODEL=model, EXL3_ABLATION=flag, ok=False)
            self.assertIn("EXL3_ABLATION", proc.stderr)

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
        self.assertEqual((self.folder / "calls").read_text().count("download aktor-lab/"), 1)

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
