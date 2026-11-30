"""Ladestatistik Muttenz – Auslastung und Tarife öffentlicher Ladestationen.

Datenquelle: ich-tanke-strom.ch (Bundesamt für Energie BFE).
"""

import re

__version__ = "0.3.0"

_contact = ""


def set_contact(contact: str) -> None:
    """Optionale Kontaktangabe für den User-Agent (``[collector] user_agent_contact``).

    Standard ist leer: Nach aussen nennt sich das Programm dann nur mit Name und Version.
    """
    global _contact
    _contact = re.sub(r"[^\x21-\x7e]", "", str(contact or ""))[:200]


def user_agent() -> str:
    return f"ladestatistik/{__version__}" + (f" (+{_contact})" if _contact else "")
