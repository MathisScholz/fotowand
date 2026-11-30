import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node ist nicht installiert")
def test_display_logic():
    files = sorted(str(path) for path in (ROOT / "tests/js").glob("*.test.mjs"))
    result = subprocess.run(["node", "--test", *files], capture_output=True, encoding="utf-8", cwd=ROOT)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
