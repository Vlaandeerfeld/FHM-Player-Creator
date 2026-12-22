"""
fhm_dat_reader.py
=================
Standalone, strictly read-only binary parser for Franchise Hockey Manager 11
save files (`nations.dat` and `template.dat`).

Used to pull authoritative nation dropdown names (244 nations), 3-letter codes,
demonyms/ethnicities, and player templates (48 templates) directly from the
game save, with automatic fallback to bundled JSON files when offline or when
a save directory is not present.
"""

from __future__ import annotations

import json
import logging
import os
import struct
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("fhm_dat_reader")

CANONICAL_POSITIONS = [
    "Goalie",
    "Left Defenceman",
    "Right Defenceman",
    "Left Wing",
    "Centre",
    "Right Wing",
]


def resolve_fhm_save_dir(save_file: str, custom_save_root: str = "") -> Optional[str]:
    """
    Resolve the FHM 11 `.lg` directory for a save name (with or without `.lg`).
    Returns None if the resolved directory does not exist.
    """
    if not save_file:
        return None
    name = save_file.strip()
    if name.lower().endswith(".lg"):
        folder = name
    else:
        folder = f"{name}.lg"

    if custom_save_root and custom_save_root.strip():
        root = custom_save_root.strip()
    else:
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if not local_app_data:
            return None
        root = os.path.join(
            local_app_data,
            "Out of the Park Developments",
            "Franchise Hockey Manager 11",
            "saved_games",
        )

    candidate = os.path.join(root, folder)
    if os.path.isdir(candidate):
        return candidate
    return None


def _read_qstring(buf: bytes, pos: int) -> Tuple[Optional[str], int]:
    """Read a big-endian Qt5 QString (UTF-16BE) from `buf` at `pos`."""
    if pos + 4 > len(buf):
        return None, pos
    qlen = struct.unpack(">I", buf[pos : pos + 4])[0]
    pos += 4
    if qlen == 0xFFFFFFFF:
        return "", pos
    if qlen > 400 or qlen % 2 != 0 or pos + qlen > len(buf):
        return None, pos
    try:
        text = buf[pos : pos + qlen].decode("utf-16be", errors="strict")
    except UnicodeDecodeError:
        return None, pos
    return text, pos + qlen


def parse_nations_dat(save_dir: str) -> List[Dict[str, Any]]:
    """
    Parse all nations from `<save_dir>/nations.dat`.
    Returns a list of `{"id", "name", "abbr", "ethnicity"}` dicts sorted
    alphabetically by `name.lower()` (matching FHM's dropdown order).
    """
    path = os.path.join(save_dir, "nations.dat")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"nations.dat not found: {path}")

    with open(path, "rb") as f:
        data = f.read()

    if len(data) < 8:
        raise ValueError(f"nations.dat too small ({len(data)} bytes)")

    _ver, expected_count = struct.unpack(">II", data[:8])
    found: Dict[int, Dict[str, Any]] = {}
    limit = len(data) - 20

    for i in range(8, limit):
        nid = struct.unpack_from(">I", data, i)[0]
        if not (1 <= nid <= 350) or nid in found:
            continue
        cont = struct.unpack_from(">H", data, i + 4)[0]
        if cont > 10:
            continue
        if i != 8:
            prev6 = data[i - 6 : i]
            prev4 = data[i - 4 : i]
            if prev6 != b"\xff\xff\xff\xff\xff\xff" and prev4 != b"\x00\x00\x00\x00":
                continue

        name, p1 = _read_qstring(data, i + 6)
        if not name or not all(32 <= ord(c) < 127 or ord(c) > 160 for c in name):
            continue
        abbr, p2 = _read_qstring(data, p1)
        if not abbr or not (2 <= len(abbr) <= 5) or not abbr.isupper():
            continue
        ethnicity, _p3 = _read_qstring(data, p2)
        if ethnicity is None:
            continue

        found[nid] = {
            "id": int(nid),
            "name": name.strip(),
            "abbr": abbr.strip(),
            "ethnicity": ethnicity.strip(),
        }

    nations = sorted(found.values(), key=lambda item: item["name"].lower())
    if expected_count and len(nations) < max(100, expected_count - 5):
        logger.warning(
            "Parsed %d nations from nations.dat (header expected %d)",
            len(nations),
            expected_count,
        )
    return nations


