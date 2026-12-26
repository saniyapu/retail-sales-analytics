"""Export item-level data for category analysis in Power BI."""

import csv
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from build_database import DATABASE_PATH
from inspect_data import PROJECT_ROOT

OUTPUT_DIR = PROJECT_ROOT / "data" / "processed"
OUTPUT_PATH = OUTPUT_DIR / "order_items.csv"

QUERY = """
    SELECT
        i.order_id,
        i.order_item_id,
        source.product_id,
        source.seller_id,
        p.category_label,
        p.category_status,
        i.price_cents,
        i.freight_cents
    FROM clean_items AS i
    JOIN raw_items AS source
        ON i.order_id = source.order_id
       AND i.order_item_id = CAST(source.order_item_id AS INTEGER)
    JOIN dim_products AS p
        ON source.product_id = p.product_id
    ORDER BY i.order_id, i.order_item_id
"""


def export_items(connection, output_file):
    # Stream rows to CSV and check that joins preserve counts and money
    expected = connection.execute(
        """
        SELECT
            COUNT(*),
            COALESCE(SUM(price_cents), 0),
            COALESCE(SUM(freight_cents), 0)
        FROM clean_items
        """
    ).fetchone()

    cursor = connection.execute(QUERY)
    columns = [description[0] for description in cursor.description]

    writer = csv.writer(output_file)
    writer.writerow(columns)

    row_count = 0
    price_total = 0
    freight_total = 0

    while True:
        rows = cursor.fetchmany(5000)

        if not rows:
            break

        writer.writerows(rows)

        for row in rows:
            row_count += 1
            price_total += row[6]
            freight_total += row[7]

    actual = (row_count, price_total, freight_total)

    if actual != expected:
        raise ValueError("Item export failed reconciliation. "
                         f"Expected {expected}; exported {actual}.")
    
    return row_count


def main():
    if not DATABASE_PATH.is_file():
        print("Database not found. Run the database and analytics builds first.")
        return 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    descriptor, temporary_name = tempfile.mkstemp(prefix="order_items_",
                                                  suffix=".csv",
                                                  dir=OUTPUT_DIR)
    temporary_path = Path(temporary_name)

    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as output_file:
            uri = DATABASE_PATH.resolve().as_uri() + "?mode=ro"

            with closing(sqlite3.connect(uri, uri=True)) as connection:
                connection.execute("BEGIN")
                row_count = export_items(connection, output_file)
                connection.rollback()

        # Publish only a fully written, reconciled export.
        os.replace(temporary_path, OUTPUT_PATH)

    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Export failed: {error}")
        print("Any previous published item export remains unchanged.")
        return 1

    finally:
        if temporary_path.exists():
            temporary_path.unlink()

    print(f"EXPORTED: {row_count:,} item rows")
    print("PASS: row count, merchandise cents and freight cents reconcile.")
    print(f"Saved to: {OUTPUT_PATH}")
    print("Includes items across all order statuses.")
    print("Delivered-order filtering will come from the Power BI model.")
    return 0


if __name__ == "__main__":
    sys.exit(main())