"""Publish only the latest official Windows manifest, after its installer is public."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import time

from sync_windows_oss import BUCKET, HOST, REGION, ENDPOINT, STS_ENV, SyncError

REPO = "zeyu06408-gif/document-quality-inspector-releases"
KEY = "updates/windows/latest.json"


def version_id(version):
    if not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}", version, re.ASCII):
        raise SyncError("版本号错误")
    return tuple(map(int, version.split(".")))


def read_public(key, limit, missing=False):
    conn = http.client.HTTPSConnection(HOST, timeout=60)
    try:
        conn.request("GET", "/" + key, headers={"Cache-Control": "no-cache"})
        with conn.getresponse() as res:
            if missing and res.status in (403, 404):
                return None
            if res.status != 200:
                raise SyncError(f"上海匿名读取失败 HTTP {res.status}")
            data = res.read(limit + 1)
            if len(data) > limit:
                raise SyncError("上海文件超出预期大小")
            return data
    finally:
        conn.close()


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def validate(raw, release, signature):
    doc = json.loads(raw)
    v = doc["version"]
    version_id(v)
    if release["draft"] or release["prerelease"] or release["tag_name"] != "app-v" + v:
        raise SyncError("清单与最新正式发布不一致")
    name = f"document-quality-inspector_{v}_x64-setup.exe"
    key = f"updates/v{v}/{name}"
    item = doc["platforms"]["windows-x86_64"]
    assets = {a["name"]: a for a in release["assets"]}
    if (assets["latest.json"]["digest"] != digest(raw)
            or assets[name + ".sig"]["digest"] != digest(signature)
            or not signature.strip() or signature.strip().decode() != item["signature"]
            or item["url"] != f"https://raw.githubusercontent.com/{REPO}/main/{key}.bin"):
        raise SyncError("清单、版本地址或签名与正式发布不匹配")
    exe = assets[name]
    if not 0 < exe["size"] <= 256 * 1024 * 1024 or digest(read_public(key, exe["size"])) != exe["digest"]:
        raise SyncError("上海安装包与已验签的正式安装包不一致")
    return v


def write(raw, first):
    import alibabacloud_oss_v2 as oss
    config = oss.Config(region=REGION, endpoint="https://" + ENDPOINT,
                        credentials_provider=oss.credentials.StaticCredentialsProvider(
                            *(os.environ[k] for k in STS_ENV)),
                        enabled_redirect=False, retry_max_attempts=2)
    oss.Client(config).put_object(oss.PutObjectRequest(
        bucket=BUCKET, key=KEY, body=raw, acl="public-read",
        cache_control="no-store, max-age=0", content_type="application/json",
        forbid_overwrite=True if first else None))


def sync(raw, release, signature):
    version = validate(raw, release, signature)
    previous = read_public(KEY, 1024 * 1024, missing=True)
    if previous == raw:
        return version
    if previous is not None and version_id(json.loads(previous)["version"]) >= version_id(version):
        raise SyncError("拒绝回退或覆盖内容不一致的同版本清单")
    write(raw, previous is None)
    for delay in (0, 2, 4):
        time.sleep(delay)
        if read_public(KEY, len(raw)) == raw:
            return version
    raise SyncError("上海清单回读不一致")


if __name__ == "__main__":
    try:
        directory = Path(sys.argv[1])
        sig, = directory.glob("*_x64-setup.exe.sig")
        v = sync((directory / "latest.json").read_bytes(),
                 json.loads((directory / "release.json").read_bytes()), sig.read_bytes())
        print(f"上海清单已回读核对 {v} https://{HOST}/{KEY}")
    except SyncError as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"上海清单同步失败，请核对发布文件、网络和临时权限 ({type(exc).__name__})")