def parse_template_dat(save_dir: str) -> List[Dict[str, str]]:
    """
    Parse all player templates from `<save_dir>/template.dat` using the exact
    QDataStream layout:
      header: (version: uint32, count: uint32)
      record: (internal_name: QString, ratings: 106 bytes, display_name: QString)
    Returns list of `{"internal": str, "display": str}` in exact file order.
    """
    path = os.path.join(save_dir, "template.dat")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"template.dat not found: {path}")

    with open(path, "rb") as f:
        data = f.read()

    if len(data) < 8:
        raise ValueError(f"template.dat too small ({len(data)} bytes)")

    _ver, count = struct.unpack(">II", data[:8])
    pos = 8
    records: List[Dict[str, str]] = []
    exact_ok = True

    for _ in range(count):
        internal, pos = _read_qstring(data, pos)
        if internal is None or pos + 106 > len(data):
            exact_ok = False
            break
        pos += 106
        display, pos = _read_qstring(data, pos)
        if display is None or not display.strip():
            exact_ok = False
            break
        records.append({"internal": internal.strip(), "display": display.strip()})

    if not exact_ok or pos != len(data) or len(records) != count:
        logger.warning(
            "Exact template.dat walk ended at %d/%d (%d/%d records); using QString fallback scan.",
            pos,
            len(data),
            len(records),
            count,
        )
        records = _scan_template_display_strings(data)

    return records


def _scan_template_display_strings(data: bytes) -> List[Dict[str, str]]:
    """Fallback scanner if a future FHM patch changes the 106-byte rating block."""
    prefixes = ("Defenceman,", "Goaltender,", "Centre,", "Winger,")
    seen = set()
    out: List[Dict[str, str]] = []
    pos = 8
    end = len(data) - 10
    while pos < end:
        s, next_pos = _read_qstring(data, pos)
        if s and s.startswith(prefixes) and s not in seen and all(32 <= ord(c) < 127 for c in s):
            seen.add(s)
            out.append({"internal": "", "display": s.strip()})
            pos = next_pos
        else:
            pos += 1
    return out


def build_templates_by_position(records: List[Dict[str, str]]) -> Dict[str, List[str]]:
    """
    Build the exact ordered dropdown list (starting with `'Automatic'`) for
    each canonical FHM main position.
    """
    displays = [r["display"] for r in records if r.get("display")]
    goalies = ["Automatic"] + [d for d in displays if d.startswith("Goaltender,")]
    defencemen = ["Automatic"] + [d for d in displays if d.startswith("Defenceman,")]
    centres = [d for d in displays if d.startswith("Centre,")]
    wingers = [d for d in displays if d.startswith("Winger,")]
    forwards = ["Automatic"] + centres + wingers

    return {
        "Goalie": goalies,
        "Left Defenceman": defencemen,
        "Right Defenceman": defencemen,
        "Left Wing": forwards,
        "Centre": forwards,
        "Right Wing": forwards,
    }


