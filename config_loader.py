"""
config_loader.py
================
Handles PyInstaller-safe path resolution, `config.json` loading, `players.csv`
parsing, normalization of FHM 11 British spellings/aliases/heights/dates, and
pre-flight validation before launching FHM.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from rapidfuzz import fuzz, process

DEFAULT_CONFIG: Dict[str, Any] = {
    "save_file": "MySave",
    "league_abbr": "NHL",
    "league_full_name": "National Hockey League",
    "commish_name": "The Commish",
    "commish_password": "",
    "launch_command": "steam://rungameid/2936410",
    "launch_game": True,
    "fhm_save_root": "",
    "fhm_install_dir": "",
    "ui_skin": "auto",
    "players_csv": "players.csv",
    "auto_save_on_finish": True,
    "save_every_n_players": 25,
    "close_game_on_finish": False,
    "action_delay_sec": 0.35,
    "step_delay_sec": 1.5,
    "transition_delay_multiplier": 1.0,
    "click_delay_multiplier": 1.0,
    "launch_timeout_sec": 180,
}

POSITION_ALIASES: Dict[str, str] = {
    "g": "Goalie",
    "gk": "Goalie",
    "goalie": "Goalie",
    "goaltender": "Goalie",
    "ld": "Left Defenceman",
    "left d": "Left Defenceman",
    "left defenceman": "Left Defenceman",
    "left defenseman": "Left Defenceman",
    "rd": "Right Defenceman",
    "right d": "Right Defenceman",
    "right defenceman": "Right Defenceman",
    "right defenseman": "Right Defenceman",
    "c": "Centre",
    "center": "Centre",
    "centre": "Centre",
    "lw": "Left Wing",
    "left wing": "Left Wing",
    "left winger": "Left Wing",
    "rw": "Right Wing",
    "right wing": "Right Wing",
    "right winger": "Right Wing",
}

SECONDARY_POSITION_OPTIONS = [
    "None",
    "Left Defenceman",
    "Right Defenceman",
    "Left Wing",
    "Centre",
    "Right Wing",
]

MAIN_POSITION_OPTIONS = [
    "Goalie",
    "Left Defenceman",
    "Right Defenceman",
    "Left Wing",
    "Centre",
    "Right Wing",
]

ABILITY_OPTIONS = ["0.5", "1.0", "1.5", "2.0", "2.5", "3.0", "3.5", "4.0", "4.5", "5.0"]
JUNIOR_PREF_OPTIONS = ["Random", "None", "College", "Junior", "Europe"]
SHOOTS_OPTIONS = ["Random", "Right", "Left"]

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]

NATION_ALIASES: Dict[str, str] = {
    "usa": "The United States",
    "us": "The United States",
    "u.s.": "The United States",
    "u.s.a.": "The United States",
    "united states": "The United States",
    "united states of america": "The United States",
    "america": "The United States",
    "netherlands": "The Netherlands",
    "holland": "The Netherlands",
    "uk": "Great Britain",
    "u.k.": "Great Britain",
    "united kingdom": "Great Britain",
    "britain": "Great Britain",
    "great britain": "Great Britain",
    "czech": "Czechia",
    "czech republic": "Czechia",
    "czechia": "Czechia",
    "slovak republic": "Slovakia",
    "russia": "Russia",
    "korea": "South Korea",
}

CSV_COLUMNS = [
    "first_name",
    "last_name",
    "use_random_name",
    "main_position",
    "secondary_position",
    "template",
    "current_ability",
    "potential",
    "dob",
    "height_inches",
    "weight_pounds",
    "nationality",
    "second_nationality",
    "third_nationality",
    "ethnicity",
    "city_of_birth",
    "junior_preference",
    "preferred_number",
    "shoots",
    "current_team",
    "contracted_to",
    "league_rights",
]

ERROR_CSV_EXTRA_COLUMNS = ["source_row", "error_stage", "error_message"]
ERROR_CSV_COLUMNS = list(CSV_COLUMNS) + ERROR_CSV_EXTRA_COLUMNS


def get_app_dir() -> str:
    """Directory holding user-editable files (`config.json`, `players.csv`, `logs/`)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_bundle_dir() -> str:
    """Directory holding read-only bundled assets (`assets/georama.ttf`, `assets/ui/`, etc.)."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.abspath(__file__))


def get_assets_dir() -> str:
    return os.path.join(get_bundle_dir(), "assets")


@dataclass
class PlayerSpec:
    row_number: int
    first_name: str = ""
    last_name: str = ""
    use_random_name: bool = False
    main_position: str = ""
    secondary_position: Optional[str] = None
    template: str = "Automatic"
    current_ability: Optional[str] = None
    potential: Optional[str] = None
    dob_day: Optional[int] = None
    dob_month: Optional[int] = None
    dob_year: Optional[int] = None
    height_inches: Optional[int] = None
    weight_pounds: Optional[int] = None
    nationality: Optional[str] = None
    second_nationality: Optional[str] = None
    third_nationality: Optional[str] = None
    ethnicity: Optional[str] = None
    city_of_birth: Optional[str] = None
    junior_preference: Optional[str] = None
    preferred_number: Optional[int] = None
    shoots: Optional[str] = None
    current_team: Optional[str] = None
    contracted_to: Optional[str] = None
    league_rights: Dict[str, str] = field(default_factory=dict)

    @property
    def display_name(self) -> str:
        if self.use_random_name:
            return "(Random Name)"
        full = f"{self.first_name} {self.last_name}".strip()
        return full or "(Unnamed)"

    @property
    def has_post_creation_edits(self) -> bool:
        return bool(self.current_team or self.contracted_to or self.league_rights)


UI_SKIN_OPTIONS = ("auto", "dark", "default")


def normalize_ui_skin(val: Any) -> str:
    """Normalize `ui_skin` config value to `'auto'`, `'dark'`, or `'default'`."""
    s = str(val or "").strip().lower()
    if not s:
        return "auto"
    if s == "light":
        return "default"
    if s in UI_SKIN_OPTIONS:
        return s
    raise ValueError(f"Invalid ui_skin '{val}' (expected 'auto', 'dark', or 'default')")


def load_config(config_path: Optional[str] = None) -> Tuple[Dict[str, Any], str]:
    """Load `config.json` merged with defaults."""
    path = config_path or os.path.join(get_app_dir(), "config.json")
    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8-sig") as f:
            user_cfg = json.load(f)
        if not isinstance(user_cfg, dict):
            raise ValueError(f"config.json must be a JSON object: {path}")
        cfg.update(user_cfg)
    else:
        raise FileNotFoundError(f"Config file not found: {path}")
    cfg["ui_skin"] = normalize_ui_skin(cfg.get("ui_skin", "auto"))
    return cfg, path


def _parse_bool(val: str) -> bool:
    s = (val or "").strip().lower()
    if s in ("true", "yes", "y", "1", "on"):
        return True
    if s in ("", "false", "no", "n", "0", "off"):
        return False
    raise ValueError(f"Invalid boolean value '{val}' (expected true/false/yes/no/1/0)")


def normalize_position(val: str, allow_none: bool = False) -> Optional[str]:
    s = " ".join((val or "").strip().split()).lower()
    if not s:
        return None
    if allow_none and s == "none":
        return "None"
    if s in POSITION_ALIASES:
        return POSITION_ALIASES[s]
    # Fuzzy fallback for tiny typos like 'left defencman'
    match = process.extractOne(s, list(POSITION_ALIASES.keys()), scorer=fuzz.ratio, score_cutoff=86)
    if match:
        return POSITION_ALIASES[match[0]]
    raise ValueError(f"Unknown position '{val}'")


def normalize_ability(val: str) -> Optional[str]:
    s = (val or "").strip()
    if not s:
        return None
    try:
        num = float(s)
    except ValueError:
        raise ValueError(f"Invalid star rating '{val}' (expected 0.5 to 5.0 in 0.5 steps)")
    if num < 0.5 or num > 5.0 or abs((num * 2) - round(num * 2)) > 1e-6:
        raise ValueError(f"Star rating '{val}' must be between 0.5 and 5.0 in 0.5 increments")
    return f"{num:.1f}"


def parse_height_inches(val: str) -> Optional[int]:
    s = (val or "").strip()
    if not s:
        return None
    # Match feet-inches like 6'2", 6' 2, 6-2, 6ft2in
    m = re.match(r"""^(\d)\s*['\-ft]+\s*(\d{1,2})\s*(?:"|in)?$""", s, flags=re.IGNORECASE)
    if m:
        feet = int(m.group(1))
        inches = int(m.group(2))
        if 0 <= inches < 12:
            return feet * 12 + inches
    try:
        h = int(round(float(s)))
    except ValueError:
        raise ValueError(f"Invalid height '{val}' (use inches like 74 or feet-inches like 6'2\")")
    if h == 0:
        return None
    if not (48 <= h <= 96):
        raise ValueError(f"Height {h} inches is out of reasonable range (48-96)")
    return h


def parse_int_optional(val: str, field_name: str, min_val: int, max_val: int, zero_means_none: bool = False) -> Optional[int]:
    s = (val or "").strip()
    if not s:
        return None
    try:
        num = int(round(float(s)))
    except ValueError:
        raise ValueError(f"Invalid {field_name} '{val}' (expected integer)")
    if zero_means_none and num == 0:
        return None
    if not (min_val <= num <= max_val):
        raise ValueError(f"{field_name} {num} out of range ({min_val}-{max_val})")
    return num


def parse_dob(dob_str: str, day_str: str = "", month_str: str = "", year_str: str = "") -> Tuple[Optional[int], Optional[int], Optional[int]]:
    s = (dob_str or "").strip()
    if s:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d-%b-%Y", "%d %b %Y", "%d %B %Y", "%B %d, %Y", "%d-%m-%Y"):
            try:
                dt = datetime.strptime(s, fmt)
                return dt.day, dt.month, dt.year
            except ValueError:
                continue
        raise ValueError(f"Invalid date of birth '{dob_str}' (use YYYY-MM-DD, MM/DD/YYYY, or DD-MMM-YYYY)")

    if day_str.strip() or month_str.strip() or year_str.strip():
        if not (day_str.strip() and month_str.strip() and year_str.strip()):
            raise ValueError("Partial DOB provided; fill all of dob_day, dob_month, dob_year or use dob")
        day = parse_int_optional(day_str, "dob_day", 1, 31)
        year = parse_int_optional(year_str, "dob_year", 1850, 2100)
        ms = month_str.strip()
        month: Optional[int] = None
        if ms.isdigit():
            month = int(ms)
            if not (1 <= month <= 12):
                raise ValueError(f"Invalid dob_month '{month_str}'")
        else:
            ml = ms.lower()
            for idx, mname in enumerate(MONTH_NAMES, start=1):
                if mname.lower().startswith(ml[:3]):
                    month = idx
                    break
            if month is None:
                raise ValueError(f"Invalid dob_month '{month_str}'")
        return day, month, year

    return None, None, None


def resolve_nation(val: str, nations: List[Dict[str, Any]], allow_none: bool = False) -> Optional[str]:
    s = " ".join((val or "").strip().split())
    if not s:
        return None
    sl = s.lower()
    if allow_none and sl == "none":
        return "None"

    by_name = {n["name"].lower(): n["name"] for n in nations}
    by_abbr = {n["abbr"].lower(): n["name"] for n in nations}

    if sl in by_name:
        return by_name[sl]
    if sl in by_abbr:
        return by_abbr[sl]
    if sl in NATION_ALIASES:
        target = NATION_ALIASES[sl]
        if target.lower() in by_name:
            return by_name[target.lower()]

    # Try adding "The " prefix
    if f"the {sl}" in by_name:
        return by_name[f"the {sl}"]

    # Fuzzy match against exact game nation names
    all_names = [n["name"] for n in nations]
    match = process.extractOne(s, all_names, scorer=fuzz.ratio, score_cutoff=84)
    if match:
        return match[0]

    raise ValueError(f"Unknown nationality '{val}' (not found in game's {len(nations)} nations)")


def normalize_template(val: str, main_position: str, templates_by_pos: Dict[str, List[str]]) -> Tuple[str, Optional[str]]:
    """
    Resolve a template string against the allowed list for `main_position`.
    Returns `(canonical_template, optional_warning)`.
    """
    allowed = templates_by_pos.get(main_position, ["Automatic"])
    s = " ".join((val or "").strip().split())
    if not s or s.lower() == "automatic":
        return "Automatic", None

    # Normalize US spellings to FHM British spellings
    norm = re.sub(r"\bdefenseman\b", "Defenceman", s, flags=re.IGNORECASE)
    norm = re.sub(r"\bcenter\b", "Centre", norm, flags=re.IGNORECASE)
    norm = re.sub(r"\bgoalie\b", "Goaltender", norm, flags=re.IGNORECASE)

    by_lower = {t.lower(): t for t in allowed}
    if norm.lower() in by_lower:
        return by_lower[norm.lower()], None

    # Fuzzy match against allowed templates for this position
    match = process.extractOne(norm, allowed, scorer=fuzz.token_set_ratio, score_cutoff=88)
    if match:
        warn = f"Template '{val}' auto-matched to '{match[0]}'"
        return match[0], warn

    sample = ", ".join(allowed[:5])
    raise ValueError(
        f"Template '{val}' is not valid for position '{main_position}'. "
        f"Examples: {sample} ..."
    )


def normalize_junior_pref(val: str) -> Optional[str]:
    s = (val or "").strip()
    if not s:
        return None
    for opt in JUNIOR_PREF_OPTIONS:
        if opt.lower() == s.lower():
            return opt
    raise ValueError(f"Invalid junior_preference '{val}' (expected one of {', '.join(JUNIOR_PREF_OPTIONS)})")


def normalize_shoots(val: str) -> Optional[str]:
    s = (val or "").strip().lower()
    if not s:
        return None
    mapping = {
        "random": "Random",
        "rand": "Random",
        "r": "Right",
        "right": "Right",
        "l": "Left",
        "left": "Left",
    }
    if s in mapping:
        return mapping[s]
    raise ValueError(f"Invalid shoots value '{val}' (expected Random, Right, or Left)")


def parse_league_rights(val: str) -> Dict[str, str]:
    """Parse `MHF:Monterrey Industriales|CJVC:Free` (pipe or semicolon delimited)."""
    s = (val or "").strip()
    if not s:
        return {}
    rights: Dict[str, str] = {}
    for part in re.split(r"[|;]+", s):
        token = part.strip()
        if not token:
            continue
        if ":" not in token:
            raise ValueError(
                f"Invalid league_rights entry '{token}' (expected format LEAGUE:Team, separated by | or ;)"
            )
        league_key, team_name = token.split(":", 1)
        lk = league_key.strip()
        tn = team_name.strip()
        if not lk or not tn:
            raise ValueError(f"Invalid league_rights entry '{token}' (empty league or team)")
        rights[lk] = tn
    return rights


def _validate_team_path(val: str, field_name: str) -> Optional[str]:
    s = (val or "").strip()
    if not s:
        return None
    parts = [p.strip() for p in s.split(">") if p.strip()]
    if len(parts) == 1 and parts[0].lower() == "free agent":
        return "Free Agent"
    if len(parts) == 3:
        return " > ".join(parts)
    raise ValueError(
        f"Invalid {field_name} '{val}' (use 'Free Agent' or 'Nation > League > Team')"
    )


def load_and_validate_players(
    csv_path: str,
    nations: List[Dict[str, Any]],
    templates_by_pos: Dict[str, List[str]],
    reference_year: Optional[int] = None,
) -> Tuple[List[PlayerSpec], List[str], List[str]]:
    """
    Load `players.csv` and validate every row against FHM's rules, nations, and templates.
    Returns `(players, errors, warnings)`.
    """
    if not os.path.isfile(csv_path):
        raise FileNotFoundError(f"Players CSV not found: {csv_path}")

    players: List[PlayerSpec] = []
    errors: List[str] = []
    warnings: List[str] = []
    seen_named: Dict[Tuple[str, str, Optional[int], Optional[int], Optional[int]], int] = {}

    known_headers = set(CSV_COLUMNS) | {"dob_day", "dob_month", "dob_year"} | set(ERROR_CSV_EXTRA_COLUMNS)

    raw_text: Optional[str] = None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(csv_path, "r", encoding=enc, newline="") as f:
                raw_text = f.read()
            if enc == "cp1252":
                warnings.append("players.csv read as Windows-1252 (Excel ANSI); UTF-8 recommended for accented names.")
            break
        except UnicodeDecodeError:
            continue
    if raw_text is None:
        return [], ["Could not decode players.csv (save as UTF-8 or Windows-1252 CSV)."], []

    import io
    with io.StringIO(raw_text, newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return [], ["players.csv is empty or missing header row."], []

        header_map = {h.strip().lower(): h for h in reader.fieldnames if h}
        for col in header_map:
            if col not in known_headers:
                suggestion = process.extractOne(col, sorted(known_headers), scorer=fuzz.ratio, score_cutoff=70)
                if suggestion:
                    warnings.append(f"Unknown column '{col}' will be ignored. Did you mean '{suggestion[0]}'?")
                else:
                    warnings.append(f"Unknown column '{col}' will be ignored.")

        if "main_position" not in header_map:
            return [], ["players.csv is missing required column 'main_position'."], warnings

        for row_idx, raw_row in enumerate(reader, start=2):
            def get(col: str) -> str:
                orig = header_map.get(col)
                if orig is None:
                    return ""
                return (raw_row.get(orig) or "").strip()

            # Skip completely blank lines
            if not any((v or "").strip() for v in raw_row.values()):
                continue

            row_errors: List[str] = []
            try:
                use_random = _parse_bool(get("use_random_name"))
            except ValueError as exc:
                row_errors.append(str(exc))
                use_random = False

            first_name = get("first_name")
            last_name = get("last_name")
            if not use_random and not (first_name or last_name):
                row_errors.append("Provide first_name/last_name or set use_random_name=true")
            if use_random and (first_name or last_name):
                warnings.append(
                    f"Row {row_idx}: use_random_name=true is set, so '{first_name} {last_name}'.strip() will be ignored."
                )

            main_pos = ""
            try:
                mp = normalize_position(get("main_position"), allow_none=False)
                if not mp:
                    row_errors.append("main_position is required")
                else:
                    main_pos = mp
            except ValueError as exc:
                row_errors.append(str(exc))

            sec_pos = None
            try:
                sec_pos = normalize_position(get("secondary_position"), allow_none=True)
            except ValueError as exc:
                row_errors.append(str(exc))
            if sec_pos == "Goalie":
                row_errors.append("secondary_position cannot be Goalie")
                sec_pos = None
            elif main_pos == "Goalie" and sec_pos and sec_pos != "None":
                warnings.append(f"Row {row_idx}: Goalie cannot have a secondary_position ('{sec_pos}' will be skipped).")
                sec_pos = None
            elif main_pos and sec_pos and sec_pos == main_pos:
                warnings.append(f"Row {row_idx}: secondary_position matches main_position ('{main_pos}').")

            template_val = "Automatic"
            if main_pos:
                try:
                    template_val, twarn = normalize_template(get("template"), main_pos, templates_by_pos)
                    if twarn:
                        warnings.append(f"Row {row_idx}: {twarn}")
                except ValueError as exc:
                    row_errors.append(str(exc))

            cur_ab = None
            try:
                cur_ab = normalize_ability(get("current_ability"))
            except ValueError as exc:
                row_errors.append(str(exc))

            pot = None
            try:
                pot = normalize_ability(get("potential"))
            except ValueError as exc:
                row_errors.append(str(exc))

            if cur_ab and pot and float(cur_ab) > float(pot):
                warnings.append(
                    f"Row {row_idx}: current_ability ({cur_ab}) is higher than potential ({pot})."
                )

            dob_d = dob_m = dob_y = None
            try:
                dob_d, dob_m, dob_y = parse_dob(get("dob"), get("dob_day"), get("dob_month"), get("dob_year"))
            except ValueError as exc:
                row_errors.append(str(exc))

            if dob_y and reference_year:
                age = reference_year - dob_y
                if age < 14 or age > 55:
                    warnings.append(
                        f"Row {row_idx}: DOB year {dob_y} makes player age ~{age} in save year {reference_year}."
                    )

            height = None
            try:
                height = parse_height_inches(get("height_inches"))
            except ValueError as exc:
                row_errors.append(str(exc))

            weight = None
            try:
                weight = parse_int_optional(get("weight_pounds"), "weight_pounds", 100, 350, zero_means_none=True)
            except ValueError as exc:
                row_errors.append(str(exc))

            nat1 = nat2 = nat3 = None
            try:
                nat1 = resolve_nation(get("nationality"), nations, allow_none=False)
            except ValueError as exc:
                row_errors.append(str(exc))
            try:
                nat2 = resolve_nation(get("second_nationality"), nations, allow_none=True)
            except ValueError as exc:
                row_errors.append(str(exc))
            try:
                nat3 = resolve_nation(get("third_nationality"), nations, allow_none=True)
            except ValueError as exc:
                row_errors.append(str(exc))

            if nat1 and nat2 and nat2 != "None" and nat2.lower() == nat1.lower():
                warnings.append(f"Row {row_idx}: second_nationality duplicates nationality ('{nat1}').")
            if nat3 and nat3 != "None":
                if not nat2 or nat2 == "None":
                    warnings.append(f"Row {row_idx}: third_nationality ('{nat3}') is set while second_nationality is blank/None.")
                if nat1 and nat3.lower() == nat1.lower():
                    warnings.append(f"Row {row_idx}: third_nationality duplicates nationality ('{nat1}').")
                if nat2 and nat2 != "None" and nat3.lower() == nat2.lower():
                    warnings.append(f"Row {row_idx}: third_nationality duplicates second_nationality ('{nat2}').")

            ethnicity = get("ethnicity") or None
            city_of_birth = get("city_of_birth") or None

            junior_pref = None
            try:
                junior_pref = normalize_junior_pref(get("junior_preference"))
            except ValueError as exc:
                row_errors.append(str(exc))

            pref_num = None
            try:
                pref_num = parse_int_optional(get("preferred_number"), "preferred_number", 0, 99, zero_means_none=False)
            except ValueError as exc:
                row_errors.append(str(exc))

            shoots = None
            try:
                shoots = normalize_shoots(get("shoots"))
            except ValueError as exc:
                row_errors.append(str(exc))

            current_team = None
            try:
                current_team = _validate_team_path(get("current_team"), "current_team")
            except ValueError as exc:
                row_errors.append(str(exc))

            contracted_to = None
            try:
                contracted_to = _validate_team_path(get("contracted_to"), "contracted_to")
            except ValueError as exc:
                row_errors.append(str(exc))

            rights: Dict[str, str] = {}
            try:
                rights = parse_league_rights(get("league_rights"))
            except ValueError as exc:
                row_errors.append(str(exc))

            if row_errors:
                for re_msg in row_errors:
                    errors.append(f"Row {row_idx}: {re_msg}")
                continue

            if not use_random:
                dup_key = (first_name.lower(), last_name.lower(), dob_d, dob_m, dob_y)
                if dup_key in seen_named:
                    warnings.append(
                        f"Row {row_idx}: Possible duplicate of row {seen_named[dup_key]} ('{first_name} {last_name}')."
                    )
                else:
                    seen_named[dup_key] = row_idx

            players.append(
                PlayerSpec(
                    row_number=row_idx,
                    first_name=first_name,
                    last_name=last_name,
                    use_random_name=use_random,
                    main_position=main_pos,
                    secondary_position=sec_pos,
                    template=template_val,
                    current_ability=cur_ab,
                    potential=pot,
                    dob_day=dob_d,
                    dob_month=dob_m,
                    dob_year=dob_y,
                    height_inches=height,
                    weight_pounds=weight,
                    nationality=nat1,
                    second_nationality=nat2,
                    third_nationality=nat3,
                    ethnicity=ethnicity,
                    city_of_birth=city_of_birth,
                    junior_preference=junior_pref,
                    preferred_number=pref_num,
                    shoots=shoots,
                    current_team=current_team,
                    contracted_to=contracted_to,
                    league_rights=rights,
                )
            )

    return players, errors, warnings


def player_spec_to_csv_row(player: PlayerSpec) -> Dict[str, str]:
    """Serialize a `PlayerSpec` back into a dict matching `CSV_COLUMNS`."""
    dob_str = ""
    if player.dob_year and player.dob_month and player.dob_day:
        dob_str = f"{int(player.dob_year):04d}-{int(player.dob_month):02d}-{int(player.dob_day):02d}"
    rights_str = (
        "|".join(f"{k}:{v}" for k, v in player.league_rights.items())
        if player.league_rights
        else ""
    )
    return {
        "first_name": player.first_name,
        "last_name": player.last_name,
        "use_random_name": "true" if player.use_random_name else "false",
        "main_position": player.main_position,
        "secondary_position": player.secondary_position or "",
        "template": player.template or "",
        "current_ability": player.current_ability or "",
        "potential": player.potential or "",
        "dob": dob_str,
        "height_inches": str(player.height_inches) if player.height_inches is not None else "",
        "weight_pounds": str(player.weight_pounds) if player.weight_pounds is not None else "",
        "nationality": player.nationality or "",
        "second_nationality": player.second_nationality or "",
        "third_nationality": player.third_nationality or "",
        "ethnicity": player.ethnicity or "",
        "city_of_birth": player.city_of_birth or "",
        "junior_preference": player.junior_preference or "",
        "preferred_number": str(player.preferred_number) if player.preferred_number is not None else "",
        "shoots": player.shoots or "",
        "current_team": player.current_team or "",
        "contracted_to": player.contracted_to or "",
        "league_rights": rights_str,
    }


def write_error_players_csv(error_records: List[Dict[str, Any]], output_path: str) -> Optional[str]:
    """
    Write failed player records (`{"player": PlayerSpec, "stage": str, "error": str}`)
    to a UTF-8-SIG CSV containing all player columns plus `source_row`, `error_stage`,
    and `error_message`. If `error_records` is empty, removes `output_path` if present
    and returns `None`.
    """
    if not error_records:
        if output_path and os.path.isfile(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        return None

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=ERROR_CSV_COLUMNS)
        writer.writeheader()
        for rec in error_records:
            player: PlayerSpec = rec["player"]
            row = player_spec_to_csv_row(player)
            row["source_row"] = str(player.row_number)
            row["error_stage"] = str(rec.get("stage") or "")
            row["error_message"] = str(rec.get("error") or "")
            writer.writerow(row)
    return output_path


def estimate_runtime_seconds(
    players: List[PlayerSpec],
    config: Dict[str, Any],
    skip_launch: bool = False,
) -> Tuple[int, int]:
    """
    Estimate realistic `(min_seconds, max_seconds)` for creating `players`
    including launch/login, per-player form filling + OCR verification, optional
    post-creation BIO/CONTRACT edits, and auto-save.
    """
    action_delay = float(config.get("action_delay_sec", 0.35))
    step_delay = float(config.get("step_delay_sec", 1.5))
    transition_mult = max(0.1, float(config.get("transition_delay_multiplier", 1.0)))
    click_mult = max(0.1, float(config.get("click_delay_multiplier", 1.0)))
    click_scale = max(0.25, min(5.0, (action_delay / 0.35) * click_mult))
    transition_scale = max(0.25, min(5.0, (step_delay / 1.5) * transition_mult))

    launch_min = 0.0 if skip_launch else 30.0 + (step_delay * transition_mult) * 4.0
    launch_max = 0.0 if skip_launch else 65.0 + (step_delay * transition_mult) * 6.0

    per_player_min = 21.0 * click_scale + 3.0 * transition_scale
    per_player_max = 36.0 * click_scale + 6.0 * transition_scale

    edit_count = sum(1 for p in players if p.has_post_creation_edits)
    edit_min = edit_count * (7.5 * click_scale + 2.5 * transition_scale)
    edit_max = edit_count * (15.0 * click_scale + 5.0 * transition_scale)

    save_min = 8.0 * transition_scale if config.get("auto_save_on_finish", True) else 0.0
    save_max = 22.0 * transition_scale if config.get("auto_save_on_finish", True) else 0.0

    total_min = int(round(launch_min + len(players) * per_player_min + edit_min + save_min))
    total_max = int(round(launch_max + len(players) * per_player_max + edit_max + save_max))
    return max(1, total_min), max(1, total_max)


def format_duration(seconds: int) -> str:
    s = max(0, int(round(seconds)))
    if s < 60:
        return f"{s}s"
    mins, rem = divmod(s, 60)
    if mins < 60:
        return f"{mins}m {rem:02d}s" if rem else f"{mins}m"
    hours, rem_m = divmod(mins, 60)
    return f"{hours}h {rem_m:02d}m"
