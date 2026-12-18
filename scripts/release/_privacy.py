"""Read the release-local terms without exposing them in errors or logs."""

import re
from pathlib import Path

import yaml

IDENTITY_FIELDS = ("names", "emails", "github_handles", "usernames", "hostnames")
SECRET_FIELDS = ("topics", "tokens")


def private_pattern(config: Path, fields: tuple[str, ...]) -> re.Pattern | None:
    try:
        values = yaml.safe_load(config.read_text(encoding="utf-8"))
        if not isinstance(values, dict):
            raise ValueError
        terms = set()
        for field in fields:
            entries = values[field]
            if not isinstance(entries, list):
                raise ValueError
            for value in entries:
                if not isinstance(value, str) or not value.strip() or "\n" in value:
                    raise ValueError
                terms.add(value.encode("utf-8"))
                if field == "names":
                    # Historical records sometimes use only the person's first name.
                    first = value.split()[0]
                    if first.isalpha() and len(first) >= 5:
                        terms.add(first.encode("utf-8"))
    except (OSError, KeyError, ValueError, yaml.YAMLError) as error:
        raise SystemExit("Could not read the private release configuration. Check the example.") from error
    if not terms:
        return None
    return re.compile(b"|".join(map(re.escape, sorted(terms, key=lambda term: (-len(term), term)))), re.I)
