"""Connect never flashes a console window (0.4.8): every process it starts asks Windows for no window."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTERS = {"run", "Popen", "call", "check_call", "check_output"}


class HiddenProcesses(unittest.TestCase):
    def test_every_subprocess_call_has_no_window_flags(self):
        missing = []
        for package in ("sharever_connect", "sharever_network"):
            for path in (ROOT / package).rglob("*.py"):
                if "tests" in path.parts:
                    continue
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    owner = node.func.value
                    if node.func.attr in STARTERS and isinstance(owner, ast.Name) and owner.id == "subprocess":
                        if not any(keyword.arg == "creationflags" for keyword in node.keywords):
                            missing.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(missing, [], "these start a process that may flash a console window")

    def test_no_shell_helpers_that_open_windows(self):
        for path in (ROOT / "sharever_connect").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("os.system(", text, path.name)
            self.assertNotIn("os.popen(", text, path.name)


if __name__ == "__main__":
    unittest.main()
