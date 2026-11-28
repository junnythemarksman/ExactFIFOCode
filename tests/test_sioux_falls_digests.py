"""``sioux_falls.build`` checks each derived file against its pinned SHA-256 digest.

These tests run without the real data. They point ``DATA_DIR`` at small
synthetic files and replace the digest table where a file should pass.
"""
from __future__ import annotations

import hashlib

import pytest

from exactfifo.io_csv import IoError
from exactfifo.scenarios import sioux_falls

NODES = "NodeID,X,Y,Type\n100,0,0,o-centroid\n1,0,0,SndNode\n200,0,0,d-centroid\n"
LINKS = (
    "LinkID,StNode,EnNode,FFTT,MinHW(0.1s/veh),dummy,FreeSpd(km/hour),Length(m),Jamdens(veh/km),Capacity\n"
    "11,100,1,60,20,1,60,100.0,999.0,999999.0\n"
    "21,1,200,60,20,1,60,100.0,999.0,999999.0\n"
)
VEHS = "Orig,Dest,VehType,Duration,Number,0\n100,200,small,30,1.0,1.0\n"
FILES = {"SiouxFallsNode.csv": NODES, "SiouxFallsLink.csv": LINKS, "SiouxFallsVehs.csv": VEHS}


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    for name, text in FILES.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(sioux_falls, "DATA_DIR", tmp_path)
    return tmp_path


def test_files_with_the_pinned_digests_load(data_dir, monkeypatch):
    digests = {n: hashlib.sha256(t.encode()).hexdigest() for n, t in FILES.items()}
    monkeypatch.setattr(sioux_falls, "OUTPUT_SHA256", digests)
    assert sioux_falls.available()
    net, demand = sioux_falls.build()
    assert [link.id for link in net.links()] == [11, 21]
    assert [(e.origin, e.dest) for e in demand.entries] == [(100, 200)]


def test_a_file_with_another_digest_is_refused_by_name(data_dir):
    assert sioux_falls.available()
    with pytest.raises(IoError, match=r"SiouxFallsNode\.csv has SHA-256 .* not the pinned"):
        sioux_falls.build()


def test_one_changed_byte_is_refused(data_dir, monkeypatch):
    digests = {n: hashlib.sha256(t.encode()).hexdigest() for n, t in FILES.items()}
    monkeypatch.setattr(sioux_falls, "OUTPUT_SHA256", digests)
    (data_dir / "SiouxFallsVehs.csv").write_text(VEHS.replace("1.0,1.0", "1.0,2.0"), encoding="utf-8")
    with pytest.raises(IoError, match=r"SiouxFallsVehs\.csv"):
        sioux_falls.build()
