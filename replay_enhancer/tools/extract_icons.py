"""Extract unit/building/upgrade icons from the local CoH1 installation.

The icons are Relic Chunky ``.rgt`` texture descriptors inside
``WW2/Archives/WW2Art.sga``. Each RGT embeds a zlib-compressed DXT5 texture
(``DATATDAT`` chunk) plus its dimensions (``DATATFMT`` chunk). This script
decodes them to PNG and writes a name -> file mapping for the app.

Nothing extracted from the game is redistributed: the PNGs are generated on
the user's machine from their own installation.

Usage:
    py replay_enhancer/tools/extract_icons.py [--game <dir>] [--out <dir>]
"""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import sys
import zlib
from pathlib import Path

# --- RGT (Relic Chunky) reader ---------------------------------------------

CHUNK_HEADER = 28  # kind(8) + version(4) + length(4) + nameLen(4) + 8 reserved


def _parse_chunks(data: bytes, start: int, end: int):
    """Yield (kind, payload_offset, payload_length) for every chunk."""
    pos = start
    while pos + CHUNK_HEADER <= end:
        kind = data[pos:pos + 8].decode("latin1")
        length = struct.unpack_from("<I", data, pos + 12)[0]
        name_len = struct.unpack_from("<I", data, pos + 16)[0]
        payload = pos + CHUNK_HEADER + name_len
        chunk_end = payload + length
        if chunk_end > end:
            break
        yield kind, payload, length
        if kind.startswith("FOLD"):
            yield from _parse_chunks(data, payload, chunk_end)
        pos = chunk_end


def read_rgt(path: Path) -> tuple[int, int, bytes]:
    """Return (width, height, dxt5_bytes) from an RGT texture file."""
    data = path.read_bytes()
    if data[:12] != b"Relic Chunky":
        raise ValueError(f"not a Relic Chunky file: {path}")
    width = height = 0
    compressed = None
    for kind, payload, length in _parse_chunks(data, 0x24, len(data)):
        if kind == "DATATFMT":
            width, height = struct.unpack_from("<II", data, payload)
        elif kind == "DATATDAT":
            compressed = data[payload:payload + length]
    if compressed is None or width == 0 or height == 0:
        raise ValueError(f"no texture data in {path}")
    raw = zlib.decompress(compressed)
    # raw = 16-byte header (0, w, h, ...) + DXT5 blocks
    return width, height, raw[16:]


# --- DXT5 decoder -----------------------------------------------------------

def _rgb565(c: int) -> tuple[int, int, int]:
    r = (c >> 11) & 0x1F
    g = (c >> 5) & 0x3F
    b = c & 0x1F
    return r * 255 // 31, g * 255 // 63, b * 255 // 31


