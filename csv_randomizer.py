"""
csv_randomizer.py
=================
Interactive and CLI random player generator for `players.csv`.
Supports exact Forward (F), Defenseman (D), and Goalie (G) counts,
filtered or weighted nationalities (validated against FHM's 244 nations),
position-matched templates, realistic height/weight/DOB/handedness, and
overwrite or append output.
"""

from __future__ import annotations

import calendar
import csv
import os
import random
from typing import Any, Dict, List, Optional, Tuple

from config_loader import (
    ABILITY_OPTIONS,
    CSV_COLUMNS,
    estimate_runtime_seconds,
    format_duration,
    load_and_validate_players,
    resolve_nation,
)

FORWARD_POSITIONS = ["Left Wing", "Centre", "Right Wing"]
DEFENCE_POSITIONS = ["Left Defenceman", "Right Defenceman"]

_FIRST_NAMES = [
    "Alex", "Tomas", "Lukas", "Mateo", "Carlos", "Diego", "Noah", "Liam",
    "Owen", "Jack", "Max", "Mikko", "Jonas", "Henrik", "Viktor", "Filip",
    "David", "Daniel", "Samuel", "Gabriel", "Ryan", "Tyler", "Connor", "Kyle",
    "Marco", "Rafael", "Luis", "Andres", "Niklas", "Elias", "Oscar", "Anton",
]
_LAST_NAMES = [
    "Miller", "Johnson", "Brown", "Taylor", "Wilson", "Anderson", "Smith", "Martin",
    "Mendoza", "Valdez", "Hernandez", "Salazar", "Romero", "Herrera", "Lopez", "Rivera",
    "Lindholm", "Berg", "Nystrom", "Kovacs", "Novak", "Horak", "Dvorak", "Makarov",
    "Petrov", "Korhonen", "Virtanen", "Saito", "Bouchard", "Roy", "Tremblay", "Gagnon",
]


MAJOR_HOCKEY_NATIONS = [
    "Canada",
    "The United States",
    "Sweden",
    "Finland",
    "Russia",
    "Czechia",
    "Slovakia",
    "Switzerland",
    "Germany",
]


def build_auto_nation_weights(
    primary_nation: Dict[str, Any],
    nations: List[Dict[str, Any]],
    nations_file_order: Optional[List[Dict[str, Any]]] = None,
    majority_pct: float = 70.0,
) -> List[Tuple[str, float]]:
    """
    Build weighted nationality pool giving `majority_pct` (default 70%) to the
    league's primary nation and distributing the remaining weight across
    same-continent regional nations + major hockey nations.
    """
    pct = max(10.0, min(100.0, float(majority_pct)))
    primary_name = primary_nation["name"]
    if pct >= 100.0:
        return [(primary_name, 100.0)]

    secondary_pool: List[str] = []
    valid_names = {n["name"] for n in nations}

    # Add major hockey nations (excluding primary)
    for mh in MAJOR_HOCKEY_NATIONS:
        if mh in valid_names and mh != primary_name and mh not in secondary_pool:
            secondary_pool.append(mh)

    # Add same-continent neighbors if continent metadata is available
    cont = primary_nation.get("continent")
    if cont is not None and nations_file_order:
        regional = [n["name"] for n in nations_file_order if n.get("continent") == cont and n["name"] != primary_name]
        for rn in regional[:12]:
            if rn not in secondary_pool:
                secondary_pool.append(rn)

    if not secondary_pool:
        secondary_pool = [n["name"] for n in nations if n["name"] != primary_name][:10]

    rem = 100.0 - pct
    each_wt = rem / len(secondary_pool)
    return [(primary_name, pct)] + [(name, each_wt) for name in secondary_pool]


