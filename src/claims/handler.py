"""AWS Lambda entry point.

Trigger: a CSV is uploaded to s3://<bucket>/incoming/.
It checks the claims, saves each claim in DynamoDB (a claim ID that is already saved is skipped,
so uploading the same file twice does not pay twice), and writes a report to reports/.
"""
import json
import os
import urllib.parse

import boto3
from botocore.exceptions import ClientError

try:
    from . import logic
except ImportError:  # Lambda runs this file as a top-level module
    import logic

REPORT_PREFIX = "reports/"


def _clients():
    return boto3.client("s3"), boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def save_claims(table, results, source_key):
    """Puts each valid claim once. Returns (saved, already_there)."""
    saved = already = 0
    for r in results:
        if r["status"] == "rejected" and not r["claimed"]:
            continue  # bad rows are only in the report
        item = {"claim_id": r["claim_id"], "employee_id": r["employee_id"], "date": r["date"],
                "category": r["category"], "claimed_rm": str(r["claimed"]),
                "approved_rm": str(r["approved"]), "status": r["status"], "reason": r["reason"],
                "source": source_key}
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(claim_id)")
            saved += 1
        except ClientError as err:
            if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            already += 1
    return saved, already


def process_object(s3, table, bucket, key):
    raw = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    name = key.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    rows, error = logic.read_rows(raw)
    if error:
        body = {"file": key, "error": error}
        s3.put_object(Bucket=bucket, Key=f"{REPORT_PREFIX}{name}-error.json",
                      Body=json.dumps(body, indent=2).encode(), ContentType="application/json")
        return body
    results = logic.check_claims(rows)
    saved, already = save_claims(table, results, key)
    summary = logic.summarise(results)
    body = {"file": key, "rows": len(results), "saved": saved, "already_saved": already,
            "approved": summary["approved"], "reduced": summary["reduced"], "rejected": summary["rejected"],
            "total_claimed_rm": f"{summary['total_claimed']:.2f}",
            "total_approved_rm": f"{summary['total_approved']:.2f}",
            "employees": {e: {"claims": p["claims"], "claimed_rm": f"{p['claimed']:.2f}",
                              "approved_rm": f"{p['approved']:.2f}", "problems": p["problems"]}
                          for e, p in summary["employees"].items()}}
    s3.put_object(Bucket=bucket, Key=f"{REPORT_PREFIX}{name}-claims.csv",
                  Body=logic.report_csv(results).encode(), ContentType="text/csv")
    s3.put_object(Bucket=bucket, Key=f"{REPORT_PREFIX}{name}-summary.json",
                  Body=json.dumps(body, indent=2).encode(), ContentType="application/json")
    return body


def lambda_handler(event, context=None):
    s3, table = _clients()
    out = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
        if not key.startswith("incoming/") or not key.lower().endswith(".csv"):
            continue
        out.append(process_object(s3, table, bucket, key))
    return {"processed": out}
