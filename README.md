# Staff claims pipeline on AWS (S3 + Lambda + DynamoDB)

[![CI](https://github.com/FatimaShiraz05/aws-staff-claims-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/FatimaShiraz05/aws-staff-claims-pipeline/actions/workflows/ci.yml)

**▶ Animated demo, no install: [fatimashiraz05.github.io/aws-staff-claims-pipeline](https://fatimashiraz05.github.io/aws-staff-claims-pipeline/)** (replay of a real tested run)

A serverless pipeline for a small company in Malaysia that pays staff claims (meals, parking, mileage, travel).
HR or finance drops the month's claims CSV into an S3 folder. A Lambda function checks every claim against
the company policy, saves the claims in DynamoDB, and writes a report back to S3.

**All data here is fictional.** Employee IDs like E001 are made up.

![Report from the sample file](screenshots/report.jpg)

## The problem
Claims usually arrive as a spreadsheet. Someone checks each line by hand: is the date real, is the meal over the daily limit,
does a big travel claim have a receipt, was the same claim sent twice? This is slow and mistakes cost money.

## How it works

```mermaid
flowchart LR
  A[Claims CSV] -->|upload to incoming/| B[(S3 bucket)]
  B -->|ObjectCreated event| C[Lambda: check claims]
  C -->|one item per claim, never twice| D[(DynamoDB table)]
  C -->|claims.csv + summary.json| E[S3 reports/]
```

- `src/claims/logic.py`: the rules, as plain Python with no AWS code, so they are easy to test.
- `src/claims/handler.py`: the Lambda. Reads the file from S3, runs the rules, writes to DynamoDB and S3.
- `template.yaml`: AWS SAM template that creates the bucket (private, encrypted), the table, the function and the trigger.

### Example policy (change it in `POLICY` in logic.py)
| Category | Rule |
|---|---|
| meal | up to RM50.00 per employee per day, all meal claims of that day together |
| parking | up to RM30.00 per claim |
| mileage | RM0.60 per km (the CSV gives km, not an amount) |
| travel | above RM100.00 needs `receipt` = yes |

This is an example company policy, not a tax or LHDN rule.

Each claim gets a status: `approved`, `reduced` (paid up to the limit) or `rejected`, with the reason in plain English.

### Checks on bad input
- Empty file or missing columns: no crash, an `-error.json` report explains what is wrong.
- Amounts like `NaN`, `Infinity`, `-5`, `abc`, `1,200.00` or `12.345`: the row is rejected with a reason.
- Dates must be real and written `YYYY-MM-DD` (`2026-11-3`, `2026-11-31`, `2026-02-30` are rejected).
- The same claim ID twice in one file: the second one is rejected.
- The same file uploaded twice: DynamoDB uses a conditional write, so no claim is saved (or paid) twice.
- CSV files saved by Excel with a BOM or in older Windows encoding are read correctly.

## Run it on your computer (no AWS account needed)
```
pip install -r requirements.txt
python run_local.py
```
This fakes S3 and DynamoDB with [moto](https://github.com/getmoto/moto), uploads `sample/claims-2026-11.csv`,
runs the Lambda handler the way S3 would call it, prints the summary and writes `output/report.html`.
Use your own file with `python run_local.py my-claims.csv`.

Sample result: 13 claims, RM 510.89 claimed, RM 308.39 approved, 5 approved, 2 reduced, 6 rejected, 8 claims saved.

## Tests
```
python -m pytest
```
15 tests passed (Python 3.12, moto 5.2.7). The expected numbers were worked out by hand from the policy. They cover:
the sample file line by line, totals per employee, the meal limit across several claims on the same day,
bad numbers, strict dates and a leap day, mileage rounding, the RM100.00 receipt boundary, empty files, missing columns,
Excel encodings, the full Lambda run against fake S3 and DynamoDB, uploading the same file twice, a broken file,
file names with spaces, and that the SAM template wires the trigger to `incoming/*.csv`.

## Deploy to your own AWS account
Needs the AWS SAM CLI and your own AWS account. Stack names must be lowercase (the bucket name is made from it).
```
sam build
sam deploy --guided --stack-name staff-claims
```
Then upload a CSV to `incoming/` in the bucket and look in `reports/`.

## Limits
- **Not yet deployed to a real AWS account.** All tests run against moto, which imitates AWS but is not AWS.
  The SAM template passed `cfn-lint` (no errors or warnings) and a test that reads it, but it has not been run by `sam deploy`.
- One policy for everyone. No grades, no per-department limits, no approval steps by a manager.
- Receipts are only a yes/no column. The pipeline does not read receipt images.
- A file with thousands of rows works, but the function writes claims one by one, so very large files would be slow.
