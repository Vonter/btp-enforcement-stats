# btp-enforcement-stats

Tidy datasets from the enforcement statistics dashboards published
by the [Bengaluru Traffic Police (BTP)](https://btp.karnataka.gov.in/152/statistics/en).

The data covers citywide violation challans by traffic police station, Field
Traffic Violation Reports (FTVR), and contact versus contactless enforcement.

View the raw dataset
[here](https://hyparam.github.io/demos/hyparquet/?key=https%3A%2F%2Fraw.githubusercontent.com%2FVonter%2Fbtp-enforcement-stats%2Fmaster%2Fdata%2Fbtp-enforcement-stats.parquet).

## Data

The unified dataset is available as
[Parquet](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats.parquet)
or a
[zipped CSV](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats.csv.zip).

Dashboard-specific files contain the same observations with only their
relevant columns:

| Dashboard | Preview | Parquet | Zipped CSV |
| --- | --- | --- | --- |
| Violation Challan Analytics I | [Preview](https://hyparam.github.io/demos/hyparquet/?key=https%3A%2F%2Fraw.githubusercontent.com%2FVonter%2Fbtp-enforcement-stats%2Fmaster%2Fdata%2Fbtp-enforcement-stats-violation-challans.parquet) | [Download](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats-violation-challans.parquet) | [Download](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats-violation-challans.csv.zip) |
| Field Traffic Violation (FTVR) Analytics | [Preview](https://hyparam.github.io/demos/hyparquet/?key=https%3A%2F%2Fraw.githubusercontent.com%2FVonter%2Fbtp-enforcement-stats%2Fmaster%2Fdata%2Fbtp-enforcement-stats-field-traffic-violations.parquet) | [Download](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats-field-traffic-violations.parquet) | [Download](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats-field-traffic-violations.csv.zip) |
| Contact vs Contactless | [Preview](https://hyparam.github.io/demos/hyparquet/?key=https%3A%2F%2Fraw.githubusercontent.com%2FVonter%2Fbtp-enforcement-stats%2Fmaster%2Fdata%2Fbtp-enforcement-stats-contact-vs-contactless.parquet) | [Download](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats-contact-vs-contactless.parquet) | [Download](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats-contact-vs-contactless.csv.zip) |

See [DATA.md](DATA.md) for the schema, dashboard coverage, and data dictionary.

## Generate

Install [uv](https://docs.astral.sh/uv/), then run:

```sh
uv sync
uv run fetch.py
uv run parse.py
```

`fetch.py` discovers all active Power BI embeds on the BTP page and caches
their models, schemas, and complete query responses under the ignored `raw/`
directory. Queries that reach Power BI's response cap are automatically split
into complete monthly partitions. Use `uv run fetch.py --no-refresh` to verify
and reuse an existing cache without network access.

`parse.py` validates, sorts, and regenerates the unified and
dashboard-specific Parquet and zipped CSV files under `data/`.


## License

This btp-enforcement-stats dataset is made available under the
[Open Database License](https://opendatacommons.org/licenses/odbl/1-0/).

Some individual contents of the database are under copyright by Bengaluru
Traffic Police.

You are free:

* **To share**: To copy, distribute and use the database.
* **To create**: To produce works from the database.
* **To adapt**: To modify, transform and build upon the database.

As long as you:

* **Attribute**: You must attribute any public use of the database, or works produced from the database, in the manner specified in the ODbL. For any use or redistribution of the database, or works produced from it, you must make clear to others the license of the database and keep intact any notices on the original database.
* **Share-Alike**: If you publicly use any adapted version of this database, or works produced from an adapted database, you must also offer that adapted database under the ODbL.
* **Keep open**: If you redistribute the database, or an adapted version of it, then you may use technological measures that restrict the work (such as DRM) as long as you also redistribute a version without such measures.

## Source

The data is published by the
[Bengaluru Traffic Police](https://btp.karnataka.gov.in/152/statistics/en).

## AI declaration

Code and documentation in this repository were written with AI assistance.
