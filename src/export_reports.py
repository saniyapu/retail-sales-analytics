"""Export analytical tables for business analysis and Power BI."""

import csv
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from build_database import DATABASE_PATH
from inspect_data import PROJECT_ROOT


EXPORT_DIR = PROJECT_ROOT / "data" / "processed"
SUMMARY_PATH = PROJECT_ROOT / "reports" / "business_summary.json"

QUERIES = {"orders": """
        SELECT
            order_id,
            customer_unique_id,
            customer_state,
            order_status,
            purchase_timestamp,
            purchase_month,
            delivered_timestamp,
            estimated_timestamp,
            item_count,
            merchandise_cents,
            freight_cents,
            payment_cents,
            review_record_count,
            average_review_score,
            is_late,
            delivery_days
        FROM fact_orders
        ORDER BY purchase_timestamp, order_id
    """,
    "monthly_sales": """
        SELECT *
        FROM monthly_sales
        ORDER BY purchase_month
    """,
    "state_performance": """
        SELECT
            customer_state,
            COUNT(*) AS delivered_orders,
            SUM(merchandise_cents) AS merchandise_cents,
            ROUND(SUM(merchandise_cents) / 100.0, 2)
                AS merchandise_sales_brl,
            ROUND(AVG(merchandise_cents) / 100.0, 2)
                AS average_order_value_brl,
            COUNT(is_late) AS known_delivery_orders,
            COALESCE(SUM(is_late), 0) AS late_orders,
            ROUND(
                100.0 * SUM(is_late) / NULLIF(COUNT(is_late), 0),
                2
            ) AS late_delivery_pct,
            COUNT(average_review_score) AS reviewed_orders,
            ROUND(AVG(average_review_score), 3)
                AS average_order_review_score
        FROM fact_orders
        WHERE order_status = 'delivered'
        GROUP BY customer_state
        ORDER BY merchandise_cents DESC, customer_state
    """,
    "category_performance": """
        SELECT
            p.category_label,
            p.category_status,
            COUNT(*) AS items_sold,
            COUNT(DISTINCT i.order_id) AS orders_containing_category,
            SUM(i.price_cents) AS merchandise_cents,
            ROUND(SUM(i.price_cents) / 100.0, 2)
                AS merchandise_sales_brl,
            SUM(i.freight_cents) AS freight_cents
        FROM clean_items AS i
        JOIN raw_items AS source
            ON i.order_id = source.order_id
           AND i.order_item_id = CAST(source.order_item_id AS INTEGER)
        JOIN dim_products AS p
            ON source.product_id = p.product_id
        JOIN fact_orders AS o
            ON i.order_id = o.order_id
        WHERE o.order_status = 'delivered'
        GROUP BY p.category_label, p.category_status
        ORDER BY merchandise_cents DESC, p.category_label
    """,
    "customer_purchases": """
        SELECT
            customer_unique_id,
            COUNT(*) AS delivered_orders,
            SUM(merchandise_cents) AS merchandise_cents,
            MIN(purchase_timestamp) AS first_delivered_purchase,
            MAX(purchase_timestamp) AS last_delivered_purchase,
            CASE WHEN COUNT(*) > 1 THEN 1 ELSE 0 END
                AS is_repeat_purchaser
        FROM fact_orders
        WHERE order_status = 'delivered'
        GROUP BY customer_unique_id
        ORDER BY merchandise_cents DESC, customer_unique_id
    """,
    "delivery_review_comparison": """
        SELECT
            CASE
                WHEN is_late = 1 THEN 'Late'
                WHEN is_late = 0 THEN 'On time'
                ELSE 'Unknown delivery timing'
            END AS delivery_group,
            COUNT(*) AS delivered_orders,
            COUNT(average_review_score) AS reviewed_orders,
            ROUND(AVG(average_review_score), 3)
                AS average_order_review_score,
            ROUND(AVG(delivery_days), 3) AS average_delivery_days
        FROM fact_orders
        WHERE order_status = 'delivered'
        GROUP BY
            CASE
                WHEN is_late = 1 THEN 'Late'
                WHEN is_late = 0 THEN 'On time'
                ELSE 'Unknown delivery timing'
            END
        ORDER BY delivery_group
    """,
    "payment_reconciliation": """
        WITH differences AS (
            SELECT
                order_status,
                item_count,
                payment_record_count,
                payment_cents - merchandise_cents - freight_cents
                    AS difference_cents
            FROM fact_orders
        )
        SELECT
            order_status,
            CASE
                WHEN ABS(difference_cents) <= 1
                    THEN 'Within one-cent tolerance'
                WHEN item_count = 0
                    THEN 'Difference with no item records'
                WHEN payment_record_count = 0
                    THEN 'Difference with no payment records'
                WHEN difference_cents > 0
                    THEN 'Payments exceed merchandise plus freight'
                ELSE 'Payments below merchandise plus freight'
            END AS reconciliation_group,
            COUNT(*) AS orders,
            SUM(difference_cents) AS net_difference_cents,
            SUM(ABS(difference_cents)) AS absolute_difference_cents
        FROM differences
        GROUP BY order_status, reconciliation_group
        ORDER BY order_status, reconciliation_group
    """
}


