"""Kleine Nachbildung der Vorlagenumgebung von Home Assistant für die Tests der HA-Pakete.

Die Rechenlogik der Pakete steckt in Jinja-Vorlagen. Die Tests laden die Vorlagen aus den
YAML-Dateien und rechnen sie hiermit durch. Ohne PyYAML/Jinja2 (z.B. im Ladestatistik-Add-on)
sind ``jinja2`` und ``yaml`` None; die Tests überspringen sich dann selbst.
"""
import ast
import datetime as dt
import re
import unicodedata
from zoneinfo import ZoneInfo

try:
    import jinja2
    import yaml
except ImportError:  # pragma: no cover
    jinja2 = yaml = None

TZ = ZoneInfo("Europe/Zurich")
JETZT = dt.datetime(2026, 12, 12, 10, 0, tzinfo=TZ).timestamp()
_FEHLT = object()


def _float(value, default=_FEHLT):
    try:
        return float(value)
    except (TypeError, ValueError):
        if default is _FEHLT:
            raise
        return default


def _int(value, default=_FEHLT):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        if default is _FEHLT:
            raise
        return default


def _round(value, precision=0, method="common", default=_FEHLT):
    try:
        result = round(float(value), precision)
    except (TypeError, ValueError):
        if default is _FEHLT:
            raise
        return default
    return int(result) if precision == 0 else result


def _as_timestamp(value, default=_FEHLT):
    if isinstance(value, dt.datetime):
        return value.timestamp()
    try:
        return dt.datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        if default is _FEHLT:
            raise
        return default


class HA:
    """Nachbildung der Vorlagenumgebung von Home Assistant, soweit die Pakete sie nutzen."""

    def __init__(self, states=None, attributes=None, now=JETZT):
        self.states = dict(states or {})
        self.attributes = dict(attributes or {})
        self.now = now
        self.env = jinja2.Environment(extensions=["jinja2.ext.loopcontrols", "jinja2.ext.do"])
        self.env.globals.update(
            states=lambda entity: self.states.get(entity, "unknown"),
            state_attr=lambda entity, name: self.attributes.get(entity, {}).get(name),
            has_value=lambda entity: self.states.get(entity, "unknown") not in ("unknown", "unavailable"),
            now=lambda: dt.datetime.fromtimestamp(self.now, TZ),
            as_timestamp=_as_timestamp,
        )
        self.env.filters.update(
            float=_float, int=_int, round=_round,
            timestamp_custom=lambda v, fmt, local=True, default=None:
                dt.datetime.fromtimestamp(float(v), TZ).strftime(fmt),
            timestamp_local=lambda v, default=None: dt.datetime.fromtimestamp(float(v), TZ).isoformat(),
        )

    def text(self, template, **variables):
        return self.env.from_string(template).render(**variables).strip()

    def render(self, template, **variables):
        """Wie HA: das Ergebnis wird nach Möglichkeit als Python-Wert gelesen."""
        text = self.text(template, **variables)
        try:
            return ast.literal_eval(text)
        except (ValueError, SyntaxError):
            return text


def slug(name: str) -> str:
    """Näherung an die Entity-ID, die Home Assistant aus einem Namen bildet."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def walk(node):
    """Alle Dicts einer verschachtelten YAML-Struktur."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)
