#!/usr/bin/env python3
"""Setup script for creating Notion databases for the Global Issue Scanner.

Creates one database per theme under a specified parent page, with all
required properties pre-configured.

Usage:
    python scripts/setup_notion.py --parent-page-id <PAGE_ID>
    python scripts/setup_notion.py --parent-page-id <PAGE_ID> --token <NOTION_TOKEN>
"""

from __future__ import annotations

import argparse
import os
import sys

from notion_client import Client
from notion_client.errors import APIResponseError

# The six standard themes used by the Global Issue Scanner.
THEMES: list[str] = [
    "politics",
    "diplomacy",
    "finance",
    "tech",
    "security",
    "energy",
]

# Common property schema shared by every theme database.
DATABASE_PROPERTIES: dict = {
    "Title": {"title": {}},
    "Source": {"rich_text": {}},
    "URL": {"url": {}},
    "Date": {"date": {}},
    "Theme": {
        "select": {
            "options": [{"name": theme, "color": color} for theme, color in zip(
                THEMES,
                ["red", "blue", "purple", "green", "yellow", "orange"],
            )]
        }
    },
    "Credibility Score": {"number": {"format": "number"}},
    "Summary KR": {"rich_text": {}},
    "Summary EN": {"rich_text": {}},
    "Claims": {"rich_text": {}},
    "Verified": {"checkbox": {}},
}


def create_databases(
    client: Client, parent_page_id: str
) -> dict[str, str]:
    """Create one Notion database per theme under the given parent page.

    Args:
        client: Authenticated Notion API client.
        parent_page_id: ID of the Notion page to host the databases.

    Returns:
        Mapping of theme slug to the created database ID.
    """
    results: dict[str, str] = {}

    for theme in THEMES:
        db_title = f"Global Issues - {theme.capitalize()}"
        print(f"Creating database: {db_title} ...", end=" ", flush=True)

        try:
            response = client.databases.create(
                parent={"type": "page_id", "page_id": parent_page_id},
                title=[{"type": "text", "text": {"content": db_title}}],
                properties=DATABASE_PROPERTIES,
            )
            db_id = response["id"]
            results[theme] = db_id
            print(f"OK  (id: {db_id})")
        except APIResponseError as exc:
            print(f"FAILED ({exc.status}: {exc.message})")
            sys.exit(1)

    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create Notion databases for the Global Issue Scanner."
    )
    parser.add_argument(
        "--parent-page-id",
        required=True,
        help="Notion page ID under which to create the databases.",
    )
    parser.add_argument(
        "--token",
        default=None,
        help=(
            "Notion integration token. "
            "Falls back to the NOTION_TOKEN environment variable."
        ),
    )
    args = parser.parse_args()

    token = args.token or os.environ.get("NOTION_TOKEN")
    if not token:
        print(
            "Error: Notion token is required. Provide --token or set NOTION_TOKEN.",
            file=sys.stderr,
        )
        sys.exit(1)

    client = Client(auth=token)
    db_map = create_databases(client, args.parent_page_id)

    # Summary
    print("\n" + "=" * 60)
    print("Setup complete. Add the following to your configuration:")
    print("=" * 60)
    print("\nNOTION_DATABASE_MAP = {")
    for theme, db_id in db_map.items():
        print(f'    "{theme}": "{db_id}",')
    print("}")
    print()


if __name__ == "__main__":
    main()
