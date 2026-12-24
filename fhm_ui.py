"""
fhm_ui.py
=========
Standalone PyAutoGUI + RapidOCR + OpenCV + PyQt5 UI automation workflow for
creating players in Franchise Hockey Manager 11 (1920x1080 layout).

Workflow:
1. Launch FHM 11 (unless already running / `--skip-launch`).
2. Select target save file, select Commissioner, enter password if configured.
3. Click target League on top bar (switching leagues via dropdown if needed) -> EDIT -> CREATE PLAYER.
4. Verify popup header displays `CREATE PLAYER` and anchor all form coordinates dynamically to it.
5. Fill all fields (names/random name, main position, secondary position, template, CA/PA, DOB,
   height, weight, nationalities 1-3, ethnicity, city of birth, junior preference, preferred number,
   shoots) with OCR verification and self-correction on dropdowns.
6. Optionally edit Current Team / Contracted To / League Rights on EDIT -> BIO / CONTRACT when
   populated in CSV.
7. Auto-save when finished (configurable).
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
import pyautogui
import pyperclip
from rapidfuzz import fuzz

import ocr_cv
import qt_templates
from config_loader import (
    ABILITY_OPTIONS,
    JUNIOR_PREF_OPTIONS,
    MAIN_POSITION_OPTIONS,
    MONTH_NAMES,
    SECONDARY_POSITION_OPTIONS,
    SHOOTS_OPTIONS,
    PlayerSpec,
    get_assets_dir,
    write_error_players_csv,
)

logger = logging.getLogger("fhm_ui")

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05

# Baseline CREATE PLAYER modal top-left anchor on 1920x1080
DEFAULT_MODAL_ANCHOR = (530, 265)

# Field offsets relative to modal anchor (x, y) — measured directly from user's 1920x1080 screenshot
MODAL_OFFSETS: Dict[str, Tuple[int, int]] = {
    "first_name": (300, 109),          # (830, 374)
    "last_name": (645, 109),           # (1175, 374)
    "use_random_name": (189, 132),     # (719, 397)
    "main_position": (314, 153),       # (844, 418)
    "secondary_position": (314, 177),  # (844, 442)
    "template": (314, 199),            # (844, 464)
    "current_ability": (612, 199),     # (1142, 464)
    "potential": (772, 199),           # (1302, 464)
    "dob_day": (217, 223),             # (747, 488)
    "dob_month": (320, 223),           # (850, 488)
    "dob_year": (434, 223),            # (964, 488)
    "height": (210, 248),              # (740, 513)
    "weight": (210, 272),              # (740, 537)
    "nationality": (314, 295),         # (844, 560)
    "second_nationality": (314, 318),  # (844, 583)
    "third_nationality": (314, 343),   # (844, 608)
    "ethnicity": (314, 366),           # (844, 631)
    "city_of_birth": (314, 392),       # (844, 657)
    "junior_preference": (314, 414),   # (844, 679)
    "preferred_number": (210, 439),    # (740, 704)
    "shoots": (314, 462),              # (844, 727)
    "ok_button": (630, 520),           # (1160, 785)
    "cancel_button": (757, 520),       # (1287, 785)
}

# Bounding boxes (dx, dy, w, h) relative to modal anchor for OCR verification of closed dropdowns
MODAL_VERIFY_BOXES: Dict[str, Tuple[int, int, int, int]] = {
    "main_position": (183, 143, 260, 22),
    "secondary_position": (183, 167, 260, 22),
    "template": (183, 189, 260, 22),
    "current_ability": (575, 189, 75, 22),
    "potential": (735, 189, 75, 22),
    "dob_day": (183, 213, 72, 22),
    "dob_month": (262, 213, 120, 22),
    "dob_year": (388, 213, 98, 22),
    "nationality": (200, 285, 240, 22),
    "second_nationality": (200, 308, 240, 22),
    "third_nationality": (200, 333, 240, 22),
    "ethnicity": (183, 356, 260, 22),
    "junior_preference": (183, 404, 260, 22),
    "shoots": (183, 452, 260, 22),
}

# Fixed 1920x1080 navigation coordinates (aligned with simmer.py & user screenshots)
LOAD_GAME_BUTTON = (1000, 445)
FILE_BUTTON = (200, 25)
FILE_SAVE_BUTTON = (200, 50)
FILE_EXIT_BUTTON = (180, 215)
DEFAULT_LEAGUE_TOPBAR = (525, 21)
DEFAULT_LEAGUE_SWITCH_HOVER = (609, 48)
PASSWORD_FIELD_FALLBACK = (970, 750)

# Player EDIT -> BIO / CONTRACT coordinates (1920x1080)
PLAYER_EDIT_TAB = (1066, 184)
PLAYER_SAVE_BTN = (1834, 257)
PLAYER_CURRENT_TEAM_DD = (1090, 656)
PLAYER_CONTRACTED_TO_DD = (1090, 678)

TOPBAR_DATE_REGION = (1420, 0, 340, 34)

_MONTH_TOKEN_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7, "ul": 7, "sul": 7,  # RapidOCR occasionally drops leading 'J' on 10px Georama
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


class NotJulyFirstError(RuntimeError):
    """Raised when the in-game date is not July 1st (the only day leagues/players can be edited)."""

    def __init__(self, detected_text: str, message: Optional[str] = None):
        self.detected_text = detected_text
        msg = message or (
            f"In-game date is '{detected_text}'. Players and leagues can only be edited on July 1st."
        )
        super().__init__(msg)


class PlayerCreationError(RuntimeError):
    """Raised when FHM 11 displays an error popup or fails during CREATE PLAYER."""


class TeamAssignmentError(RuntimeError):
    """Raised when post-creation team, contract, league rights, or SAVE assignment fails."""


def parse_topbar_date(raw_text: str) -> Optional[Tuple[int, int, int]]:
    """
    Parse `(month, day, year)` from FHM's top-right status bar text, e.g.
    `'Unemployed | SUN. JUL. 1 1917'` or OCR variant `'Unemployed SUN UL 1 1917'`.
    Returns None if no valid date is found.
    """
    if not raw_text:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", raw_text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    pattern = re.compile(
        r"\b(JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUN(?:E)?|"
        r"S?UL|JUL(?:Y)?|AUG(?:UST)?|SEP(?:T|TEMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)\s*"
        r"(\d{1,2})\s*(\d{4})\b",
        flags=re.IGNORECASE,
    )
    m = pattern.search(cleaned)
    if not m:
        return None
    month = _MONTH_TOKEN_MAP.get(m.group(1).lower())
    day = int(m.group(2))
    year = int(m.group(3))
    if month and 1 <= day <= 31 and 1800 <= year <= 2200:
        return (month, day, year)
    return None


def read_topbar_date_from_image(bgr_img: np.ndarray) -> Tuple[Optional[Tuple[int, int, int]], str]:
    """Read and parse FHM's top-right date from a full 1920x1080 screenshot."""
    crop, _, _ = ocr_cv.crop_bgr(bgr_img, TOPBAR_DATE_REGION)
    raw1 = ocr_cv.read_image_text(crop, scale=3.5)
    parsed = parse_topbar_date(raw1)
    if parsed:
        return parsed, raw1

    # Fallback: inverted crisp black-on-white threshold for small Georama font
    up = cv2.resize(crop, (crop.shape[1] * 4, crop.shape[0] * 4), interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 110, 255, cv2.THRESH_BINARY_INV)
    bgr_bw = cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)
    raw2 = ocr_cv.read_image_text(bgr_bw, scale=1.0)
    parsed2 = parse_topbar_date(raw2)
    return parsed2, (raw2 or raw1)


def check_screen_resolution() -> Tuple[bool, Tuple[int, int]]:
    """Return `(is_1920x1080, (width, height))`."""
    try:
        sz = pyautogui.size()
        w, h = int(sz.width), int(sz.height)
        return (w == 1920 and h == 1080), (w, h)
    except Exception:
        return True, (1920, 1080)


def _normalize_compare(text: str) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", (text or "").lower()).strip()


def _is_game_running(exe_name: str = "fhm11.exe") -> bool:
    try:
        res = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return exe_name.lower() in (res.stdout or "").lower()
    except Exception:
        return False


def _shortest_unique_prefix(target_text: str, ordered_list: Sequence[str]) -> str:
    """
    Compute the shortest case-insensitive prefix of `target_text` that uniquely
    distinguishes it from every other item in `ordered_list` (e.g. 'Cuba' vs 'Curacao' -> 'cub').
    """
    t = target_text.strip()
    if not t:
        return ""
    t_low = t.lower()
    others = [item.strip().lower() for item in ordered_list if item and item.strip().lower() != t_low]
    for length in range(1, len(t_low) + 1):
        prefix = t_low[:length]
        if not any(o.startswith(prefix) for o in others):
            return prefix
    return t_low


