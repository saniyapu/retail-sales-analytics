"""Build a reproducible local database from the nine Olist CSV files."""

import csv
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from inspect_data import (EXPECTED_FILES, PROJECT_ROOT, RAW_DATA_DIR, calculate_sha256)
from validate_data import (RELATIONSHIPS, UNIQUE_KEYS, check_relationship, check_unique_key)


DATABASE_DIR = PROJECT_ROOT / "data" / "warehouse"
DATABASE_PATH = DATABASE_DIR / "retail.sqlite"

SOURCE_TABLES = {"olist_customers_dataset.csv": "raw_customers",
                 "olist_orders_dataset.csv": "raw_orders",
                 "olist_order_items_dataset.csv": "raw_items",
                 "olist_order_payments_dataset.csv": "raw_payments",
                 "olist_order_reviews_dataset.csv": "raw_reviews",
                 "olist_products_dataset.csv": "raw_products",
                 "olist_sellers_dataset.csv": "raw_sellers",
                 "olist_geolocation_dataset.csv": "raw_geolocation",
                 "product_category_name_translation.csv": "raw_categories"}

BATCH_SIZE = 5000


def load_csv(connection, filename, table):
    # Load source fields as text, preserving comments and original values
    path = RAW_DATA_DIR / filename

    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file)
        columns = next(reader, None)

        if not columns or len(columns) != len(set(columns)):
            raise ValueError(f"{filename}: missing or duplicate headers.")

        if any(not re.fullmatch(r"[a-z][a-z0-9_]*", column)
               for column in columns):
            raise ValueError(f"{filename}: unexpected column name.")

        missing = EXPECTED_FILES[filename] - set(columns)
        if missing:
            raise ValueError(f"{filename}: missing columns {sorted(missing)}")

        definitions = ", ".join(f'"{column}" TEXT' for column in columns)
        connection.execute(f'CREATE TABLE "{table}" ({definitions})')

        placeholders = ", ".join("?" for _ in columns)
        insert_sql = f'INSERT INTO "{table}" VALUES ({placeholders})'

        batch = []
        row_count = 0

        for record in reader:
            if not record or all(not value.strip() for value in record):
                continue

            if len(record) != len(columns):
                raise ValueError(f"{filename}: incorrect field count near "
                                 f"line {reader.line_num}.")

            # Empty fields become SQL NULL. Nonempty text stays unchanged.
            batch.append([value if value != "" else None
                          for value in record])
            row_count += 1

            if len(batch) >= BATCH_SIZE:
                connection.executemany(insert_sql, batch)
                batch.clear()

        if batch:
            connection.executemany(insert_sql, batch)

    if row_count == 0:
        raise ValueError(f"{filename}: no populated records.")

    return row_count


def create_indexes(connection):
    # Index keys used in integrity checks and analytical joins
    indexed_columns = {"raw_customers": ["customer_id", "customer_unique_id"],
                       "raw_orders": ["order_id", "customer_id"],
                       "raw_items": ["order_id", "product_id", "seller_id"],
                       "raw_payments": ["order_id"],
                       "raw_reviews": ["order_id", "review_id"],
                       "raw_products": ["product_id", "product_category_name"],
                       "raw_sellers": ["seller_id"],
                       "raw_categories": ["product_category_name"],
                       "raw_geolocation": ["geolocation_zip_code_prefix"]}

    for table, columns in indexed_columns.items():
        for column in columns:
            connection.execute(f'CREATE INDEX "idx_{table}_{column}" '
                               f'ON "{table}" ("{column}")')


def validate_loaded_data(connection):
    # Recheck identifiers and relationships in the actual loaded data
    for table, columns in UNIQUE_KEYS.items():
        result = check_unique_key(connection, f"raw_{table}", columns)
        if not result["passed"]:
            raise ValueError(f"Unique-key validation failed for {table}: {result}")

    for child, child_key, parent, parent_key, severity in RELATIONSHIPS:
        result = check_relationship(connection,
                                    f"raw_{child}",
                                    child_key,
                                    f"raw_{parent}",
                                    parent_key)

        if not result["passed"] and severity == "error":
            raise ValueError(f"Relationship failed: {child}.{child_key} "
                             f"-> {parent}.{parent_key}: {result}")

    # Restrict casting to known valid score values.
    invalid_scores = connection.execute(
        """
        SELECT COUNT(*)
        FROM raw_reviews
        WHERE review_score IS NULL
           OR TRIM(review_score) NOT IN ('1', '2', '3', '4', '5')
        """
    ).fetchone()[0]

    if invalid_scores:
        raise ValueError(f"Found {invalid_scores} missing or invalid review scores.")


