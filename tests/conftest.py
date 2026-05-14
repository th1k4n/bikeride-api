from pathlib import Path
import sys
import os
import re


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


# Load environment variables from .env (simple parser with ${VAR} expansion)
env_path = ROOT_DIR / ".env"
if env_path.exists():
    text = env_path.read_text(encoding="utf-8")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]

        def _expand(match: re.Match) -> str:
            var = match.group(1)
            return os.environ.get(var, "")

        val = re.sub(r"\$\{([^}]+)\}", _expand, val)

        if key not in os.environ:
            os.environ[key] = val
