#!/usr/bin/env python3
"""Parse cached BTP Power BI responses into tidy enforcement datasets."""

import json
import logging
import re
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

RAW = Path("raw/powerbi")
DATA = Path("data")
ALL = "All"
GEOGRAPHY_LOOKUP_ALIASES = {
    "Halasur Gate": "Halasuru Gate",
    "Sanjay Nagara": "Kodigehalli",
}
DASHBOARD_ORDER = {
    "violation_challans": 0,
    "field_traffic_violations": 1,
    "contact_vs_contactless": 2,
}
FILES = {
    "violation_challans": "violation-challans",
    "field_traffic_violations": "field-traffic-violations",
    "contact_vs_contactless": "contact-vs-contactless",
}
SCHEMA = {
    "dashboard": pl.String,
    "month": pl.Date,
    "division": pl.String,
    "sub_division": pl.String,
    "traffic_police_station": pl.String,
    "offence": pl.String,
    "enforcement_method": pl.String,
    "violation_count": pl.Int64,
}
SPECIFIC_COLUMNS = {
    "violation_challans": (
        "month",
        "division",
        "sub_division",
        "traffic_police_station",
        "offence",
        "violation_count",
    ),
    "field_traffic_violations": (
        "month",
        "division",
        "sub_division",
        "traffic_police_station",
        "offence",
        "violation_count",
    ),
    "contact_vs_contactless": (
        "month",
        "offence",
        "enforcement_method",
        "violation_count",
    ),
}
logger = logging.getLogger(__name__)