def load_nations(save_dir: Optional[str], fallback_json_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Load nations from live `nations.dat`, falling back to `nations_fallback.json`."""
    if save_dir:
        try:
            nations = parse_nations_dat(save_dir)
            if nations:
                return nations
        except Exception as exc:
            logger.warning("Could not parse live nations.dat (%s); trying fallback JSON.", exc)

    if fallback_json_path and os.path.isfile(fallback_json_path):
        with open(fallback_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
    raise FileNotFoundError("Could not load nations from either FHM save or fallback JSON.")


def load_templates(
    save_dir: Optional[str], fallback_json_path: Optional[str] = None
) -> Tuple[List[Dict[str, str]], Dict[str, List[str]]]:
    """
    Load templates from live `template.dat`, falling back to `templates_fallback.json`.
    Returns `(records, templates_by_position)`.
    """
    records: Optional[List[Dict[str, str]]] = None
    if save_dir:
        try:
            parsed = parse_template_dat(save_dir)
            if parsed:
                records = parsed
        except Exception as exc:
            logger.warning("Could not parse live template.dat (%s); trying fallback JSON.", exc)

    if records is None and fallback_json_path and os.path.isfile(fallback_json_path):
        with open(fallback_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                records = data

    if not records:
        raise FileNotFoundError("Could not load templates from either FHM save or fallback JSON.")

    return records, build_templates_by_position(records)


def export_fallback_jsons(save_dir: str, assets_dir: str) -> Tuple[str, str]:
    """Export `nations_fallback.json` and `templates_fallback.json` into `assets_dir`."""
    os.makedirs(assets_dir, exist_ok=True)
    nations = parse_nations_dat(save_dir)
    templates = parse_template_dat(save_dir)

    nations_path = os.path.join(assets_dir, "nations_fallback.json")
    templates_path = os.path.join(assets_dir, "templates_fallback.json")

    with open(nations_path, "w", encoding="utf-8") as f:
        json.dump(nations, f, indent=2, ensure_ascii=False)
    with open(templates_path, "w", encoding="utf-8") as f:
        json.dump(templates, f, indent=2, ensure_ascii=False)

    return nations_path, templates_path


def _jd_to_date(jd: int) -> date:
    """Convert Gregorian Julian Day number to a Python `date`."""
    l = int(jd) + 68569
    n = (4 * l) // 146097
    l = l - (146097 * n + 3) // 4
    i = (4000 * (l + 1)) // 1461001
    l = l - (1461 * i) // 4 + 31
    j = (80 * l) // 2447
    d = l - (2447 * j) // 80
    l = j // 11
    m = j + 2 - 12 * l
    y = 100 * (n - 49) + i + l
    return date(y, m, d)


def read_world_date(save_dir: Optional[str]) -> Optional[date]:
    """Read current in-game date from `<save_dir>/world.dat` (big-endian int32 at offset 84)."""
    if not save_dir:
        return None
    path = os.path.join(save_dir, "world.dat")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as f:
            header = f.read(96)
        if len(header) < 88:
            return None
        jd = struct.unpack(">i", header[84:88])[0]
        if not (2350000 <= jd <= 2650000):
            return None
        return _jd_to_date(jd)
    except Exception as exc:
        logger.debug("Could not read world.dat date: %s", exc)
        return None


def parse_nations_file_order(save_dir: str) -> List[Dict[str, Any]]:
    """
    Parse all nations from `<save_dir>/nations.dat` preserving exact file order
    (0-based index used by `leagues.dat` at offset +164 after the 4 header QStrings).
    """
    path = os.path.join(save_dir, "nations.dat")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"nations.dat not found: {path}")
    with open(path, "rb") as f:
        data = f.read()

    out: List[Dict[str, Any]] = []
    seen_ids = set()
    limit = len(data) - 20
    for i in range(8, limit):
        nid = struct.unpack_from(">I", data, i)[0]
        if not (1 <= nid <= 350) or nid in seen_ids:
            continue
        cont = struct.unpack_from(">H", data, i + 4)[0]
        if cont > 10:
            continue
        if i != 8:
            prev6 = data[i - 6 : i]
            prev4 = data[i - 4 : i]
            if prev6 != b"\xff\xff\xff\xff\xff\xff" and prev4 != b"\x00\x00\x00\x00":
                continue
        name, p1 = _read_qstring(data, i + 6)
        if not name or not all(32 <= ord(c) < 127 or ord(c) > 160 for c in name):
            continue
        abbr, p2 = _read_qstring(data, p1)
        if not abbr or not (2 <= len(abbr) <= 5) or not abbr.isupper():
            continue
        ethnicity, _p3 = _read_qstring(data, p2)
        if ethnicity is None:
            continue
        seen_ids.add(nid)
        out.append({
            "file_idx": len(out),
            "id": int(nid),
            "continent": int(cont),
            "name": name.strip(),
            "abbr": abbr.strip(),
            "ethnicity": ethnicity.strip(),
        })
    return out


def read_league_primary_nation(
    save_dir: Optional[str],
    league_abbr: str = "",
    league_full_name: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Resolve a league's primary nation from `<save_dir>/leagues.dat` + `nations.dat`.
    Returns `{"name", "abbr", "continent", "file_idx", "id", "ethnicity"}` or None.
    """
    if not save_dir:
        return None
    leagues_path = os.path.join(save_dir, "leagues.dat")
    if not os.path.isfile(leagues_path):
        return None
    try:
        nations_order = parse_nations_file_order(save_dir)
        with open(leagues_path, "rb") as f:
            ld = f.read()
    except Exception as exc:
        logger.debug("Could not read leagues.dat/nations.dat: %s", exc)
        return None

    probes = [p.strip() for p in (league_full_name, league_abbr) if p and p.strip()]
    abbr_target = (league_abbr or "").strip().upper()
    name_target = (league_full_name or "").strip().lower()

    for probe in probes:
        needle = probe.encode("utf-16be")
        start = 0
        while True:
            pos = ld.find(needle, start)
            if pos == -1:
                break
            start = pos + 2
            # If probe matched qstr[0] (full name), qstr[0] length starts at pos-4.
            # If probe matched qstr[1] (abbr), check if it sits right after a valid qstr[0].
            cand_starts = [pos - 4]
            for back in range(10, 140, 2):
                if pos - back >= 4:
                    s0, p1 = _read_qstring(ld, pos - back)
                    if s0 and p1 == pos - 4:
                        cand_starts.append(pos - back)
                        break

            for q0_pos in cand_starts:
                if q0_pos < 8:
                    continue
                s0, p1 = _read_qstring(ld, q0_pos)
                if not s0:
                    continue
                s1, p2 = _read_qstring(ld, p1)
                if not s1:
                    continue
                if abbr_target and s1.strip().upper() != abbr_target and (not name_target or s0.strip().lower() != name_target):
                    continue
                s2, p3 = _read_qstring(ld, p2)
                s3, p4 = _read_qstring(ld, p3)
                if s2 is None or s3 is None or p4 + 166 > len(ld):
                    continue
                nation_idx = struct.unpack_from(">H", ld, p4 + 164)[0]
                if 0 <= nation_idx < len(nations_order):
                    return dict(nations_order[nation_idx])
    return None


def parse_teams_dat(save_dir: str) -> List[Dict[str, Any]]:
    """
    Strictly read-only parser for `<save_dir>/teams.dat`.
    Returns a list of dicts: `{"team_id", "league_id", "abbr", "city", "nickname", "full_name"}`.
    """
    teams_path = os.path.join(save_dir, "teams.dat")
    if not os.path.isfile(teams_path):
        return []
    with open(teams_path, "rb") as f:
        data = f.read()
    if len(data) < 8:
        return []
    _ver, count = struct.unpack_from(">II", data, 0)
    results: List[Dict[str, Any]] = []
    pos = 8
    for expected_tid in range(count):
        needle = struct.pack(">ii", expected_tid, 0)
        search_pos = pos
        while True:
            idx = data.find(needle, search_pos)
            if idx < 0 or idx + 20 > len(data):
                break
            s1, p1 = _read_qstring(data, idx + 8)
            s2, p2 = _read_qstring(data, p1) if s1 else (None, p1)
            if (
                s1
                and s2
                and 2 <= len(s1) <= 6
                and 2 <= len(s2) <= 6
                and p2 + 1 < len(data)
                and data[p2] in (0, 1)
            ):
                city, p3 = _read_qstring(data, p2 + 1)
                nick, p4 = _read_qstring(data, p3) if city else (None, p3)
                if city and nick is not None and 1 <= len(city) <= 60 and len(nick) <= 60:
                    p = p4
                    for _ in range(3):
                        _, p = _read_qstring(data, p)
                    if p < len(data):
                        lid = data[p]
                        full_name = f"{city.strip()} {nick.strip()}".strip()
                        results.append(
                            {
                                "team_id": expected_tid,
                                "league_id": lid,
                                "abbr": s1.strip(),
                                "city": city.strip(),
                                "nickname": nick.strip(),
                                "full_name": full_name,
                            }
                        )
                        pos = p + 1
                        break
            search_pos = idx + 1
    return results


def read_league_teams(
    save_dir: Optional[str],
    league_abbr: str,
    league_full_name: str = "",
) -> List[str]:
    """
    Resolve all teams in the target league as full cascading dropdown specs:
    `["Region > League > Team", ...]` (e.g. `"Cuba > Cuban Hockey Enterprise > Havana Habaneros"`).
    """
    if not save_dir:
        return []
    leagues_path = os.path.join(save_dir, "leagues.dat")
    if not os.path.isfile(leagues_path):
        return []
    try:
        nations_order = parse_nations_file_order(save_dir)
        teams = parse_teams_dat(save_dir)
        with open(leagues_path, "rb") as f:
            ld = f.read()
    except Exception as exc:
        logger.debug("Could not read leagues.dat/teams.dat: %s", exc)
        return []

    probes = [p.strip() for p in (league_full_name, league_abbr) if p and p.strip()]
    abbr_target = (league_abbr or "").strip().upper()
    name_target = (league_full_name or "").strip().lower()

    league_id: Optional[int] = None
    resolved_league_name = (league_full_name or "").strip()
    region_name = ""

    for probe in probes:
        needle = probe.encode("utf-16be")
        start = 0
        while True:
            pos = ld.find(needle, start)
            if pos == -1:
                break
            start = pos + 2
            cand_starts = [pos - 4]
            for back in range(10, 140, 2):
                if pos - back >= 4:
                    s0, p1 = _read_qstring(ld, pos - back)
                    if s0 and p1 == pos - 4:
                        cand_starts.append(pos - back)
                        break
            for q0_pos in cand_starts:
                if q0_pos < 8:
                    continue
                s0, p1 = _read_qstring(ld, q0_pos)
                if not s0:
                    continue
                s1, p2 = _read_qstring(ld, p1)
                if not s1:
                    continue
                if abbr_target and s1.strip().upper() != abbr_target and (not name_target or s0.strip().lower() != name_target):
                    continue
                s2, p3 = _read_qstring(ld, p2)
                s3, p4 = _read_qstring(ld, p3)
                if s2 is None or s3 is None or p4 + 166 > len(ld):
                    continue
                nation_idx = struct.unpack_from(">H", ld, p4 + 164)[0]
                if 0 <= nation_idx < len(nations_order):
                    league_id = struct.unpack_from(">I", ld, q0_pos - 7)[0]
                    resolved_league_name = s0.strip()
                    region_name = nations_order[nation_idx]["name"]
                    break
            if league_id is not None:
                break
        if league_id is not None:
            break

    if league_id is None or not region_name or not resolved_league_name:
        return []

    return [
        f"{region_name} > {resolved_league_name} > {t['full_name']}"
        for t in teams
        if t["league_id"] == league_id
    ]
