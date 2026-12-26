"""Validate Olist identifiers and table relationships using SQLite."""

import csv
import json
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from inspect_data import RAW_DATA_DIR, PROJECT_ROOT


REPORT_PATH = PROJECT_ROOT / "reports" / "data_validation.json"

# Load only the columns needed for relational checks.
TABLES = {"customers": ("olist_customers_dataset.csv", ["customer_id", "customer_unique_id"]),
          "orders": ("olist_orders_dataset.csv", ["order_id", "customer_id"]),
          "items": ("olist_order_items_dataset.csv", ["order_id", "order_item_id", "product_id", "seller_id"]),
          "payments": ("olist_order_payments_dataset.csv", ["order_id", "payment_sequential"]),
          "reviews": ("olist_order_reviews_dataset.csv", ["review_id", "order_id"]),
          "products": ("olist_products_dataset.csv", ["product_id", "product_category_name"]),
          "sellers": ("olist_sellers_dataset.csv", ["seller_id"]),
          "categories": ("product_category_name_translation.csv", ["product_category_name"])}

UNIQUE_KEYS = {"customers": ["customer_id"],
               "orders": ["order_id"],
               "items": ["order_id", "order_item_id"],
               "payments": ["order_id", "payment_sequential"],
               "products": ["product_id"],
               "sellers": ["seller_id"],
               "categories": ["product_category_name"]}

RELATIONSHIPS = [("orders", "customer_id", "customers", "customer_id", "error"),
                 ("items", "order_id", "orders", "order_id", "error"),
                 ("items", "product_id", "products", "product_id", "error"),
                 ("items", "seller_id", "sellers", "seller_id", "error"),
                 ("payments", "order_id", "orders", "order_id", "error"),
                 ("reviews", "order_id", "orders", "order_id", "error"),
                 ("products", "product_category_name", "categories", "product_category_name", "warning")]

def load_table(connection, table, filename, columns):
    # Stream selected CSV columns into a temporary database
    definitions = ", ".join(f'"{column}" TEXT' for column in columns)
    connection.execute(f'CREATE TABLE "{table}" ({definitions})')

    path = RAW_DATA_DIR / filename

    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        missing = set(columns) - set(reader.fieldnames or [])

        if missing:
            raise ValueError(f"{filename}: missing columns {sorted(missing)}")

        def rows():
            for row in reader:
                if None in row:
                    raise ValueError(f"{filename}: extra fields near line {reader.line_num}")

                values = [(row.get(column) or "").strip() or None for column in columns]
                yield values

        placeholders = ", ".join("?" for _ in columns)
        connection.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', rows())

    for column in columns:
        connection.execute(f'CREATE INDEX "idx_{table}_{column}" '
                           f'ON "{table}" ("{column}")')
    
    return connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]

def check_unique_key(connection, table, columns):
    # Count missing keys and duplicate rows beyond the first occurrence
    missing_condition = " OR ".join(f'"{column}" IS NULL' for column in columns)
    present_condition = " AND ".join(f'"{column}" IS NOT NULL' for column in columns)
    grouped_columns = ", ".join(f'"{column}"' for column in columns)
    missing = connection.execute(f'SELECT COUNT(*) FROM "{table}" WHERE {missing_condition}').fetchone()[0]
    duplicates = connection.execute(f"""
        SELECT COALESCE(SUM(record_count - 1), 0)
        FROM (
            SELECT COUNT(*) AS record_count
            FROM "{table}"
            WHERE {present_condition}
            GROUP BY {grouped_columns}
            HAVING COUNT(*) > 1
        )
        """).fetchone()[0]

    return {"columns": columns,
            "missing_key_rows": missing,
            "duplicate_key_rows": duplicates,
            "passed": missing == 0 and duplicates == 0}

def check_relationship(connection, child, child_key, parent, parent_key):
    # Count missing foreign keys and populated keys without a parent
    missing = connection.execute(f'SELECT COUNT(*) FROM "{child}" WHERE "{child_key}" IS NULL').fetchone()[0]

    orphaned = connection.execute(
        f"""
        SELECT COUNT(*)
        FROM "{child}" AS c
        WHERE c."{child_key}" IS NOT NULL
          AND NOT EXISTS (
              SELECT 1
              FROM "{parent}" AS p
              WHERE p."{parent_key}" = c."{child_key}"
          )
        """
    ).fetchone()[0]

    return {"missing_key_rows": missing, 
            "orphan_rows": orphaned, 
            "passed": missing == 0 and orphaned == 0,}

def validate(connection):
    # Collect validation results without modifying the source files
    report = {"generated_at_utc": datetime.now(timezone.utc).isoformat(),
              "scope": "Relational integrity; numeric and date checks come later.",
              "row_counts": {},
              "unique_keys": {},
              "relationships": {},
              "warnings": []}

    for table, (filename, columns) in TABLES.items():
        count = load_table(connection, table, filename, columns)
        if count == 0:
            raise ValueError(f"{filename}: no data records found.")
        report["row_counts"][table] = count

    for table, columns in UNIQUE_KEYS.items():
        result = check_unique_key(connection, table, columns)
        report["unique_keys"][table] = result
        status = "PASS" if result["passed"] else "FAIL"
        print(f"{status}  Unique key: {table}")

    for child, child_key, parent, parent_key, severity in RELATIONSHIPS:
        name = f"{child}.{child_key} -> {parent}.{parent_key}"
        result = check_relationship(connection, child, child_key, parent, parent_key)
        result["severity"] = severity
        report["relationships"][name] = result

        if result["passed"]:
            status = "PASS"
        elif severity == "warning":
            status = "WARN"
            report["warnings"].append(name)
        else:
            status = "FAIL"

        print(f"{status}  {name}: "
              f"missing={result['missing_key_rows']:,}, "
              f"orphans={result['orphan_rows']:,}")

    review_profile = check_unique_key(connection, "reviews", ["review_id"])
    report["review_id_profile"] = review_profile

    if not review_profile["passed"]:
        report["warnings"].append("Review IDs contain missing or repeated values. "
                                  "Review aggregation needs an explicit policy.")

    report["passed"] = (
        all(result["passed"] for result in report["unique_keys"].values())
        and all(
            result["passed"]
            for result in report["relationships"].values()
            if result["severity"] == "error"
        )
    )

    return report


def main():
    # Run checks in a disposable database and save a validation report
    try:
        with tempfile.TemporaryDirectory(prefix="olist_validation_") as folder:
            database_path = Path(folder) / "validation.sqlite"

            with closing(sqlite3.connect(database_path)) as connection:
                report = validate(connection)

    except (OSError, UnicodeError, csv.Error, ValueError, sqlite3.Error) as error:
        print(f"Validation could not complete: {error}")
        print("No new validation report was saved.")
        return 1

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"\nReport saved to: {REPORT_PATH}")

    for warning in report["warnings"]:
        print(f"WARNING: {warning}")

    if not report["passed"]:
        print("Required relational checks failed. Inspect the report.")
        return 1

    print("Required relational checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())