def export_query(connection, name, sql):
    # Stream one query result to CSV, including column headers
    path = EXPORT_DIR / f"{name}.csv"
    cursor = connection.execute(sql)
    columns = [description[0] for description in cursor.description]
    row_count = 0

    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(columns)

        while True:
            rows = cursor.fetchmany(5000)
            if not rows:
                break

            writer.writerows(rows)
            row_count += len(rows)

    print(f"EXPORTED  {name}.csv: {row_count:,} rows")
    return row_count


def query_records(connection, sql):
    # Return a small result set as dictionaries for the summary report
    cursor = connection.execute(sql)
    columns = [description[0] for description in cursor.description]

    return [dict(zip(columns, row))
            for row in cursor.fetchall()]


def create_summary(connection):
    # Calculate headline metrics with explicit denominators
    sales = query_records(connection,
        """
        SELECT
            COUNT(*) AS delivered_orders,
            SUM(merchandise_cents) AS merchandise_cents,
            ROUND(SUM(merchandise_cents) / 100.0, 2)
                AS merchandise_sales_brl,
            ROUND(AVG(merchandise_cents) / 100.0, 2)
                AS average_order_value_brl,
            MIN(purchase_timestamp) AS first_delivered_purchase,
            MAX(purchase_timestamp) AS last_delivered_purchase,
            COUNT(is_late) AS known_delivery_orders,
            COALESCE(SUM(is_late), 0) AS late_orders,
            ROUND(
                100.0 * SUM(is_late) / NULLIF(COUNT(is_late), 0),
                2
            ) AS late_delivery_pct
        FROM fact_orders
        WHERE order_status = 'delivered'
        """)[0]

    customers = query_records(connection,
        """
        WITH purchases AS (
            SELECT customer_unique_id, COUNT(*) AS order_count
            FROM fact_orders
            WHERE order_status = 'delivered'
            GROUP BY customer_unique_id
        )
        SELECT
            COUNT(*) AS purchasing_customers,
            COALESCE(SUM(order_count > 1), 0) AS repeat_purchasers,
            ROUND(
                100.0 * SUM(order_count > 1) / NULLIF(COUNT(*), 0),
                2
            ) AS repeat_purchase_pct
        FROM purchases
        """)[0]

    category_rows = query_records(connection, QUERIES["category_performance"])

    category_total = sum(row["merchandise_cents"] for row in category_rows)

    if category_total != sales["merchandise_cents"]:
        raise ValueError("Category sales do not reconcile to delivered merchandise sales.")

    return {"generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "currency": "BRL",
            "sales_scope": "Delivered orders; merchandise excludes freight.",
            "sales": sales,
            "customers": customers,
            "category_sales_reconciled": True,
            "top_five_categories": category_rows[:5],
            "delivery_review_comparison": query_records(connection, QUERIES["delivery_review_comparison"]),
            "payment_reconciliation": query_records(connection, QUERIES["payment_reconciliation"]),
            "interpretation_notes": ["Repeat purchasing is measured within this historical dataset.",
                                     "Monthly coverage can be incomplete at dataset boundaries.",
                                     "Category order counts are not additive across categories.",
                                     "Review comparisons describe associations, not causal effects.",
                                     "Payment differences require investigation, not automatic deletion.",
                                     "CSV empty numeric fields represent missing values, not zero."]}


def main():
    if not DATABASE_PATH.is_file():
        print("Database not found. Run the database and analytics builds first.")
        return 1

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)

    try:
        uri = DATABASE_PATH.resolve().as_uri() + "?mode=ro"

        with closing(sqlite3.connect(uri, uri=True)) as connection:
            # Read all outputs from one consistent database snapshot.
            connection.execute("BEGIN")
            summary = create_summary(connection)

            exported_rows = {}

            for name, sql in QUERIES.items():
                exported_rows[name] = export_query(connection, name, sql)

            summary["exported_rows"] = exported_rows
            connection.rollback()

        SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        SUMMARY_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Export failed: {error}")
        print("Exports may be incomplete. Resolve the issue and rerun.")
        return 1

    print("\nHEADLINE METRICS")
    print(json.dumps(summary["sales"], indent=2))
    print(json.dumps(summary["customers"], indent=2))

    print("\nDELIVERY AND REVIEWS")
    print(json.dumps(summary["delivery_review_comparison"], indent=2))

    print("\nPAYMENT RECONCILIATION")
    print(json.dumps(summary["payment_reconciliation"], indent=2))

    print(f"\nCSV exports: {EXPORT_DIR}")
    print(f"Business summary: {SUMMARY_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())