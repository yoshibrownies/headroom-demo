"""Entry point for a Hugging Face Space that uses the Gradio SDK slot: it starts Headroom's demo
(made-up data, Flask) on port 7860. No Gradio code is used.

That slot builds on Python 3.10 whatever the README asks for, and Headroom is written for 3.12 and
3.13, where `datetime.UTC` exists. The one thing 3.10 lacks that Headroom uses is that name, so it is
added here before Headroom is imported. Nothing else in the code needs a newer Python."""
import datetime
import os
import sys

if not hasattr(datetime, "UTC"):
    datetime.UTC = datetime.timezone.utc

# This account's Gradio Spaces run on ZeroGPU hardware, which refuses to start an app with no `@spaces.GPU`
# function ("No @spaces.GPU function detected during startup"). The demo needs no GPU: this does nothing
# and is never called. Without the `spaces` package (anywhere but a Space) it is simply not defined.
try:
    import spaces

    @spaces.GPU
    def _gpu_placeholder() -> None:
        return None

except ImportError:
    pass

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))
os.environ["HEADROOM_DEMO"] = "1"

from headroom.cli import main  # noqa: E402

raise SystemExit(
    main(["demo", "--host", "0.0.0.0", "--port", "7860", "--allow-host", "*.hf.space", "--behind-proxy", "--no-browser"])
)