def parse_nationality_spec(
    spec: str,
    nations: List[Dict[str, Any]],
    primary_nation: Optional[Dict[str, Any]] = None,
    nations_file_order: Optional[List[Dict[str, Any]]] = None,
    majority_pct: float = 70.0,
) -> List[Tuple[str, float]]:
    """
    Parse nationality selection into `[(canonical_nation_name, weight), ...]`.
    Accepts:
      - `"AUTO"` (or blank when `primary_nation` is set) -> league-majority weighted pool
      - `""` or `"ALL"` -> all game nations equally weighted
      - `"Cuba, USA, Canada"` -> equal weights
      - `"Cuba:60, Canada:25, USA:15"` -> relative weights
    Raises `ValueError` on unknown nation names or invalid weights.
    """
    s = (spec or "").strip()
    if s.upper() == "AUTO" or (not s and primary_nation is not None):
        if primary_nation is not None:
            return build_auto_nation_weights(primary_nation, nations, nations_file_order, majority_pct=majority_pct)
        return [(n["name"], 1.0) for n in nations]
    if not s or s.upper() == "ALL":
        return [(n["name"], 1.0) for n in nations]

    entries: List[Tuple[str, float]] = []
    for raw_part in s.split(","):
        token = raw_part.strip()
        if not token:
            continue
        if ":" in token:
            nat_raw, wt_raw = token.split(":", 1)
            try:
                weight = float(wt_raw.strip())
            except ValueError:
                raise ValueError(f"Invalid weight '{wt_raw.strip()}' for nationality '{nat_raw.strip()}'")
            if weight <= 0:
                raise ValueError(f"Weight for '{nat_raw.strip()}' must be > 0 (got {weight})")
        else:
            nat_raw = token
            weight = 1.0

        canonical = resolve_nation(nat_raw.strip(), nations, allow_none=False)
        if not canonical:
            raise ValueError(f"Empty nationality in '{spec}'")
        entries.append((canonical, weight))

    if not entries:
        raise ValueError("No valid nationalities specified.")
    return entries


def _ability_steps(min_val: float, max_val: float) -> List[str]:
    if min_val > max_val:
        min_val, max_val = max_val, min_val
    steps = [opt for opt in ABILITY_OPTIONS if min_val - 1e-6 <= float(opt) <= max_val + 1e-6]
    if not steps:
        raise ValueError(f"No valid 0.5-increment star ratings in range {min_val}..{max_val} (must be 0.5-5.0)")
    return steps


def _pick_template(pos: str, templates_by_pos: Dict[str, List[str]], rng: random.Random) -> str:
    allowed = templates_by_pos.get(pos, ["Automatic"])
    if pos == "Centre":
        pool = [t for t in allowed if t.startswith("Centre,")]
    elif pos in ("Left Wing", "Right Wing"):
        pool = [t for t in allowed if t.startswith("Winger,")]
    elif pos in DEFENCE_POSITIONS:
        pool = [t for t in allowed if t.startswith("Defenceman,")]
    elif pos == "Goalie":
        pool = [t for t in allowed if t.startswith("Goaltender,")]
    else:
        pool = []
    return rng.choice(pool) if pool else "Automatic"