def clean(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()
    text = clean(value)
    if not text:
        return None
    match = re.search(r"/Date\((\d+)", text)
    if match:
        return datetime.fromtimestamp(
            int(match.group(1)) / 1000, tz=timezone.utc
        ).date()
    return date.fromisoformat(text[:10])


def encoded_rows(dataset: dict) -> list[dict]:
    if dataset.get("DM0"):
        return dataset["DM0"]
    return [
        row for partition in dataset.get("PH", []) for row in partition.get("DM0", [])
    ]


def decode(response: dict) -> list[dict[str, Any]]:
    data = response["results"][0]["result"]["data"]
    names = {
        item["Value"]: item["Name"].split(".", 1)[-1]
        for item in data["descriptor"]["Select"]
    }
    output: list[dict[str, Any]] = []
    for dataset in data["dsr"]["DS"]:
        dictionaries = dataset.get("ValueDicts", {})
        schema: list[dict] = []
        previous: list[Any] = []
        for encoded in encoded_rows(dataset):
            if "S" in encoded:
                schema = encoded["S"]
                previous = [None] * len(schema)
            if not schema:
                raise ValueError("Power BI row schema is missing")
            values = iter(encoded.get("C", []))
            current = []
            null_mask = encoded.get("D", 0) | encoded.get("Ø", 0)
            for index, field in enumerate(schema):
                if encoded.get("R", 0) & (1 << index):
                    value = previous[index]
                elif null_mask & (1 << index):
                    value = None
                else:
                    value = next(values, None)
                dictionary = field.get("DN")
                if dictionary and isinstance(value, int):
                    value = dictionaries[dictionary][value]
                current.append(value)
            previous = current
            output.append(
                {
                    names.get(field["N"], field["N"]): value
                    for field, value in zip(schema, current)
                }
            )
    return output


def responses(path: Path) -> list[dict]:
    payload = json.loads(path.read_text())
    return payload.get("responses", [payload])


def geography(directory: Path) -> dict[str, tuple[str | None, str | None]]:
    path = directory / "geography.json"
    if not path.exists():
        return {}
    output: dict[str, tuple[str | None, str | None]] = {}
    for row in decode(json.loads(path.read_text())):
        station = clean(row.get("traffic_police_station"))
        location = (clean(row.get("division")), clean(row.get("sub_division")))
        if not station:
            continue
        if station in output and output[station] != location:
            raise ValueError(f"Conflicting geography for {station}")
        output[station] = location
    return output


def parse_dashboard(dashboard: str, slug: str) -> list[dict[str, Any]]:
    directory = RAW / slug
    path = directory / "query.json"
    if not path.exists():
        raise FileNotFoundError(f"Missing {path}; run fetch.py first")
    places = geography(directory)
    rows = []
    for response in responses(path):
        for source in decode(response):
            station = clean(source.get("traffic_police_station"))
            lookup_station = GEOGRAPHY_LOOKUP_ALIASES.get(station, station)
            division, sub_division = places.get(lookup_station, (None, None))
            method = clean(source.get("enforcement_method"))
            if dashboard == "contact_vs_contactless" and method:
                method = (
                    "Contactless" if method.casefold() == "contactless" else "Contact"
                )
            rows.append(
                {
                    "dashboard": dashboard,
                    "month": as_date(source.get("month")),
                    "division": (
                        ALL if dashboard == "contact_vs_contactless" else division
                    ),
                    "sub_division": (
                        ALL
                        if dashboard == "contact_vs_contactless"
                        else sub_division
                    ),
                    "traffic_police_station": (
                        ALL if dashboard == "contact_vs_contactless" else station
                    ),
                    "offence": clean(source.get("offence")),
                    "enforcement_method": (
                        method if dashboard == "contact_vs_contactless" else ALL
                    ),
                    "violation_count": source.get("violation_count"),
                }
            )
    if not rows:
        raise ValueError(f"No rows parsed for {dashboard}")
    logger.info("Parsed %s %s rows", len(rows), dashboard)
    return rows


def validate(frame: pl.DataFrame) -> None:
    required = ["dashboard", "month", "offence", "violation_count"]
    if frame.select(pl.any_horizontal(pl.col(required).is_null()).any()).item():
        raise ValueError("Required dataset fields contain nulls")
    if frame.filter(pl.col("month").dt.day() != 1).height:
        raise ValueError("Source contains dates below monthly granularity")
    methods = frame.filter(pl.col("dashboard") == "contact_vs_contactless").get_column(
        "enforcement_method"
    )
    if methods.null_count() or set(methods.unique()) != {"Contact", "Contactless"}:
        raise ValueError("Unexpected enforcement methods found")
    dimensions = [column for column in SCHEMA if column != "violation_count"]
    duplicates = frame.group_by(dimensions).len().filter(pl.col("len") > 1)
    if duplicates.height:
        raise ValueError(f"Found {duplicates.height} duplicate dimension keys")

    totals = (
        frame.filter(
            pl.col("dashboard").is_in(["violation_challans", "contact_vs_contactless"])
        )
        .group_by("dashboard", "month")
        .agg(pl.col("violation_count").sum())
        .pivot("dashboard", index="month", values="violation_count")
        .drop_nulls()
    )
    if (
        totals.height
        and totals.filter(
            pl.col("violation_challans") != pl.col("contact_vs_contactless")
        ).height
    ):
        logger.warning(
            "The two independently refreshed challan reports have differing "
            "monthly totals"
        )


def write_dataset(frame: pl.DataFrame, stem: str) -> None:
    frame.write_parquet(DATA / f"{stem}.parquet", compression="zstd", statistics=True)
    with zipfile.ZipFile(
        DATA / f"{stem}.csv.zip", "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        archive.writestr(f"{stem}.csv", frame.write_csv())
    logger.info("Wrote %s rows and %s columns to %s", frame.height, frame.width, stem)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    rows = [
        row
        for dashboard, slug in FILES.items()
        for row in parse_dashboard(dashboard, slug)
    ]
    frame = pl.DataFrame(rows, schema=SCHEMA, strict=False)
    dimensions = [column for column in SCHEMA if column != "violation_count"]
    frame = (
        frame.group_by(dimensions)
        .agg(pl.col("violation_count").sum())
        .with_columns(
            pl.col("dashboard")
            .replace_strict(DASHBOARD_ORDER)
            .alias("_dashboard_order")
        )
        .sort(
            [
                "month",
                "_dashboard_order",
                "division",
                "sub_division",
                "traffic_police_station",
                "offence",
                "enforcement_method",
            ],
            descending=[True, False, False, False, False, False, False],
            nulls_last=True,
        )
        .drop("_dashboard_order")
    )
    validate(frame)

    DATA.mkdir(exist_ok=True)
    write_dataset(frame, "btp-enforcement-stats")
    for dashboard, columns in SPECIFIC_COLUMNS.items():
        write_dataset(
            frame.filter(pl.col("dashboard") == dashboard).select(columns),
            f"btp-enforcement-stats-{FILES[dashboard]}",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
