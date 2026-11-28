"""Network topology before discretization: nodes, links and their validation.

Node and link ids are ``int`` values read from the network files. Link
attributes keep the units of the input files: free speed in km/h, length in m,
jam density in veh/km and capacity in veh/h.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from collections.abc import Iterator


class NodeKind(Enum):
    """Role of a node in the network."""

    REGULAR = "Regular"
    ORIGIN = "Origin"
    DESTINATION = "Destination"

    @staticmethod
    def from_csv(s: str) -> "NodeKind":
        """Parse the ``Type`` column of a node file.

        ``SndNode`` is a regular node, ``o-centroid`` an origin and
        ``d-centroid`` a destination. Surrounding whitespace is ignored. Any
        other value raises ``ParseNodeKindError``.
        """
        t = s.strip()
        if t == "SndNode":
            return NodeKind.REGULAR
        if t == "o-centroid":
            return NodeKind.ORIGIN
        if t == "d-centroid":
            return NodeKind.DESTINATION
        raise ParseNodeKindError(t)


class ParseNodeKindError(ValueError):
    """Raised for an unknown node type string."""

    def __init__(self, value: str) -> None:
        super().__init__(f"unknown node type string: {value!r}")
        self.value = value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ParseNodeKindError) and other.value == self.value

    def __hash__(self) -> int:
        return hash(self.value)


@dataclass(frozen=True)
class Node:
    id: int
    x: float
    y: float
    kind: NodeKind


@dataclass(frozen=True)
class Link:
    """A directed link.

    ``fftt_ds`` is the free-flow travel time from the input file in deciseconds.
    It is informational only, since discretization derives travel time from
    the free speed and the length.
    """

    id: int
    start: int
    end: int
    fftt_ds: float
    min_headway_ds: float
    is_dummy: bool
    free_speed_kmh: float
    length_m: float
    jam_density_vpk: float
    capacity_vph: float


class NetworkError(ValueError):
    """A network that fails validation. ``args`` identifies the cause."""

    def __eq__(self, other: object) -> bool:
        return type(other) is type(self) and other.args == self.args

    def __hash__(self) -> int:
        return hash((type(self), self.args))


class DuplicateNode(NetworkError):
    def __init__(self, node: int) -> None:
        super().__init__(node)
        self.node = node

    def __str__(self) -> str:
        return f"duplicate node id {self.node}"


class DuplicateLink(NetworkError):
    def __init__(self, link: int) -> None:
        super().__init__(link)
        self.link = link

    def __str__(self) -> str:
        return f"duplicate link id {self.link}"


class DanglingLink(NetworkError):
    def __init__(self, link: int, node: int) -> None:
        super().__init__(link, node)
        self.link = link
        self.node = node

    def __str__(self) -> str:
        return f"link {self.link} references unknown node {self.node}"


class SelfLoopLink(NetworkError):
    """A link whose start and end are the same node.

    The cell graph would join the link's last cell to its own first cell, so
    the node models would process it twice per step and exceed its capacity.
    """

    def __init__(self, link: int, node: int) -> None:
        super().__init__(link, node)
        self.link = link
        self.node = node

    def __str__(self) -> str:
        return f"link {self.link} starts and ends at node {self.node}"


class InvalidLinkAttribute(NetworkError):
    def __init__(self, link: int, field: str, value: float) -> None:
        super().__init__(link, field, value)
        self.link = link
        self.field = field
        self.value = value

    def __str__(self) -> str:
        return f"link {self.link} has invalid {self.field} = {self.value}"


class Network:
    """A validated network.

    The constructor rejects duplicate ids, links that name an unknown node,
    self-loop links and real links with invalid attributes.

    Nodes are kept in ascending id order, which fixes the order in which the
    discretization visits them. Links keep their input order.
    """

    def __init__(self, nodes: list[Node], links: list[Link]) -> None:
        node_map: dict[int, Node] = {}
        for node in nodes:
            if node.id in node_map:
                raise DuplicateNode(node.id)
            node_map[node.id] = node
        seen: set[int] = set()
        for link in links:
            if link.id in seen:
                raise DuplicateLink(link.id)
            seen.add(link.id)
            for endpoint in (link.start, link.end):
                if endpoint not in node_map:
                    raise DanglingLink(link.id, endpoint)
            if link.start == link.end:
                raise SelfLoopLink(link.id, link.start)
        # Real links carry the bottleneck attributes, so they must be positive and
        # finite. Dummy connectors are pure conduits and are not checked.
        for link in links:
            if link.is_dummy:
                continue
            checks = (
                ("free_speed_kmh", link.free_speed_kmh, link.free_speed_kmh > 0.0),
                ("jam_density_vpk", link.jam_density_vpk, link.jam_density_vpk > 0.0),
                ("capacity_vph", link.capacity_vph, link.capacity_vph > 0.0),
                ("length_m", link.length_m, link.length_m >= 0.0 and math.isfinite(link.length_m)),
            )
            for field, value, ok in checks:
                if not math.isfinite(value) or not ok:
                    raise InvalidLinkAttribute(link.id, field, value)
        self._nodes: dict[int, Node] = {k: node_map[k] for k in sorted(node_map)}
        self._links: list[Link] = list(links)

    def nodes(self) -> Iterator[Node]:
        """Nodes in ascending id order."""
        return iter(self._nodes.values())

    def links(self) -> list[Link]:
        return self._links

    def node(self, node_id: int) -> Node | None:
        return self._nodes.get(node_id)

    def links_from(self, node_id: int) -> Iterator[Link]:
        """Links starting at ``node_id``, in link order. Time O(links)."""
        return (l for l in self._links if l.start == node_id)

    def links_into(self, node_id: int) -> Iterator[Link]:
        """Links ending at ``node_id``, in link order. Time O(links)."""
        return (l for l in self._links if l.end == node_id)
