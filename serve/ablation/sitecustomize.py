"""Opt-in startup hook for the pinned TabbyAPI runner (python main.py)."""
import os
import sys

if sys.argv[0] == "main.py" and os.environ.get("EXL3_ABLATION") == "1":
    try:
        from glimmer import install

        install(os.environ["GLIMMER_EDIT"])
    except Exception as error:
        # Python normally ignores exceptions in sitecustomize. Never silently
        # serve stock when the requested projection could not be installed.
        raise SystemExit(f"Cannot enable Glimmer ablation: {error}") from error
