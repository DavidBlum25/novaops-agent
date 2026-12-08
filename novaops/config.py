"""Central configuration. Everything overridable by environment variables."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (KEY=value lines). Variables already exported in the shell win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


_load_dotenv(ROOT / ".env")

# The dataset is NOT committed (restricted documents). Put it next to the repo or set the env var.
DATA_DIR = Path(os.getenv("NOVAOPS_DATA_DIR", ROOT / "novaops-enterprise-agent-dataset"))
STATE_DIR = Path(os.getenv("NOVAOPS_STATE_DIR", ROOT / ".state"))
DB_PATH = Path(os.getenv("NOVAOPS_DB_PATH", STATE_DIR / "novaops.sqlite"))
CHECKPOINT_PATH = Path(os.getenv("NOVAOPS_CHECKPOINT_PATH", STATE_DIR / "checkpoints.sqlite"))
RUNS_DIR = Path(os.getenv("NOVAOPS_RUNS_DIR", ROOT / "runs"))

# Pinned clock: the evaluation set requires 2026-07-01 for every case.
AS_OF = os.getenv("NOVAOPS_AS_OF", "2026-07-01")

# Bedrock: Nova 2 Lite by default. Verify the exact id in your account with
#   aws bedrock list-inference-profiles --region <region> --query "inferenceProfileSummaries[].inferenceProfileId"
MODEL_ID = os.getenv("NOVAOPS_MODEL_ID", "us.amazon.nova-2-lite-v1:0")
AWS_REGION = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))

# Bounded retrieval refinement: at most this many tool rounds per turn (1 + one refinement).
MAX_TOOL_ROUNDS = int(os.getenv("NOVAOPS_MAX_TOOL_ROUNDS", "3"))

STATE_DIR.mkdir(parents=True, exist_ok=True)
RUNS_DIR.mkdir(parents=True, exist_ok=True)
