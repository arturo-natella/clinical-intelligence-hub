"""The services that the daily check asks."""

from typing import Iterable, Optional


def as_recorded(*names: Optional[str], details: Iterable[Optional[str]] = ()) -> str:
    """Such as "CYP2C19 *2/*2 (Poor Metabolizer)", without what the record doesn't say."""
    name = " ".join(filter(None, names))
    remark = " ".join(filter(None, details))
    return f"{name} ({remark})" if remark else name
