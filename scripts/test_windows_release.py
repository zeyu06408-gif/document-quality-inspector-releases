"""Exercise the real Windows manifest step with only local fixture files."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import unittest

WORKFLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/publish.yml").read_text(encoding="utf-8")


class WindowsReleaseTests(unittest.TestCase):
    def test_windows_only_with_shanghai_gate(self):
        self.assertNotRegex(WORKFLOW, r"(?i)macos|darwin|\.app\.tar\.gz|release-mac")
        mirror, publish = WORKFLOW.split("\n  mirror:\n")[1].split("\n  publish:\n")
        self.assertRegex(mirror, r"(?m)^    needs: (?:build|\[build\])$")
        self.assertIn("scripts/sync_windows_oss.py", mirror)
        self.assertRegex(publish, r"(?m)^    needs: .*\bmirror\b")

    def test_manifest_from_windows_artifact(self):
        step = re.search(
            r"(?m)^      - name: 生成更新清单\n        shell: bash\n        run: \|\n((?:          .*\n)+)",
            WORKFLOW,
        )
        self.assertIsNotNone(step)
        version, repo = "1.23.45", "example/windows-releases"
        notes = '中文更新 "多行"\n保留 $ 符号'
        name = f"document-quality-inspector_{version}_x64-setup.exe"
        with tempfile.TemporaryDirectory() as root:
            assets = Path(root) / "release-assets"
            assets.mkdir()
            (assets / name).write_bytes(b"MZ-fixture")
            (assets / (name + ".sig")).write_bytes(b"ab+c/d==\r\n")
            subprocess.run(
                ["bash", "-e", "-c", textwrap.dedent(step[1])], cwd=root, check=True,
                env={"PATH": os.environ["PATH"], "GITHUB_REPOSITORY": repo,
                     "RELEASE_VERSION": version, "RELEASE_NOTES": notes},
            )
            data = json.loads((assets / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual((data["version"], data["notes"]), (version, notes))
        self.assertEqual(data["platforms"], {"windows-x86_64": {
            "signature": "ab+c/d==",
            "url": f"https://raw.githubusercontent.com/{repo}/main/updates/v{version}/{name}.bin",
        }})


if __name__ == "__main__":
    unittest.main()
