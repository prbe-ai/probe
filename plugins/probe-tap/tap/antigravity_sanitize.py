"""Lives in `tap.transcripts.sanitizers.antigravity`;
kept: `tap.sources` loads a sanitizer as `tap.<registry key>` (harnesses.json `sanitizer`)."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module(".transcripts.sanitizers.antigravity", __package__)
