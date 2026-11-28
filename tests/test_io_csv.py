"""Input checks of the CSV readers: repeated header columns, a byte order mark
in text, and demand rows that cannot describe a trip."""
from __future__ import annotations

import pytest

from exactfifo.io_csv import IoError, read_demand_from, read_network_from

NODES = "NodeID,X,Y,Type\n100,0.0,0.0,o-centroid\n1,1.0,0.0,SndNode\n105,2.0,0.0,d-centroid\n"
HEADER = "LinkID,StNode,EnNode,FFTT,MinHW(0.1s/veh),dummy,FreeSpd(km/hour),Length(m),Jamdens(veh/km),Capacity"
ROWS = "11,100,1,400.0,20.0,1,40.0,1000.0,135.0,1800.0\n1,1,105,400.0,20.0,0,40.0,1000.0,135.0,1800.0\n"
LINKS = HEADER + "\n" + ROWS
VEHS_HEADER = "Orig,Dest,VehType,Duration,Number,T0\n"


def test_a_repeated_link_column_is_refused():
    links = HEADER + ",Capacity\n" + ROWS.replace("1800.0\n", "1800.0,5\n")
    with pytest.raises(IoError, match="'Capacity' more than once"):
        read_network_from(NODES, links)


def test_a_repeated_node_column_is_refused():
    with pytest.raises(IoError, match="'X' more than once"):
        read_network_from(NODES.replace("Type\n", "Type,X\n", 1).replace("centroid\n", "centroid,9\n").replace("SndNode\n", "SndNode,9\n"), LINKS)


def test_a_byte_order_mark_in_text_is_skipped():
    net = read_network_from("﻿" + NODES, "﻿" + LINKS)
    assert [link.id for link in net.links()] == [11, 1]
    assert read_demand_from("﻿" + VEHS_HEADER + "100,105,1,60,2,2.0\n").entries[0].origin == 100


def test_a_demand_row_from_a_node_to_itself_is_refused():
    with pytest.raises(IoError, match=r"100 to 100 has the same origin and destination \(line 3\)"):
        read_demand_from(VEHS_HEADER + "100,105,1,60,2,2.0\n100,100,1,60,2,2.0\n")


@pytest.mark.parametrize(
    "row, role",
    [("999,105,1,60,2,2.0\n", "origin 999"), ("100,998,1,60,2,2.0\n", "destination 998")],
)
def test_a_demand_row_naming_an_unknown_node_is_refused(row, role):
    net = read_network_from(NODES, LINKS)
    with pytest.raises(IoError, match=rf"names {role}, which the network lacks \(line 2\)"):
        read_demand_from(VEHS_HEADER + row, net)


def test_known_nodes_pass_the_network_check():
    net = read_network_from(NODES, LINKS)
    assert read_demand_from(VEHS_HEADER + "100,105,1,60,2,2.0\n", net).entries[0].per_period == [2.0]