def decode_dxt5(data: bytes, width: int, height: int) -> bytes:
    """Decode DXT5 blocks to RGBA8."""
    out = bytearray(width * height * 4)
    bw, bh = width // 4, height // 4
    pos = 0
    for by in range(bh):
        for bx in range(bw):
            block = data[pos:pos + 16]
            pos += 16
            a0, a1 = block[0], block[1]
            alpha_bits = int.from_bytes(block[2:8], "little")
            alphas = [a0, a1]
            if a0 > a1:
                for i in range(1, 7):
                    alphas.append(((7 - i) * a0 + i * a1) // 7)
            else:
                for i in range(1, 5):
                    alphas.append(((5 - i) * a0 + i * a1) // 5)
                alphas.append(0)
                alphas.append(255)
            c0 = struct.unpack_from("<H", block, 8)[0]
            c1 = struct.unpack_from("<H", block, 10)[0]
            r0, g0, b0 = _rgb565(c0)
            r1, g1, b1 = _rgb565(c1)
            colors = [(r0, g0, b0), (r1, g1, b1)]
            if c0 > c1:
                colors.append(((2 * r0 + r1) // 3, (2 * g0 + g1) // 3, (2 * b0 + b1) // 3))
                colors.append(((r0 + 2 * r1) // 3, (g0 + 2 * g1) // 3, (b0 + 2 * b1) // 3))
            else:
                colors.append(((r0 + r1) // 2, (g0 + g1) // 2, (b0 + b1) // 2))
                colors.append((0, 0, 0))
            color_bits = int.from_bytes(block[12:16], "little")
            for py in range(4):
                for px in range(4):
                    idx = py * 4 + px
                    a = alphas[(alpha_bits >> (idx * 3)) & 7]
                    r, g, b = colors[(color_bits >> (idx * 2)) & 3]
                    # RGT textures are stored bottom-up; flip vertically.
                    y = height - 1 - (by * 4 + py)
                    o = (y * width + bx * 4 + px) * 4
                    out[o:o + 4] = bytes((r, g, b, a))
    return bytes(out)


# --- PNG writer -------------------------------------------------------------

def write_png(path: Path, width: int, height: int, rgba: bytes) -> None:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        body = tag + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(rows, 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


# --- Name mapping -----------------------------------------------------------

# Order name (as it appears in definitions.json) -> RGT basename (without .rgt).
# The RGT files live under art/ui/ingame/portraits, upgrades, or icon.
UNIT_ICONS = {
    "Engineers": "unit_allied_engineer_portrait",
    "Heavy Machine Gun Team": "unit_allied_mg_portrait",
    "Mortar Team": "unit_allied_mortar_portrait",
    "Riflemen": "unit_allied_rifleman_portrait",
    "Sniper": "unit_allied_sniper_portrait",
    "Captain": "unit_allied_able_portrait",
    "HMG Commandos": "unit_cmnw_commando_mg_portrait",
    "Mortar Commandos": "unit_cmnw_commando_mortar_portrait",
    "PIAT Commandos": "unit_cmnw_commando_piat_portrait",
    "Commandos": "unit_cmnw_commando_portrait",
    "Lieutenant": "unit_cmnw_lieutenant_portrait",
    "Sappers": "unit_cmnw_sapper_portrait",
    "Infantry Section": "unit_cmnw_infantry_portrait",
    "Grenadiers": "unit_axis_grenadier_portrait",
    "MG42 Heavy Machine Gun": "unit_axis_mg_portrait",
    "Knight's Cross Holders": "unit_axis_knights_cross_portrait",
    "Gr. 34 8cm Mortar Team": "unit_axis_mortar_team_portrait",
    "Officer": "unit_axis_lieutenant_portrait",
    "Pioneers": "unit_axis_pioneer_portrait",
    "Volksgrenadiers": "unit_axis_volksgrenadier_portrait",
    "Panzer Grenadiers": "unit_pnze_panzer_grenadier_portrait",
    "Assault Grenadier Heavy Infantry": "unit_pnze_mp44_heavy_infantry_portrait",
    "Tank Buster Heavy Infantry": "unit_pnze_panzerfaust_portrait",
    "Airborne Ranger": "unit_allied_airborne_portrait",
    "Ranger": "unit_allied_ranger_portrait",
    "Medic": "unit_allied_medic_portrait",
    "Combat Medic": "unit_allied_combat_medic_portrait",
    "Fallschirmjäger": "unit_pnze_fallschirmjager_portrait",
    "Luftwaffe": "unit_pnze_luftwaffe_portrait",
    "Teller Mines": "unit_pnze_teller_mines_portrait",
}

BUILDING_ICONS = {
    "Barracks": "building_allied_barracks_portrait",
    "Tank Depot": "building_allied_tank_depot_portrait",
    "Motor Pool": "building_allied_motorpool_portrait",
    "Supply Yard": "building_allied_supply_yard_portrait",
    "Medic Station": "building_allied_aide_station_portrait",
    "Machine Gun Emplacement": "building_allied_mg_nest_portrait",
    "Mines": "building_allied_mines_portrait",
    "Barbed Wire": "building_allied_razorwire_portrait",
    "Sand Bags": "building_allied_sandbags_portrait",
    "Tank Traps": "building_allied_tank_traps_portrait",
    "Triage Center": "building_allied_triage_portrait",
    "Observation Post": "building_allied_checkpoint_portrait",
    "Weapons Support Center": "building_allied_armoury_portrait",
    "M2 105mm Howitzer": "building_allied_supply_drops_portrait",
    "17 Pounder AT Gun": "building_cmnw_at_gun_portrait",
    "Bofors 40mm Cannon": "building_cmnw_bofor_portrait",
    "25 Pounder Gun Howitzer": "building_cmnw_howitzer_portrait",
    "25 Pounder Howitzer Gun": "building_cmnw_howitzer_portrait",
    "Vickers Machine Gun Emplacement": "building_cmnw_mg_nest_portrait",
    "3'' Mortar Emplacement": "building_cmnw_mortar_portrait",
    "Detector for Radio Triangulation": "building_cmnw_radio_triangulation_portrait",
    "Slit Trench": "building_cmnw_slit_trench_portrait",
    "Casualty Clearing Station": "building_cmnw_triage_center_portrait",
    "Bunker": "building_axis_bunker_portrait",
    "Wehrmacht Quarters": "building_axis_quartermasters_portrait",
    "Panzer Command": "building_axis_howitzer_portrait",
    "Sturm Armory": "building_axis_basic_support_center_portrait",
    "Krieg Barracks": "building_axis_battalion_support_center_portrait",
    "Kampfkraft Centre": "building_axis_company_support_center_portrait",
    "88mm Flak 36 AT/AA": "building_pnze_flak88_portrait",
    "Flak 88mm 36 AT/AA": "building_pnze_flak88_portrait",
    "Flakvierling 38 20mm AA": "building_pnze_flak88_portrait",
    "Kampfgruppe Kompanie": "building_pnze_kampfgruppe_portrait",
    "Logistik Kompanie": "building_pnze_logistik_portrait",
    "Panzer-Support Kommand": "building_pnze_panzer_artillerie_portrait",
    "Panzer-Jäger Kommand": "building_pnze_panzer_jager_portrait",
    "Panzer-Jager Kommand": "building_pnze_panzer_jager_portrait",
    "Road Blocks": "building_pnze_tank_trap_portrait",
    "Teller Mines": "building_pnze_tank_trap_portrait",
}

UPGRADE_ICONS = {
    "Demolitions": "icon_upgrade_allied_demolitions",
    "Mk2 Grenades": "icon_upgrade_allied_grenade",
    "Defensive Smoke Screen": "icon_upgrade_allied_smoke",
    "Sticky Bombs": "icon_upgrade_allied_sticky_bomb",
    "Aid Station (Bunker)": "icon_upgrade_allied_med_kit",
    "M2HB .50 cal Machine Gun (M18)": "icon_upgrade_allied_50cal_greyhound_upgrade",
    "M2HB .50 cal Machine Gun (M8)": "icon_upgrade_allied_50cal_greyhound_upgrade",
    "M2HB .50 cal Machine Gun (M4)": "icon_upgrade_allied_50cal_sherman_upgrade",
    "M2HB .50 cal Machine Gun": "icon_upgrade_allied_50cal_sherman_upgrade",
    "M1A1C 76mm Gun": "icon_upgrade_allied_76mm_sherman_upgrade",
    "Armor Skirts": "icon_upgrade_armor_skirts",
    "M1918 Browning Automatic Rifle (BAR)": "icon_upgrade_allied_bar",
    "Quad .50 cal Maxson Mount": "icon_upgrade_allied_quad50_halftrack_upgrade",
    "Bulldozer": "icon_upgrade_allied_sherman_bulldozer",
    "Crab Mine Flail": "icon_upgrade_allied_sherman_crab",
    "Minesweeper": "icon_upgrade_allied_wirecutters",
    "Flammenwerfer 42": "icon_upgrade_axis_halftrack_flammerz",
    "Flamenwerfer 42 (Pioneers)": "icon_upgrade_axis_halftrack_flammerz",
    "Flammenwerfers (Halftrack)": "icon_upgrade_axis_halftrack_flammerz",
    "Walking Stuka": "icon_upgrade_axis_halftrack_stuka",
    "MG42 Heavy Machine Gun (Bunker)": "icon_upgrade_axis_mg42",
    "Puma 50mm Gun": "icon_upgrade_axis_puma_50mm",
    "M18 57mm Recoilless Rifle": "icon_upgrade_baker_recoil_double",
    "Bren Light Machine Gun": "icon_upgrade_cmnw_bren",
    "Mine Plow (Churchill)": "icon_upgrade_cmnw_churchill_mine_plow",
    "Speed Governors": "icon_upgrade_cmnw_cromwell_speed",
    "Disposal and Detection Section (Sappers)": "icon_upgrade_cmnw_disposal_detection",
    "PIAT": "icon_upgrade_cmnw_piat",
    "Recon Element": "icon_upgrade_cmnw_recon",
    "Rifle Grenades": "icon_upgrade_cmnw_rifle_grenadier",
    "Secured Resourcing": "icon_upgrade_cmnw_secured_resourcing",
    "Tank Crew Commander": "icon_upgrade_cmnw_tank_commander",
    "Littlejohn Adapter (Tetrarch)": "icon_upgrade_cmnw_tetrarch_little_john",
    "Advanced Repair": "icon_upgrade_pnze_advance_repair",
    "Anti Tank Grenades": "icon_upgrade_pnze_anti_tank_grenade",
    "Artillerie Kommand": "icon_upgrade_pnze_artillerie_kommand",
    "Defensive Operations": "icon_upgrade_pnze_defensive_operations",
    "FG42 Assault Rifle": "icon_upgrade_pnze_fg42",
    "Group Zeal": "icon_upgrade_pnze_group_zeal",
    "Long-barreled 37mm Cannon": "icon_upgrade_pnze_hotchkiss_h35_gun",
    "Incendiary Grenades": "icon_upgrade_pnze_incendiary_grenades",
    "Increase Squad Sizes": "icon_upgrade_pnze_increase_squad_sizes",
    "Jagdpanzer": "icon_upgrade_pnze_jagdpanzer",
    "Jäger Kommand Upgrade": "icon_upgrade_pnze_jager_kommand",
    "Jager Kommand Upgrade": "icon_upgrade_pnze_jager_kommand",
    "Logistik Upgrade (SC)": "icon_upgrade_pnze_logistics_car",
    "Spotting Scope": "icon_upgrade_pnze_spotting_scope",
    "Veteran Sergeant": "icon_upgrade_pnze_veteran_sergeant",
    "Gewehr 43 Package": "package_gewehr43",
    "MG42 Light Machine Gun": "package_mg42",
    "MP40 Sub-Machine Gun": "package_mp40_smg",
    "MP44 Sturmgewehr (Assault Rifles)": "package_mp44_smg",
    "RPzB 54 Panzerschreck": "package_panzerschrek",
    "Panzerschreck": "package_panzerschrek",
}


def _find_rgt(extract_dir: Path, basename: str) -> Path | None:
    for sub in ("portraits", "upgrades", "icon"):
        candidate = extract_dir / "art" / "ui" / "ingame" / sub / f"{basename}.rgt"
        if candidate.is_file():
            return candidate
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", default=None, help="Company of Heroes install directory")
    parser.add_argument("--out", default=None, help="output icon directory")
    parser.add_argument("--extract", default=None, help="existing Archive.exe extraction dir")
    args = parser.parse_args()

    here = Path(__file__).resolve()
    game_dir = Path(args.game) if args.game else here.parents[4]
    out_dir = Path(args.out) if args.out else here.parents[1] / "app" / "Data" / "icons"
    extract_dir = Path(args.extract) if args.extract else here.parents[2] / "_extract"

    if not (extract_dir / "art" / "ui" / "ingame").is_dir():
        archive = game_dir / "WW2" / "Archives" / "WW2Art.sga"
        archive_exe = game_dir / "Archive.exe"
        if not archive.is_file() or not archive_exe.is_file():
            print(f"missing {archive} or {archive_exe}", file=sys.stderr)
            return 2
        print(f"extracting {archive} -> {extract_dir} ...")
        subprocess.run([str(archive_exe), "-a", str(archive), "-e", str(extract_dir)], check=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    mapping: dict[str, dict[str, str]] = {"UNIT": {}, "BUILDING": {}, "UPGRADE": {}}
    missing: list[str] = []

    for category, table in (("UNIT", UNIT_ICONS), ("BUILDING", BUILDING_ICONS), ("UPGRADE", UPGRADE_ICONS)):
        for name, basename in table.items():
            rgt = _find_rgt(extract_dir, basename)
            if rgt is None:
                missing.append(f"{category}:{name} -> {basename}.rgt")
                continue
            try:
                width, height, dxt5 = read_rgt(rgt)
                rgba = decode_dxt5(dxt5, width, height)
            except Exception as exc:  # noqa: BLE001
                missing.append(f"{category}:{name} -> {basename}.rgt ({exc})")
                continue
            png_name = f"{basename}.png"
            write_png(out_dir / png_name, width, height, rgba)
            mapping[category][name] = png_name

    (out_dir.parent / "icons.json").write_text(
        json.dumps(mapping, indent=1, ensure_ascii=False), encoding="utf-8")

    total = sum(len(v) for v in mapping.values())
    print(f"wrote {total} icons to {out_dir}")
    for category, entries in mapping.items():
        print(f"  {category}: {len(entries)}")
    if missing:
        print(f"missing {len(missing)}:")
        for line in missing:
            print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
