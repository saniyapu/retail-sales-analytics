"""Create validated monetary tables and an order-level analytics model."""

import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from build_database import DATABASE_PATH
from inspect_data import PROJECT_ROOT


REPORT_PATH = PROJECT_ROOT / "reports" / "analytics_build.json"
BATCH_SIZE = 5000


def to_cents(value):
    # Convert a nonnegative BRL amount to exact integer cents
    if value is None or not str(value).strip():
        raise ValueError("Missing monetary value.")

    try:
        amount = Decimal(str(value).strip())

        if not amount.is_finite() or amount < 0:
            raise ValueError(f"Invalid monetary value: {value!r}")

        rounded = amount.quantize(Decimal("0.01"))

        if amount != rounded:
            raise ValueError(f"More than two decimal places: {value!r}")

        cents = int(amount * 100)

        if cents > 9_223_372_036_854_775_807:
            raise ValueError("Monetary value exceeds SQLite integer capacity.")

        return cents

    except InvalidOperation as error:
        raise ValueError(f"Invalid monetary value: {value!r}") from error


def parse_timestamp(value, required=False):
    # Validating source-local timestamps without assuming they represent UTC
    if value is None or not str(value).strip():
        if required:
            raise ValueError("Missing purchase timestamp.")
        return None

    parsed = datetime.strptime(str(value).strip(), "%Y-%m-%d %H:%M:%S")
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def insert_batches(connection, sql, rows):
    # Insert transformed records without materializing the whole dataset
    batch = []

    for row in rows:
        batch.append(row)

        if len(batch) >= BATCH_SIZE:
            connection.executemany(sql, batch)
            batch.clear()

    if batch:
        connection.executemany(sql, batch)


def create_clean_tables(connection):
    # Rebuild typed fields inside the caller's transaction
    connection.execute("DROP VIEW IF EXISTS monthly_sales")
    connection.execute("DROP TABLE IF EXISTS fact_orders")
    connection.execute("DROP TABLE IF EXISTS clean_items")
    connection.execute("DROP TABLE IF EXISTS clean_payments")
    connection.execute("DROP TABLE IF EXISTS clean_orders")

    connection.execute(
        """
        CREATE TABLE clean_items (
            order_id TEXT NOT NULL,
            order_item_id INTEGER NOT NULL CHECK(order_item_id > 0),
            price_cents INTEGER NOT NULL CHECK(price_cents >= 0),
            freight_cents INTEGER NOT NULL CHECK(freight_cents >= 0),
            PRIMARY KEY (order_id, order_item_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE clean_payments (
            order_id TEXT NOT NULL,
            payment_sequential INTEGER NOT NULL
                CHECK(payment_sequential > 0),
            payment_cents INTEGER NOT NULL CHECK(payment_cents >= 0),
            PRIMARY KEY (order_id, payment_sequential)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE clean_orders (
            order_id TEXT PRIMARY KEY NOT NULL,
            customer_id TEXT NOT NULL,
            order_status TEXT NOT NULL,
            purchase_timestamp TEXT NOT NULL,
            delivered_timestamp TEXT,
            estimated_timestamp TEXT
        )
        """
    )

    item_rows = connection.execute(
        """
        SELECT order_id, order_item_id, price, freight_value
        FROM raw_items
        """
    )

    insert_batches(
        connection,
        "INSERT INTO clean_items VALUES (?, ?, ?, ?)",
        (
            (row[0],
             int(row[1]),
             to_cents(row[2]),
             to_cents(row[3]))
            for row in item_rows))

    payment_rows = connection.execute(
        """
        SELECT order_id, payment_sequential, payment_value
        FROM raw_payments
        """
    )

    insert_batches(
        connection,
        "INSERT INTO clean_payments VALUES (?, ?, ?)",
        ((row[0], int(row[1]), to_cents(row[2]))
         for row in payment_rows))

    order_rows = connection.execute(
        """
        SELECT
            order_id,
            customer_id,
            order_status,
            order_purchase_timestamp,
            order_delivered_customer_date,
            order_estimated_delivery_date
        FROM raw_orders
        """
    )

    insert_batches(
        connection,
        "INSERT INTO clean_orders VALUES (?, ?, ?, ?, ?, ?)",
        (
            (row[0],
             row[1],
             row[2],
             parse_timestamp(row[3], required=True),
             parse_timestamp(row[4]),
             parse_timestamp(row[5]))
            for row in order_rows))


