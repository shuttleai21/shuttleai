from datetime import datetime, timezone

from r2 import presign


def test_matches_aws_documented_example():
    # "Authenticating Requests: Using Query Parameters", AWS S3 API reference (SigV4 example).
    url = presign(method="GET", host="examplebucket.s3.amazonaws.com", path="/test.txt",
                  access_key="AKIAIOSFODNN7EXAMPLE", secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                  region="us-east-1", expires=86400, now=datetime(2013, 5, 24, tzinfo=timezone.utc))
    assert url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")
