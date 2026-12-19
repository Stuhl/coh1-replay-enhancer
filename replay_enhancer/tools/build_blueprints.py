"""Build the blueprint catalogue from the user's own CoH installation.

Reads the loose RGD cache that CoHFramework extracts from AttribArchive.sga
(``<game>/cohframework/cache/attrib``), resolves blueprint inheritance, and
writes ``app/Data/blueprints.json``.

Nothing extracted from the game is redistributed: the JSON is generated on the
user's machine from their own installation and only contains the fields the
metrics engine needs (display name, cost, population, build time, hitpoints).

Usage:
    py replay_enhancer/tools/build_blueprints.py [--game <dir>] [--out <file>]
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

# --- RGD field hashes (from cohframework UnitCatalogue.cpp) -----------------

REFERENCE = 0x49D60FAE
SQUAD_LOADOUT = 0xE5E5A333
SQUAD_UI = 0xBC66A3B7
UNIT_LIST = 0x8A3254B8
UI_INFO = 0x092474F8
SCREEN_NAME = 0x4E2CD8B4
COST_EXT = 0xE3506FDF
TIME_COST = 0x8A6E8012
TIME_SECONDS = 0x0338164A
COST = 0xE7056DB7
MANPOWER = 0xCBDEC7F1
FUEL = 0x6394C6BC
MUNITION = 0xC1A4CE60
POPULATION_EXT = 0xF7D90152
PERSONNEL_POP = 0x4CF1D507
HEALTH_EXT = 0x90255BA9
HITPOINTS = 0xF0A351FD
LOADOUT_COUNT = 0x4B20C920

# --- RGD reader -------------------------------------------------------------


def parse_table(data: bytes, offset: int, depth: int = 0) -> dict:
    if depth > 64:
        raise ValueError("RGD nesting too deep")
    count = struct.unpack_from("<I", data, offset)[0]
    descriptors = offset + 4
    values = descriptors + count * 12
    out: dict[int, object] = {}
    for index in range(count):
        field_hash, field_type, relative = struct.unpack_from(
            "<III", data, descriptors + index * 12)
        position = values + relative
        if field_type == 0:
            value = struct.unpack_from("<f", data, position)[0]
        elif field_type == 1:
            value = struct.unpack_from("<i", data, position)[0]
        elif field_type == 2:
            value = data[position] != 0
        elif field_type == 3:
            end = data.index(b"\x00", position)
            value = data[position:end].decode("latin1")
        elif field_type == 4:
            end = position
            while data[end:end + 2] != b"\x00\x00":
                end += 2
            value = data[position:end].decode("utf-16-le")
        elif field_type in (100, 101):
            value = parse_table(data, position, depth + 1)
        elif field_type == 254:
            value = None
        else:
            raise ValueError(f"unsupported RGD field type {field_type}")
        out[field_hash] = value
    return out


def read_rgd(path: Path) -> dict:
    data = path.read_bytes()
    if data[:15] != b"Relic Chunky\r\n\x1a":
        raise ValueError(f"{path}: bad Relic Chunky signature")
    descriptor_length = struct.unpack_from("<I", data, 52)[0]
    raw_length_offset = 68 + descriptor_length
    raw_length = struct.unpack_from("<I", data, raw_length_offset)[0]
    raw_offset = raw_length_offset + 4
    return parse_table(data[raw_offset:raw_offset + raw_length], 0)


def normalise(path: str) -> str:
    value = path.replace("\\", "/").lower()
    if value.endswith(".lua") or value.endswith(".rgd"):
        value = value[:-4]
    if value.startswith("attrib/"):
        value = value[7:]
    return value


def table(value: object) -> dict | None:
    return value if isinstance(value, dict) else None


def number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def text(value: object) -> str | None:
    return value if isinstance(value, str) else None


# --- Blueprint resolver -----------------------------------------------------


class Resolver:
    def __init__(self, root: Path):
        self.root = root
        self.cache: dict[str, dict | None] = {}

    def get(self, path: str, depth: int = 0) -> dict | None:
        key = normalise(path)
        if key in self.cache:
            return self.cache[key]
        if depth > 32:
            return None
        file = self.root / (key + ".rgd")
        if not file.is_file():
            self.cache[key] = None
            return None
        try:
            value = read_rgd(file)
        except Exception:
            self.cache[key] = None
            return None
        parent_ref = text(value.get(REFERENCE))
        if parent_ref:
            parent = self.get(parent_ref, depth + 1)
            if parent:
                value = merge(parent, value)
        self.cache[key] = value
        return value


def merge(base: dict, derived: dict) -> dict:
    result = dict(base)
    for key, value in derived.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


# --- Locale -----------------------------------------------------------------


def read_locale(files: list[Path]) -> dict[int, str]:
    result: dict[int, str] = {}
    for path in files:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if raw[:2] == b"\xff\xfe":
            raw = raw[2:]
        content = raw.decode("utf-16-le", errors="replace")
        for line in content.splitlines():
            tab = line.find("\t")
            if tab <= 0:
                continue
            try:
                key = int(line[:tab])
            except ValueError:
                continue
            value = line[tab + 1:].strip()
            if value:
                result[key] = value
    return result


def fallback_name(path: str) -> str:
    name = normalise(path).rsplit("/", 1)[-1].replace("_", " ")
    return " ".join(word.capitalize() for word in name.split())


# --- Catalogue --------------------------------------------------------------


def collect_references(value: object, prefix: str, out: list[str]) -> None:
    if isinstance(value, dict):
        for child in value.values():
            collect_references(child, prefix, out)
    elif isinstance(value, str):
        normal = normalise(value)
        if normal.startswith(prefix):
            out.append(normal)


def build(game_dir: Path) -> dict:
    attrib = game_dir / "cohframework" / "cache" / "attrib"
    if not (attrib / "sbps").is_dir():
        raise SystemExit(
            f"missing attribute cache: {attrib}\n"
            "Run the game once with CoHFramework installed, or extract "
            "WW2/Archives/AttribArchive.sga with Archive.exe first.")

    locale_files = sorted(game_dir.glob("CoH/Engine/Locale/*/*.ucs"))
    locale = read_locale(locale_files)
    resolver = Resolver(attrib)

    squads: dict[str, dict] = {}
    for file in sorted((attrib / "sbps").rglob("*.rgd")):
        relative = file.relative_to(attrib).with_suffix("").as_posix()
        squad = resolver.get(relative)
        if not squad:
            continue

        # Display name: squad UI ScreenName -> locale, else filename.
        name = fallback_name(relative)
        ui = table(squad.get(SQUAD_UI))
        if ui:
            screen = number(ui.get(SCREEN_NAME))
            if screen is None:
                info = table(ui.get(UI_INFO))
                if info:
                    screen = number(info.get(SCREEN_NAME))
            if screen is not None:
                localised = locale.get(int(screen))
                if localised:
                    name = localised

        # Members: SquadLoadout -> UnitList -> each entry references an ebps.
        members: list[tuple[str, float]] = []
        loadout = table(squad.get(SQUAD_LOADOUT))
        unit_list = table(loadout.get(UNIT_LIST)) if loadout else None
        if unit_list:
            for entry in unit_list.values():
                if not isinstance(entry, dict):
                    continue
                paths: list[str] = []
                collect_references(entry, "ebps/", paths)
                if not paths:
                    continue
                count = number(entry.get(LOADOUT_COUNT)) or 1.0
                members.append((paths[0], count))

        manpower = munitions = fuel = pop = build_time = hitpoints = 0.0
        entity_paths: list[str] = []
        for entity_path, count in members:
            entity = resolver.get(entity_path)
            if not entity:
                continue
            entity_paths.append(entity_path)
            cost_ext = table(entity.get(COST_EXT))
            time_cost = table(cost_ext.get(TIME_COST)) if cost_ext else None
            cost = table(time_cost.get(COST)) if time_cost else None
            if cost:
                manpower += (number(cost.get(MANPOWER)) or 0.0) * count
                munitions += (number(cost.get(MUNITION)) or 0.0) * count
                fuel += (number(cost.get(FUEL)) or 0.0) * count
            if time_cost:
                build_time += (number(time_cost.get(TIME_SECONDS)) or 0.0) * count
            population = table(entity.get(POPULATION_EXT))
            if population:
                pop += (number(population.get(PERSONNEL_POP)) or 0.0) * count
            health = table(entity.get(HEALTH_EXT))
            if health and hitpoints == 0.0:
                hitpoints = number(health.get(HITPOINTS)) or 0.0

        if not entity_paths:
            continue

        squads[relative] = {
            "name": name,
            "faction": relative.split("/")[2] if relative.count("/") >= 2 else "",
            "manpower": round(manpower),
            "munitions": round(munitions),
            "fuel": round(fuel),
            "pop": round(pop),
            "build_time": round(build_time, 1),
            "hitpoints": round(hitpoints),
            "entities": entity_paths,
        }

    return {
        "version": "1",
        "source": "local installation",
        "locale_files": [str(p.relative_to(game_dir)) for p in locale_files],
        "squads": squads,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", default=None, help="Company of Heroes install directory")
    parser.add_argument("--out", default=None, help="output JSON path")
    args = parser.parse_args()

    here = Path(__file__).resolve()
    # tools -> replay_enhancer -> enhancer -> REPLAY_ENHANCER -> game install
    game_dir = Path(args.game) if args.game else here.parents[4]
    out = Path(args.out) if args.out else here.parents[1] / "app" / "Data" / "blueprints.json"

    catalogue = build(game_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(catalogue, indent=1, ensure_ascii=False), encoding="utf-8")

    squads = catalogue["squads"]
    priced = sum(1 for s in squads.values() if s["manpower"] > 0)
    print(f"wrote {out}")
    print(f"squads: {len(squads)} (priced: {priced})")
    for key in list(squads)[:5]:
        s = squads[key]
        print(f"  {key}: {s['name']} mp={s['manpower']} mu={s['munitions']} "
              f"f={s['fuel']} pop={s['pop']} t={s['build_time']} hp={s['hitpoints']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
