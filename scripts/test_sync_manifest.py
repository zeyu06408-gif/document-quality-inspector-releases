import json
import unittest
from unittest.mock import patch
import sync_manifest as m


class Manifest(unittest.TestCase):
    def setUp(self):
        self.exe = b"MZfixture"
        self.sig = b"test-signature"
        name = "document-quality-inspector_0.2.65_x64-setup.exe"
        self.raw = json.dumps({"version": "0.2.65", "platforms": {"windows-x86_64": {
            "url": f"https://raw.githubusercontent.com/{m.REPO}/main/updates/v0.2.65/{name}.bin",
            "signature": self.sig.decode()}}}).encode()
        self.release = {"tag_name": "app-v0.2.65", "draft": False, "prerelease": False,
                        "assets": [{"name": n, "digest": m.digest(b), "size": len(b)}
                                   for n, b in [(name, self.exe), (name+".sig", self.sig),
                                                ("latest.json", self.raw)]]}
        for attr, target in [("write", "write"), ("read", "read_public")]:
            p = patch.object(m, target)
            setattr(self, attr, p.start())
            self.addCleanup(p.stop)

    def test_publish_and_update(self):
        for old in (None, b'{"version":"0.2.9"}'):
            self.read.side_effect = [self.exe, old, self.raw]
            self.assertEqual(m.sync(self.raw, self.release, self.sig), "0.2.65")
            self.write.assert_called_with(self.raw, old is None)
            self.assertEqual(self.read.call_args.args[0], "updates/windows/latest.json")

    def test_repeat_and_rollback(self):
        self.read.side_effect = [self.exe, self.raw]
        m.sync(self.raw, self.release, self.sig)
        for old in (b'{"version":"0.2.66"}', b'{"version":"0.2.65"}'):
            self.read.side_effect = [self.exe, old]
            with self.assertRaises(m.SyncError):
                m.sync(self.raw, self.release, self.sig)
        self.write.assert_not_called()

    def test_mismatch(self):
        self.read.return_value = b"unexpected"
        for raw, sig in [(self.raw, self.sig), (self.raw+b" ", self.sig), (self.raw, b"wrong")]:
            with self.assertRaises(m.SyncError):
                m.sync(raw, self.release, sig)
        self.write.assert_not_called()

    @patch("sync_manifest.time.sleep")
    def test_readback_required(self, _):
        self.read.side_effect = [self.exe, None, b"bad", b"bad", b"bad"]
        with self.assertRaises(m.SyncError):
            m.sync(self.raw, self.release, self.sig)


if __name__ == "__main__":
    unittest.main()
