"""Configuration and the reader's portable profile."""

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

SUBJECTS = json.loads(files("paperzilla_lite").joinpath("subjects.json").read_text())
SUBJECT_NAMES = json.loads(files("paperzilla_lite").joinpath("subject_names.json").read_text())
Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Settings:
    data: Path
    work: Path
    origin: str
    base_url: str
    model: str
    key: str = field(default="", repr=False)
    daily_limit: int = 500_000  # characters of model input, including retries

    @classmethod
    def load(cls):
        return cls(
            Path(os.getenv("DATA_DIR", "data")),
            Path(os.getenv("WORK_DIR", "work")),
            os.environ["PUBLIC_URL"].rstrip("/"),
            os.environ["LLM_BASE_URL"].rstrip("/"),
            os.environ["LLM_MODEL"],
            os.getenv("LLM_API_KEY", ""),
            int(os.getenv("DAILY_INPUT_CHARS", "500000")),
        )

    def __post_init__(self):
        url = urlsplit(self.origin)
        if not url.hostname or url.username or url.path or url.query or url.fragment:
            raise ValueError("PUBLIC_URL must be an origin without a path")
        if url.scheme != "https" and not (
            url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
        ):
            raise ValueError("Use HTTPS except for a loopback test")
        llm = urlsplit(self.base_url)
        if (
            not llm.hostname
            or llm.scheme not in ("http", "https")
            or llm.username
            or llm.query
            or llm.fragment
        ):
            raise ValueError("Invalid LLM_BASE_URL")
        if not self.model.strip() or self.daily_limit < 1:
            raise ValueError("Set LLM_MODEL and a positive DAILY_INPUT_CHARS")


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interests: list[Phrase] = Field(min_length=1, max_length=12)
    keywords: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    ] = Field(
        default_factory=list,
        max_length=48,
        description="Distinctive words, acronyms or phrases for local ranking. A final * matches prefixes.",
    )
    subjects: list[str] = Field(
        min_length=1,
        max_length=12,
        description="arXiv codes or unique names, e.g. cs.SE or Digital Libraries",
    )
    exclusions: list[Phrase] = Field(default_factory=list, max_length=12)
    adjacent: bool = False
    brief: Phrase = Field(
        description="Desired count or all, grouping, depth and when to investigate full text"
    )
    timezone: str = Field(description="IANA time zone or unique city, e.g. Europe/Athens")
    morning: str = Field(default="08:00", description="Local cutoff, e.g. 08:00 or 8 am")

    @field_validator("timezone")
    @classmethod
    def zone(cls, value):
        value = value.strip().replace(" ", "_")
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            matches = [
                zone
                for zone in available_timezones()
                if value and value.casefold() in (zone.casefold(), zone.split("/")[-1].casefold())
            ]
            if len(matches) == 1:
                return matches[0]
            raise ValueError(
                "Use a city and region such as Europe/Athens or America/New_York."
            ) from exc
        return value

    @field_validator("morning", mode="before")
    @classmethod
    def clock(cls, value):
        if isinstance(value, str):
            for fmt in ("%H:%M", "%I:%M%p", "%I%p"):
                try:
                    return datetime.strptime(value.replace(" ", "").upper(), fmt).strftime("%H:%M")
                except ValueError:
                    pass
        raise ValueError("Use a local time such as 08:00 or 8 am.")

    @field_validator("subjects")
    @classmethod
    def subjects_known(cls, values):
        codes = set()
        for value in values:
            label = value.strip().casefold()
            options = [
                code
                for code, name in SUBJECT_NAMES.items()
                if label in (code.casefold(), name.casefold())
            ]
            if len(options) > 1:
                raise ValueError(
                    "Several subjects share that name. Choose a code from "
                    + ", ".join(options)
                    + "."
                )
            if not options:
                raise ValueError(
                    "Use an arXiv subject such as Software Engineering (cs.SE) or Digital Libraries (cs.DL)."
                )
            codes.add(options[0])
        return sorted(codes)

    def criteria(self):
        return {"interests": self.interests, "exclusions": self.exclusions}

    @property
    def minimum_tier(self):
        return 1 if self.adjacent else 2

    def revision(self, cfg: Settings):
        # The model labels adjacent work even when hidden. Presentation is a local filter.
        return digest(
            json.dumps(
                [self.criteria(), self.keywords, cfg.model, cfg.base_url, "hybrid-1"],
                sort_keys=True,
            )
        )
