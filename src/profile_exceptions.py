"""Investigate category and review exceptions without modifying raw data."""

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from inspect_data import PROJECT_ROOT, RAW_DATA_DIR


REPORT_PATH = PROJECT_ROOT / "reports" / "exception_profile.json"

def read_rows(filename, required_columns):
    # Yield CSV records after checking required columns
    path = RAW_DATA_DIR / filename

    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        missing = set(required_columns) - set(reader.fieldnames or [])

        if missing:
            raise ValueError(f"{filename}: missing required columns {sorted(missing)}")

        for row in reader:
            if None in row:
                raise ValueError(f"{filename}: extra fields near line {reader.line_num}")
            yield row


def profile_categories():
    # Identify missing categories and untranslated category values
    translations = {}

    for row in read_rows("product_category_name_translation.csv", ["product_category_name", "product_category_name_english"]):
        category = row["product_category_name"].strip()
        english = row["product_category_name_english"].strip()

        if category in translations:
            raise ValueError(f"Duplicate translation key: {category}")

        translations[category] = english

    missing_categories = 0
    untranslated = Counter()
    empty_translations = Counter()
    total_products = 0

    for row in read_rows("olist_products_dataset.csv", ["product_id", "product_category_name"]):
        total_products += 1
        category = row["product_category_name"].strip()

        if not category:
            missing_categories += 1
        elif category not in translations:
            untranslated[category] += 1
        elif not translations[category]:
            empty_translations[category] += 1

    return {"total_products": total_products,
            "products_missing_category": missing_categories,
            "products_without_translation": sum(untranslated.values()),
            "untranslated_categories": dict(sorted(untranslated.items())),
            "products_with_empty_translation": sum(empty_translations.values()),
            "empty_translation_categories": dict(sorted(empty_translations.items()))}


def profile_reviews():
    # Separate exact duplicate records from repeated identifiers
    review_ids = Counter()
    orders = Counter()
    id_to_orders = {}
    seen_records = set()

    total_rows = 0
    exact_duplicates = 0
    missing_review_ids = 0
    missing_order_ids = 0
    invalid_scores = 0
    retained_rows = 0

    for row in read_rows("olist_order_reviews_dataset.csv", ["review_id", "order_id", "review_score"]):
        total_rows += 1

        # Comparing all source fields, including comments and timestamps
        fingerprint = tuple(sorted(row.items()))

        if fingerprint in seen_records:
            exact_duplicates += 1
            continue

        seen_records.add(fingerprint)
        retained_rows += 1

        review_id = row["review_id"].strip()
        order_id = row["order_id"].strip()
        score_text = row["review_score"].strip()

        if review_id:
            review_ids[review_id] += 1
        else:
            missing_review_ids += 1

        if order_id:
            orders[order_id] += 1
        else:
            missing_order_ids += 1

        if review_id and order_id:
            id_to_orders.setdefault(review_id, set()).add(order_id)

        try:
            score = int(score_text)
            if not 1 <= score <= 5:
                invalid_scores += 1
        except ValueError:
            invalid_scores += 1

    repeated_ids = {key: count
                    for key, count in review_ids.items()
                    if count > 1}

    multi_review_orders = {key: count
                           for key, count in orders.items()
                           if count > 1}

    shared_ids = {key: sorted(order_ids)
                  for key, order_ids in id_to_orders.items()
                  if len(order_ids) > 1}

    return {"source_rows": total_rows,
            "exact_duplicate_rows": exact_duplicates,
            "rows_after_exact_deduplication": retained_rows,
            "missing_review_ids": missing_review_ids,
            "missing_order_ids": missing_order_ids,
            "invalid_score_rows": invalid_scores,
            "distinct_review_ids": len(review_ids),
            "repeated_review_id_count": len(repeated_ids),
            "review_ids_shared_across_orders": len(shared_ids),
            "distinct_orders_with_reviews": len(orders),
            "orders_with_multiple_review_records": len(multi_review_orders),
            "maximum_review_records_per_order": max(orders.values(), default=0),
            "repeated_review_id_examples": dict(sorted(repeated_ids.items())[:5]),
            "multiple_review_order_examples": dict(sorted(multi_review_orders.items())[:5]),
            "shared_review_id_examples": dict(sorted(shared_ids.items())[:5])}


def main():
    # Save exception counts and examples for modelling decisions
    try:
        categories = profile_categories()
        reviews = profile_reviews()
    except (OSError, UnicodeError, csv.Error, ValueError, AttributeError) as error:
        print(f"Exception profiling failed: {error}")
        print("No new exception report was saved.")
        return 1

    report = {"generated_at_utc": datetime.now(timezone.utc).isoformat(),
              "categories": categories,
              "reviews": reviews}

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("CATEGORY EXCEPTIONS")
    print(json.dumps(categories, indent=2))

    print("\nREVIEW EXCEPTIONS")
    print(json.dumps(reviews, indent=2))

    print(f"\nReport saved to: {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())