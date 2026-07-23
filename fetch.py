#!/usr/bin/env python3
"""Download every public Power BI dataset on the BTP statistics page."""

import argparse
import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, Comment

SOURCE_URL = "https://btp.karnataka.gov.in/152/statistics/en"
RAW = Path("raw")
TIMEOUT = 120
RETRIES = 3
ROW_LIMIT = 1_000_000
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0 Safari/537.36"
    )
}
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Dashboard:
    slug: str
    fact: str
    fields: tuple[tuple[str, str, str], ...]
    measure: str
    period_entity: str
    period_fields: tuple[str, str]
    geography: bool


DASHBOARDS = {
    "violation-challans": Dashboard(
        "violation-challans",
        "Summary_Violations",
        (
            ("Date", "Column", "month"),
            ("offence", "Column", "offence"),
            ("Traffic PS Names", "Column", "traffic_police_station"),
            ("Total Summary violation", "Measure", "violation_count"),
        ),
        "Total Summary violation",
        "Date2",
        ("Year", "Month"),
        True,
    ),
    "field-traffic-violations": Dashboard(
        "field-traffic-violations",
        "FTVR2023",
        (
            ("Date", "Column", "month"),
            ("Offence", "Column", "offence"),
            ("Traffic PS Names", "Column", "traffic_police_station"),
            ("FTVR VILOATION", "Measure", "violation_count"),
        ),
        "FTVR VILOATION",
        "FTVR2023",
        ("Year", "Month Name"),
        True,
    ),
    "contact-vs-contactless": Dashboard(
        "contact-vs-contactless",
        "Summary_Violations",
        (
            ("Date", "Column", "month"),
            ("offence", "Column", "offence"),
            ("Contact Vs Contactless", "Column", "enforcement_method"),
            ("Total Summary violation", "Measure", "violation_count"),
        ),
        "Total Summary violation",
        "Date2",
        ("Year", "Month"),
        False,
    ),
}


class Client:
    """Thread-local HTTP sessions with bounded retries."""

    def __init__(self) -> None:
        self.local = threading.local()

    def _session(self) -> requests.Session:
        if not hasattr(self.local, "session"):
            session = requests.Session()
            session.headers.update(HEADERS)
            self.local.session = session
        return self.local.session

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        for attempt in range(1, RETRIES + 1):
            try:
                response = self._session().request(
                    method, url, timeout=TIMEOUT, **kwargs
                )
                response.raise_for_status()
                if not response.content:
                    raise requests.RequestException("empty response")
                return response
            except requests.RequestException as exc:
                if attempt == RETRIES:
                    raise
                logger.warning("%s (%s/%s): %s", url, attempt, RETRIES, exc)
                time.sleep(2**attempt)
        raise RuntimeError("unreachable")


def save(path: Path, value: bytes | dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        value
        if isinstance(value, bytes)
        else json.dumps(value, separators=(",", ":")).encode()
    )
    path.write_bytes(content)
    logger.info("Saved %s", path)


def active_iframes(html: bytes) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    for comment in soup.find_all(string=lambda node: isinstance(node, Comment)):
        comment.extract()
    return list(
        dict.fromkeys(
            frame["src"]
            for frame in soup.find_all("iframe", src=True)
            if "app.powerbi.com/view" in frame["src"]
        )
    )


def powerbi_bootstrap(html: str) -> tuple[str, str]:
    cluster = re.search(r"resolvedClusterUri\s*=\s*'([^']+)'", html)
    descriptor = re.search(r"resourceDescriptor\s*=\s*JSON\.parse\('([^']+)'\)", html)
    if not cluster or not descriptor:
        raise ValueError("Power BI bootstrap metadata not found")
    resource_key = json.loads(json.loads(f'"{descriptor.group(1)}"'))["k"]
    parsed = urlparse(cluster.group(1))
    labels = (parsed.hostname or "").split(".")
    labels[0] = labels[0].replace("-redirect", "").replace("global-", "") + "-api"
    return f"{parsed.scheme}://{'.'.join(labels)}", resource_key


def query_headers(resource_key: str) -> dict[str, str]:
    return {
        "Accept": "application/json, text/plain, */*",
        "ActivityId": str(uuid.uuid4()),
        "RequestId": str(uuid.uuid4()),
        "X-PowerBI-ResourceKey": resource_key,
        "Origin": "https://app.powerbi.com",
    }


def queried_fields(model: dict) -> set[str]:
    fields: set[str] = set()
    for section in model["exploration"]["sections"]:
        for visual in section.get("visualContainers", []):
            if not visual.get("query"):
                continue
            query = json.loads(visual["query"])
            selects = (
                query.get("Commands", [{}])[0]
                .get("SemanticQueryDataShapeCommand", {})
                .get("Query", {})
                .get("Select", [])
            )
            fields.update(item.get("Name", "") for item in selects)
    return fields


