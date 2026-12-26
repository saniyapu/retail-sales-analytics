# Retail Sales & Customer Analytics

An analytics project using Python, SQL, SQLite and Power BI to
analyse sales, customer purchasing behaviour, product categories
and delivery performance.

## View the dashboard

- [View the PDF report](reports/retail_sales_analytics.pdf)
- [Download the Power BI dashboard](reports/retail_sales_analytics.pbix)

The PDF can be viewed without Power BI. The PBIX requires
Power BI Desktop for interactive exploration.

## Business questions

- How do merchandise sales change over time?
- Which customer states and product categories contribute the most sales?
- How many customers make repeat purchases?
- How often do delivered orders arrive late?
- How do review scores differ between late and on-time deliveries?

## Dataset

Source: Olist Brazilian E-Commerce Public Dataset.

https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce

The source contains nine related CSV files covering orders,
customers, items, payments, reviews, products, sellers,
geolocation and category translations.

This is historical Brazilian marketplace data. Monetary values
are in Brazilian reais (BRL).

The source dataset was provided by Olist and is licensed under
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).

The included Power BI dashboard, PDF, and data-derived reports contain
transformations and analysis of this dataset and are shared under
CC BY-NC-SA 4.0. Changes include data validation, aggregation,
analytical modelling, and visualisation.

Raw source CSVs, generated reporting CSVs, and the SQLite database
are not included in this repository. Download the source dataset
and run the pipeline to reproduce them.

## Tools

- Python: inspection, validation, transformation and CSV exports
- SQLite and SQL: relational storage and analytical modelling
- Power Query: explicit data types and report preparation
- DAX: filter-aware business metrics
- Power BI Desktop: interactive reporting
- PDF: static report for readers without Power BI

## Project structure

- src/: Python pipeline scripts
- data/raw/: downloaded source CSV files
- data/warehouse/: generated SQLite database
- data/processed/: generated reporting CSV files
- reports/: validation reports, business summary, PBIX and PDF

## Data pipeline

1. Inspect the nine source files.
2. Validate unique keys and relationships.
3. Profile category and review exceptions.
4. Load source tables into SQLite.
5. Build clean tables and an order-level analytical fact table.
6. Export business reporting datasets.
7. Export item-level data for product-category analysis.
8. Refresh the Power BI report.

Item and payment records are aggregated separately before joining
to orders, preventing duplicate counting from one-to-many joins.

Money is modelled as integer cents in the analytical database.

## Run locally on Windows

### Requirements

- Python 3
- Power BI Desktop for opening and editing the PBIX report

The Python pipeline uses the standard library and requires no
third-party Python packages.

### Prepare the data

Download and extract the dataset from the source page.

Place these files directly inside data/raw/:

- olist_customers_dataset.csv
- olist_orders_dataset.csv
- olist_order_items_dataset.csv
- olist_order_payments_dataset.csv
- olist_order_reviews_dataset.csv
- olist_products_dataset.csv
- olist_sellers_dataset.csv
- olist_geolocation_dataset.csv
- product_category_name_translation.csv

### Run the scripts

Open PowerShell in the project root and run these commands in order.
Stop and investigate if a script fails.

    python src/inspect_data.py
    python src/validate_data.py
    python src/profile_exceptions.py
    python src/build_database.py
    python src/build_analytics.py
    python src/export_reports.py
    python src/export_order_items.py

Alternatively, run the complete pipeline with:

    python src/run_pipeline.py

The runner stops if any script fails.

### Open the dashboard

Open reports/retail_sales_analytics.pbix in Power BI Desktop.

If the project has moved to a different folder or computer, update
the file paths in the Orders and OrderItems Power Query queries
to point to the CSV files in data/processed/.

Select Home > Refresh, wait for completion, and save the report.

Power BI refresh reads the exported CSV files. It does not run
the Python pipeline automatically.

## Report pages

- Validation
- Sales Overview
- Customer Insights
- Delivery Insights
- Product Insights
- Key Findings

The PDF is a static snapshot. It does not support slicers,
tooltips or scrolling through tables.

## Metric definitions

### Merchandise sales

Sum of item prices for delivered orders, excluding freight.
This measures merchandise value, not platform revenue or profit.

### Average order value

Delivered merchandise sales divided by delivered orders.

### Purchasing customers

Distinct customer_unique_id values with delivered orders.

### Repeat purchasers

Customers with at least two delivered orders within the
current filter context.

### Repeat purchase rate

Repeat purchasers divided by purchasing customers.

This is an observed repeat-purchase measure, not a cohort
retention rate.

### Late delivery rate

Late delivered orders divided by delivered orders with valid
delivery-timing information.

Lateness compares the actual and estimated delivery calendar dates.

### Average review score

Review scores are first averaged within each order, then averaged
across reviewed orders. Each reviewed order receives equal weight.

## Data-handling decisions

- Retain missing and untranslated product categories using
  explicit category labels.
- Do not deduplicate reviews solely by review_id, because some
  review IDs appear across different orders.
- Preserve multiple distinct review records and aggregate per order.
- Exclude unknown delivery timing from the late-rate denominator.
- Retain payment reconciliation differences for investigation.
  Do not automatically classify them as losses or incorrect records.

## Validated full-dataset results

| Metric | Result |
|---|---:|
| All orders | 99,441 |
| Delivered orders | 96,478 |
| Delivered merchandise sales | BRL 13,221,498.11 |
| Average order value | BRL 137.04 |
| Purchasing customers | 93,358 |
| Repeat purchasers | 2,801 |
| Repeat purchase rate | 3.00% |
| Delivered orders with known timing | 96,470 |
| Late orders | 6,534 |
| Late delivery rate | 6.77% |
| Average review score: late orders | 2.272 |
| Average review score: on-time orders | 4.291 |

These values describe the full dataset and change under
interactive report filters.

## Validation performed

- Source structure, row counts and required columns
- Required unique keys and foreign-key relationships
- Order count preservation during analytical modelling
- Merchandise, freight and payment total preservation
- Item-export row count and monetary reconciliation
- Power BI headline totals against Python exports
- Date-filter propagation from Dates through Orders to OrderItems
- Delivery chart tooltip counts
- Report refresh followed by headline-total checks

## Findings and recommendations

Late deliveries are associated with lower review scores.
Investigate delays by seller, customer region and purchase month.

Only 3.00% of observed purchasing customers made repeat purchases.
Test targeted repeat-purchase campaigns and evaluate incremental
results rather than assuming a campaign will improve retention.

## Limitations

- Historical marketplace data does not represent the current market.
- Delivered-order purchase dates span September 2016 to August 2018.
- 2016 and 2018 are partial years, so annual totals are not directly
  comparable as full-year performance.
- Customers have different observation periods.
- Monthly distinct customer counts must not be summed to calculate
  distinct customers across the entire period.
- State-level customer counts can overlap if a customer purchased
  using addresses in different states.
- Review comparisons show association, not causation.
- The project runs locally; cloud deployment, scheduled refresh
  and CI/CD have not been implemented.