def create_views(connection):
    # Create views with explicitly defined product and review rules
    connection.executescript(
        """
        CREATE VIEW dim_products AS
        SELECT
            p.product_id,
            p.product_category_name AS category_original,
            CASE
                WHEN p.product_category_name IS NULL
                  OR TRIM(p.product_category_name) = ''
                    THEN 'Uncategorised'
                WHEN c.product_category_name_english IS NULL
                  OR TRIM(c.product_category_name_english) = ''
                    THEN 'Untranslated: ' || p.product_category_name
                ELSE c.product_category_name_english
            END AS category_label,
            CASE
                WHEN p.product_category_name IS NULL
                  OR TRIM(p.product_category_name) = ''
                    THEN 'missing_category'
                WHEN c.product_category_name_english IS NULL
                  OR TRIM(c.product_category_name_english) = ''
                    THEN 'missing_translation'
                ELSE 'translated'
            END AS category_status
        FROM raw_products AS p
        LEFT JOIN raw_categories AS c
            ON p.product_category_name = c.product_category_name;

        CREATE VIEW order_reviews AS
        SELECT
            order_id,
            COUNT(*) AS review_record_count,
            AVG(CAST(TRIM(review_score) AS INTEGER)) AS average_review_score,
            MIN(CAST(TRIM(review_score) AS INTEGER)) AS minimum_review_score,
            MAX(CAST(TRIM(review_score) AS INTEGER)) AS maximum_review_score
        FROM raw_reviews
        GROUP BY order_id;
        """
    )

    product_count = connection.execute("SELECT COUNT(*) FROM dim_products").fetchone()[0]

    source_count = connection.execute("SELECT COUNT(*) FROM raw_products").fetchone()[0]

    if product_count != source_count:
        raise ValueError("Product view changed the source product count.")

    duplicate_orders = connection.execute(
        """
        SELECT COUNT(*)
        FROM (
            SELECT order_id
            FROM order_reviews
            GROUP BY order_id
            HAVING COUNT(*) > 1
        )
        """
    ).fetchone()[0]

    if duplicate_orders:
        raise ValueError("Review view contains repeated order IDs.")


def build_database(path):
    # Build all tables, validate them, and record source fingerprints
    source_metadata = []

    with closing(sqlite3.connect(path)) as connection:
        for filename, table in SOURCE_TABLES.items():
            count = load_csv(connection, filename, table)

            source_metadata.append({"filename": filename,
                                    "table": table,
                                    "rows": count,
                                    "sha256": calculate_sha256(RAW_DATA_DIR / filename)})

            print(f"LOADED  {table}: {count:,} rows")

        create_indexes(connection)
        validate_loaded_data(connection)

        # Commit raw tables before executescript creates the views.
        # Everything remains in the temporary database until publication.
        connection.commit()
        create_views(connection)

        connection.execute(
            """
            CREATE TABLE build_metadata (
                generated_at_utc TEXT NOT NULL,
                source_metadata_json TEXT NOT NULL,
                review_policy TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO build_metadata VALUES (?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(),
             json.dumps(source_metadata, sort_keys=True),
             "Preserve source records; average scores per order.",
            ),
        )
        connection.commit()


def main():
    # Publish the new database only after the complete build succeeds
    DATABASE_DIR.mkdir(parents=True, exist_ok=True)

    descriptor, temporary_name = tempfile.mkstemp(prefix="retail_build_",
                                                  suffix=".sqlite",
                                                  dir=DATABASE_DIR)
    
    os.close(descriptor)
    temporary_path = Path(temporary_name)

    try:
        build_database(temporary_path)

        # Connections are closed before replacement, including on Windows.
        # Reruns replace the database instead of appending duplicate rows.
        os.replace(temporary_path, DATABASE_PATH)

    except (OSError, UnicodeError, csv.Error, ValueError, sqlite3.Error) as error:
        print(f"\nBuild failed: {error}")
        print("Any previously published database remains unchanged.")
        return 1

    finally:
        if temporary_path.exists():
            temporary_path.unlink()

    print(f"\nDatabase saved to: {DATABASE_PATH}")
    print("Created nine source tables and two analytical views.")
    print("Numeric, date and sales-metric modelling comes next.")
    return 0


if __name__ == "__main__":
    sys.exit(main())