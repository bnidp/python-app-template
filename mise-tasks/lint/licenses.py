#!/usr/bin/env -S uv run --isolated --locked --no-dev python
# MISE description="Every package that goes into the image has an accepted licence, and its text with it"
"""Runs in an environment that has the packages of the image and nothing else."""

import re
import sys
from importlib.metadata import Distribution, distributions

ACCEPTED = frozenset({"Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "ISC", "PSF-2.0"})
# Of packages from before License-Expression.
ACCEPTED_CLASSIFIERS = frozenset(
    {
        "License :: OSI Approved :: Apache Software License",
        "License :: OSI Approved :: MIT License",
    }
)


def licences(package: Distribution) -> set[str]:
    if expression := package.metadata.get("License-Expression"):
        return set(re.split(r" AND | OR ", expression))
    return {text for text in package.metadata.get_all("Classifier", []) if text.startswith("License :: ")}


def refusal(package: Distribution) -> str | None:
    found = licences(package)
    if not found or found - ACCEPTED - ACCEPTED_CLASSIFIERS:
        return f"licence {found or 'not named'}"
    return None if package.metadata.get_all("License-File") else "no licence text"


refusals = [f"{package.name}: {reason}" for package in distributions() if (reason := refusal(package))]
if refusals:
    sys.exit("mise-tasks/lint/licenses.py does not accept:\n" + "\n".join(sorted(refusals)))