def create_order_fact(connection):
    # Aggregate child tables before joining to preserve one row per order
    connection.execute(
        """
        CREATE TABLE fact_orders AS
        WITH item_totals AS (
            SELECT
                order_id,
                COUNT(*) AS item_count,
                SUM(price_cents) AS merchandise_cents,
                SUM(freight_cents) AS freight_cents
            FROM clean_items
            GROUP BY order_id
        ),
        payment_totals AS (
            SELECT
                order_id,
                COUNT(*) AS payment_record_count,
                SUM(payment_cents) AS payment_cents
            FROM clean_payments
            GROUP BY order_id
        )
        SELECT
            o.order_id,
            o.customer_id,
            c.customer_unique_id,
            c.customer_state,
            c.customer_city,
            o.order_status,
            o.purchase_timestamp,
            SUBSTR(o.purchase_timestamp, 1, 7) AS purchase_month,
            o.delivered_timestamp,
            o.estimated_timestamp,
            COALESCE(i.item_count, 0) AS item_count,
            COALESCE(i.merchandise_cents, 0) AS merchandise_cents,
            COALESCE(i.freight_cents, 0) AS freight_cents,
            COALESCE(p.payment_record_count, 0) AS payment_record_count,
            COALESCE(p.payment_cents, 0) AS payment_cents,
            COALESCE(r.review_record_count, 0) AS review_record_count,
            r.average_review_score,
            CASE
                WHEN o.delivered_timestamp < o.purchase_timestamp
                  OR o.estimated_timestamp < o.purchase_timestamp
                    THEN 1
                ELSE 0
            END AS chronology_exception,
            CASE
                WHEN o.order_status = 'delivered'
                 AND o.delivered_timestamp IS NOT NULL
                 AND o.estimated_timestamp IS NOT NULL
                 AND o.delivered_timestamp >= o.purchase_timestamp
                 AND o.estimated_timestamp >= o.purchase_timestamp
                THEN CASE
                    WHEN DATE(o.delivered_timestamp)
                       > DATE(o.estimated_timestamp) THEN 1
                    ELSE 0
                END
            END AS is_late,
            CASE
                WHEN o.order_status = 'delivered'
                 AND o.delivered_timestamp >= o.purchase_timestamp
                THEN JULIANDAY(o.delivered_timestamp)
                   - JULIANDAY(o.purchase_timestamp)
            END AS delivery_days
        FROM clean_orders AS o
        JOIN raw_customers AS c
            ON o.customer_id = c.customer_id
        LEFT JOIN item_totals AS i
            ON o.order_id = i.order_id
        LEFT JOIN payment_totals AS p
            ON o.order_id = p.order_id
        LEFT JOIN order_reviews AS r
            ON o.order_id = r.order_id
        """
    )

    connection.execute(
        "CREATE UNIQUE INDEX fact_orders_order_idx ON fact_orders(order_id)"
    )
    connection.execute(
        """
        CREATE INDEX fact_orders_customer_idx
        ON fact_orders(customer_unique_id)
        """
    )
    connection.execute(
        """
        CREATE INDEX fact_orders_month_idx
        ON fact_orders(purchase_month)
        """
    )

    connection.execute(
        """
        CREATE VIEW monthly_sales AS
        SELECT
            purchase_month,
            COUNT(*) AS delivered_orders,
            SUM(merchandise_cents) AS merchandise_cents,
            SUM(freight_cents) AS freight_cents,
            ROUND(SUM(merchandise_cents) / 100.0, 2)
                AS merchandise_sales_brl,
            ROUND(AVG(merchandise_cents) / 100.0, 2)
                AS average_order_value_brl,
            COUNT(is_late) AS known_delivery_orders,
            COALESCE(SUM(is_late), 0) AS late_orders,
            ROUND(
                100.0 * SUM(is_late) / NULLIF(COUNT(is_late), 0),
                2
            ) AS late_delivery_pct
        FROM fact_orders
        WHERE order_status = 'delivered'
        GROUP BY purchase_month
        """
    )


