"""End-to-end test of the Lambda with S3 and DynamoDB faked by moto (no AWS account, no cost)."""
import json
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from claims import handler

SAMPLE = (Path(__file__).resolve().parents[1] / "sample" / "claims-2026-11.csv").read_bytes()
BUCKET, TABLE = "test-claims", "test-claims-table"


def s3_event(key):
    return {"Records": [{"s3": {"bucket": {"name": BUCKET}, "object": {"key": key}}}]}


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-southeast-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("TABLE_NAME", TABLE)
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-southeast-1"})
        boto3.client("dynamodb").create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "claim_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "claim_id", "KeyType": "HASH"}])
        yield s3, boto3.resource("dynamodb").Table(TABLE)


def test_upload_is_processed_and_reported(aws):
    s3, table = aws
    s3.put_object(Bucket=BUCKET, Key="incoming/claims-2026-11.csv", Body=SAMPLE)
    out = handler.lambda_handler(s3_event("incoming/claims-2026-11.csv"))["processed"][0]
    assert (out["rows"], out["saved"], out["already_saved"]) == (13, 8, 0)
    assert (out["total_claimed_rm"], out["total_approved_rm"]) == ("510.89", "308.39")
    assert table.scan()["Count"] == 8
    item = table.get_item(Key={"claim_id": "C1004"})["Item"]
    assert (item["approved_rm"], item["status"]) == ("30.00", "reduced")
    keys = sorted(o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET, Prefix="reports/")["Contents"])
    assert keys == ["reports/claims-2026-11-claims.csv", "reports/claims-2026-11-summary.json"]
    summary = json.loads(s3.get_object(Bucket=BUCKET, Key=keys[1])["Body"].read())
    assert summary["employees"]["E002"] == {"claims": 3, "claimed_rm": "345.00", "approved_rm": "150.00", "problems": 2}


def test_same_file_twice_is_not_saved_twice(aws):
    s3, table = aws
    s3.put_object(Bucket=BUCKET, Key="incoming/a.csv", Body=SAMPLE)
    handler.lambda_handler(s3_event("incoming/a.csv"))
    s3.put_object(Bucket=BUCKET, Key="incoming/a-again.csv", Body=SAMPLE)
    out = handler.lambda_handler(s3_event("incoming/a-again.csv"))["processed"][0]
    assert (out["saved"], out["already_saved"]) == (0, 8)
    assert table.scan()["Count"] == 8


def test_bad_file_gets_error_report(aws):
    s3, table = aws
    s3.put_object(Bucket=BUCKET, Key="incoming/broken.csv", Body=b"name,amount\nx,1\n")
    out = handler.lambda_handler(s3_event("incoming/broken.csv"))["processed"][0]
    assert out["error"].startswith("Missing column(s): claim_id")
    body = json.loads(s3.get_object(Bucket=BUCKET, Key="reports/broken-error.json")["Body"].read())
    assert body["file"] == "incoming/broken.csv"
    assert table.scan()["Count"] == 0


def test_other_keys_are_ignored_and_names_are_decoded(aws):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key="reports/x.csv", Body=SAMPLE)
    s3.put_object(Bucket=BUCKET, Key="incoming/note.txt", Body=b"hi")
    assert handler.lambda_handler({"Records": [
        {"s3": {"bucket": {"name": BUCKET}, "object": {"key": "reports/x.csv"}}},
        {"s3": {"bucket": {"name": BUCKET}, "object": {"key": "incoming/note.txt"}}}]})["processed"] == []
    s3.put_object(Bucket=BUCKET, Key="incoming/nov claims.csv", Body=SAMPLE)
    out = handler.lambda_handler(s3_event("incoming/nov+claims.csv"))["processed"][0]  # S3 sends spaces as +
    assert out["file"] == "incoming/nov claims.csv"


def test_template_is_wired():
    import yaml

    class Loader(yaml.SafeLoader):
        pass
    for tag in ("!Ref", "!Sub", "!GetAtt"):
        Loader.add_constructor(tag, lambda loader, node: loader.construct_scalar(node))
    t = yaml.load((Path(__file__).resolve().parents[1] / "template.yaml").read_text(), Loader=Loader)
    fn = t["Resources"]["ProcessClaimsFunction"]["Properties"]
    assert fn["Handler"] == "handler.lambda_handler" and fn["Runtime"] == "python3.12"
    rules = fn["Events"]["CsvUploaded"]["Properties"]["Filter"]["S3Key"]["Rules"]
    assert {r["Name"]: r["Value"] for r in rules} == {"prefix": "incoming/", "suffix": ".csv"}
    assert t["Resources"]["ClaimsTable"]["Properties"]["KeySchema"][0]["AttributeName"] == "claim_id"
