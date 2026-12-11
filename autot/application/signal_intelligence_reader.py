"""Read-only access to saved Signal Intelligence research.

This module does not execute simulations, download prices,
modify research outputs or interact with brokers.
"""

from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal
import json
import re

from autot.runtime import data_dir


class ResearchReadError(Exception):
    """A saved research resource cannot be read safely."""


class SignalIntelligenceReader:

    CATEGORIES = {
        "research_runs",
        "simulation_runs",
        "freezes",
    }

    FILE_TYPES = {
        "metadata.json": dict,
        "summary.json": dict,
        "configurations.json": list,
        "outcomes.json": list,
        "matched_comparisons.json": list,
        "data_quality_exclusions.json": list,
        "freeze.json": dict,
        "assumptions.json": dict,
        "limitations.json": list,
    }

    MAX_FILE_BYTES = 128 * 1024 * 1024

    def __init__(self, root=None):
        self.root = (
            Path(root)
            if root is not None
            else data_dir() / "signal_intelligence"
        ).resolve()

    @staticmethod
    def _validate_identifier(value):
        if (
            not isinstance(value, str)
            or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,160}", value
            )
        ):
            raise ResearchReadError(
                "Invalid research identifier"
            )

    def _safe_path(self, *parts):
        path = self.root.joinpath(*parts)

        current = self.root

        for part in parts:
            current = current / part
            if current.is_symlink():
                raise ResearchReadError(
                    "Research symlinks are not supported"
                )

        if not path.resolve().is_relative_to(self.root):
            raise ResearchReadError(
                "Invalid research path"
            )

        return path

    def _run_dir(self, category, run_id):
        if category not in self.CATEGORIES:
            raise ResearchReadError(
                "Unsupported research category"
            )

        self._validate_identifier(run_id)
        return self._safe_path(category, run_id)

    @staticmethod
    def _reject_constant(value):
        raise ValueError("Non-finite JSON value")

    @staticmethod
    def _unique_object(pairs):
        result = {}

        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value

        return result

    def _read(self, path, expected_type, raw=False):

        try:
            if path.is_symlink() or not path.is_file():
                raise ResearchReadError(
                    "Research file unavailable"
                )

            with path.open("rb") as handle:
                content = handle.read(
                    self.MAX_FILE_BYTES + 1
                )

            if len(content) > self.MAX_FILE_BYTES:
                raise ResearchReadError(
                    "Research file exceeds read limit"
                )

            value = json.loads(
                content,
                parse_constant=self._reject_constant,
                parse_float=Decimal,
                object_pairs_hook=self._unique_object,
            )

        except (
            OSError,
            ValueError,
            RecursionError,
        ) as error:
            raise ResearchReadError(
                "Unable to read saved research file"
            ) from error

        if not isinstance(value, expected_type):
            raise ResearchReadError(
                "Unexpected research file structure"
            )

        return content if raw else value

    def _load(self, category, run_id, filename):

        self._run_dir(category, run_id)

        if filename not in self.FILE_TYPES:
            raise ResearchReadError(
                "Unsupported research file"
            )

        path = self._safe_path(
            category, run_id, filename
        )

        return self._read(
            path, self.FILE_TYPES[filename]
        )

    def load_metadata(self, category, run_id):
        return self._load(
            category, run_id, "metadata.json"
        )

    def load_summary(self, category, run_id):
        return self._load(
            category, run_id, "summary.json"
        )

    def load_configurations(self, run_id):
        return self._load(
            "simulation_runs", run_id,
            "configurations.json"
        )

    def load_outcomes(self, run_id):
        return self._load(
            "simulation_runs", run_id,
            "outcomes.json"
        )

    def load_comparisons(self, run_id):
        return self._load(
            "simulation_runs", run_id,
            "matched_comparisons.json"
        )

    def load_exclusions(self, run_id):
        return self._load(
            "simulation_runs", run_id,
            "data_quality_exclusions.json"
        )

    def load_freeze(self, run_id):
        return self._load(
            "freezes", run_id, "freeze.json"
        )

    def load_simulation_freeze(self, run_id):
        return self._load(
            "simulation_runs", run_id,
            "freeze.json"
        )

    @staticmethod
    def _timestamp(value):
        try:
            stamp = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )

            if stamp.tzinfo is None:
                return float("-inf")

            return stamp.astimezone(
                timezone.utc
            ).timestamp()

        except (
            ValueError,
            TypeError,
            OverflowError,
            OSError,
        ):
            return float("-inf")

    def list_runs(self, category):

        if category not in self.CATEGORIES:
            raise ResearchReadError(
                "Unsupported research category"
            )

        directory = self._safe_path(category)

        if not directory.exists():
            return []

        if not directory.is_dir():
            raise ResearchReadError(
                "Invalid research directory"
            )

        rows = []

        try:
            children = sorted(directory.iterdir())
        except OSError as error:
            raise ResearchReadError(
                "Unable to list research runs"
            ) from error

        for child in children:

            if not child.is_dir():
                continue

            row = {
                "directory": child.name,
                "category": category,
                "status": "UNAVAILABLE",
                "metadata": None,
            }

            try:
                metadata = (
                    self.load_freeze(child.name)
                    if category == "freezes"
                    else self.load_metadata(
                        category, child.name
                    )
                )

                row.update({
                    "metadata": metadata,
                    "version": metadata.get("version"),
                    "status": metadata.get(
                        "status",
                        "SAVED_FREEZE"
                        if category == "freezes"
                        else "UNKNOWN",
                    ),
                    "as_of": metadata.get("as_of"),
                    "created_at": (
                        metadata.get("completed_at")
                        or metadata.get("created_at")
                        or metadata.get("frozen_at")
                        or metadata.get("as_of")
                    ),
                })

            except ResearchReadError:
                row["status"] = "UNREADABLE"

            rows.append(row)

        return sorted(
            rows,
            key=lambda row: (
                self._timestamp(
                    row.get("created_at")
                ),
                row["directory"],
            ),
            reverse=True,
        )

    def list_instruments(self, run_id):
        directory = self._run_dir(
            "research_runs", run_id
        )

        if not directory.is_dir():
            raise ResearchReadError(
                "Historical run unavailable"
            )

        try:
            return sorted(
                path.name
                for path in directory.glob(
                    "instrument_*.json"
                )
                if (
                    not path.is_symlink()
                    and path.is_file()
                    and re.fullmatch(
                        r"instrument_[0-9]+[.]json",
                        path.name,
                    )
                )
            )
        except OSError as error:
            raise ResearchReadError(
                "Unable to list instruments"
            ) from error

    def load_instrument(self, run_id, filename):

        if (
            not isinstance(filename, str)
            or not re.fullmatch(
                r"instrument_[0-9]+[.]json",
                filename,
            )
        ):
            raise ResearchReadError(
                "Invalid instrument filename"
            )

        self._run_dir("research_runs", run_id)

        return self._read(
            self._safe_path(
                "research_runs", run_id, filename
            ),
            dict,
        )

    def resource(self, category, run_id, filename, *, raw=False):
        """Read an allowlisted resource; raw exports retain original JSON bytes."""
        self._run_dir(category, run_id)
        allowed = {
            "research_runs": {"metadata.json", "summary.json"},
            "simulation_runs": set(self.FILE_TYPES),
            "freezes": {"freeze.json"},
        }
        instrument = (category == "research_runs" and isinstance(filename, str)
                      and re.fullmatch(r"instrument_[0-9]+[.]json", filename))
        if not isinstance(filename, str) or (filename not in allowed[category] and not instrument):
            raise ResearchReadError("Unsupported research resource")
        return self._read(self._safe_path(category, run_id, filename),
                          dict if instrument else self.FILE_TYPES[filename], raw=raw)