def classify(model: dict) -> str:
    fields = queried_fields(model)
    if any(name.startswith("FTVR2023.") for name in fields):
        return "field-traffic-violations"
    if any("Contactless" in name or "Automation" in name for name in fields):
        return "contact-vs-contactless"
    if any(name.startswith("Summary_Violations.") for name in fields):
        return "violation-challans"
    raise ValueError("Unrecognized BTP Power BI report")


def selector(
    source: str, entity: str, prop: str, kind: str, alias: str
) -> dict[str, Any]:
    return {
        kind: {
            "Expression": {"SourceRef": {"Source": source}},
            "Property": prop,
        },
        "Name": f"{entity}.{alias}",
        "NativeReferenceName": alias,
    }


def literal(value: Any) -> str:
    return f"'{str(value).replace(chr(39), chr(39) * 2)}'"


def semantic_query(
    dashboard: Dashboard,
    period: tuple[Any, Any] | None = None,
) -> dict:
    sources = [{"Name": "f", "Entity": dashboard.fact, "Type": 0}]
    period_source = "f"
    if period and dashboard.period_entity != dashboard.fact:
        period_source = "p"
        sources.append(
            {"Name": period_source, "Entity": dashboard.period_entity, "Type": 0}
        )
    selects = [
        selector("f", dashboard.fact, prop, kind, alias)
        for prop, kind, alias in dashboard.fields
    ]
    query: dict[str, Any] = {"Version": 2, "From": sources, "Select": selects}
    if period:
        query["Where"] = [
            {
                "Condition": {
                    "In": {
                        "Expressions": [
                            {
                                "Column": {
                                    "Expression": {
                                        "SourceRef": {"Source": period_source}
                                    },
                                    "Property": prop,
                                }
                            }
                            for prop in dashboard.period_fields
                        ],
                        "Values": [
                            [{"Literal": {"Value": literal(value)}} for value in period]
                        ],
                    }
                }
            }
        ]
    return data_shape(query, len(selects))


def period_query(dashboard: Dashboard) -> dict:
    same_entity = dashboard.period_entity == dashboard.fact
    sources = [{"Name": "p", "Entity": dashboard.period_entity, "Type": 0}]
    if not same_entity:
        sources.append({"Name": "f", "Entity": dashboard.fact, "Type": 0})
    measure_source = "p" if same_entity else "f"
    selects = [
        selector("p", dashboard.period_entity, prop, "Column", alias)
        for prop, alias in zip(dashboard.period_fields, ("year", "month_name"))
    ]
    selects.append(
        selector(
            measure_source,
            dashboard.fact,
            dashboard.measure,
            "Measure",
            "violation_count",
        )
    )
    return data_shape({"Version": 2, "From": sources, "Select": selects}, len(selects))


def data_shape(query: dict, count: int) -> dict:
    return {
        "Commands": [
            {
                "SemanticQueryDataShapeCommand": {
                    "Query": query,
                    "Binding": {
                        "Primary": {"Groupings": [{"Projections": list(range(count))}]},
                        "DataReduction": {
                            "DataVolume": 6,
                            "Primary": {"Window": {"Count": ROW_LIMIT}},
                        },
                        "Version": 1,
                    },
                }
            }
        ]
    }


def payload(model: dict, query: dict) -> dict:
    dataset = model["models"][0]
    return {
        "version": "1.0.0",
        "queries": [
            {
                "Query": query,
                "ApplicationContext": {"DatasetId": dataset["dbName"]},
            }
        ],
        "cancelQueries": [],
        "modelId": dataset["id"],
    }


def run_query(
    client: Client,
    api_url: str,
    resource_key: str,
    model: dict,
    query: dict,
) -> dict:
    response = client.request(
        "POST",
        f"{api_url}/public/reports/querydata?synchronous=true",
        headers={**query_headers(resource_key), "Content-Type": "application/json"},
        json=payload(model, query),
    ).json()
    if response.get("error") or not response.get("results"):
        raise RuntimeError(f"Invalid Power BI query response: {response}")
    return response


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


def has_continuation(response: dict) -> bool:
    datasets = response["results"][0]["result"]["data"]["dsr"]["DS"]
    return any(dataset.get("RT") for dataset in datasets)


def schema_property(schema: dict, entity_name: str, wanted: str) -> str:
    normalized = re.sub(r"[^a-z0-9]", "", wanted.lower())
    entities = schema["schemas"][0]["schema"]["Entities"]
    entity = next(item for item in entities if item["Name"] == entity_name)
    return next(
        prop["Name"]
        for prop in entity["Properties"]
        if re.sub(r"[^a-z0-9]", "", prop["Name"].lower()) == normalized
    )


