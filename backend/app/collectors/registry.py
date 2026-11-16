from app.collectors.base import BaseCollector
from app.collectors.cisco import CiscoCollector
from app.collectors.generic import GenericCollector
from app.collectors.mikrotik import MikroTikCollector
from app.models import CollectorType

_COLLECTORS: dict[str, BaseCollector] = {}


def _collector_key(name: str | CollectorType) -> str:
    return name.value if isinstance(name, CollectorType) else name


def register_collector(
    name: str | CollectorType, collector: BaseCollector
) -> None:
    """Register a collector implementation under a stable name.

    Plugins use this same entry point; duplicate names are rejected so a
    plugin cannot silently replace the built-in collector.
    """
    key = _collector_key(name)
    if not key:
        raise ValueError("collector name must not be empty")
    if key in _COLLECTORS:
        raise ValueError(f"collector already registered: {key}")
    _COLLECTORS[key] = collector


def get_collector(collector: CollectorType | str) -> BaseCollector:
    key = _collector_key(collector)
    try:
        return _COLLECTORS[key]
    except KeyError as exc:
        raise ValueError(f"unsupported collector: {key}") from exc


def collector_names() -> tuple[str, ...]:
    return tuple(sorted(_COLLECTORS))


register_collector(CollectorType.GENERIC, GenericCollector())
register_collector(CollectorType.MIKROTIK, MikroTikCollector())
register_collector(CollectorType.CISCO, CiscoCollector())
