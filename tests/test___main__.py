import subprocess
import sys


def test_module_entry_point_displays_help():
    result = subprocess.run(
        [sys.executable, "-m", "plankalkul", "--help"],
        capture_output=True,
        check=True,
    )
    assert b"plankalkul" in result.stdout
    assert b"--version" in result.stdout
