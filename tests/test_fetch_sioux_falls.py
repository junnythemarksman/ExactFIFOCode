"""Offline tests of ``scripts/fetch_sioux_falls.py``.

The parsers and the derivation run on a few synthetic TNTP lines, and the
download error path runs with ``urllib.request.urlopen`` replaced, so no test
touches the network.
"""
from __future__ import annotations

import http.client
import importlib.util
import pathlib
import urllib.error
from pathlib import Path

import pytest

from exactfifo.scenarios import sioux_falls

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "fetch_sioux_falls.py"


def _load():
    spec = importlib.util.spec_from_file_location("fetch_sioux_falls", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fetch = _load()

NET = """<NUMBER OF ZONES> 2
<END OF METADATA>

~ init_node term_node capacity length free_flow_time b power speed toll link_type ;
\t1\t2\t25900.20064\t6\t6\t0.15\t4\t0\t0\t1\t;
\t2\t1\t4958.180928\t4\t4\t0.15\t4\t0\t0\t1\t;
"""

NODES = """Node\tX\tY\t;
1\t-96.77041974\t43.61282792\t;
2\t-96.71125063\t43.60581298\t;
"""

TRIPS = """<NUMBER OF ZONES> 2
<END OF METADATA>

Origin  1
    1 :      0.0;    2 :    600.0;

Origin  2
    1 :    300.0;    2 :      0.0;
"""


def test_parse_net_reads_capacity_and_free_flow_time_as_text():
    assert fetch.parse_net(NET) == [(1, 2, "25900.20064", "6"), (2, 1, "4958.180928", "4")]


def test_parse_nodes_keeps_shortest_round_trip_coordinates():
    assert fetch.parse_nodes(NODES) == [
        (1, "-96.77041974", "43.61282792"),
        (2, "-96.71125063", "43.60581298"),
    ]


def test_parse_trips_groups_destinations_by_origin():
    assert fetch.parse_trips(TRIPS) == {1: [(1, 0.0), (2, 600.0)], 2: [(1, 300.0), (2, 0.0)]}


def test_derive_builds_nodes_links_and_demand():
    files = fetch.derive(NET, TRIPS, NODES)
    nodes = files["SiouxFallsNode.csv"].decode().splitlines()
    assert nodes[0] == "NodeID,X,Y,Type"
    assert nodes[1:] == [
        "1,-96.77041974,43.61282792,SndNode",
        "2,-96.71125063,43.60581298,SndNode",
        "101,-96.77041974,43.61282792,o-centroid",
        "102,-96.71125063,43.60581298,o-centroid",
        "201,-96.77041974,43.61282792,d-centroid",
        "202,-96.71125063,43.60581298,d-centroid",
    ]
    links = files["SiouxFallsLink.csv"].decode().splitlines()
    # Free-flow time 6 read as minutes at 60 km/h gives 6000 m and 3600 tenths of a second.
    assert links[1] == "1,1,2,3600,20,0,60,6000.0,1726.6800,25900.2006"
    assert links[3:] == [
        "1001,101,1,60,20,1,60,100.0,999.0,999999.0",
        "1002,102,2,60,20,1,60,100.0,999.0,999999.0",
        "2001,1,201,60,20,1,60,100.0,999.0,999999.0",
        "2002,2,202,60,20,1,60,100.0,999.0,999999.0",
    ]
    vehs = files["SiouxFallsVehs.csv"].decode().splitlines()
    # Intrazonal pairs and zero demand are dropped; 600 trips scaled to 10 percent over 60 periods.
    assert len(vehs) == 3
    assert vehs[1].startswith("101,202,small,1800,60.0000,1.000000,")
    assert vehs[2].startswith("102,201,small,1800,30.0000,0.500000,")
    assert len(vehs[1].split(",")) == 5 + 60


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("no route to host"),
        urllib.error.HTTPError("https://example.invalid", 404, "Not Found", {}, None),
        TimeoutError("timed out"),
        ConnectionResetError(104, "Connection reset by peer"),
        http.client.IncompleteRead(b"partial", 10),
        http.client.RemoteDisconnected("Remote end closed connection without response"),
    ],
)
def test_download_error_exits_1_with_one_line(monkeypatch, tmp_path, capsys, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(fetch.urllib.request, "urlopen", fail)
    assert fetch.main(["--out", str(tmp_path / "out")]) == 1
    err = capsys.readouterr().err
    assert err.startswith("download failed:") and err.count("\n") == 1
    assert not (tmp_path / "out").exists()


def test_failed_write_exits_1_and_leaves_no_part_files(monkeypatch, tmp_path, capsys):
    files = {"A.csv": b"a", "B.csv": b"b"}
    monkeypatch.setattr(fetch, "download", lambda name: "")
    monkeypatch.setattr(fetch, "derive", lambda *sources: files)
    monkeypatch.setattr(fetch, "OUTPUT_SHA256", {n: fetch._sha256(d) for n, d in files.items()})
    write_bytes = pathlib.Path.write_bytes

    def fail_on_b(self, data):
        if self.name == "B.csv.part":
            raise OSError(28, "No space left on device")
        return write_bytes(self, data)

    monkeypatch.setattr(pathlib.Path, "write_bytes", fail_on_b)
    out = tmp_path / "out"
    assert fetch.main(["--out", str(out)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("writing the derived files failed:") and err.count("\n") == 1
    assert sorted(p.name for p in out.iterdir()) == []


def test_script_and_package_share_one_digest_table():
    assert fetch.OUTPUT_SHA256 is sioux_falls.OUTPUT_SHA256
