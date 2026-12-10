"""Entry point for a Hugging Face Space that uses the Gradio SDK slot: it starts Headroom's demo
(made-up data, Flask) on port 7860. No Gradio code is used."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))
os.environ["HEADROOM_DEMO"] = "1"

from headroom.cli import main  # noqa: E402

raise SystemExit(
    main(["demo", "--host", "0.0.0.0", "--port", "7860", "--allow-host", "*.hf.space", "--behind-proxy", "--no-browser"])
)