def scalar(connection, sql):
    # Return a single SQL result
    return connection.execute(sql).fetchone()[0]


def verify_model(connection):
    # Fail if joins have lost orders or inflated monetary totals
    checks = {"order_count_preserved": 
              (scalar(connection, "SELECT COUNT(*) FROM raw_orders") 
               == scalar(connection, "SELECT COUNT(*) FROM fact_orders")),
              "merchandise_total_preserved": 
              (scalar(connection, "SELECT COALESCE(SUM(price_cents), 0) FROM clean_items") 
               == scalar(connection, "SELECT COALESCE(SUM(merchandise_cents), 0) FROM fact_orders",)),
              "freight_total_preserved": 
              (scalar(connection, "SELECT COALESCE(SUM(freight_cents), 0) FROM clean_items") 
               == scalar(connection, "SELECT COALESCE(SUM(freight_cents), 0) FROM fact_orders",)),
              "payment_total_preserved": 
              (scalar(connection, "SELECT COALESCE(SUM(payment_cents), 0) FROM clean_payments") 
               == scalar(connection, "SELECT COALESCE(SUM(payment_cents), 0) FROM fact_orders",)),}

    if not all(checks.values()):
        raise ValueError(f"Analytical model checks failed: {checks}")

    return checks


def create_report(connection, checks):
    # Report descriptive results and exceptions without hiding them
    status_counts = dict(
        connection.execute(
            """
            SELECT order_status, COUNT(*)
            FROM fact_orders
            GROUP BY order_status
            ORDER BY order_status
            """
        ).fetchall()
    )

    delivered = connection.execute(
        """
        SELECT
            COUNT(*),
            ROUND(COALESCE(SUM(merchandise_cents), 0) / 100.0, 2),
            COUNT(DISTINCT customer_unique_id),
            COUNT(is_late),
            COALESCE(SUM(is_late), 0)
        FROM fact_orders
        WHERE order_status = 'delivered'
        """
    ).fetchone()

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "order_status_counts": status_counts,
        "delivered_summary": {"orders": delivered[0],
                              "merchandise_sales_brl": delivered[1],
                              "purchasing_customers": delivered[2],
                              "known_delivery_orders": delivered[3],
                              "late_orders": delivered[4]},
        "exceptions": {"chronology_exception_orders": scalar(connection,
                """
                SELECT COUNT(*) FROM fact_orders
                WHERE chronology_exception = 1
                """),
            "delivered_without_valid_lateness_measure": scalar(connection,
                """
                SELECT COUNT(*) FROM fact_orders
                WHERE order_status = 'delivered' AND is_late IS NULL
                """),
            "delivered_without_items": scalar(connection,
                """
                SELECT COUNT(*) FROM fact_orders
                WHERE order_status = 'delivered' AND item_count = 0
                """),
            "payment_reconciliation_exceptions_all_statuses": scalar(connection,
                """
                SELECT COUNT(*) FROM fact_orders
                WHERE ABS(
                    payment_cents - merchandise_cents - freight_cents
                ) > 1
                """),
        },
    }


def main():
    if not DATABASE_PATH.is_file():
        print("Database not found. Run build_database.py first.")
        return 1

    try:
        with closing(sqlite3.connect(DATABASE_PATH)) as connection:
            # Transactional DDL preserves the previous model if this fails.
            connection.execute("BEGIN IMMEDIATE")

            try:
                create_clean_tables(connection)
                create_order_fact(connection)
                checks = verify_model(connection)
                report = create_report(connection, checks)
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    except (sqlite3.Error, ValueError, TypeError, OverflowError) as error:
        print(f"Analytics build failed: {error}")
        print("Changes were rolled back.")
        return 1

    print(json.dumps(report, indent=2))

    try:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"\nDatabase model saved, but report writing failed: {error}")
        return 1

    print(f"\nReport saved to: {REPORT_PATH}")
    print("Created clean_items, clean_payments, clean_orders and fact_orders.")
    print("Created monthly_sales view.")
    return 0

if __name__ == "__main__":
    sys.exit(main())