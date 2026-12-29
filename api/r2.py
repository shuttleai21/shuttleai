"""Presigned URLs for Cloudflare R2 (S3-compatible, AWS Signature V4, query auth).

Hand-rolled instead of boto3 (~80 MB) because the API only ever presigns.
Verified against the AWS documentation example in tests/test_r2.py.
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone
from urllib.parse import quote


def _h(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def presign(*, method: str, host: str, path: str, access_key: str, secret_key: str,
            region: str = "auto", expires: int = 3600, now: datetime | None = None,
            extra: dict | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    scope = f"{day}/{region}/s3/aws4_request"
    canonical_path = quote(path, safe="/-_.~")
    params = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{access_key}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
        **(extra or {}),
    }
    query = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(params.items()))
    canonical = "\n".join([method, canonical_path, query, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _h(_h(_h(_h(f"AWS4{secret_key}".encode(), day), region), "s3"), "aws4_request")
    sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{canonical_path}?{query}&X-Amz-Signature={sig}"


class R2:
    def __init__(self, account_id: str, access_key: str, secret_key: str, bucket: str):
        self.host = f"{account_id}.r2.cloudflarestorage.com"
        self.access_key, self.secret_key, self.bucket = access_key, secret_key, bucket

    def url(self, method: str, key: str, expires: int) -> str:
        return presign(method=method, host=self.host, path=f"/{self.bucket}/{key}",
                       access_key=self.access_key, secret_key=self.secret_key, expires=expires)

    def head_size(self, key: str) -> int | None:
        """Object size in bytes, or None if it does not exist (yet)."""
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.url("HEAD", key, 60), method="HEAD")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return int(r.headers.get("Content-Length", 0))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    # ---- server-side object access (analytics, feedback): small JSON files only ----

    def put_json(self, key: str, obj) -> None:
        import json
        import urllib.request
        data = json.dumps(obj, separators=(",", ":")).encode()
        req = urllib.request.Request(self.url("PUT", key, 300), data=data, method="PUT",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()

    def get_json(self, key: str):
        import json
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(self.url("GET", key, 300), timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def delete(self, key: str) -> None:
        import urllib.request
        urllib.request.urlopen(urllib.request.Request(self.url("DELETE", key, 300), method="DELETE"), timeout=20).read()

    def list(self, prefix: str, limit: int = 10000) -> list[str]:
        """Keys under a prefix (ListObjectsV2, follows continuation tokens)."""
        import urllib.request
        import xml.etree.ElementTree as ET
        keys, token = [], None
        while len(keys) < limit:
            extra = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
            if token:
                extra["continuation-token"] = token
            url = presign(method="GET", host=self.host, path=f"/{self.bucket}", access_key=self.access_key,
                          secret_key=self.secret_key, expires=300, extra=extra)
            with urllib.request.urlopen(url, timeout=20) as r:
                root = ET.fromstring(r.read())
            ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
            keys += [c.findtext(f"{ns}Key") for c in root.findall(f"{ns}Contents")]
            if root.findtext(f"{ns}IsTruncated") != "true":
                break
            token = root.findtext(f"{ns}NextContinuationToken")
        return keys[:limit]
