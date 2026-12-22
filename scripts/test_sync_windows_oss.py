import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import sync_windows_oss as sync


class OperationError(Exception):
    def unwrap(self):
        return self


class MirrorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.assets = Path(directory.name)
        self.name = "document-quality-inspector_1.2.3_x64-setup.exe"
        self.payload = b"MZ test bytes"
        (self.assets / self.name).write_bytes(self.payload)
        self.signature = self.assets / (self.name + ".sig")
        self.signature.write_bytes(b"test-only")
        self.sdk = MagicMock()
        self.sdk.exceptions.OperationError = OperationError
        self.put = self.sdk.Client.return_value.put_object
        self.get = MagicMock()
        self.conn = self.get.return_value
        for p in (
            patch.dict(os.environ, dict.fromkeys(sync.STS_ENV, "temporary-test"), clear=True),
            patch.dict(sys.modules, {"alibabacloud_oss_v2": self.sdk}),
            patch.object(sync.http.client, "HTTPSConnection", self.get),
            patch.object(sync.time, "sleep"),
            patch.object(sys, "stdout", io.StringIO()),
        ):
            p.start()
            self.addCleanup(p.stop)

    def responses(self, *items):
        results = []
        for item in items:
            if isinstance(item, Exception):
                results.append(item)
            else:
                response = MagicMock()
                response.__enter__.return_value = response
                response.status = item if isinstance(item, int) else 200
                response.read.return_value = item
                results.append(response)
        self.conn.getresponse.side_effect = results

    def run_sync(self):
        sync.sync("1.2.3", self.assets)

    def test_public_read_only_installer_and_anonymous_check(self):
        self.responses(403, self.payload)
        self.run_sync()
        self.put.assert_called_once()
        key = "updates/v1.2.3/" + self.name
        self.sdk.PutObjectRequest.assert_called_once_with(
            bucket="fergus-wenshu-update", key=key, body=self.payload,
            acl="public-read", forbid_overwrite=True, content_type="application/octet-stream")
        self.assertEqual(self.get.call_count, 2)
        for call in self.get.call_args_list:
            self.assertEqual(call.args, ("fergus-wenshu-update.oss-cn-shanghai.aliyuncs.com",))
        for call in self.conn.request.call_args_list:
            self.assertEqual(call.args, ("GET", "/" + key))
            self.assertNotIn("Authorization", call.kwargs["headers"])

    def test_same_bytes_skip_upload_and_different_bytes_stop(self):
        self.responses(self.payload, self.payload + b"x")
        self.run_sync()
        with self.assertRaisesRegex(sync.SyncError, "拒绝覆盖"):
            self.run_sync()
        self.put.assert_not_called()

    def test_retry_transient_get_and_verify_after_put(self):
        self.responses(TimeoutError(), 503, 404, 403, 429, self.payload)
        self.run_sync()
        self.put.assert_called_once()
        self.assertEqual(self.get.call_count, 6)

    def test_409_requires_readable_identical_file(self):
        error = OperationError("secret")
        error.status_code = 409
        self.put.side_effect = error
        self.responses(404, self.payload, 404, b"other", 403, 403, 403, 403, 403)
        self.run_sync()
        with self.assertRaisesRegex(sync.SyncError, "拒绝覆盖"):
            self.run_sync()
        with self.assertRaisesRegex(sync.SyncError, "匿名下载未通过"):
            self.run_sync()

    def test_put_error_does_not_disclose_credentials(self):
        self.responses(404)
        error = OperationError("secret")
        error.status_code = 403
        self.put.side_effect = error
        with self.assertRaisesRegex(sync.SyncError, "HTTP 403") as caught:
            self.run_sync()
        self.assertNotIn("secret", str(caught.exception))

    def test_redirect_or_network_failure_does_not_imply_missing(self):
        self.responses(302, 503, 503, 503, 503)
        for _ in range(2):
            with self.assertRaises(sync.SyncError):
                self.run_sync()
        self.put.assert_not_called()

    def test_require_versioned_signed_files_and_ephemeral_credentials(self):
        for invalid in ("1.2", "1.2.3/", "../1.2.3", "1.2.3-rc", "1.2.3\n", "01.2.3"):
            with self.assertRaisesRegex(sync.SyncError, "版本号"):
                sync.sync(invalid, self.assets)
        for variable in sync.STS_ENV:
            with patch.dict(os.environ, {variable: ""}), self.assertRaisesRegex(sync.SyncError, "临时凭证"):
                self.run_sync()
        self.signature.write_bytes(b" \n")
        with self.assertRaises(sync.SyncError):
            self.run_sync()
        self.signature.unlink()
        with self.assertRaises(sync.SyncError):
            self.run_sync()
        self.get.assert_not_called()
        self.put.assert_not_called()


if __name__ == "__main__":
    unittest.main()