def geography_query(schema: dict) -> dict:
    entity = "Final_MasterPS_LU"
    fields = (
        (
            schema_property(schema, entity, "Traffic PS Names"),
            "traffic_police_station",
        ),
        (
            schema_property(schema, entity, "Sub-Division Case Corrected"),
            "sub_division",
        ),
        (
            schema_property(schema, entity, "Zone Case Corrected"),
            "division",
        ),
    )
    selects = [selector("g", entity, prop, "Column", alias) for prop, alias in fields]
    return data_shape(
        {
            "Version": 2,
            "From": [{"Name": "g", "Entity": entity, "Type": 0}],
            "Select": selects,
        },
        len(selects),
    )


def fetch_data(
    client: Client,
    dashboard: Dashboard,
    directory: Path,
    api_url: str,
    resource_key: str,
    model: dict,
    schema: dict,
    workers: int,
) -> None:
    response = run_query(
        client, api_url, resource_key, model, semantic_query(dashboard)
    )
    responses = [response]
    if has_continuation(response):
        periods_response = run_query(
            client, api_url, resource_key, model, period_query(dashboard)
        )
        if has_continuation(periods_response):
            raise RuntimeError(f"{dashboard.slug}: period query was truncated")
        expected = {
            (row["year"], row["month_name"]): row["violation_count"]
            for row in decode(periods_response)
            if row.get("violation_count")
        }
        periods = sorted(expected)
        logger.info(
            "%s exceeds 30,000 rows; fetching %s monthly partitions",
            dashboard.slug,
            len(periods),
        )
        results: dict[tuple[Any, Any], dict] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    run_query,
                    client,
                    api_url,
                    resource_key,
                    model,
                    semantic_query(dashboard, period),
                ): period
                for period in periods
            }
            for future in as_completed(futures):
                period = futures[future]
                partition = future.result()
                if has_continuation(partition):
                    raise RuntimeError(
                        f"{dashboard.slug}: truncated partition {period}"
                    )
                actual = sum(
                    row.get("violation_count") or 0 for row in decode(partition)
                )
                if actual != expected[period]:
                    raise RuntimeError(
                        f"{dashboard.slug}: total mismatch in {period}: "
                        f"{actual} != {expected[period]}"
                    )
                results[period] = partition
        responses = [results[period] for period in periods]
    save(directory / "query.json", {"responses": responses})

    if dashboard.geography:
        geography = run_query(
            client,
            api_url,
            resource_key,
            model,
            geography_query(schema),
        )
        if has_continuation(geography):
            raise RuntimeError(f"{dashboard.slug}: geography query was truncated")
        save(directory / "geography.json", geography)


def fetch_report(client: Client, embed_url: str, workers: int) -> tuple[str, Path]:
    embed = client.request("GET", embed_url).content
    api_url, resource_key = powerbi_bootstrap(embed.decode("utf-8", "replace"))
    headers = query_headers(resource_key)
    model = client.request(
        "GET",
        f"{api_url}/public/reports/{resource_key}/modelsAndExploration"
        "?preferReadOnlySession=true",
        headers=headers,
    ).json()
    slug = classify(model)
    dashboard = DASHBOARDS[slug]
    directory = RAW / "powerbi" / slug
    schema = client.request(
        "GET",
        f"{api_url}/public/reports/{resource_key}/conceptualschema",
        headers=query_headers(resource_key),
    ).json()
    save(directory / "embed.html", embed)
    save(directory / "model.json", model)
    save(directory / "schema.json", schema)
    save(
        directory / "metadata.json",
        {
            "source_url": SOURCE_URL,
            "embed_url": embed_url,
            "api_url": api_url,
            "resource_key": resource_key,
        },
    )
    fetch_data(
        client,
        dashboard,
        directory,
        api_url,
        resource_key,
        model,
        schema,
        workers,
    )
    return slug, directory


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-refresh",
        action="store_true",
        help="Use the existing raw cache without network requests",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=6,
        help="Concurrent Power BI partition requests (default: 6)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    if args.workers < 1:
        raise ValueError("--workers must be at least 1")
    if args.no_refresh:
        required = []
        for slug, dashboard in DASHBOARDS.items():
            names = [
                "embed.html",
                "model.json",
                "schema.json",
                "metadata.json",
                "query.json",
            ]
            if dashboard.geography:
                names.append("geography.json")
            required.extend(RAW / "powerbi" / slug / name for name in names)
        missing = [str(path) for path in required if not path.exists()]
        if missing:
            raise FileNotFoundError("Missing raw cache: " + ", ".join(missing))
        logger.info("Raw cache is complete")
        return 0

    client = Client()
    page = client.request("GET", SOURCE_URL).content
    save(RAW / "page.html", page)
    embeds = active_iframes(page)
    if len(embeds) != len(DASHBOARDS):
        raise ValueError(
            f"Expected {len(DASHBOARDS)} Power BI reports, found {len(embeds)}"
        )
    found = [fetch_report(client, embed, args.workers)[0] for embed in embeds]
    if set(found) != set(DASHBOARDS) or len(found) != len(set(found)):
        raise ValueError(f"Unexpected dashboard set: {found}")
    logger.info("Fetched all %s BTP dashboards", len(found))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