def _build_player_row(
    pos: str,
    nation_weights: List[Tuple[str, float]],
    templates_by_pos: Dict[str, List[str]],
    min_year: int,
    max_year: int,
    ca_steps: List[str],
    pa_steps: List[str],
    use_fhm_random_name: bool,
    second_nat_chance: float,
    rng: random.Random,
    current_team: str = "",
    contracted_to: str = "",
) -> Dict[str, str]:
    names_pool = [n for n, _w in nation_weights]
    weights_pool = [w for _n, w in nation_weights]
    primary_nat = rng.choices(names_pool, weights=weights_pool, k=1)[0]

    unique_nations = list(dict.fromkeys(names_pool))
    second_nat = ""
    if len(unique_nations) > 1 and rng.random() < second_nat_chance:
        others = [n for n in unique_nations if n != primary_nat]
        if others:
            second_nat = rng.choice(others)

    if use_fhm_random_name:
        first_name = ""
        last_name = ""
        use_rand_str = "true"
    else:
        first_name = rng.choice(_FIRST_NAMES)
        last_name = rng.choice(_LAST_NAMES)
        use_rand_str = "false"

    sec_pos = "None"
    if pos in DEFENCE_POSITIONS and rng.random() < 0.35:
        sec_pos = "Right Defenceman" if pos == "Left Defenceman" else "Left Defenceman"
    elif pos in FORWARD_POSITIONS and rng.random() < 0.45:
        sec_pos = rng.choice([p for p in FORWARD_POSITIONS if p != pos])

    template = _pick_template(pos, templates_by_pos, rng)

    ca_str = rng.choice(ca_steps)
    ca_val = float(ca_str)
    valid_pa = [p for p in pa_steps if float(p) >= ca_val]
    pa_str = rng.choice(valid_pa) if valid_pa else ca_str

    year = rng.randint(min(min_year, max_year), max(min_year, max_year))
    month = rng.randint(1, 12)
    day = rng.randint(1, calendar.monthrange(year, month)[1])
    dob_str = f"{year:04d}-{month:02d}-{day:02d}"

    if pos == "Goalie":
        height = rng.randint(71, 77)
        weight = int(round(170 + (height - 70) * 6 + rng.randint(-10, 12)))
        number = rng.choice([1, 29, 30, 31, 32, 33, 34, 35, 39, 40])
        shoots = "Left" if rng.random() < 0.85 else "Right"
    elif pos in DEFENCE_POSITIONS:
        height = rng.randint(71, 78)
        weight = int(round(180 + (height - 70) * 7 + rng.randint(-10, 15)))
        number = rng.randint(2, 77)
        shoots = "Left" if rng.random() < 0.60 else "Right"
    else:
        height = rng.randint(69, 76)
        weight = int(round(170 + (height - 69) * 6.5 + rng.randint(-10, 14)))
        number = rng.randint(7, 97)
        shoots = "Left" if rng.random() < 0.60 else "Right"

    weight = max(150, min(255, weight))

    return {
        "first_name": first_name,
        "last_name": last_name,
        "use_random_name": use_rand_str,
        "main_position": pos,
        "secondary_position": sec_pos,
        "template": template,
        "current_ability": ca_str,
        "potential": pa_str,
        "dob": dob_str,
        "height_inches": str(height),
        "weight_pounds": str(weight),
        "nationality": primary_nat,
        "second_nationality": second_nat,
        "third_nationality": "",
        "ethnicity": "",
        "city_of_birth": "",
        "junior_preference": "Random",
        "preferred_number": str(number),
        "shoots": shoots,
        "current_team": current_team,
        "contracted_to": contracted_to,
        "league_rights": "",
    }


def generate_random_players(
    num_f: int,
    num_d: int,
    num_g: int,
    nation_weights: List[Tuple[str, float]],
    templates_by_pos: Dict[str, List[str]],
    min_year: int = 1895,
    max_year: int = 1901,
    min_ability: float = 1.5,
    max_ability: float = 3.5,
    min_potential: float = 2.5,
    max_potential: float = 5.0,
    use_fhm_random_name: bool = True,
    second_nat_chance: float = 0.10,
    current_team: str = "",
    contracted_to: str = "",
    team_pool: Optional[List[str]] = None,
    seed: Optional[int] = None,
) -> List[Dict[str, str]]:
    """Generate exact counts of random F, D, and G player CSV row dicts."""
    if num_f < 0 or num_d < 0 or num_g < 0:
        raise ValueError("Player counts (F, D, G) must be non-negative integers.")
    if num_f + num_d + num_g == 0:
        raise ValueError("Total player count (F + D + G) must be at least 1.")
    if not nation_weights:
        raise ValueError("At least one nationality must be provided.")

    rng = random.Random(seed)
    ca_steps = _ability_steps(min_ability, max_ability)
    pa_steps = _ability_steps(min_potential, max_potential)

    positions: List[str] = []
    for i in range(num_f):
        positions.append(FORWARD_POSITIONS[i % len(FORWARD_POSITIONS)])
    for i in range(num_d):
        positions.append(DEFENCE_POSITIONS[i % len(DEFENCE_POSITIONS)])
    positions.extend(["Goalie"] * num_g)
    rng.shuffle(positions)

    ct_spec = current_team.strip()
    co_spec = contracted_to.strip()
    rows: List[Dict[str, str]] = []
    for pos in positions:
        chosen_ct = ct_spec
        chosen_co = co_spec
        if ct_spec.upper() == "RANDOM" and team_pool:
            chosen_ct = rng.choice(team_pool)
            if co_spec.upper() == "RANDOM":
                chosen_co = chosen_ct
        elif co_spec.upper() == "RANDOM" and team_pool:
            chosen_co = rng.choice(team_pool)
        rows.append(
            _build_player_row(
                pos=pos,
                nation_weights=nation_weights,
                templates_by_pos=templates_by_pos,
                min_year=min_year,
                max_year=max_year,
                ca_steps=ca_steps,
                pa_steps=pa_steps,
                use_fhm_random_name=use_fhm_random_name,
                second_nat_chance=second_nat_chance,
                rng=rng,
                current_team=chosen_ct,
                contracted_to=chosen_co,
            )
        )
    return rows


