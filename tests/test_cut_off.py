"""#197: what stops or keeps the spare voice away, and a generation cut off. Stubs on loopback only."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.system import gpu


class Launchers(unittest.TestCase):
    def playing(self, program: str, comm: str) -> bool:
        with tempfile.TemporaryDirectory() as proc:
            folder = Path(proc, "7")
            folder.mkdir()
            (folder / "cmdline").write_bytes(program.encode() + b"\0")
            (folder / "comm").write_text(comm[:15] + "\n", encoding="utf-8")
            (folder / "cwd").symlink_to("/")
            with patch.object(gpu, "PROC", proc):
                return gpu.game_running()

    def test_a_launcher_left_open_is_no_game(self):
        image = "/home/k/Apps/GodotHub-1.6.5-linux-amd64_0a1b2c3d.AppImage"
        self.assertFalse(self.playing(image, "GodotHub-1.6.5-linux-amd64"))
        self.assertFalse(self.playing("/tmp/mounted/usr/bin/godot-hub", "godot-hub"))
        self.assertFalse(self.playing("/home/k/.local/share/Steam/ubuntu12_32/steam", "steam"))


if __name__ == "__main__":
    unittest.main()
