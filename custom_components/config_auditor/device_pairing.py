"""Which entity of a new device takes the place of which entity of the old one.

Two devices of different brands name and split their entities differently, and
nothing in Home Assistant says that one stands for the other. What they measure
or drive does: the domain, the device class, the unit, then the name.

A pair is proposed only when one candidate stands out. A wrong pair would give
an automation another sensor without a word, so between two equal candidates
none is chosen: they are listed, best first, for the user to choose.

Works on registry entries, or on anything with the same attributes, and never
sees ``hass``.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any, NamedTuple

# Confidence of a pair.
SURE = "sure"
LIKELY = "likely"
CHOSEN = "chosen"  # by the user

# A device has one of these because that is what it is: the only light of a
# lamp replaces the only light of another, whatever their names. The only
# `select` of each can be about anything.
_MAIN_DOMAINS = frozenset({
    "alarm_control_panel", "camera", "climate", "cover", "device_tracker", "fan",
    "humidifier", "lawn_mower", "light", "lock", "media_player", "remote", "siren",
    "switch", "vacuum", "valve", "water_heater",
})

_SAME_NAME = 4
_SAME_CLASS = 3
_SAME_UNIT = 1


class Pair(NamedTuple):
    """``new`` takes the place of ``old``, both entity ids."""

    old: str
    new: str
    confidence: str


class Pairing(NamedTuple):
    pairs: list[Pair]
    # Every old entity -> the new ones that could replace it, best first.
    candidates: dict[str, list[str]]


def domain_of(entity_id: str) -> str:
    return entity_id.partition(".")[0]


def pair_entities(old: Iterable[Any], new: Iterable[Any]) -> Pairing:
    """The pairs that stand out, and the candidates of every old entity."""
    old, new = list(old), list(new)
    scores: dict[tuple[str, str], int] = {}
    for one in old:
        for other in new:
            if (score := _likeness(one, other)) is not None:
                scores[one.entity_id, other.entity_id] = score

    candidates = {
        one.entity_id: sorted(
            (b for a, b in scores if a == one.entity_id),
            key=lambda b, a=one.entity_id: (-scores[a, b], b),
        )
        for one in old
    }
    wanted_by = Counter(b for _, b in scores)

    pairs: list[Pair] = []
    taken: set[str] = set()
    for score in sorted(set(scores.values()), reverse=True):
        level = [
            key for key, value in scores.items()
            if value == score and taken.isdisjoint(key)
        ]
        as_old, as_new = Counter(a for a, _ in level), Counter(b for _, b in level)
        for a, b in level:
            alone = len(candidates[a]) == 1 and wanted_by[b] == 1
            confidence = _confidence(score, alone, domain_of(a))
            if confidence and as_old[a] == as_new[b] == 1:
                pairs.append(Pair(a, b, confidence))
        # Equal candidates are not left for a weaker match to pick among.
        if score >= _SAME_CLASS:
            taken.update(as_old, as_new)
        else:
            taken.update(entity for pair in pairs for entity in pair[:2])

    order = {one.entity_id: index for index, one in enumerate(old)}
    pairs.sort(key=lambda pair: order[pair.old])
    return Pairing(pairs, candidates)


def what_it_is(entities: Iterable[Any]) -> list[Any]:
    """The entities a device is there for: the switch of a plug, not the quality
    of its signal, which any device of the network has too."""
    entities = list(entities)
    own = [entity for entity in entities if not entity.entity_category]
    return [entity for entity in own if domain_of(entity.entity_id) in _MAIN_DOMAINS] or own or entities


def how_many_fit(old: Iterable[Any], new: Iterable[Any]) -> int:
    """How many entities of a device have at least one that could replace them."""
    new = list(new)
    return sum(any(_likeness(one, other) is not None for other in new) for one in old)


def same_class(one: Any, other: Any) -> bool:
    """Whether both have a device class, and the same one."""
    return bool(_class(one)) and _class(one) == _class(other)


def _likeness(old: Any, new: Any) -> int | None:
    """How much two entities have in common, or None if one cannot replace the other."""
    domain = domain_of(old.entity_id)
    if domain != domain_of(new.entity_id):
        return None
    # The switch of a plug, against the one for its status light.
    if bool(old.entity_category) != bool(new.entity_category):
        return None
    classes = _class(old), _class(new)
    if all(classes) and classes[0] != classes[1]:
        return None
    units = old.unit_of_measurement or None, new.unit_of_measurement or None
    # Home Assistant converts units within a device class, °F to °C. Elsewhere,
    # two units are two quantities, and a sensor without one gives a text.
    if units[0] != units[1] and not (all(units) and all(classes)):
        return None

    score = 0
    if all(classes):
        score += _SAME_CLASS
    if units[0] and units[0] == units[1]:
        score += _SAME_UNIT
    if _same_name(old, new):
        score += _SAME_NAME
    return score


def _confidence(score: int, alone: bool, domain: str) -> str | None:
    """How sure a pair is, or None when it is not worth proposing."""
    if score >= _SAME_NAME + _SAME_CLASS or (alone and score >= _SAME_CLASS):
        return SURE
    if alone and domain in _MAIN_DOMAINS:
        return SURE
    return LIKELY if score >= _SAME_CLASS else None


def _class(entry: Any) -> str | None:
    value = entry.device_class or entry.original_device_class
    return str(value) if value else None


def _same_name(old: Any, new: Any) -> bool:
    key = getattr(old, "translation_key", None)
    if key and key == getattr(new, "translation_key", None):
        return True
    return _name(old) == _name(new)


def _name(entry: Any) -> str:
    """The name the integration gave, without the device's. Empty for the main
    entity of a device, which is called like it."""
    name = getattr(entry, "original_name_unprefixed", None)
    if name is None:
        name = entry.original_name
    return (name or "").strip().casefold()
