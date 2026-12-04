"""Root pytest setup: tests never read the developer's real `.env` (keys, models, agent name).

Settings fall back to their defaults and test fixtures pass explicit overrides; the voice worker
skips `load_dotenv` when SOLESUPPORT_SKIP_DOTENV is set. This runs before any test module import.
"""

import os

os.environ["SOLESUPPORT_SKIP_DOTENV"] = "1"

from app.config import Settings  # noqa: E402

Settings.model_config["env_file"] = None
