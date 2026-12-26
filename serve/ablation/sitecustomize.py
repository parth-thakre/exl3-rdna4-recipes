"""Startup hook scoped to the recipe's opt-in TabbyAPI process."""
import os
import sys
from functools import wraps


def install():
    from live import Profile, install_control

    if os.environ.get("EXL3_GRAPHS", "0") != "0":
        raise ValueError("Live ablation requires EXL3_GRAPHS=0")
    name = os.environ["RDNA4_PROFILE"]
    if name == "glimmer":
        import glimmer as adapter
    elif name == "qwen4":
        import qwen4 as adapter
    else:
        raise ValueError(f"Unknown profile {name}")
    target, edit, digest = adapter.load_profile(os.environ["RDNA4_EDIT"])
    init = target.__init__

    @wraps(init)
    def initialize(self, *args, **kwargs):
        init(self, *args, **kwargs)
        profile = Profile(name, digest, os.environ.get("EXL3_ABLATION") == "1")
        adapter.attach(self, edit, profile)
        profile.apply(profile.enabled)
        self._rdna4_profile = profile

    target.__init__ = initialize
    install_control(os.environ["RDNA4_CONTROL"])


if sys.argv[0] == "main.py" and os.environ.get("RDNA4_PROFILE"):
    try:
        install()
    except Exception as error:
        # Python normally ignores errors in sitecustomize. Do not serve the
        # wrong model when a requested profile could not be installed.
        raise SystemExit(f"Cannot enable live ablation: {error}") from error
