"""Download the Sioux Falls network and derive the three input CSV files.

The Sioux Falls network (LeBlanc, Morlok and Pierskalla, 1975) is taken from the
Transportation Networks for Research repository, pinned to one commit. Its terms
restrict use to academic research, so this package does not redistribute the
files. This script downloads them, checks their SHA-256 digests, and writes the
derived files into ``src/exactfifo/scenarios/data/sioux_falls/``, a folder that
is not tracked by version control.

The derivation is as follows.

* Every link gets a uniform free speed of 60 km/h. Its length is the speed times
  the free-flow time, so a free-flow time of 6 minutes gives 6000 m. The TNTP
  file gives free-flow times in units of 0.01 h, and the script reads them as
  minutes.
* The jam density is four times the capacity divided by the speed, so a cell
  can hold four times the vehicles it holds at capacity. The receiving flow of
  the model has no wave-speed factor, so congestion moves back at the free speed.
* Each of the 24 zones becomes a physical node ``z`` plus an origin centroid
  ``100 + z`` and a destination centroid ``200 + z``. Dummy connectors
  ``1000 + z`` (from ``100 + z`` to ``z``) and ``2000 + z`` (from ``z`` to
  ``200 + z``) join them to the network.
* Demand is the origin-destination matrix scaled to 10 percent and spread
  uniformly over 60 periods of 30 s (a duration of 1800 s). Pairs with zero
  demand and intrazonal pairs are left out. The TNTP matrix is already 0.1 of
  the daily flows of LeBlanc et al. (1975), so the demand is 1 percent of them.

The script finally checks that each output file has the expected SHA-256 digest,
so the derived files are byte-identical to the reference inputs. It writes the
three files to ``.part`` files and renames them only after all three are
written, and it removes the ``.part`` files when a write fails. A failed
download or a failed write prints one line and exits with code 1.

Usage: ``python scripts/fetch_sioux_falls.py [--out DIR]``.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import sys
import urllib.request
from pathlib import Path

from exactfifo.scenarios.sioux_falls import OUTPUT_SHA256

COMMIT = "d1639b4ef218c17928ba573e806ddf8ba5e7ae6d"
BASE_URL = (
    "https://raw.githubusercontent.com/bstabler/TransportationNetworks/"
    f"{COMMIT}/SiouxFalls/"
)
SOURCE_SHA256 = {
    "SiouxFalls_net.tntp": "ace99b24cec69c273ff0cf3d6d074110177f0cc0ae24b0c7a9f4f4cb5e27635c",
    "SiouxFalls_trips.tntp": "56f9566857f3f66730fd5c4232258d7ee3ac2931a476526331afd062f4958de7",
    "SiouxFalls_node.tntp": "91c0b954dcfc6f6f08f48de1ce9d245261f5188a33aef76acf3ce1fff0809969",
}

FREE_SPEED_KMH = 60.0
DEMAND_SCALE = 0.1
NUM_PERIODS = 60
DURATION_S = 1800
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "src/exactfifo/scenarios/data/sioux_falls"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def download(name: str) -> str:
    """Download one source file and check its digest. Returns its text."""
    with urllib.request.urlopen(BASE_URL + name, timeout=60) as resp:
        data = resp.read()
    digest = _sha256(data)
    if digest != SOURCE_SHA256[name]:
        raise SystemExit(f"{name}: SHA-256 {digest} does not match the pinned digest")
    return data.decode("utf-8")


def parse_net(text: str) -> list[tuple[int, int, str, str]]:
    """Return ``(init, term, capacity, free_flow_time)`` per link, in file order."""
    rows = []
    body = text.split("<END OF METADATA>", 1)[1]
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("~"):
            continue
        f = line.rstrip(";").split()
        rows.append((int(f[0]), int(f[1]), f[2], f[4]))
    return rows


def parse_nodes(text: str) -> list[tuple[int, str, str]]:
    """Return ``(node, x, y)`` with each coordinate in shortest round-trip form."""
    rows = []
    for line in text.splitlines()[1:]:
        f = line.rstrip().rstrip(";").split()
        if f:
            rows.append((int(f[0]), repr(float(f[1])), repr(float(f[2]))))
    return rows


def parse_trips(text: str) -> dict[int, list[tuple[int, float]]]:
    """Return the demand per origin as ``(dest, trips)`` pairs in file order."""
    body = text.split("<END OF METADATA>", 1)[1]
    out: dict[int, list[tuple[int, float]]] = {}
    origin = None
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("Origin"):
            origin = int(line.split()[1])
            out[origin] = []
            continue
        for part in line.split(";"):
            if ":" in part:
                d, v = part.split(":")
                out[origin].append((int(d), float(v)))
    return out


def derive(net: str, trips: str, nodes: str) -> dict[str, bytes]:
    """Derive the node, link and demand CSV files as bytes."""
    node_rows = parse_nodes(nodes)
    zones = [n for n, _, _ in node_rows]

    node_lines = ["NodeID,X,Y,Type"]
    for kind, offset in (("SndNode", 0), ("o-centroid", 100), ("d-centroid", 200)):
        for n, x, y in node_rows:
            node_lines.append(f"{n + offset},{x},{y},{kind}")

    link_lines = [
        "LinkID,StNode,EnNode,FFTT,MinHW(0.1s/veh),dummy,FreeSpd(km/hour),"
        "Length(m),Jamdens(veh/km),Capacity"
    ]
    for i, (a, b, cap_s, fft_s) in enumerate(parse_net(net), start=1):
        cap = float(cap_s)
        fft_min = float(fft_s)
        fftt_ds = fft_min * 600.0
        length_m = FREE_SPEED_KMH * fft_min / 60.0 * 1000.0
        jam = 4.0 * cap / FREE_SPEED_KMH
        link_lines.append(
            f"{i},{a},{b},{fftt_ds:.0f},20,0,{FREE_SPEED_KMH:.0f},"
            f"{length_m:.1f},{jam:.4f},{cap:.4f}"
        )
    connector = "60,20,1,60,100.0,999.0,999999.0"
    for z in zones:
        link_lines.append(f"{1000 + z},{100 + z},{z},{connector}")
    for z in zones:
        link_lines.append(f"{2000 + z},{z},{200 + z},{connector}")

    header = "Orig,Dest,VehType,Duration,Number," + ",".join(str(k) for k in range(NUM_PERIODS))
    veh_lines = [header]
    for o, dests in parse_trips(trips).items():
        for d, v in dests:
            if o == d or v <= 0.0:
                continue
            number = v * DEMAND_SCALE
            per = number / NUM_PERIODS
            per_s = ",".join([f"{per:.6f}"] * NUM_PERIODS)
            veh_lines.append(f"{100 + o},{200 + d},small,{DURATION_S},{number:.4f},{per_s}")

    return {
        "SiouxFallsNode.csv": ("\n".join(node_lines) + "\n").encode(),
        "SiouxFallsLink.csv": ("\n".join(link_lines) + "\n").encode(),
        "SiouxFallsVehs.csv": ("\n".join(veh_lines) + "\n").encode(),
    }


def main(argv: list[str] | None = None) -> int:
    description = __doc__.splitlines()[0] if __doc__ else "Fetch the Sioux Falls input files."
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    try:
        sources = [download(n) for n in ("SiouxFalls_net.tntp", "SiouxFalls_trips.tntp", "SiouxFalls_node.tntp")]
    except (OSError, http.client.HTTPException) as e:
        # URLError, HTTPError, TimeoutError and ConnectionResetError are subclasses
        # of OSError. IncompleteRead and RemoteDisconnected are HTTPExceptions.
        print(f"download failed: {e}", file=sys.stderr)
        return 1
    files = derive(*sources)
    bad = [n for n, data in files.items() if _sha256(data) != OUTPUT_SHA256[n]]
    if bad:
        print(f"derived files differ from the reference inputs: {bad}", file=sys.stderr)
        return 1
    # Write every file to a .part file first, and rename only once all three are
    # written, so a failed write never leaves a mix of old and new files.
    parts = {name: args.out / (name + ".part") for name in files}
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            parts[name].write_bytes(data)
        for name, part in parts.items():
            part.replace(args.out / name)
    except OSError as e:
        print(f"writing the derived files failed: {e}", file=sys.stderr)
        return 1
    finally:
        for part in parts.values():
            part.unlink(missing_ok=True)
    print(f"wrote {len(files)} files to {args.out}; all digests match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
