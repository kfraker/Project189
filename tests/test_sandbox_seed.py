"""tools/sandbox/seed_mock_data.py refuses to run outside the sandbox. The data it writes
is the demo history, tested in test_demo_data.py."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "sandbox" / "seed_mock_data.py"
spec = importlib.util.spec_from_file_location("seed_mock_data", SCRIPT)
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


@pytest.mark.parametrize("env", [{}, {"APP_ENV": "production"}, {"APP_ENV": "sandbox", "VERCEL": "1"}])
def test_refuses_unless_this_is_the_local_sandbox(env):
    with pytest.raises(SystemExit, match="Refusing"):
        seed.refuse_unless_sandbox(env)


def test_allows_the_local_sandbox():
    seed.refuse_unless_sandbox({"APP_ENV": "sandbox"})


@pytest.mark.parametrize("env", [{"APP_ENV": "production"}, {"APP_ENV": "sandbox", "VERCEL": "1"}])
def test_the_command_stops_before_touching_a_database(env):
    """A dead database address proves it refuses before trying to connect."""
    run_env = {**os.environ, "VERCEL": "", "DATABASE_URL": "postgresql://nobody@invalid.invalid/none", **env}
    done = subprocess.run([sys.executable, str(SCRIPT)], env=run_env, capture_output=True, text=True, timeout=60)
    assert done.returncode != 0
    assert "Refusing to run" in done.stderr
