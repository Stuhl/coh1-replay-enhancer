"""Build the building/upgrade build-time table from the local CoH installation.

Reads the loose RGD attribute cache (``<game>/cohframework/cache/attrib`` or an
extracted ``AttribArchive.sga``) and writes ``app/Data/buildtimes.json``.

The replay only records *orders*, so the production panel needs to know how
long a building or upgrade takes to finish. Squad build times already live in
``blueprints.json``; this covers the other two order categories.

Usage:
    py replay_enhancer/tools/build_buildtimes.py [--attrib <dir>] [--out <file>]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_blueprints import (  # noqa: E402
    Resolver, TIME_COST, TIME_SECONDS, number, table,
)

# Order name (as it appears in definitions.json / the replay) -> RGD path.
# Paths are relative to the attrib root, without the .rgd suffix.
BUILDINGS: dict[str, str] = {
    # United States
    "Barracks": "ebps/races/allies/buildings/barracks",
    "Weapons Support Center": "ebps/races/allies/buildings/support_weapons",
    "Motor Pool": "ebps/races/allies/buildings/motorpool",
    "Tank Depot": "ebps/races/allies/buildings/2nd_motorpool",
    "Supply Yard": "ebps/races/allies/buildings/quarter_master",
    "Medic Station": "ebps/races/allies/buildings/checkpoint",
    "Triage Center": "ebps/races/allies/buildings/triage_center",
    "Observation Post": "ebps/races/allies/buildings/secure_structure",
    "Machine Gun Emplacement": "ebps/races/allies/buildings/machine_gun_nest",
    "Mines": "ebps/races/allies/mines/allies_mine",
    "Mines(Riflemen)": "ebps/races/allies/mines/allies_mine",
    "Mines(Engineers)": "ebps/races/allies/mines/allies_mine",
    "Mines(Sappers)": "ebps/races/allies/mines/allies_mine",
    "Mines (Riflemen)": "ebps/races/allies/mines/allies_mine",
    "Barbed Wire": "ebps/races/allies/buildings/barbed_wire",
    "Barbed Wire(Riflemen)": "ebps/races/allies/buildings/barbed_wire",
    "Barbed Wire(Engineers)": "ebps/races/allies/buildings/barbed_wire",
    "Barbed Wire(Sappers)": "ebps/races/allies/buildings/barbed_wire",
    "Barbed Wire (Riflemen)": "ebps/races/allies/buildings/barbed_wire",
    "Barbed Wire (LGF)": "ebps/races/allies/buildings/barbed_wire",
    "Barbed Wire (SE PGren)": "ebps/races/axis_panzer_elite/buildings/barbed_wire",
    "Sand Bags": "ebps/races/allies/buildings/sand_bag",
    "Sandbags": "ebps/races/allies/buildings/sand_bag",
    "Sandbags(Engineers)": "ebps/races/allies/buildings/sand_bag",
    "Sandbags(Riflemen)": "ebps/races/allies/buildings/sand_bag",
    "Sandbags(Sappers)": "ebps/races/allies/buildings/sand_bag",
    "Sand Bags (Riflemen)": "ebps/races/allies/buildings/sand_bag",
    "Sandbags (LGF)": "ebps/races/allies/buildings/sand_bag",
    "Sandbags (Riflemen)": "ebps/races/allies/buildings/sand_bag",
    "Tank Traps": "ebps/races/allies/buildings/tank_traps",
    "Tank Traps(Engineers)": "ebps/races/allies/buildings/tank_traps",
    "Tank Traps(Riflemen)": "ebps/races/allies/buildings/tank_traps",
    "M2 105mm Howitzer": "ebps/races/allies/vehicles/m2a1_105mm_howitzer",
    # Wehrmacht
    "Wehrmacht Quarters": "ebps/races/axis/buildings/basic_support",
    "Krieg Barracks": "ebps/races/axis/buildings/platoon_support_building",
    "Sturm Armory": "ebps/races/axis/buildings/battalion_support_building",
    "Panzer Command": "ebps/races/axis/buildings/company_support_building",
    "Kampfkraft Centre": "ebps/races/axis/buildings/quarter_master",
    "Bunker": "ebps/races/axis/buildings/axis_bunker",
    "88mm Flak 36 AT/AA": "ebps/races/axis/vehicles/88mm_flak_36_at",
    "Flak 88mm 36 AT/AA": "ebps/races/axis/vehicles/88mm_flak_36_at",
    # British Commonwealth
    "25 Pounder Gun Howitzer": "ebps/races/allies_commonwealth/buildings/howitzer_gun_nest",
    "25 Pounder Howitzer Gun": "ebps/races/allies_commonwealth/buildings/howitzer_gun_nest",
    "Bofors 40mm Cannon": "ebps/races/allies_commonwealth/buildings/bofors_gun_nest",
    "17 Pounder AT Gun": "ebps/races/allies_commonwealth/buildings/anti_tank_gun_nest",
    "Vickers Machine Gun Emplacement": "ebps/races/allies_commonwealth/buildings/machine_gun_nest",
    "3'' Mortar Emplacement": "ebps/races/allies_commonwealth/buildings/mortar_gun_nest",
    "Detector for Radio Triangulation": "ebps/races/allies_commonwealth/buildings/detector_radio",
    "Slit Trench": "ebps/races/allies_commonwealth/buildings/slit_trench",
    "Casualty Clearing Station": "ebps/races/allies_commonwealth/buildings/casualty_clearing_station",
    # Panzer Elite
    "Kampfgruppe Kompanie": "ebps/races/axis_panzer_elite/buildings/kampfgruppe_kompanie",
    "Logistik Kompanie": "ebps/races/axis_panzer_elite/buildings/logistik_kompanie",
    "Panzer-Support Kommand": "ebps/races/axis_panzer_elite/buildings/panzer_artillerie_kommand",
    "Panzer-Jäger Kommand": "ebps/races/axis_panzer_elite/buildings/panzerjager_kommand",
    "Panzer-Jager Kommand": "ebps/races/axis_panzer_elite/buildings/panzerjager_kommand",
    "Flakvierling 38 20mm AA": "ebps/races/axis_panzer_elite/vehicles/flakvierling38_quad20mm_aagun",
    "Teller Mines": "ebps/races/axis_panzer_elite/mines/pe_teller_mine",
    "Road Blocks": "ebps/races/axis_panzer_elite/buildings/tank_traps",
}

UPGRADES: dict[str, str] = {
    # United States
    "Level 1 Production": "upgrade/allies/allies_resource_upgrade",
    "Level 2 Production": "upgrade/allies/allies_resource_upgrade_advanced",
    "M1918 Browning Automatic Rifle (BAR)": "upgrade/allies/weapon_package_bar",
    "M2 Flamethrower": "upgrade/allies/weapon_package_flamethrower",
    "Sticky Bombs": "upgrade/allies/armory_use_stickybomb",
    "Mk2 Grenades": "upgrade/allies/armory_throw_grenade",
    "Demolitions": "upgrade/allies/armory_satchel_charge",
    "M1A1C 76mm Gun": "upgrade/allies/armory_76mm_upgrade",
    "Defensive Smoke Screen": "upgrade/allies/armory_upgrade_smoke_screen",
    "Aid Station (Bunker)": "upgrade/allies/cp_aide_station_upgrade",
    "M2HB .50 cal Machine Gun": "upgrade/allies/items/allies_50cal_hmg_squad",
    "M2HB .50 cal Machine Gun (M18)": "upgrade/allies/items/allies_50cal_hellcat_turret_mount",
    "M2HB .50 cal Machine Gun (M8)": "upgrade/allies/items/allies_50cal_m8_greyhound",
    "M2HB .50 cal Machine Gun (M4)": "upgrade/allies/items/allies_50cal_sherman_turret_mount",
    "Quad .50 cal Maxson Mount": "upgrade/allies/items/allies_quad_50cal_maxson",
    "Bulldozer": "upgrade/allies/items/allies_sherman_bulldozer",
    "Crab Mine Flail": "upgrade/allies/items/allies_sherman_crab",
    "Minesweeper": "upgrade/allies/items/allies_squad_item_minesweeper",
    "Thompson SMG": "upgrade/allies/items/allies_rifle_squad_anti_infantry_package",
    "M18 57mm Recoilless Rifle": "upgrade/allies/items/allies_paratrooper_anti_tank_package",
    # Wehrmacht
    "Armor Skirts": "upgrade/axis/items/axis_squad_item_panzer_iv_armour_skirts",
    "Armor Skirts (P4 IST)": "upgrade/axis/items/axis_squad_item_panzer_iv_armour_skirts",
    "RPzB 54 Panzerschreck": "upgrade/axis/items/axis_squad_item_panzerschreck",
    "Panzerschreck": "upgrade/axis/items/axis_squad_item_panzerschreck",
    "MP40 Sub-Machine Gun": "upgrade/axis/items/axis_squad_item_volksgrenadier_smg",
    "MP44 Sturmgewehr (Assault Rifles)": "upgrade/axis/items/axis_squad_item_mp44",
    "MG42 Light Machine Gun": "upgrade/axis/items/axis_squad_item_mg42",
    "MG42 Heavy Machine Gun (Bunker)": "upgrade/axis/axis_bunker_mg42_addition",
    "MG42 gunner (P4 IST)": "upgrade/axis/items/axis_squad_item_stug_iv_top_mg42",
    "Panzerfaust": "upgrade/axis/items/axis_squad_item_panzerfaust",
    "Puma 50mm Gun": "upgrade/axis/items/axis_squad_item_50mm_puma",
    "Flammenwerfer 42": "upgrade/axis/items/axis_flammenwerfer42_flamethrower",
    "Flamenwerfer 42 (Pioneers)": "upgrade/axis/items/axis_flammenwerfer42_flamethrower",
    "Flammenwerfers (Halftrack)": "upgrade/axis/items/axis_halftrack_flammenwerfer",
    "Walking Stuka": "upgrade/axis/items/axis_halftrack_stuka",
    "Goliath": "upgrade/axis/items/axis_goliath_upgrade",
    "Frankfurt 42 Mine Detector": "upgrade/axis/items/axis_squad_item_minesweeper",
    "Repair Station (Bunker)": "upgrade/axis/axis_bunker_to_repair_facility",
    "Veteran Infantry": "upgrade/axis/veteran_infantry_1",
    "Crack Infantry": "upgrade/axis/veteran_infantry_2",
    "Elite Infantry": "upgrade/axis/veteran_infantry_3",
    "Veteran Support Units": "upgrade/axis/veteran_support_1",
    "Crack Support Units": "upgrade/axis/veteran_support_2",
    "Elite Support Units": "upgrade/axis/veteran_support_3",
    "Veteran Tanks": "upgrade/axis/veteran_tank_1",
    "Crack Tanks": "upgrade/axis/veteran_tank_2",
    "Elite Tanks": "upgrade/axis/veteran_tank_3",
    "Veteran Vehicles": "upgrade/axis/veteran_vehicle_1",
    "Crack Vehicles": "upgrade/axis/veteran_vehicle_2",
    "Elite Vehicles": "upgrade/axis/veteran_vehicle_3",
    "Escalate to Skirmish Phase": "upgrade/axis/research/phase_2",
    "Escalate to Assault Phase": "upgrade/axis/research/phase_3",
    "Escalate to Battle Phase": "upgrade/axis/research/phase_4",
    "Upgrade to Barracks": "upgrade/convert_ambient_building",
    "Upgrade to Barracks (FHQ)": "upgrade/convert_ambient_building",
    # British Commonwealth
    "Become Mobile": "upgrade/allies_cw/commonwealth_building_enable_mobile",
    "Secured Resourcing": "upgrade/allies_cw/commonwealth_building_economy_upgrade",
    "Speed Governors": "upgrade/allies_cw/commonwealth_building_speed_upgrade",
    "Lieutenant (Available From Command HQ)": "upgrade/allies_cw/commonwealth_building_lieutenant_upgrade",
    "Reinforce Point (FHQ)": "upgrade/allies_cw/commonwealth_building_enable_spawning",
    "Bren Light Machine Gun": "upgrade/allies_cw/items/commonwealth_sgt_bren_package",
    "PIAT": "upgrade/allies_cw/items/commonwealth_sgt_piat_package",
    "Rifle Grenades": "upgrade/allies_cw/items/commonwealth_sgt_rifle_grenade",
    "Expert Engineers": "upgrade/allies_cw/items/commonwealth_sgt_expert_engineer",
    "Disposal and Detection Section (Sappers)": "upgrade/allies_cw/items/commonwealth_sgt_demolitions",
    "Recon Element": "upgrade/allies_cw/items/commonwealth_sgt_recon_team",
    "Tank Crew Commander": "upgrade/allies_cw/items/commonwealth_tank_commander",
    "Tank Crew Commander (Firefly)": "upgrade/allies_cw/items/commonwealth_tank_commander_firefly",
    "Convert to MMG Carrier (BC)": "upgrade/allies_cw/items/commonwealth_bren_carrier_mmg_upgrade",
    "Mine Plow (Churchill)": "upgrade/allies_cw/items/commonwealth_churchill_mine_plow",
    "Littlejohn Adapter (Tetrarch)": "upgrade/allies_cw/items/commonwealth_tetrarch_littlejohn_adapter",
    # Panzer Elite
    "Advanced Repair": "upgrade/axis_pe/upgrade_advanced_repair",
    "Anti Tank Grenades": "upgrade/axis_pe/upgrade_at_grenade",
    "Artillerie Kommand": "upgrade/axis_pe/gebaude_heavy_arms",
    "Defensive Operations": "upgrade/axis_pe/upgrade_regeneration",
    "FG42 Assault Rifle": "upgrade/axis_pe/items/panzer_elite_falschirmjager_fg42_package",
    "Group Zeal": "upgrade/axis_pe/upgrade_mob_bonus",
    "Long-barreled 37mm Cannon": "upgrade/axis_pe/items/panzer_elite_hotchkiss_h35_gun",
    "Incendiary Grenades": "upgrade/axis_pe/upgrade_incendiary_grenade",
    "Increase Squad Sizes": "upgrade/axis_pe/upgrade_squad_size",
    "Jäger Kommand Upgrade": "upgrade/axis_pe/gebaude_light_arms_upgrade",
    "Jager Kommand Upgrade": "upgrade/axis_pe/gebaude_light_arms_upgrade",
    "Logistik Upgrade (SC)": "upgrade/axis_pe/items/panzer_elite_221_secure_package",
    "Spotting Scope": "upgrade/axis_pe/items/panzer_elite_hetzer_spotting_scope",
    "Sprint Ability": "upgrade/axis_pe/upgrade_sprint",
    "Veteran Sergeant": "upgrade/axis_pe/upgrade_vet_sgt",
    "Field Craft": "upgrade/axis_pe/upgrade_capture_rate",
    "Gewehr 43 Package": "upgrade/axis_pe/items/panzer_elite_squad_g43_package",
    "Kampfgruppe Kompanie Upgrade": "upgrade/axis_pe/struktur_armaments_upgrade",
    "Logistik Kompanie Upgrade": "upgrade/axis_pe/struktur_capital_upgrade",
    "Support Kommand Upgrade": "upgrade/axis_pe/gebaude_heavy_arms_upgrade",
    "Activate Panther Battlegroup": "upgrade/axis_pe/axis_pe_panther_battlegroup",
    "Defensive Bonus 1 (Infantry)": "upgrade/axis/veteran_infantry_1",
    "Defensive Bonus 2 (Infantry)": "upgrade/axis/veteran_infantry_2",
    "Defensive Bonus 3 (Infantry)": "upgrade/axis/veteran_infantry_3",
    "Offensive Bonus 1 (Infantry)": "upgrade/axis/veteran_infantry_1",
    "Offensive Bonus 2 (Infantry)": "upgrade/axis/veteran_infantry_2",
    "Offensive Bonus 3 (Infantry)": "upgrade/axis/veteran_infantry_3",
    "Defensive Bonus 1 (Vehicle)": "upgrade/axis/veteran_vehicle_1",
    "Defensive Bonus 2 (Vehicle)": "upgrade/axis/veteran_vehicle_2",
    "Defensive Bonus 3 (Vehicle)": "upgrade/axis/veteran_vehicle_3",
    "Offensive Bonus 1 (Vehicle)": "upgrade/axis/veteran_vehicle_1",
    "Offensive Bonus 2 (Vehicle)": "upgrade/axis/veteran_vehicle_2",
    "Offensive Bonus 3 (Vehicle)": "upgrade/axis/veteran_vehicle_3",
}


def find_time_cost(value: object) -> dict | None:
    """Depth-first search for the first TIME_COST table in an RGD tree."""
    if not isinstance(value, dict):
        return None
    if TIME_COST in value:
        found = table(value[TIME_COST])
        if found:
            return found
    for child in value.values():
        found = find_time_cost(child)
        if found:
            return found
    return None


def build(attrib: Path) -> dict:
    if not (attrib / "sbps").is_dir():
        raise SystemExit(
            f"missing attribute cache: {attrib}\n"
            "Extract WW2/Archives/AttribArchive.sga with Archive.exe first, "
            "or point --attrib at an existing cache.")

    resolver = Resolver(attrib)
    result: dict[str, dict[str, float]] = {"BUILDING": {}, "UPGRADE": {}}
    missing: list[str] = []

    for category, mapping in (("BUILDING", BUILDINGS), ("UPGRADE", UPGRADES)):
        for name, path in mapping.items():
            value = resolver.get(path)
            if not value:
                missing.append(f"{category}: {name} -> {path}")
                continue
            time_cost = find_time_cost(value)
            seconds = number(time_cost.get(TIME_SECONDS)) if time_cost else None
            if not seconds or seconds <= 0:
                missing.append(f"{category}: {name} -> {path} (no time)")
                continue
            result[category][name] = round(seconds, 2)

    if missing:
        print("unresolved entries:", file=sys.stderr)
        for line in missing:
            print("  " + line, file=sys.stderr)

    return {
        "version": "1",
        "source": "local installation",
        "build_times": result,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attrib", default=None, help="attribute cache directory")
    parser.add_argument("--out", default=None, help="output JSON path")
    args = parser.parse_args()

    here = Path(__file__).resolve()
    # tools -> replay_enhancer -> enhancer -> REPLAY_ENHANCER -> game install
    game_dir = here.parents[4]
    attrib = Path(args.attrib) if args.attrib else game_dir / "cohframework" / "cache" / "attrib"
    out = Path(args.out) if args.out else here.parents[1] / "app" / "Data" / "buildtimes.json"

    catalogue = build(attrib)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(catalogue, indent=1, ensure_ascii=False), encoding="utf-8")

    times = catalogue["build_times"]
    print(f"wrote {out}")
    for category, table_ in times.items():
        print(f"{category}: {len(table_)} entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