def write_players_csv(rows: List[Dict[str, str]], output_path: str, append: bool = False) -> int:
    """Write or append randomized rows to `output_path` and return total data rows now in file."""
    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    file_has_content = os.path.isfile(output_path) and os.path.getsize(output_path) > 0
    mode = "a" if (append and file_has_content) else "w"
    write_header = (mode == "w")

    with open(output_path, mode, encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if write_header:
            writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in CSV_COLUMNS})

    with open(output_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        data_rows = sum(1 for idx, r in enumerate(reader) if idx > 0 and any(c.strip() for c in r))
    return data_rows


def _prompt_int(prompt: str, default: int, min_val: int = 0) -> int:
    while True:
        raw = input(f"{prompt} [{default}]: ").strip()
        if not raw:
            return default
        try:
            val = int(raw)
            if val < min_val:
                print(f"  Please enter a number >= {min_val}.")
                continue
            return val
        except ValueError:
            print("  Please enter a whole number.")


def _prompt_float(prompt: str, default: float) -> float:
    while True:
        raw = input(f"{prompt} [{default:.1f}]: ").strip()
        if not raw:
            return default
        try:
            val = float(raw)
            if val < 0.5 or val > 5.0 or abs((val * 2) - round(val * 2)) > 1e-6:
                print("  Please enter a value between 0.5 and 5.0 in 0.5 steps.")
                continue
            return val
        except ValueError:
            print("  Please enter a number (e.g. 2.5).")


def _prompt_yes_no(prompt: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"{prompt} ({hint}): ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print("  Please enter y or n.")


def interactive_randomize(
    default_csv_path: str,
    nations: List[Dict[str, Any]],
    templates_by_pos: Dict[str, List[str]],
    config: Dict[str, Any],
    reference_year: Optional[int] = None,
    primary_nation: Optional[Dict[str, Any]] = None,
    nations_file_order: Optional[List[Dict[str, Any]]] = None,
    majority_pct: float = 70.0,
    league_teams: Optional[List[str]] = None,
) -> int:
    """Guided interactive prompt for generating a randomized `players.csv`."""
    print("\n" + "=" * 64)
    print("         RANDOM PLAYER CSV GENERATOR")
    print("=" * 64)

    while True:
        num_f = _prompt_int("How many Forwards (F)?", 6, min_val=0)
        num_d = _prompt_int("How many Defensemen (D)?", 4, min_val=0)
        num_g = _prompt_int("How many Goalies (G)?", 2, min_val=0)
        if num_f + num_d + num_g > 0:
            break
        print("  Total players must be at least 1.")

    if primary_nation:
        default_nat_label = f"AUTO ({primary_nation['name']} {int(round(majority_pct))}%)"
        print(f"\nDetected league primary nation: {primary_nation['name']}")
        print("Nationalities: Enter for AUTO league majority, ALL for all 244,")
        print("  comma-separated (e.g. Cuba, Canada, USA), or weighted (e.g. Cuba:60, Canada:40).")
    else:
        default_nat_label = "ALL"
        print("\nNationalities: comma-separated (e.g. Cuba, Canada, USA),")
        print("  weighted (e.g. Cuba:60, Canada:25, USA:15), or Enter for ALL 244.")

    while True:
        nat_spec = input(f"Nationalities [{default_nat_label}]: ").strip()
        try:
            nation_weights = parse_nationality_spec(
                nat_spec,
                nations,
                primary_nation=primary_nation,
                nations_file_order=nations_file_order,
                majority_pct=majority_pct,
            )
            break
        except ValueError as exc:
            print(f"  Error: {exc}")

    use_fhm_random = _prompt_yes_no("Let FHM pick random nationality-matched names?", default=True)

    def_min_y = (reference_year - 22) if reference_year else 1896
    def_max_y = (reference_year - 18) if reference_year else 1900
    min_year = _prompt_int("Minimum birth year", def_min_y, min_val=1850)
    max_year = _prompt_int("Maximum birth year", max(def_max_y, min_year), min_val=min_year)

    min_ca = _prompt_float("Minimum Current Ability", 1.5)
    max_ca = _prompt_float("Maximum Current Ability", max(3.5, min_ca))
    min_pa = _prompt_float("Minimum Potential", max(2.5, min_ca))
    max_pa = _prompt_float("Maximum Potential", max(5.0, min_pa))

    print("\nOptional Team Assignment (format: 'Region > League > Team', 'Free Agent', 'RANDOM', or blank to skip):")
    if league_teams:
        print("  Detected league teams:")
        for idx, tspec in enumerate(league_teams, start=1):
            print(f"    {idx}) {tspec}")
        print("    RANDOM) Assign each player to a random team in this league")
    current_team = input("Current Team [skip]: ").strip()
    if league_teams and current_team.isdigit():
        t_idx = int(current_team) - 1
        if 0 <= t_idx < len(league_teams):
            current_team = league_teams[t_idx]
    default_contract_hint = current_team if current_team else "skip"
    contracted_raw = input(f"Contracted To [{default_contract_hint}]: ").strip()
    if league_teams and contracted_raw.isdigit():
        t_idx = int(contracted_raw) - 1
        if 0 <= t_idx < len(league_teams):
            contracted_raw = league_teams[t_idx]
    contracted_to = contracted_raw if contracted_raw else current_team

    out_raw = input(f"Output CSV path [{default_csv_path}]: ").strip()
    out_path = out_raw or default_csv_path
    append = False
    if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
        append = _prompt_yes_no(f"Append to existing '{os.path.basename(out_path)}' (No = overwrite)?", default=False)

    rows = generate_random_players(
        num_f=num_f,
        num_d=num_d,
        num_g=num_g,
        nation_weights=nation_weights,
        templates_by_pos=templates_by_pos,
        min_year=min_year,
        max_year=max_year,
        min_ability=min_ca,
        max_ability=max_ca,
        min_potential=min_pa,
        max_potential=max_pa,
        use_fhm_random_name=use_fhm_random,
        current_team=current_team,
        contracted_to=contracted_to,
        team_pool=league_teams,
    )
    total_rows = write_players_csv(rows, out_path, append=append)

    players, errors, warnings = load_and_validate_players(
        out_path, nations, templates_by_pos, reference_year=reference_year
    )
    eta_min, eta_max = estimate_runtime_seconds(players, config, skip_launch=False)

    print("\n" + "-" * 64)
    print(f"GENERATED {len(rows)} player(s) ({num_f} F, {num_d} D, {num_g} G) -> {out_path}")
    print(f"Total rows in CSV : {total_rows}")
    print(f"Validation errors : {len(errors)}  |  Warnings: {len(warnings)}")
    print(f"Estimated runtime : ~{format_duration(eta_min)} - {format_duration(eta_max)}")
    print("-" * 64)
    return 0 if not errors else 1
