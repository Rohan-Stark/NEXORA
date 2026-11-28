from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from nexora_coordinator.main import SCHEMA_REVISION

pytestmark = pytest.mark.unit


def test_the_readiness_check_expects_the_alembic_head() -> None:
    root = Path(__file__).resolve().parents[2] / "coordinator"
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))

    assert ScriptDirectory.from_config(config).get_current_head() == SCHEMA_REVISION