class FHMPlayerCreatorBot:
    def __init__(
        self,
        config: Dict[str, Any],
        nations: List[Dict[str, Any]],
        templates_by_pos: Dict[str, List[str]],
        dry_run: bool = False,
    ):
        self.cfg = config
        self.nations = nations
        self.nation_names = [n["name"] for n in nations]
        self.templates_by_pos = templates_by_pos
        self.dry_run = dry_run

        self.save_file = str(config.get("save_file") or "CHE").strip()
        self.league_abbr = str(config.get("league_abbr") or "CHE").strip().upper()
        self.league_full_name = str(config.get("league_full_name") or "").strip()
        self.commish_name = str(config.get("commish_name") or "The Commish").strip()
        self.commish_password = str(config.get("commish_password") or "")
        self.launch_command = str(config.get("launch_command") or "steam://rungameid/2936410").strip()
        self.launch_game = bool(config.get("launch_game", True))
        self.auto_save = bool(config.get("auto_save_on_finish", True))
        self.save_every_n_players = max(0, int(config.get("save_every_n_players", 25)))
        self.close_game = bool(config.get("close_game_on_finish", False))
        self.action_delay = float(config.get("action_delay_sec", 0.35))
        self.step_delay = float(config.get("step_delay_sec", 1.5))
        self.transition_delay_multiplier = max(0.1, float(config.get("transition_delay_multiplier", 1.0)))
        self.click_delay_multiplier = max(0.1, float(config.get("click_delay_multiplier", 1.0)))
        self.launch_timeout = int(config.get("launch_timeout_sec", 180))

        self.ui_dir = os.path.join(get_assets_dir(), "ui")
        self.current_game_year: Optional[int] = None
        self._last_team_error: Optional[str] = None
        self.error_records: List[Dict[str, Any]] = []
        self.last_error_csv_path: Optional[str] = None

        self.skin_theme = qt_templates.resolve_skin_theme(
            requested_skin=str(config.get("ui_skin") or "auto"),
            fhm_install_dir=str(config.get("fhm_install_dir") or ""),
        )
        qt_templates.set_active_skin_theme(self.skin_theme)
        logger.info(
            "UI skin resolved: %s (from %s; styling: %s)",
            self.skin_theme.skin_name,
            self.skin_theme.detected_from,
            self.skin_theme.source,
        )

        self.exit_img = os.path.join(self.ui_dir, "Exit.png")
        self.ok_img = os.path.join(self.ui_dir, "OK.png")
        self.cancel_img = os.path.join(self.ui_dir, "Cancel.png")
        self.please_wait_img = os.path.join(self.ui_dir, "PleaseWait.png")
        self.play_img = os.path.join(self.ui_dir, "Play.png")
        if not self.skin_theme.is_dark:
            try:
                self.ok_img = qt_templates.generate_dialog_button_template("OK", theme=self.skin_theme)
                self.cancel_img = qt_templates.generate_dialog_button_template("CANCEL", theme=self.skin_theme)
                self.exit_img = qt_templates.generate_exit_button_template("EXIT", theme=self.skin_theme)
                self.please_wait_img = qt_templates.generate_list_row_template(
                    "Please wait...", theme=self.skin_theme
                )
            except Exception as exc:
                logger.warning("Could not render Default-skin button templates; falling back to bundled PNGs: %s", exc)

    def _sleep_click(self, sec: Optional[float] = None, *, min_sec: float = 0.0) -> None:
        base = self.action_delay if sec is None else sec
        time.sleep(max(min_sec, base * self.click_delay_multiplier))

    def _sleep_transition(self, sec: Optional[float] = None, *, min_sec: float = 0.0) -> None:
        base = self.step_delay if sec is None else sec
        time.sleep(max(min_sec, base * self.transition_delay_multiplier))

    def _click_interval(self, sec: float, *, min_sec: float = 0.005) -> float:
        return max(min_sec, sec * self.click_delay_multiplier)

    def _sleep(self, sec: Optional[float] = None) -> None:
        self._sleep_click(sec)

    def _pt(self, anchor: Tuple[int, int], key: str) -> Tuple[int, int]:
        dx, dy = MODAL_OFFSETS[key]
        return (anchor[0] + dx, anchor[1] + dy)

    def _vbox(self, anchor: Tuple[int, int], key: str) -> Tuple[int, int, int, int]:
        dx, dy, w, h = MODAL_VERIFY_BOXES[key]
        return (anchor[0] + dx, anchor[1] + dy, w, h)

    def prepare_qt_templates(self) -> Dict[str, str]:
        """Pre-generate all dynamic Qt5 Georama-Bold templates for this league/session."""
        t = self.skin_theme
        tpls = {
            "league_topbar": qt_templates.generate_topbar_league_template(self.league_abbr, theme=t),
            "edit_menu": qt_templates.generate_dropdown_item_template("EDIT", theme=t),
            "create_player_btn": qt_templates.generate_button_template("CREATE PLAYER", theme=t),
            "create_player_hdr": qt_templates.generate_modal_header_template("CREATE PLAYER", theme=t),
            "save_btn": qt_templates.generate_button_template("SAVE", theme=t),
            "save_row": qt_templates.generate_list_row_template(self.save_file, theme=t),
            "commish_row": qt_templates.generate_list_row_template(self.commish_name, theme=t),
        }
        return tpls

    def wait_for_please_wait(self, max_wait_sec: float = 180.0) -> None:
        if not os.path.isfile(self.please_wait_img):
            self._sleep_transition(self.step_delay)
            return
        deadline = time.time() + max_wait_sec
        saw_dialog = False
        while time.time() < deadline:
            hit = ocr_cv.find_template_on_screen(self.please_wait_img, confidence=0.85, scales=(1.0,))
            if hit is not None:
                saw_dialog = True
                time.sleep(0.5)
                continue
            if saw_dialog:
                self._sleep_transition(0.5)
            return

    def click_ok_button(self, region: Tuple[int, int, int, int] = (700, 500, 560, 420), timeout: float = 20.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            pos = ocr_cv.locate_with_fallback(
                ["OK"],
                template_path=self.ok_img,
                region=region,
                prefer_template=True,
                template_confidence=0.78,
                exact_token=True,
            )
            if pos is not None:
                pyautogui.click(pos[0], pos[1])
                self._sleep_transition(self.step_delay * 0.5)
                return True
            time.sleep(0.4)
        return False

    def dismiss_unexpected_modal(self, timeout: float = 2.0) -> bool:
        pos = ocr_cv.locate_with_fallback(
            ["OK"],
            template_path=self.ok_img,
            region=(600, 380, 720, 380),
            prefer_template=True,
            template_confidence=0.82,
            exact_token=True,
        )
        if pos is not None:
            logger.info("Dismissing modal OK at %s", pos)
            pyautogui.click(pos[0], pos[1])
            self._sleep_transition(0.4)
            return True
        return False

    def check_and_dismiss_error_modal(self, timeout: float = 1.5) -> Optional[str]:
        """
        Check for an unexpected FHM modal dialog (with an OK button) for up to `timeout` seconds.
        If found, OCRs the dialog text, clicks OK to dismiss it, and returns the message string.
        Returns `None` if no modal appeared.
        """
        deadline = time.time() + max(0.0, timeout)
        while True:
            pos = ocr_cv.locate_with_fallback(
                ["OK"],
                template_path=self.ok_img,
                region=(600, 380, 720, 380),
                prefer_template=True,
                template_confidence=0.82,
                exact_token=True,
            )
            if pos is not None:
                raw_text = ""
                try:
                    bgr, _, _ = ocr_cv.capture_region_bgr((560, 300, 800, 420))
                    raw_text = ocr_cv.read_image_text(bgr, scale=2.0)
                except Exception as exc:
                    logger.debug("Failed to OCR error modal text: %s", exc)
                logger.info("Dismissing error modal OK at %s (text=%r)", pos, raw_text)
                pyautogui.click(pos[0], pos[1])
                self._sleep_transition(0.4)
                cleaned = " ".join((raw_text or "").split())
                return cleaned or "FHM displayed an unexpected error dialog"
            if time.time() >= deadline:
                return None
            time.sleep(0.25)

    # ------------------------------------------------------------------
    # Launch & Login
    # ------------------------------------------------------------------
    def launch_and_login(self, tpls: Dict[str, str]) -> bool:
        """Launch FHM 11, open target save, select Commissioner, enter password if needed."""
        logger.info("Launching FHM 11 using: %s", self.launch_command)
        if not _is_game_running():
            if self.launch_command.lower().startswith("steam://"):
                os.startfile(self.launch_command)
            else:
                subprocess.Popen(self.launch_command, shell=True)
        else:
            logger.info("fhm11.exe is already running; waiting for main menu.")

        # 1. Wait for main menu (Exit button or LOAD GAME text)
        deadline = time.time() + self.launch_timeout
        menu_ready = False
        while time.time() < deadline:
            if ocr_cv.find_template_on_screen(self.exit_img, confidence=0.78, scales=(1.0,)) is not None:
                menu_ready = True
                break
            if ocr_cv.find_text_on_screen(["LOAD GAME"], region=(750, 350, 480, 200), threshold=75.0) is not None:
                menu_ready = True
                break
            time.sleep(1.5)

        if not menu_ready:
            raise RuntimeError(f"FHM 11 main menu did not appear within {self.launch_timeout}s.")

        self._sleep_transition(self.step_delay)

        # 2. Click LOAD GAME
        load_pos = ocr_cv.find_text_on_screen(["LOAD GAME"], region=(750, 350, 480, 200), threshold=75.0)
        if load_pos:
            pyautogui.click(load_pos[0], load_pos[1])
        else:
            pyautogui.click(*LOAD_GAME_BUTTON)
        self._sleep_transition(self.step_delay)

        # 3. Select target save file (match ONLY the save name, never league_full_name,
        # so another save with the same league name like 'test1' is never selected by mistake)
        save_targets = [self.save_file, f"{self.save_file}.lg"]

        save_pos = None
        for attempt in range(1, 26):
            save_pos = ocr_cv.locate_with_fallback(
                save_targets,
                template_path=tpls.get("save_row"),
                region=(400, 220, 1120, 680),
                threshold=85.0,
                template_confidence=0.78,
                exact_token=True,
            )
            if save_pos:
                break
            time.sleep(1.0)
        if not save_pos:
            raise RuntimeError(f"Could not find save file '{self.save_file}' in Load Game dialog.")

        logger.info("Found save '%s' at %s", self.save_file, save_pos)
        pyautogui.click(save_pos[0], save_pos[1])
        self._sleep(0.5)
        if not self.click_ok_button(region=(700, 520, 560, 420), timeout=20.0):
            raise RuntimeError("Could not click OK after selecting save file.")

        self._sleep_transition(self.step_delay * 2)
        self.wait_for_please_wait(max_wait_sec=240.0)
        self._sleep_transition(self.step_delay)

        # 4. Select Commissioner & enter password if configured
        commish_targets = list(
            dict.fromkeys([self.commish_name, "The Commish", "Commissioner", "Commish", "Gary Bettman"])
        )
        comm_pos = None
        for _ in range(1, 61):
            comm_pos = ocr_cv.locate_with_fallback(
                commish_targets,
                template_path=tpls.get("commish_row"),
                region=(600, 240, 720, 560),
                threshold=72.0,
                template_confidence=0.72,
            )
            if comm_pos:
                break
            time.sleep(1.0)
        if not comm_pos:
            raise RuntimeError(f"Could not find commissioner '{self.commish_name}' in Select Manager dialog.")

        cx, cy = comm_pos
        if cx < 770:
            # Shift into selectable row body (matches simmer.py)
            cx = 810
        logger.info("Selecting commissioner '%s' at (%d, %d)", self.commish_name, cx, cy)
        pyautogui.click(cx, cy)
        self._sleep(0.35)
        if not self.commish_password:
            pyautogui.doubleClick(cx, cy)
            self._sleep(0.5)
        else:
            self._enter_commish_password(self.commish_password)

        self.click_ok_button(region=(760, 680, 420, 240), timeout=15.0)
        self._sleep_transition(self.step_delay * 2)
        self.wait_for_please_wait(max_wait_sec=60.0)

        # 5. Verify main game screen loaded
        ready = (
            ocr_cv.find_template_on_screen(self.play_img, region=(680, 0, 260, 60), confidence=0.72) is not None
            or ocr_cv.find_text_on_screen(["PLAY", "FILE", "WORLD"], region=(120, 0, 820, 45), threshold=72.0) is not None
        )
        if not ready:
            logger.warning("Could not positively confirm main top bar after login; continuing cautiously.")
        else:
            logger.info("FHM 11 main game screen confirmed.")
        return True

    def read_topbar_date(self) -> Tuple[Optional[Tuple[int, int, int]], str]:
        """Capture the top-right status bar region and parse `(month, day, year)`."""
        bgr, _, _ = ocr_cv.capture_region_bgr(TOPBAR_DATE_REGION)
        # Re-use parser on the already-cropped region
        raw1 = ocr_cv.read_image_text(bgr, scale=3.5)
        parsed = parse_topbar_date(raw1)
        if parsed:
            return parsed, raw1
        up = cv2.resize(bgr, (bgr.shape[1] * 4, bgr.shape[0] * 4), interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
        _, bw = cv2.threshold(gray, 110, 255, cv2.THRESH_BINARY_INV)
        bgr_bw = cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)
        raw2 = ocr_cv.read_image_text(bgr_bw, scale=1.0)
        parsed2 = parse_topbar_date(raw2)
        return parsed2, (raw2 or raw1)

    def verify_is_july_first(self, retries: int = 3) -> Tuple[bool, str]:
        """
        Confirm the in-game date in the top-right corner is July 1st.
        Raises `NotJulyFirstError` if the date is NOT July 1st or cannot be verified.
        """
        last_raw = ""
        for attempt in range(1, retries + 1):
            parsed, raw = self.read_topbar_date()
            last_raw = raw
            if parsed is not None:
                month, day, year = parsed
                label = f"{MONTH_NAMES[month - 1]} {day}, {year}"
                if month == 7 and day == 1:
                    self.current_game_year = year
                    logger.info("Top-right date verified: %s (OK to edit).", label)
                    return True, label
                raise NotJulyFirstError(
                    label,
                    f"In-game date is {label}. League/player creation can only be edited on July 1st!",
                )
            logger.debug("verify_is_july_first attempt %d/%d could not parse '%s'", attempt, retries, raw)
            if attempt < retries:
                time.sleep(0.5)

        raise NotJulyFirstError(
            last_raw or "Unreadable",
            f"Could not confirm top-right date is July 1st (OCR saw: '{last_raw}'). "
            "Exiting safely — league/player creation can only be edited on July 1st.",
        )

    def _enter_commish_password(self, password: str) -> None:
        """Click the manager password input field and paste `password`."""
        pw_label = ocr_cv.find_text_on_screen(["Password"], region=(620, 690, 320, 120), threshold=72.0)
        if pw_label:
            px, py = (max(pw_label[0] + 130, 960), pw_label[1])
        else:
            px, py = PASSWORD_FIELD_FALLBACK
        logger.info("Entering commissioner password at (%d, %d)", px, py)
        self.paste_text_field(px, py, password)

    # ------------------------------------------------------------------
    # League Navigation -> EDIT -> CREATE PLAYER
    # ------------------------------------------------------------------
    def _find_league_in_topbar(self, tpls: Dict[str, str]) -> Optional[Tuple[int, int]]:
        return ocr_cv.locate_with_fallback(
            [self.league_abbr],
            template_path=tpls.get("league_topbar"),
            region=(440, 0, 420, 42),
            prefer_template=True,
            template_confidence=0.72,
            threshold=78.0,
            exact_token=True,
            scale=3.0,
        )

    def _switch_active_league(self, tpls: Dict[str, str]) -> bool:
        targets = [t for t in [self.league_full_name, self.league_abbr] if t]
        logger.info("Switching active league to: %s", targets)
        pyautogui.click(*DEFAULT_LEAGUE_TOPBAR)
        self._sleep(0.6)
        pyautogui.moveTo(*DEFAULT_LEAGUE_SWITCH_HOVER)
        self._sleep(0.6)

        for mode in ("hover", "click"):
            if mode == "click":
                pyautogui.click(*DEFAULT_LEAGUE_SWITCH_HOVER)
                self._sleep(0.6)
            hit = ocr_cv.find_text_on_screen(
                targets,
                region=(820, 0, 520, 1080),
                threshold=75.0,
                exclude_substrings=["EVENTS"],
            )
            if hit:
                pyautogui.click(hit[0], hit[1])
                self._sleep_transition(self.step_delay)
                return True

        pyautogui.press("escape")
        self._sleep(0.3)
        return False

    def open_create_player_popup(self, tpls: Dict[str, str], already_on_league_edit: bool = False) -> Tuple[int, int]:
        """
        Navigate `<League> -> EDIT -> CREATE PLAYER` (or click `CREATE PLAYER` directly
        when `already_on_league_edit=True`), verify `CREATE PLAYER` header appears in the
        top-left of the popup, and return the modal `(anchor_x, anchor_y)`.
        """
        self.dismiss_unexpected_modal()

        if not already_on_league_edit:
            # 1. Ensure target league is shown on top bar
            league_pos = self._find_league_in_topbar(tpls)
            if not league_pos:
                if not self._switch_active_league(tpls):
                    logger.warning("Could not switch to league %s; trying topbar click fallback.", self.league_abbr)
                league_pos = self._find_league_in_topbar(tpls)
            if not league_pos:
                league_pos = DEFAULT_LEAGUE_TOPBAR

            # 2. Open league dropdown and click EDIT
            logger.info("Opening league dropdown at %s", league_pos)
            pyautogui.click(league_pos[0], league_pos[1])
            self._sleep(0.6)

            dd_region = (max(0, league_pos[0] - 80), 32, 380, 920)
            edit_pos = ocr_cv.locate_with_fallback(
                ["EDIT"],
                template_path=tpls.get("edit_menu"),
                region=dd_region,
                prefer_template=False,
                threshold=80.0,
                template_confidence=0.72,
                exact_token=True,
                scale=2.0,
            )
            if not edit_pos:
                edit_pos = ocr_cv.find_text_on_screen(["EDIT"], region=(0, 32, 900, 1000), threshold=80.0, exact_token=True)
            if not edit_pos:
                pyautogui.press("escape")
                raise RuntimeError(f"Could not find 'EDIT' in '{self.league_abbr}' league dropdown.")

            logger.info("Clicking league 'EDIT' at %s", edit_pos)
            pyautogui.click(edit_pos[0], edit_pos[1])
            self._sleep_transition(self.step_delay)

        # 3. Click CREATE PLAYER button on League Edit screen (poll up to 5s while screen renders)
        cp_btn = None
        btn_deadline = time.time() + 5.0
        while time.time() < btn_deadline:
            cp_btn = ocr_cv.locate_with_fallback(
                ["CREATE PLAYER"],
                template_path=tpls.get("create_player_btn"),
                region=(580, 780, 440, 220),
                prefer_template=False,
                threshold=75.0,
                template_confidence=0.72,
            )
            if cp_btn:
                break
            time.sleep(0.3)
        if not cp_btn:
            cp_btn = ocr_cv.find_text_on_screen(["CREATE PLAYER"], region=(500, 600, 900, 460), threshold=75.0)
        if not cp_btn:
            raise RuntimeError("Could not find 'CREATE PLAYER' button on League Edit screen.")

        logger.info("Clicking 'CREATE PLAYER' button at %s", cp_btn)
        pyautogui.click(cp_btn[0], cp_btn[1])
        self._sleep_transition(0.8)

        # 4. Verify popup opened by checking top-left of popup for CREATE PLAYER
        anchor = self.verify_create_player_popup(tpls, timeout=10.0)
        if anchor is None:
            logger.warning("CREATE PLAYER popup not yet detected; retrying button click once.")
            pyautogui.click(cp_btn[0], cp_btn[1])
            self._sleep_transition(0.9)
            anchor = self.verify_create_player_popup(tpls, timeout=10.0)
        if anchor is None:
            raise RuntimeError("CREATE PLAYER popup failed verification (header text not found).")

        logger.info("Verified CREATE PLAYER popup open (anchor=%s).", anchor)
        return anchor

    def verify_create_player_popup(
        self, tpls: Dict[str, str], timeout: float = 10.0
    ) -> Optional[Tuple[int, int]]:
        """
        Check top-left of the CREATE PLAYER modal for the words `CREATE PLAYER`.
        Returns `(anchor_x, anchor_y)` corresponding to the modal header top-left,
        or None if not detected before `timeout`.
        """
        deadline = time.time() + timeout
        tight_region = (505, 248, 300, 60)
        wide_region = (440, 200, 560, 140)

        while time.time() < deadline:
            for reg in (tight_region, wide_region):
                bgr, off_x, off_y = ocr_cv.capture_region_bgr(reg)
                hit = ocr_cv.find_text_in_image(bgr, ["CREATE PLAYER"], threshold=75.0, scale=2.5)
                if hit is not None:
                    cx, cy, _score, _txt = hit
                    # `CREATE PLAYER` text center is roughly (+84, +14) from modal top-left corner
                    ax = max(0, off_x + cx - 84)
                    ay = max(0, off_y + cy - 14)
                    # Snap near default when match is within a few pixels
                    if abs(ax - DEFAULT_MODAL_ANCHOR[0]) <= 12 and abs(ay - DEFAULT_MODAL_ANCHOR[1]) <= 12:
                        return DEFAULT_MODAL_ANCHOR
                    return (ax, ay)

                tpl_path = tpls.get("create_player_hdr")
                if tpl_path:
                    thit = ocr_cv.find_template_in_image(bgr, tpl_path, confidence=0.72)
                    if thit is not None:
                        return DEFAULT_MODAL_ANCHOR

            time.sleep(0.35)
        return None

    # ------------------------------------------------------------------
    # Input Primitives
    # ------------------------------------------------------------------
    def paste_text_field(self, x: int, y: int, text: str, press_enter: bool = False) -> None:
        pyautogui.click(x, y)
        self._sleep(0.15)
        pyautogui.hotkey("ctrl", "a")
        self._sleep(0.08)
        pyautogui.press("backspace")
        self._sleep(0.08)
        pyperclip.copy(str(text))
        pyautogui.hotkey("ctrl", "v")
        self._sleep(0.20)
        if press_enter:
            pyautogui.press("enter")
            self._sleep(0.15)

    def set_numeric_spinbox(self, x: int, y: int, value: int) -> None:
        pyautogui.click(x, y)
        self._sleep(0.15)
        pyautogui.hotkey("ctrl", "a")
        self._sleep(0.08)
        pyautogui.press("backspace")
        pyautogui.press("delete")
        self._sleep(0.08)
        pyautogui.write(str(int(value)), interval=self._click_interval(0.03))
        self._sleep(0.12)
        pyautogui.press("enter")
        self._sleep(0.12)

    def is_checkbox_checked(self, x: int, y: int) -> bool:
        if self.skin_theme.is_dark:
            bgr, _, _ = ocr_cv.capture_region_bgr((x - 7, y - 7, 14, 14))
            gray = bgr.mean(axis=2)
            # Dark skin: checkmark renders bright pixels (>150) inside the dark (~40) checkbox
            return float(np.mean(gray > 140)) > 0.10
        bgr, _, _ = ocr_cv.capture_region_bgr((x - 5, y - 5, 10, 10))
        gray = bgr.mean(axis=2)
        # Default skin: white unchecked interior vs dark filled/checked interior
        return float(np.mean(gray < 120)) > 0.10

    def set_checkbox(self, x: int, y: int, desired: bool) -> None:
        current = self.is_checkbox_checked(x, y)
        if current != desired:
            pyautogui.click(x, y)
            self._sleep(0.2)

    def _matches_value(self, detected: str, expected: str) -> bool:
        d = _normalize_compare(detected)
        e = _normalize_compare(expected)
        if not d:
            return False
        if d == e or e in d:
            return True
        if len(e) >= 4 and fuzz.ratio(e, d) >= 82.0:
            return True
        return False

    def focus_dropdown(self, x: int, y: int, post_close_delay: float = 0.25) -> None:
        """
        Click a QComboBox once to open, wait >0.5s (past Windows double-click threshold),
        then click again to close while keeping keyboard focus, and pause before typing.
        """
        pyautogui.click(x, y)
        self._sleep_click(0.55, min_sec=0.52)
        pyautogui.click(x, y)
        self._sleep_click(post_close_delay)

    def select_dropdown_by_index(
        self,
        click_xy: Tuple[int, int],
        ordered_list: List[str],
        target_text: str,
        verify_box: Tuple[int, int, int, int],
        allow_typing_fallback: bool = True,
    ) -> bool:
        """Select item in a focused closed Qt5 QComboBox using Home + Down*index, then OCR verify."""
        try:
            target_idx = next(i for i, v in enumerate(ordered_list) if v.lower() == target_text.lower())
        except StopIteration:
            logger.warning("Target '%s' not in ordered list; falling back to typing.", target_text)
            return self.select_dropdown_by_typing(click_xy, target_text, ordered_list, verify_box)

        x, y = click_xy
        self.focus_dropdown(x, y)
        pyautogui.press("home")
        self._sleep(0.1)
        for _ in range(target_idx):
            pyautogui.press("down")
            time.sleep(self._click_interval(0.03))
        self._sleep(0.22)

        detected = ocr_cv.read_region_text(verify_box, scale=2.5)
        if self._matches_value(detected, target_text):
            return True

        logger.warning(
            "Dropdown verify mismatch for '%s' (got '%s') at %s; attempting self-correction.",
            target_text,
            detected,
            click_xy,
        )
        if allow_typing_fallback:
            return self.select_dropdown_by_typing(click_xy, target_text, ordered_list, verify_box)
        return False

    def select_dropdown_by_typing(
        self,
        click_xy: Tuple[int, int],
        target_text: str,
        ordered_list: Optional[List[str]],
        verify_box: Tuple[int, int, int, int],
        post_close_delay: float = 0.25,
        key_interval: float = 0.04,
    ) -> bool:
        """
        Select item in a focused closed QComboBox by typing the shortest unique prefix
        WITHOUT spaces (Spacebar opens a closed Qt5 QComboBox popup!). If the unique
        prefix would need a space (e.g. 'The United States'), type the first word
        ('the') and step via Up/Down delta in `ordered_list`.
        """
        x, y = click_xy
        self.focus_dropdown(x, y, post_close_delay=post_close_delay)

        raw_prefix = (
            _shortest_unique_prefix(target_text, ordered_list)
            if ordered_list
            else target_text.strip()[:10].lower()
        )
        # Never type spaces into a closed QComboBox (space opens the dropdown popup)
        safe_prefix = raw_prefix.split(" ")[0] if " " in raw_prefix else raw_prefix
        if safe_prefix:
            pyautogui.write(safe_prefix, interval=self._click_interval(key_interval))
        self._sleep(0.25)

        detected = ocr_cv.read_region_text(verify_box, scale=2.5)
        if self._matches_value(detected, target_text):
            return True

        # Self-correction using signed delta in ordered_list (handles 'The Netherlands' -> 'The United States')
        if ordered_list and detected:
            d_norm = _normalize_compare(detected)
            best_idx = None
            best_score = 0.0
            for idx, item in enumerate(ordered_list):
                sc = fuzz.ratio(d_norm, _normalize_compare(item))
                if sc > best_score:
                    best_score = sc
                    best_idx = idx
            tgt_idx = next((i for i, item in enumerate(ordered_list) if item.lower() == target_text.lower()), None)
            if best_idx is not None and tgt_idx is not None and best_score >= 68.0:
                delta = tgt_idx - best_idx
                if 0 < abs(delta) <= 40:
                    logger.info("Correcting dropdown '%s' from '%s' (delta=%+d)", target_text, detected, delta)
                    key = "down" if delta > 0 else "up"
                    for _ in range(abs(delta)):
                        pyautogui.press(key)
                        time.sleep(self._click_interval(0.03))
                    self._sleep(0.25)
                    detected = ocr_cv.read_region_text(verify_box, scale=2.5)
                    if self._matches_value(detected, target_text):
                        return True

        logger.warning("Dropdown '%s' could not be positively verified (saw '%s').", target_text, detected)
        return False

    def set_city_of_birth(self, anchor: Tuple[int, int], city: str) -> bool:
        """
        Paste City of Birth and select the top autocomplete suggestion if one pops up.
        FHM's city autocomplete list opens directly over the Junior Preference dropdown:
          - If OCR on the Junior Preference box still sees 'Random', no popup appeared (invalid city).
          - Otherwise, the popup is open over it -> click the top suggestion to select & close it.
        """
        self.paste_text_field(*self._pt(anchor, "city_of_birth"), city, press_enter=False)
        self._sleep(0.35)
        jp_vbox = self._vbox(anchor, "junior_preference")
        detected = ocr_cv.read_region_text(jp_vbox, scale=2.5)
        if self._matches_value(detected, "Random"):
            logger.warning("City of Birth '%s' had no autocomplete popup (Junior Preference still visible as '%s').", city, detected)
            return False
        # Top autocomplete item sits directly over the Junior Preference row
        top_item_xy = self._pt(anchor, "junior_preference")
        logger.info("Selecting top City of Birth suggestion at %s (saw '%s')", top_item_xy, detected)
        pyautogui.click(*top_item_xy)
        self._sleep(0.25)
        return True

    def select_ability_dropdown(
        self,
        anchor: Tuple[int, int],
        field_key: str,
        target_ability: str,
        min_ability: str = "0.5",
    ) -> bool:
        """
        Select 0.5-5.0 star rating on a focused closed dropdown:
          - Minimum allowed value (`min_ability`, e.g. '0.5' for CA, or CA for PA) -> Home
          - Whole star (1.0, 2.0, ..., 5.0) -> press leading digit once
          - Half star (1.5, 2.5, 3.5, 4.5) -> press leading digit, wait 0.65s, press leading digit again
        """
        click_xy = self._pt(anchor, field_key)
        vbox = self._vbox(anchor, field_key)
        min_val = float(min_ability)
        allowed_options = [opt for opt in ABILITY_OPTIONS if float(opt) >= min_val - 1e-6]

        self.focus_dropdown(*click_xy)
        pyautogui.press("home")
        self._sleep(0.15)

        val = float(target_ability)
        lead_digit = str(int(val))
        is_half = abs((val - int(val)) - 0.5) < 1e-6

        if abs(val - min_val) > 1e-6:
            pyautogui.press(lead_digit)
            if is_half:
                # If whole star (e.g. 3.0) is below min_val (e.g. 3.5), 1st press already lands on 3.5
                whole_str = f"{int(val)}.0"
                if whole_str in allowed_options:
                    self._sleep_click(0.65, min_sec=0.55)
                    pyautogui.press(lead_digit)
        self._sleep(0.25)

        detected = ocr_cv.read_region_text(vbox, scale=2.5)
        if self._matches_value(detected, target_ability):
            return True

        logger.warning("Ability '%s' verify mismatch on %s (saw '%s'); falling back to index.", target_ability, field_key, detected)
        return self.select_dropdown_by_index(click_xy, allowed_options, target_ability, vbox, allow_typing_fallback=False)

    def select_secondary_position_dropdown(self, anchor: Tuple[int, int], main_position: str, secondary_position: str) -> bool:
        """
        Select secondary position dynamically excluding `main_position` and `Goalie`.
        Uses index stepping on focused closed dropdown (avoids Spacebar opening popup on 'Left Wing').
        """
        if main_position == "Goalie" or secondary_position == "Goalie":
            return True
        dynamic_list = ["None"] + [p for p in SECONDARY_POSITION_OPTIONS if p != "None" and p != main_position]
        click_xy = self._pt(anchor, "secondary_position")
        vbox = self._vbox(anchor, "secondary_position")
        return self.select_dropdown_by_index(click_xy, dynamic_list, secondary_position, vbox, allow_typing_fallback=False)

    def select_day_dropdown(self, anchor: Tuple[int, int], target_day: int) -> bool:
        """Reset day dropdown to 1st (Home) on focused closed dropdown, then type digits for day != 1."""
        click_xy = self._pt(anchor, "dob_day")
        vbox = self._vbox(anchor, "dob_day")
        day_str = str(int(target_day))

        for attempt_idx, interval in enumerate((0.03, 0.02), start=1):
            self.focus_dropdown(*click_xy)
            pyautogui.press("home")
            self._sleep(0.12)
            if int(target_day) != 1:
                pyautogui.write(day_str, interval=self._click_interval(interval))
            self._sleep(0.22)
            after = ocr_cv.read_region_text(vbox, scale=2.5)
            m = re.search(r"\b(\d{1,2})\b", after)
            if m and int(m.group(1)) == int(target_day):
                return True
            logger.warning(
                "Birth day %d keypress verify mismatch on attempt %d (saw '%s').",
                target_day,
                attempt_idx,
                after,
            )

        days = [str(d) for d in range(1, 32)]
        return self.select_dropdown_by_index(click_xy, days, day_str, vbox, allow_typing_fallback=False)

    def select_month_dropdown(self, anchor: Tuple[int, int], target_month: int) -> bool:
        """
        Reset month dropdown to January (Home) on focused closed dropdown, then
        type the shortest unique prefix (e.g. 'jul' for July, 'mar' for March).
        """
        click_xy = self._pt(anchor, "dob_month")
        vbox = self._vbox(anchor, "dob_month")
        month_name = MONTH_NAMES[int(target_month) - 1]
        prefix = _shortest_unique_prefix(month_name, MONTH_NAMES)

        self.focus_dropdown(*click_xy)
        pyautogui.press("home")  # Resets to January
        self._sleep(0.12)

        if int(target_month) != 1:
            pyautogui.write(prefix, interval=self._click_interval(0.03))
        self._sleep(0.25)

        after = ocr_cv.read_region_text(vbox, scale=2.5)
        if self._matches_value(after, month_name) or month_name[:3].lower() in _normalize_compare(after):
            return True

        logger.warning("Birth month '%s' verify mismatch (saw '%s'); falling back to index.", month_name, after)
        return self.select_dropdown_by_index(click_xy, MONTH_NAMES, month_name, vbox, allow_typing_fallback=False)

    def select_junior_preference_dropdown(self, anchor: Tuple[int, int], target_pref: str) -> bool:
        """
        Junior Preference starts on Random. If Random, do nothing; otherwise focus
        closed dropdown (open + close) and type the unique starting letter ('n', 'c', 'j', 'e').
        """
        if not target_pref or target_pref == "Random":
            return True
        click_xy = self._pt(anchor, "junior_preference")
        vbox = self._vbox(anchor, "junior_preference")
        for attempt in (1, 2):
            self.focus_dropdown(*click_xy)
            pyautogui.press(target_pref[0].lower())
            self._sleep(0.25)
            detected = ocr_cv.read_region_text(vbox, scale=2.5)
            if not detected or self._matches_value(detected, target_pref):
                return True
            logger.warning("Junior Preference '%s' verify mismatch on attempt %d (saw '%s').", target_pref, attempt, detected)
        return False

    def select_hand_dropdown(self, anchor: Tuple[int, int], target_hand: str) -> bool:
        """
        Shoots/Catches Hand starts on Random.
        Random -> do nothing; Right -> focus closed dropdown + 'r'; Left -> focus closed dropdown + 'l'.
        """
        if not target_hand or target_hand == "Random":
            return True
        click_xy = self._pt(anchor, "shoots")
        vbox = self._vbox(anchor, "shoots")
        for attempt in (1, 2):
            self.focus_dropdown(*click_xy)
            pyautogui.press(target_hand[0].lower())
            self._sleep(0.25)
            detected = ocr_cv.read_region_text(vbox, scale=2.5)
            # Short words like 'Left' can occasionally OCR blank; only retry if OCR clearly saw a wrong value
            if not detected or self._matches_value(detected, target_hand):
                return True
            logger.warning("Shoots/Catches Hand '%s' verify mismatch on attempt %d (saw '%s').", target_hand, attempt, detected)
        return False

    def select_year_dropdown(self, anchor: Tuple[int, int], target_year: int) -> bool:
        """
        Reset year dropdown to baseline (20 years before current in-game year when known)
        on focused closed dropdown, then type the 4-digit target year.
        """
        click_xy = self._pt(anchor, "dob_year")
        vbox = self._vbox(anchor, "dob_year")
        year_str = str(int(target_year))

        if self.current_game_year:
            baseline_year = str(int(self.current_game_year) - 20)
            self.focus_dropdown(*click_xy)
            pyautogui.write(baseline_year, interval=self._click_interval(0.03))
            self._sleep_click(0.65, min_sec=0.55)
            if target_year == int(baseline_year):
                after = ocr_cv.read_region_text(vbox, scale=2.5)
                if year_str in after:
                    return True

        for attempt_idx, (press_home, interval) in enumerate(((False, 0.03), (True, 0.02)), start=1):
            self.focus_dropdown(*click_xy)
            if press_home:
                pyautogui.press("home")
                self._sleep(0.08)
            pyautogui.write(year_str, interval=self._click_interval(interval))
            self._sleep(0.22)
            after = ocr_cv.read_region_text(vbox, scale=2.5)
            if year_str in after:
                return True
            logger.warning(
                "Birth year %d keypress verify mismatch on attempt %d (saw '%s').",
                target_year,
                attempt_idx,
                after,
            )

        # Safety-net fallback: OCR-read delta Up/Down adjustment
        cur_txt = ocr_cv.read_region_text(vbox, scale=2.5)
        m = re.search(r"\b(18\d\d|19\d\d|20\d\d)\b", cur_txt)
        if m:
            cur_year = int(m.group(1))
            if cur_year == target_year:
                return True
            delta = target_year - cur_year
            if abs(delta) <= 120:
                self.focus_dropdown(*click_xy)
                key = "down" if delta > 0 else "up"
                for _ in range(abs(delta)):
                    pyautogui.press(key)
                    time.sleep(self._click_interval(0.015))
                self._sleep(0.2)
                after = ocr_cv.read_region_text(vbox, scale=2.5)
                if year_str in after:
                    return True

        logger.warning("Birth year %d verify mismatch after fallback.", target_year)
        return False

    # ------------------------------------------------------------------
    # Fill CREATE PLAYER Form
    # ------------------------------------------------------------------
    def fill_create_player_form(self, player: PlayerSpec, anchor: Tuple[int, int], submit: bool = True) -> None:
        logger.info("Filling CREATE PLAYER form for row %d: %s (%s)", player.row_number, player.display_name, player.main_position)

        # 1. Name / Random Name
        self.set_checkbox(*self._pt(anchor, "use_random_name"), player.use_random_name)
        if not player.use_random_name:
            if player.first_name:
                self.paste_text_field(*self._pt(anchor, "first_name"), player.first_name)
            if player.last_name:
                self.paste_text_field(*self._pt(anchor, "last_name"), player.last_name)

        # 2. Main Position (MUST be set before Template!)
        self.select_dropdown_by_index(
            self._pt(anchor, "main_position"),
            MAIN_POSITION_OPTIONS,
            player.main_position,
            self._vbox(anchor, "main_position"),
        )
        self._sleep(0.25)

        # 3. Secondary Position (optional; never Goalie and skipped if primary is Goalie)
        if player.secondary_position is not None and player.main_position != "Goalie":
            self.select_secondary_position_dropdown(anchor, player.main_position, player.secondary_position)

        # 4. Template (depends on Main Position!)
        if player.template and player.template != "Automatic":
            pos_templates = self.templates_by_pos.get(player.main_position, ["Automatic"])
            self.select_dropdown_by_index(
                self._pt(anchor, "template"),
                pos_templates,
                player.template,
                self._vbox(anchor, "template"),
            )

        # 5. Current Ability & Potential (0.5 .. 5.0; CA starts at 3.0 and Potential cannot be lower than CA)
        effective_ca = player.current_ability or "3.0"
        if player.current_ability:
            self.select_ability_dropdown(anchor, "current_ability", player.current_ability, min_ability="0.5")
        if player.potential:
            target_pa = player.potential
            if float(target_pa) < float(effective_ca):
                logger.warning("Potential %s < Current Ability %s; clamping Potential to %s.", target_pa, effective_ca, effective_ca)
                target_pa = effective_ca
            self.select_ability_dropdown(anchor, "potential", target_pa, min_ability=effective_ca)

        # 6. Date of Birth (dropdowns + keypress typing, no arrow scrolling)
        if player.dob_day and player.dob_month and player.dob_year:
            self.select_day_dropdown(anchor, player.dob_day)
            self.select_month_dropdown(anchor, player.dob_month)
            self.select_year_dropdown(anchor, player.dob_year)

        # 7. Height (inches) & Weight (pounds)
        if player.height_inches is not None:
            self.set_numeric_spinbox(*self._pt(anchor, "height"), player.height_inches)
        if player.weight_pounds is not None:
            self.set_numeric_spinbox(*self._pt(anchor, "weight"), player.weight_pounds)

        # 8. Nationality 1, 2, 3
        if player.nationality:
            self.select_dropdown_by_typing(
                self._pt(anchor, "nationality"),
                player.nationality,
                self.nation_names,
                self._vbox(anchor, "nationality"),
            )
            self._sleep(0.3)  # Allow FHM to auto-update Ethnicity

        nat_with_none = ["None"] + self.nation_names
        if player.second_nationality:
            self.select_dropdown_by_typing(
                self._pt(anchor, "second_nationality"),
                player.second_nationality,
                nat_with_none,
                self._vbox(anchor, "second_nationality"),
            )
        if player.third_nationality:
            self.select_dropdown_by_typing(
                self._pt(anchor, "third_nationality"),
                player.third_nationality,
                nat_with_none,
                self._vbox(anchor, "third_nationality"),
            )

        # 9. Ethnicity (optional; blank leaves FHM auto default)
        if player.ethnicity:
            self.select_dropdown_by_typing(
                self._pt(anchor, "ethnicity"),
                player.ethnicity,
                None,
                self._vbox(anchor, "ethnicity"),
            )

        # 10. City of Birth (autocomplete popup opens over Junior Preference; click top item if popup appears)
        if player.city_of_birth:
            self.set_city_of_birth(anchor, player.city_of_birth)

        # 11. Junior Preference (starts on Random; unique starting letter for None/College/Junior/Europe)
        if player.junior_preference:
            self.select_junior_preference_dropdown(anchor, player.junior_preference)

        # 12. Preferred Number (typable copy/paste box)
        if player.preferred_number is not None:
            self.paste_text_field(*self._pt(anchor, "preferred_number"), str(int(player.preferred_number)))

        # 13. Shoots / Catches Hand (starts on Random; 'r' for Right, 'l' for Left, skip Random)
        if player.shoots:
            self.select_hand_dropdown(anchor, player.shoots)

        # 14. Click OK to create player (skipped when submit=False, e.g. timing benchmark)
        if submit:
            ok_xy = self._pt(anchor, "ok_button")
            logger.info("Clicking CREATE PLAYER OK at %s", ok_xy)
            pyautogui.click(*ok_xy)
            self._sleep_transition(1.0)
            modal_err = self.check_and_dismiss_error_modal(timeout=1.5)
            if modal_err:
                logger.error("FHM error popup while creating %s: %s", player.display_name, modal_err)
                try:
                    pyautogui.press("escape")
                    self._sleep(0.3)
                except Exception:
                    pass
                raise PlayerCreationError(f"FHM error popup while creating player: {modal_err}")

    def verify_create_player_form(
        self, player: PlayerSpec, anchor: Tuple[int, int]
    ) -> List[Tuple[str, str, str]]:
        """
        OCR-review the CREATE PLAYER fields that RapidOCR reads reliably before submitting.
        Skips tiny-font / short-token fields (`current_ability`, `potential`, `dob_year`,
        `shoots`) that produce known OCR artifacts unrelated to click/transition timing.
        Returns a list of `(field_name, expected, detected)` mismatches (empty = all good).
        """
        mismatches: List[Tuple[str, str, str]] = []
        checks: List[Tuple[str, str, Tuple[int, int, int, int]]] = [
            ("main_position", player.main_position, self._vbox(anchor, "main_position")),
        ]
        if player.secondary_position is not None and player.main_position != "Goalie":
            checks.append(("secondary_position", player.secondary_position, self._vbox(anchor, "secondary_position")))
        if player.template and player.template != "Automatic":
            checks.append(("template", player.template, self._vbox(anchor, "template")))
        if player.dob_day and player.dob_month:
            checks.append(("dob_day", str(int(player.dob_day)), self._vbox(anchor, "dob_day")))
            checks.append(("dob_month", MONTH_NAMES[int(player.dob_month) - 1], self._vbox(anchor, "dob_month")))
        if player.nationality:
            checks.append(("nationality", player.nationality, self._vbox(anchor, "nationality")))
        if player.junior_preference and player.junior_preference != "Random":
            checks.append(("junior_preference", player.junior_preference, self._vbox(anchor, "junior_preference")))

        for field_name, expected, vbox in checks:
            detected = ocr_cv.read_region_text(vbox, scale=2.5)
            if field_name == "dob_day":
                m = re.search(r"\b(\d{1,2})\b", detected)
                ok = bool(m and int(m.group(1)) == int(expected))
            elif field_name == "dob_month":
                ok = self._matches_value(detected, expected) or expected[:3].lower() in _normalize_compare(detected)
            else:
                ok = self._matches_value(detected, expected)
            if not ok:
                mismatches.append((field_name, expected, detected))
        return mismatches

    def cancel_create_player_form(self, anchor: Tuple[int, int]) -> None:
        """Click Cancel on the CREATE PLAYER modal without creating the player."""
        cancel_xy = self._pt(anchor, "cancel_button")
        logger.info("Clicking CREATE PLAYER Cancel at %s", cancel_xy)
        pyautogui.click(*cancel_xy)
        self._sleep_transition(0.8)
        self.dismiss_unexpected_modal(timeout=1.5)

    # ------------------------------------------------------------------
    # Optional Post-Creation Player Edit (BIO / CONTRACT)
    # ------------------------------------------------------------------
    def _select_cascading_team(self, dd_xy: Tuple[int, int], spec: str, max_attempts: int = 2) -> bool:
        """
        Handle FHM's cascading team dropdown:
          - `'Free Agent'`
          - `'Nation > League > Team'`
        Retries once on miss after closing the dropdown via neutral whitespace click.
        """
        self._last_team_error = None
        parts = [p.strip() for p in spec.split(">") if p.strip()]
        is_fa = len(parts) == 1 and parts[0].lower() == "free agent"
        if not is_fa and len(parts) != 3:
            self._last_team_error = f"Invalid team path '{spec}' (expected 'Free Agent' or 'Nation > League > Team')"
            logger.warning("Expected 'Free Agent' or 'Nation > League > Team', got '%s'", spec)
            return False

        for attempt in range(1, max_attempts + 1):
            pyautogui.click(*dd_xy)
            self._sleep_click(0.45, min_sec=0.45)

            if is_fa:
                hit = ocr_cv.find_text_on_screen(["Free Agent"], region=(900, 660, 400, 120), threshold=78.0, scale=2.0)
                if hit:
                    pyautogui.click(*hit)
                    self._sleep_click(0.35, min_sec=0.3)
                    self._last_team_error = None
                    return True
                self._last_team_error = "Could not find 'Free Agent' in team dropdown"
                logger.warning("Could not find 'Free Agent' in dropdown at %s (attempt %d/%d).", dd_xy, attempt, max_attempts)
                pyautogui.click(640, 220)
                self._sleep_click(0.3, min_sec=0.3)
                continue

            nation, league, team = parts
            # Start search strictly below the clicked dropdown button (dd_xy[1] + 14) so a
            # previously set Current Team containing the nation name (e.g. 'Santiago de Cuba Sharks')
            # above Contracted To is never matched instead of the dropdown's own region item.
            dd_y_top = dd_xy[1] + 14
            n_hit = ocr_cv.find_text_on_screen(
                [nation],
                region=(880, dd_y_top, 420, max(200, 1060 - dd_y_top)),
                threshold=74.0,
                exact_token=True,
                scale=2.0,
            )
            if not n_hit:
                self._last_team_error = f"Could not find region '{nation}' in team dropdown"
                logger.warning("Could not find region '%s' in team dropdown (attempt %d/%d).", nation, attempt, max_attempts)
                pyautogui.click(640, 220)
                self._sleep_click(0.35, min_sec=0.35)
                continue
            pyautogui.click(*n_hit)
            self._sleep_click(0.45, min_sec=0.45)

            l_hit = ocr_cv.find_text_on_screen([league], region=(1100, 580, 520, 470), threshold=74.0, scale=2.0)
            if not l_hit:
                self._last_team_error = f"Could not find league '{league}' in team dropdown"
                logger.warning("Could not find league '%s' in cascading team dropdown (attempt %d/%d).", league, attempt, max_attempts)
                pyautogui.click(640, 220)
                self._sleep_click(0.35, min_sec=0.35)
                continue
            pyautogui.click(*l_hit)
            self._sleep_click(0.45, min_sec=0.45)

            t_hit = ocr_cv.find_text_on_screen([team], region=(1350, 480, 560, 580), threshold=74.0, scale=2.0)
            if not t_hit:
                self._last_team_error = f"Could not find team '{team}' in team dropdown"
                logger.warning("Could not find team '%s' in cascading team dropdown (attempt %d/%d).", team, attempt, max_attempts)
                pyautogui.click(640, 220)
                self._sleep_click(0.35, min_sec=0.35)
                continue
            pyautogui.click(*t_hit)
            self._sleep_click(0.35, min_sec=0.3)
            self._last_team_error = None
            return True

        return False

    def confirm_attention_popup(self, timeout: float = 5.0) -> bool:
        """
        Wait for the FHM 'ATTENTION' confirmation dialog (e.g. 'Saved!' after clicking SAVE),
        verify the 'ATTENTION' header via OCR, and click OK.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            hit = ocr_cv.find_text_on_screen(
                ["ATTENTION"],
                region=(550, 320, 820, 260),
                threshold=75.0,
            )
            if hit is not None:
                logger.info("Confirmed ATTENTION popup at %s; clicking OK.", hit)
                return self.click_ok_button(region=(700, 480, 620, 320), timeout=4.0)
            time.sleep(0.25)
        logger.warning("ATTENTION popup not detected within %.1fs after SAVE; attempting generic OK dismiss.", timeout)
        return self.dismiss_unexpected_modal(timeout=1.5)

    def apply_post_creation_edits(self, player: PlayerSpec, tpls: Dict[str, str]) -> None:
        if not player.has_post_creation_edits:
            return

        logger.info("Applying post-creation BIO/CONTRACT edits for %s", player.display_name)
        self._sleep_transition(0.8)

        edit_tab = ocr_cv.find_text_on_screen(["EDIT"], region=(960, 165, 220, 42), threshold=80.0, exact_token=True)
        pyautogui.click(*(edit_tab or PLAYER_EDIT_TAB))
        self._sleep_transition(1.0, min_sec=0.8)

        errors: List[str] = []

        if player.current_team:
            if not self._select_cascading_team(PLAYER_CURRENT_TEAM_DD, player.current_team):
                errors.append(
                    f"current_team '{player.current_team}': {self._last_team_error or 'selection failed'}"
                )
        if player.contracted_to:
            pyautogui.click(640, 220)
            self._sleep_click(0.25, min_sec=0.25)
            if not self._select_cascading_team(PLAYER_CONTRACTED_TO_DD, player.contracted_to):
                errors.append(
                    f"contracted_to '{player.contracted_to}': {self._last_team_error or 'selection failed'}"
                )

        if player.league_rights:
            # Scan visible league abbreviations on the left side of LEAGUE RIGHTS panel
            bgr, off_x, off_y = ocr_cv.capture_region_bgr((1290, 565, 175, 380))
            dets = ocr_cv.ocr_image(bgr, scale=2.5)
            row_map: Dict[str, int] = {}
            for box, txt, _sc in dets:
                key = txt.strip().upper()
                if key:
                    cy = int(off_y + (min(p[1] for p in box) + max(p[1] for p in box)) / 2.0)
                    row_map[key] = cy

            for league_key, target_team in player.league_rights.items():
                ry = row_map.get(league_key.strip().upper())
                if ry is None:
                    logger.warning("League Rights row '%s' not found on screen (visible=%s).", league_key, list(row_map))
                    errors.append(
                        f"league_rights '{league_key}:{target_team}': league row '{league_key}' not found on screen"
                    )
                    continue
                pyautogui.click(1680, ry)
                self._sleep(0.35)
                opt_hit = ocr_cv.find_text_on_screen(
                    [target_team],
                    region=(1460, max(0, ry - 40), 440, 420),
                    threshold=76.0,
                )
                if opt_hit:
                    pyautogui.click(*opt_hit)
                    self._sleep(0.25)
                else:
                    logger.warning("League Rights option '%s' not found for %s.", target_team, league_key)
                    errors.append(
                        f"league_rights '{league_key}:{target_team}': team option '{target_team}' not found"
                    )
                    pyautogui.press("escape")
                    self._sleep(0.2)

        save_pos = ocr_cv.locate_with_fallback(
            ["SAVE"],
            template_path=tpls.get("save_btn"),
            region=(1760, 240, 145, 42),
            threshold=80.0,
            template_confidence=0.72,
            exact_token=True,
        )
        pyautogui.click(*(save_pos or PLAYER_SAVE_BTN))
        self._sleep_transition(0.6)
        saved_ok = self.confirm_attention_popup(timeout=5.0)
        if not saved_ok:
            errors.append("SAVE confirmation dialog was not detected")

        if errors:
            raise TeamAssignmentError(
                "Player created, but team/edit assignment failed: " + "; ".join(errors)
            )

    # ------------------------------------------------------------------
    # Save / Exit / Run Loop
    # ------------------------------------------------------------------
    def save_game(self) -> None:
        logger.info("Auto-saving game...")
        pyautogui.click(*FILE_BUTTON)
        self._sleep_click(0.45)
        pyautogui.click(*FILE_SAVE_BUTTON)
        self._sleep_transition(1.2)
        self.wait_for_please_wait(max_wait_sec=120.0)
        self.dismiss_unexpected_modal(timeout=2.0)
        logger.info("Save complete.")

    def exit_game(self) -> None:
        logger.info("Closing FHM 11...")
        pyautogui.click(*FILE_BUTTON)
        self._sleep_click(0.45)
        pyautogui.click(*FILE_EXIT_BUTTON)
        self._sleep_transition(1.5)
        self.dismiss_unexpected_modal(timeout=3.0)

    def describe_player_plan(self, player: PlayerSpec) -> List[str]:
        steps = [
            f"Open {self.league_abbr} -> EDIT -> CREATE PLAYER (verify popup header)",
            f"Name: {'Random Name checkbox ON' if player.use_random_name else f'{player.first_name} {player.last_name}'.strip()}",
            f"Main Position: {player.main_position}",
        ]
        if player.secondary_position is not None:
            steps.append(f"Secondary Position: {player.secondary_position}")
        if player.template and player.template != "Automatic":
            pos_list = self.templates_by_pos.get(player.main_position, ["Automatic"])
            idx = pos_list.index(player.template) if player.template in pos_list else -1
            steps.append(f"Template: {player.template} (index {idx}/{len(pos_list)})")
        if player.current_ability:
            steps.append(f"Current Ability: {player.current_ability}")
        if player.potential:
            steps.append(f"Potential: {player.potential}")
        if player.dob_day and player.dob_month and player.dob_year:
            steps.append(f"DOB: {player.dob_day} {MONTH_NAMES[player.dob_month - 1]} {player.dob_year}")
        if player.height_inches is not None:
            steps.append(f"Height: {player.height_inches} in")
        if player.weight_pounds is not None:
            steps.append(f"Weight: {player.weight_pounds} lbs")
        if player.nationality:
            steps.append(f"Nationality: {player.nationality}")
        if player.second_nationality:
            steps.append(f"2nd Nationality: {player.second_nationality}")
        if player.third_nationality:
            steps.append(f"3rd Nationality: {player.third_nationality}")
        if player.ethnicity:
            steps.append(f"Ethnicity: {player.ethnicity}")
        if player.city_of_birth:
            steps.append(f"City of Birth: {player.city_of_birth}")
        if player.junior_preference:
            steps.append(f"Junior Preference: {player.junior_preference}")
        if player.preferred_number is not None:
            steps.append(f"Preferred Number: {player.preferred_number}")
        if player.shoots:
            steps.append(f"Shoots/Catches: {player.shoots}")
        if player.has_post_creation_edits:
            steps.append(
                f"Post-Creation Edit: current_team={player.current_team!r}, "
                f"contracted_to={player.contracted_to!r}, league_rights={player.league_rights!r}"
            )
        return steps

    def run_all(
        self,
        players: List[PlayerSpec],
        skip_launch: bool = False,
        error_csv_path: Optional[str] = None,
    ) -> Tuple[int, int]:
        self.error_records = []
        self.last_error_csv_path = None
        tpls = self.prepare_qt_templates()
        if self.dry_run:
            logger.info("[DRY RUN] Generated %d Qt5 templates cleanly:", len(tpls))
            for k, p in tpls.items():
                logger.info("  %s -> %s", k, p)
            ocr_cv.get_ocr_engine()
            logger.info("[DRY RUN] RapidOCR offline ONNX engine initialized cleanly.")
            for idx, player in enumerate(players, start=1):
                logger.info("[DRY RUN] Player %d/%d: %s", idx, len(players), player.display_name)
                for st in self.describe_player_plan(player):
                    logger.info("    - %s", st)
            return len(players), 0

        do_launch = self.launch_game and not skip_launch
        if do_launch:
            self.launch_and_login(tpls)

        # Verify in-game date in the top-right corner is July 1st before attempting any edits
        self.verify_is_july_first()

        succeeded_indices = set()
        failed_indices = set()
        error_records_by_idx: Dict[int, Dict[str, Any]] = {}
        last_saved_idx = 0
        unsaved_since_checkpoint = 0
        consecutive_crashes = 0
        max_crash_recoveries = 3

        def _flush_errors() -> None:
            ordered = [error_records_by_idx[k] for k in sorted(error_records_by_idx)]
            self.error_records = ordered
            if error_csv_path:
                self.last_error_csv_path = write_error_players_csv(ordered, error_csv_path)

        def _recover_from_crash(at_idx: int) -> int:
            nonlocal consecutive_crashes, unsaved_since_checkpoint, do_launch
            consecutive_crashes += 1
            if consecutive_crashes > max_crash_recoveries:
                raise RuntimeError(
                    f"FHM 11 crashed {consecutive_crashes} times in a row (last saved player #{last_saved_idx}); aborting."
                )
            resume_idx = last_saved_idx + 1
            logger.error(
                "FHM 11 crash detected at player #%d! Recovery %d/%d: relaunching and resuming from player #%d (last saved #%d).",
                at_idx,
                consecutive_crashes,
                max_crash_recoveries,
                resume_idx,
                last_saved_idx,
            )
            # Clear unsaved progress since the last save checkpoint
            for k in range(resume_idx, at_idx + 1):
                succeeded_indices.discard(k)
                failed_indices.discard(k)
                error_records_by_idx.pop(k, None)
            _flush_errors()
            unsaved_since_checkpoint = 0
            do_launch = True
            self.launch_and_login(tpls)
            self.verify_is_july_first()
            return resume_idx

        idx = 1
        while idx <= len(players):
            if not _is_game_running():
                idx = _recover_from_crash(idx)
                continue

            player = players[idx - 1]
            current_stage = "create_player"
            created_ok = False
            logger.info("=== [%d/%d] Creating %s (%s) ===", idx, len(players), player.display_name, player.main_position)
            try:
                # When launch_game is False (or --skip-launch), player #1 begins directly on the League Edit page
                anchor = self.open_create_player_popup(tpls, already_on_league_edit=(not do_launch and idx == 1))
                self.fill_create_player_form(player, anchor)
                created_ok = True
                if player.has_post_creation_edits:
                    current_stage = "assign_team"
                    self.apply_post_creation_edits(player, tpls)
                succeeded_indices.add(idx)
                failed_indices.discard(idx)
                error_records_by_idx.pop(idx, None)
                unsaved_since_checkpoint += 1
                consecutive_crashes = 0
                logger.info("[%d/%d] SUCCESS: %s", idx, len(players), player.display_name)

                # Periodic checkpoint save every N players
                if (
                    self.save_every_n_players > 0
                    and unsaved_since_checkpoint >= self.save_every_n_players
                    and idx < len(players)
                ):
                    logger.info(
                        "Checkpoint save triggered after player #%d/%d (every %d players).",
                        idx,
                        len(players),
                        self.save_every_n_players,
                    )
                    self.save_game()
                    last_saved_idx = idx
                    unsaved_since_checkpoint = 0

                idx += 1
            except pyautogui.FailSafeException:
                logger.error("PyAutoGUI FailSafe triggered (mouse moved to top-left corner). Aborting run.")
                for rem in range(idx, len(players) + 1):
                    failed_indices.add(rem)
                    error_records_by_idx[rem] = {
                        "player": players[rem - 1],
                        "stage": "aborted",
                        "error": "Run aborted by PyAutoGUI FailSafe (mouse moved to top-left corner)",
                    }
                _flush_errors()
                break
            except Exception as exc:
                logger.exception(
                    "[%d/%d] FAILED (%s) for %s: %s",
                    idx,
                    len(players),
                    current_stage,
                    player.display_name,
                    exc,
                )
                if not _is_game_running():
                    idx = _recover_from_crash(idx)
                    continue
                failed_indices.add(idx)
                error_records_by_idx[idx] = {
                    "player": player,
                    "stage": current_stage,
                    "error": str(exc),
                }
                if created_ok:
                    # Player was already created in memory; keep checkpoint counter accurate so save preserves them
                    unsaved_since_checkpoint += 1
                _flush_errors()
                # Attempt to dismiss any open modal so next player can proceed
                try:
                    pyautogui.press("escape")
                    self._sleep(0.3)
                    self.dismiss_unexpected_modal(timeout=1.0)
                except Exception:
                    pass
                if (
                    created_ok
                    and self.save_every_n_players > 0
                    and unsaved_since_checkpoint >= self.save_every_n_players
                    and idx < len(players)
                ):
                    logger.info(
                        "Checkpoint save triggered after player #%d/%d (every %d players).",
                        idx,
                        len(players),
                        self.save_every_n_players,
                    )
                    self.save_game()
                    last_saved_idx = idx
                    unsaved_since_checkpoint = 0
                idx += 1

        _flush_errors()
        if self.last_error_csv_path:
            logger.warning(
                "Exported %d error player(s) to %s",
                len(self.error_records),
                self.last_error_csv_path,
            )

        succeeded = len(succeeded_indices)
        failed = len(failed_indices)
        if self.auto_save and unsaved_since_checkpoint > 0:
            self.save_game()
        if self.close_game:
            self.exit_game()
        return succeeded, failed
