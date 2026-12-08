# btp-enforcement-stats

The complete dataset is available as
[Parquet](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats.parquet)
and a
[zipped CSV](https://raw.githubusercontent.com/Vonter/btp-enforcement-stats/master/data/btp-enforcement-stats.csv.zip).

Each ZIP contains one CSV with the same base filename.

Dashboard-specific files use the suffixes `violation-challans`,
`field-traffic-violations`, and `contact-vs-contactless`.

## Columns

| Column | Type | Description |
| --- | --- | --- |
| `dashboard` | string | Dashboard identifier. Present only in the unified dataset. |
| `month` | date | Reported calendar month, represented by its first day. |
| `division` | string | BTP traffic division (the source model's corrected zone). |
| `sub_division` | string | BTP traffic sub-division. |
| `traffic_police_station` | string | Standardized traffic police station name. |
| `offence` | string | Traffic offence as published by BTP. |
| `enforcement_method` | string | Normalized `Contact` or `Contactless` method. |
| `violation_count` | integer | Net number of violation challans/reports for the row's dimensions. |

`division`, `sub_division`, and `traffic_police_station` apply to the two
station-oriented dashboards. `enforcement_method` applies to the contact
versus contactless dashboard. In the unified dataset, dimensions that a
dashboard does not break down are labeled `All`.

## Grain

Each row is the number of violations for the finest dimension combination
exposed by the dashboard:

| `dashboard` | Row grain |
| --- | --- |
| `violation_challans` | Month × division × sub-division × traffic police station × offence |
| `field_traffic_violations` | Month × division × sub-division × traffic police station × offence |
| `contact_vs_contactless` | Month × offence × enforcement method |

The `violation_challans` and `contact_vs_contactless` datasets are separate
views of the same overall challan domain. Do not add them together.
FTVR is a specific contactless reporting channel and may overlap conceptually
with contactless challans.

## Cleaning and ordering

Power BI epoch dates are decoded as UTC calendar dates. Whitespace is
normalized, and missing values remain null. Station names are kept as
published in the fact data, but two station names that differ from the
geography lookup table are reconciled when assigning division and
sub-division: the `Halasur Gate`/`Halasuru Gate` spelling variant, and
`Sanjay Nagara`, which BTP renamed from `Kodigehalli` across the full history
while the lookup table still lists the old name. Rows are sorted by
month in reverse chronological order, then by dashboard, geography, offence,
and enforcement method.
Dashboard-specific files omit inapplicable columns.

Some station-oriented rows have null geography because Power BI explicitly
returns a blank traffic police station for those source records. These are
unassigned observations, not totals, so they remain null rather than being
misidentified as `All`.

The source model stores some contact-enforcement records under traffic station
names in its method field. The pipeline normalizes every method other than
`Contactless` to `Contact`, matching BTP's definition of direct police
intervention while preserving the dashboard's overall totals.

BTP reports one `-4` value for footpath parking at Vijayanagara in October
2024. It is retained as a source correction; monthly and overall totals
therefore match the dashboards.

The fetcher first requests each complete fact query. If Power BI returns a
continuation token, it discovers all populated months from the fact table's
own `Date` column and refetches the query month by month. (The report's
`Date2` calendar table can lag behind the fact data, so it is not used for
partitioning.) Every response and partition is rejected if it
remains truncated.
