"""Mirror a verified Windows release to Shanghai without replacing any object."""

import argparse
import hashlib
import http.client
import os
from pathlib import Path
import re
import sys
import time

BUCKET = "fergus-wenshu-update"
REGION = "cn-shanghai"
ENDPOINT = f"oss-{REGION}.aliyuncs.com"
HOST = f"{BUCKET}.{ENDPOINT}"
STS_ENV = ("ALIBABA_CLOUD_ACCESS_KEY_ID", "ALIBABA_CLOUD_ACCESS_KEY_SECRET",
           "ALIBABA_CLOUD_SECURITY_TOKEN")


class SyncError(Exception):
    pass


def matches_public_copy(key, payload, *, before_upload):
    # Use the public URL without a signed query, credentials or redirects.
    # A missing object in a private bucket can return 403 instead of 404.
    for retry in range(4):
        if retry:
            time.sleep(2 ** retry)
        conn = http.client.HTTPSConnection(HOST, timeout=60)
        try:
            conn.request("GET", "/" + key, headers={"Cache-Control": "no-cache",
                                                     "Accept": "application/octet-stream"})
            with conn.getresponse() as response:
                status = response.status
                if status == 200:
                    if response.read(len(payload) + 1) != payload:
                        raise SyncError("同版本 OSS 安装包与本次产物不同，拒绝覆盖或发布")
                    return True
                if status in (403, 404) and before_upload:
                    return False
                if status not in (403, 404, 408, 429) and status < 500:
                    raise SyncError(f"OSS 匿名下载返回 HTTP {status}，停止发布")
        except (OSError, http.client.HTTPException):
            status = "连接异常"
        finally:
            conn.close()
    raise SyncError(f"OSS 匿名下载未通过，最后一次结果为 {status}")


def upload_once(key, payload, credentials):
    import alibabacloud_oss_v2 as oss

    config = oss.Config(
        region=REGION, endpoint=f"https://{ENDPOINT}",
        credentials_provider=oss.credentials.StaticCredentialsProvider(*credentials),
        retry_max_attempts=3, connect_timeout=15, readwrite_timeout=90,
        enabled_redirect=False,
    )
    request = oss.PutObjectRequest(
        bucket=BUCKET, key=key, body=payload, content_type="application/octet-stream",
        acl="public-read", forbid_overwrite=True,
    )
    try:
        oss.Client(config).put_object(request)
    except oss.exceptions.OperationError as exc:
        status = getattr(exc.unwrap(), "status_code", None)
        # A racing upload or a lost successful PUT response can yield 409.
        # Only the subsequent anonymous byte comparison can accept that case.
        if status != 409:
            reason = f"HTTP {status}" if isinstance(status, int) else "连接或认证异常"
            raise SyncError(f"OSS 上传未通过，{reason}") from None


def sync(version, directory):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", version):
        raise SyncError("版本号必须为三段数字")
    name = f"document-quality-inspector_{version}_x64-setup.exe"
    key = f"updates/v{version}/{name}"
    installer, signature = directory / name, directory / (name + ".sig")
    for path in (installer, signature):
        if path.is_symlink() or not path.is_file():
            raise SyncError("缺少同版本 Windows 安装包或签名，或路径为符号链接")
    payload = installer.read_bytes()
    if not payload.startswith(b"MZ") or not signature.read_bytes().strip():
        raise SyncError("安装包格式异常或签名为空")
    credentials = [os.environ.get(key) for key in STS_ENV]
    if not all(value and value.strip() for value in credentials):
        raise SyncError("缺少阿里云 STS 临时凭证")
    if not matches_public_copy(key, payload, before_upload=True):
        upload_once(key, payload, credentials)
        matches_public_copy(key, payload, before_upload=False)
    print(f"上海 OSS 匿名下载与原包一致，{len(payload)} 字节，SHA-256 {hashlib.sha256(payload).hexdigest()}")
    print(f"https://{HOST}/{key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        sync(args.version, args.directory)
    except SyncError as error:
        sys.exit(str(error))
    except Exception:
        # Never echo SDK responses, request headers, or credentials to Actions.
        sys.exit("OSS 同步异常，请核对发布文件、SDK 与临时身份配置")


if __name__ == "__main__":
    main()
