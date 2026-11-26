"""reply-guard: are my automated replies being hidden as spam? Measure it, and stop it before it happens."""
__version__ = "0.1.0"

from .config import DEFAULTS, load  # noqa: E402
from .guard import PASS, REFUSE, WAIT, Decision, Guard  # noqa: E402

__all__ = ["DEFAULTS", "load", "Guard", "Decision", "PASS", "REFUSE", "WAIT", "__version__"]
