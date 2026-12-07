"""Runs the whole pipeline on this computer with S3 and DynamoDB faked by moto.

No AWS account, no keys, no cost. It uploads a claims CSV to incoming/, calls the Lambda handler
the way S3 would, and prints what landed in DynamoDB and reports/. It also writes
output/report.html so you can look at the result in a browser.

    python run_local.py                      # uses sample/claims-2026-11.csv
    python run_local.py my-claims.csv
"""
import csv
import html
import io
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
for k, v in {"AWS_DEFAULT_REGION": "ap-southeast-1", "AWS_ACCESS_KEY_ID": "local-fake",
             "AWS_SECRET_ACCESS_KEY": "local-fake", "TABLE_NAME": "claims-local"}.items():
    os.environ[k] = v

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

from claims import handler  # noqa: E402

BUCKET = "claims-local"


def page(summary, report_rows):
    esc = html.escape
    people = "".join(
        f"<tr><td>{esc(e)}</td><td>{p['claims']}</td><td>{p['claimed_rm']}</td><td>{p['approved_rm']}</td><td>{p['problems']}</td></tr>"
        for e, p in summary["employees"].items())
    lines = "".join("<tr class='{}'>{}</tr>".format(esc(r[7]), "".join(f"<td>{esc(c)}</td>" for c in r[1:]))
                    for r in report_rows)
    return f"""<!doctype html><meta charset="utf-8"><title>Claims report</title>
<style>body{{font:14px system-ui,sans-serif;margin:24px;color:#1d2b36;max-width:1000px}}h1{{font-size:20px;margin:0 0 4px}}
.k{{display:flex;gap:12px;margin:16px 0}}.k div{{border:1px solid #c9d4dc;border-radius:6px;padding:10px 14px}}.k b{{display:block;font-size:20px}}
table{{border-collapse:collapse;width:100%;margin:8px 0 20px}}td,th{{border-bottom:1px solid #e1e7ec;padding:5px 8px;text-align:left}}
th{{background:#eef3f6}}tr.rejected td{{color:#9b1c1c}}tr.reduced td{{color:#8a5a00}}small{{color:#5b6b77}}</style>
<h1>Staff claims check: {esc(summary['file'])}</h1><small>Fictional demo data. Run locally with S3 and DynamoDB faked by moto.</small>
<div class="k"><div>Claimed<b>RM {summary['total_claimed_rm']}</b></div><div>Approved<b>RM {summary['total_approved_rm']}</b></div>
<div>Approved / reduced / rejected<b>{summary['approved']} / {summary['reduced']} / {summary['rejected']}</b></div>
<div>Saved in DynamoDB<b>{summary['saved']}</b></div></div>
<h2>Per employee</h2><table><tr><th>Employee</th><th>Claims</th><th>Claimed RM</th><th>Approved RM</th><th>Problems</th></tr>{people}</table>
<h2>Every claim</h2><table><tr><th>Claim</th><th>Employee</th><th>Date</th><th>Category</th><th>Claimed RM</th><th>Approved RM</th><th>Status</th><th>Reason</th></tr>{lines}</table>"""


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "sample" / "claims-2026-11.csv"
    if not src.is_file():
        sys.exit(f"File not found: {src}")
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-southeast-1"})
        boto3.client("dynamodb").create_table(
            TableName="claims-local", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "claim_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "claim_id", "KeyType": "HASH"}])
        key = "incoming/" + src.name
        s3.put_object(Bucket=BUCKET, Key=key, Body=src.read_bytes())
        result = handler.lambda_handler({"Records": [{"s3": {"bucket": {"name": BUCKET}, "object": {"key": key}}}]})
        summary = result["processed"][0]
        print(json.dumps(summary, indent=2))
        if "error" in summary:
            return 1
        name = src.stem
        report = s3.get_object(Bucket=BUCKET, Key=f"reports/{name}-claims.csv")["Body"].read().decode()
        rows = list(csv.reader(io.StringIO(report)))[1:]
        stored = boto3.resource("dynamodb").Table("claims-local").scan()["Count"]
        print(f"\nDynamoDB now holds {stored} claims. Reports written: reports/{name}-claims.csv, reports/{name}-summary.json")
        out = HERE / "output"
        out.mkdir(exist_ok=True)
        (out / "report.html").write_text(page(summary, rows), encoding="utf-8")
        print(f"Open output/report.html to see the report.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
