"""Inspect the Olist CSV files"""

import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"
REPORT_PATH = PROJECT_ROOT / "reports" / "dataset_inspection.json"

# Minimum columns required
EXPECTED_FILES = {"olist_customers_dataset.csv": {"customer_id", "customer_unique_id", "customer_city", "customer_state"},
                  "olist_orders_dataset.csv": {"order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_delivered_customer_date", "order_estimated_delivery_date"},
                  "olist_order_items_dataset.csv": {"order_id", "order_item_id", "product_id", "seller_id", "price", "freight_value"},
                  "olist_order_payments_dataset.csv": {"order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"},
                  "olist_order_reviews_dataset.csv": {"review_id", "order_id", "review_score"},
                  "olist_products_dataset.csv": {"product_id", "product_category_name"},
                  "olist_sellers_dataset.csv": {"seller_id", "seller_city", "seller_state"},
                  "olist_geolocation_dataset.csv": {"geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng", "geolocation_city", "geolocation_state"},
                  "product_category_name_translation.csv": {"product_category_name", "product_category_name_english"}}


def calculate_sha256(path):
    # Calculate a file fingerprint without loading the file into memory
    fingerprint = hashlib.sha256()

    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            fingerprint.update(block)
    
    return fingerprint.hexdigest()


def inspect_csv(path, required_columns):
    # Check CSV structure and count populated and empty records
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file)
        columns = next(reader, None)

        if not columns:
            raise ValueError("File is empty or has no header.")
        
        if len(columns) != len(set(columns)):
            raise ValueError("Header contains duplicate column names.")
        
        missing_columns = sorted(required_columns - set(columns))

        if missing_columns:
            raise ValueError(f"Missing required columns: {', '.join(missing_columns)}")
        
        row_count = 0
        empty_records = 0

        for record in reader:
            if not record or all(not value.strip() for value in record):
                empty_records += 1
                continue

            if len(record) != len(columns):
                raise ValueError(f"Record ending at line {reader.line_num} has {len(record)} fields; expected {len(columns)}.")
            
            row_count += 1
    
    if row_count == 0:
        raise ValueError("File contains no populated data records.")
    
    return {"rows": row_count,
            "column_count": len(columns),
            "columns": columns,
            "empty_records": empty_records,
            "size_bytes": path.stat().st_size,
            "sha256": calculate_sha256(path)}

def main():
    # Inspect every required input and save the results
    report = {"generated_at_utc": datetime.now(timezone.utc).isoformat(),
              "source": "Olist Brazilian E-Commerce Public Dataset",
              "scope": "File structure inspection; business validation comes later.",
              "files": {},
              "errors": {}}

    for filename, required_columns in EXPECTED_FILES.items():
        path = RAW_DATA_DIR / filename

        if not path.is_file():
            report["errors"][filename] = "Required file not found."
            print(f"MISSING  {filename}")
            continue

        try:
            details = inspect_csv(path, required_columns)
        except (OSError, UnicodeError, csv.Error, ValueError) as error:
            report["errors"][filename] = str(error)
            print(f"FAILED   {filename}: {error}")
            continue

        report["files"][filename] = details
        print(f"OK       {filename}: "
              f"{details['rows']:,} rows, "
              f"{details['column_count']} columns")
    
    report["passed"] = not report["errors"]

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"\nReport saved to: {REPORT_PATH}")

    if report["errors"]:
        print("Inspection failed. Resolve the listed errors before continuing.")
        return 1
    
    print("All nine files passed structural inspection.")
    return 0

if __name__ == "__main__":
    sys.exit(main())