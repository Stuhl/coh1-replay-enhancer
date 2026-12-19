"""Verify that one or more replays decode cleanly.

Usage: py verify_samples.py replay1.rec [replay2.rec ...]
"""

import sys
from pathlib import Path

from coh_parser import parse_replay


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: py verify_samples.py replay1.rec [replay2.rec ...]")
        return 2

    failures = 0
    for name in sys.argv[1:]:
        try:
            replay = parse_replay(name)
        except Exception as exc:  # noqa: BLE001 - report any parse failure
            failures += 1
            print(f"FAIL {Path(name).name}: {exc}")
            continue

        print(f"OK   {Path(name).name}")
        print(f"     map: {replay['map_label']}")
        print("     players: " + ", ".join(
            f"{p['name']} ({p['faction']}, id {p.get('id')})" for p in replay["players"]))
        print(f"     format: outer v{replay['outer_version']} / Chunky {replay['relic_chunky_version']}")
        print(f"     tick packets: {replay['tick_packets']:,}   last tick: {replay['last_tick']:,}")
        print(f"     duration: {replay['duration_seconds']:.1f} s")
        print(f"     actions: {len(replay['actions']):,}   chat: {len(replay['chat'])}")
        print(f"     build order entries: {len(replay['build_order']['entries'])}")
        counts = ", ".join(f"{k}:{v}" for k, v in sorted(replay["build_order"]["counts"].items()))
        print(f"     order mix: {counts or 'none'}")
        for player, stats in replay["command_stats"].items():
            print(f"     CPM {player}: {stats['cpm']} over {stats['minutes']:.1f} min")
        if replay["warnings"]:
            failures += 1
            print(f"     WARN {replay['warnings']}")
        if not replay["actions"]:
            failures += 1
            print("     FAIL no actions decoded")

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())