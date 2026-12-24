import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import cv2

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config_loader as cl
import csv_randomizer as cr
import fhm_dat_reader as dr
import main as app_main
import ocr_cv
import qt_templates
from fhm_ui import (
    DEFAULT_MODAL_ANCHOR,
    FHMPlayerCreatorBot,
    NotJulyFirstError,
    _shortest_unique_prefix,
    parse_topbar_date,
    read_topbar_date_from_image,
)

UPLOAD_DIR = os.environ.get("FHM_TEST_SCREENSHOT_DIR", "")
IMG_CREATE_FULL = os.path.join(UPLOAD_DIR, "media_1797906449225_49e18a0f.jpg") if UPLOAD_DIR else ""
IMG_LEAGUE_DD = os.path.join(UPLOAD_DIR, "media_1797906437606_6bb1c9dd.png") if UPLOAD_DIR else ""
IMG_EDIT_PLAYER = os.path.join(UPLOAD_DIR, "media_1797906449148_abea9ecc.png") if UPLOAD_DIR else ""
IMG_EDIT_RIGHTS = os.path.join(UPLOAD_DIR, "media_1797906449196_115b4614.png") if UPLOAD_DIR else ""


class TestFhmDatReader(unittest.TestCase):
    def test_nations_live_and_fallback(self):
        save_dir = dr.resolve_fhm_save_dir("CHE")
        fallback = os.path.join(PROJECT_ROOT, "assets", "nations_fallback.json")
        nations = dr.load_nations(save_dir, fallback)
        self.assertEqual(len(nations), 244)
        names = {n["name"] for n in nations}
        for expected in ("The United States", "Canada", "Cuba", "The Netherlands"):
            self.assertIn(expected, names)

    def test_templates_live_and_fallback(self):
        save_dir = dr.resolve_fhm_save_dir("CHE")
        fallback = os.path.join(PROJECT_ROOT, "assets", "templates_fallback.json")
        records, by_pos = dr.load_templates(save_dir, fallback)
        self.assertEqual(len(records), 48)
        self.assertEqual(len(by_pos["Goalie"]), 7)
        self.assertEqual(len(by_pos["Left Defenceman"]), 11)
        self.assertEqual(len(by_pos["Right Defenceman"]), 11)
        self.assertEqual(len(by_pos["Centre"]), 33)
        self.assertEqual(len(by_pos["Left Wing"]), 33)
        self.assertEqual(len(by_pos["Right Wing"]), 33)
        self.assertEqual(by_pos["Left Wing"][0], "Automatic")
        self.assertEqual(by_pos["Left Wing"][1], "Centre, Playmaker, Non-Physical")
        self.assertEqual(by_pos["Left Wing"][-1], "Winger, Enforcer")


class TestConfigAndCsvLoader(unittest.TestCase):
    def setUp(self):
        assets = os.path.join(PROJECT_ROOT, "assets")
        self.nations = dr.load_nations(None, os.path.join(assets, "nations_fallback.json"))
        _, self.templates_by_pos = dr.load_templates(None, os.path.join(assets, "templates_fallback.json"))

    def test_default_config_and_sample_csv(self):
        cfg_path = os.path.join(PROJECT_ROOT, "config.example.json")
        cfg, _ = cl.load_config(cfg_path)
        self.assertTrue(bool(cfg["save_file"]))
        self.assertTrue(bool(cfg["league_abbr"]))
        self.assertEqual(cfg["commish_name"], "The Commish")
        self.assertEqual(cfg["commish_password"], "")
        self.assertTrue(cfg["auto_save_on_finish"])

        players, errors, _warnings = cl.load_and_validate_players(
            os.path.join(PROJECT_ROOT, "players.csv"),
            self.nations,
            self.templates_by_pos,
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(players), 3)
        self.assertEqual(players[1].height_inches, 73)
        self.assertTrue(players[1].use_random_name)
        self.assertEqual(players[2].main_position, "Left Defenceman")
        self.assertEqual(players[2].nationality, "The United States")

    def test_aliases_heights_dates_and_post_creation(self):
        csv_text = (
            "first_name,last_name,use_random_name,main_position,secondary_position,template,"
            "current_ability,potential,dob,height_inches,weight_pounds,nationality,"
            "second_nationality,third_nationality,ethnicity,city_of_birth,junior_preference,"
            "preferred_number,shoots,current_team,contracted_to,league_rights\n"
            "John,Doe,false,Center,RW,\"Center, Two-Way\",3,4.5,06/28/1892,6'2\",205,US,Holland,None,"
            "American,Boston,College,7,R,Cuba > Cuban Hockey Enterprise > Havana Habaneros,"
            "Free Agent,MHF:Monterrey Industriales|CJVC:Free\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as tmp:
            tmp.write(csv_text)
            tmp_path = tmp.name
        try:
            players, errors, _ = cl.load_and_validate_players(tmp_path, self.nations, self.templates_by_pos)
            self.assertEqual(errors, [])
            p = players[0]
            self.assertEqual(p.main_position, "Centre")
            self.assertEqual(p.secondary_position, "Right Wing")
            self.assertEqual(p.template, "Centre, Two-Way")
            self.assertEqual(p.current_ability, "3.0")
            self.assertEqual(p.dob_day, 28)
            self.assertEqual(p.dob_month, 6)
            self.assertEqual(p.dob_year, 1892)
            self.assertEqual(p.height_inches, 74)
            self.assertEqual(p.nationality, "The United States")
            self.assertEqual(p.second_nationality, "The Netherlands")
            self.assertEqual(p.third_nationality, "None")
            self.assertEqual(p.shoots, "Right")
            self.assertTrue(p.has_post_creation_edits)
            self.assertEqual(p.league_rights, {"MHF": "Monterrey Industriales", "CJVC": "Free"})
        finally:
            os.remove(tmp_path)

    def test_validation_catches_bad_rows(self):
        csv_text = (
            "first_name,last_name,main_position,template,current_ability,nationality,shoots\n"
            "Bad,Player,Goalie,\"Winger, Enforcer\",3.3,Atlantis,Both\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as tmp:
            tmp.write(csv_text)
            tmp_path = tmp.name
        try:
            players, errors, _ = cl.load_and_validate_players(tmp_path, self.nations, self.templates_by_pos)
            self.assertEqual(len(players), 0)
            self.assertGreaterEqual(len(errors), 4)
        finally:
            os.remove(tmp_path)

    def test_shortest_unique_prefix(self):
        names = ["Afghanistan", "Albania", "Canada", "Cuba", "Curacao", "The Netherlands", "The United States"]
        self.assertEqual(_shortest_unique_prefix("Cuba", names), "cub")
        self.assertEqual(_shortest_unique_prefix("Curacao", names), "cur")
        self.assertEqual(_shortest_unique_prefix("Canada", names), "ca")
        self.assertEqual(_shortest_unique_prefix("The United States", names), "the u")


class TestQtTemplatesAndScreenshotDetection(unittest.TestCase):
    def test_qt_template_generation(self):
        for path in [
            qt_templates.generate_topbar_league_template("CHE"),
            qt_templates.generate_dropdown_item_template("EDIT"),
            qt_templates.generate_button_template("CREATE PLAYER"),
            qt_templates.generate_modal_header_template("CREATE PLAYER"),
            qt_templates.generate_list_row_template("The Commish"),
        ]:
            self.assertTrue(os.path.isfile(path), f"Missing template: {path}")

    @unittest.skipUnless(os.path.isfile(IMG_CREATE_FULL), "Screenshot not available")
    def test_detect_create_player_full_screenshot(self):
        img = cv2.imread(IMG_CREATE_FULL)
        # 1. Verify top-left of popup header for CREATE PLAYER
        hdr_hit = ocr_cv.find_text_in_image(img, ["CREATE PLAYER"], region=(505, 248, 300, 60), threshold=75.0, scale=2.5)
        tpl_hdr = qt_templates.generate_modal_header_template("CREATE PLAYER")
        hdr_tpl_hit = ocr_cv.find_template_in_image(img, tpl_hdr, region=(505, 248, 300, 60), confidence=0.65)
        print(f"\n  [CREATE PLAYER hdr] OCR={hdr_hit} | Qt5_tpl={hdr_tpl_hit}")
        self.assertTrue(hdr_hit is not None or hdr_tpl_hit is not None)

        # 2. Verify CHE in top bar
        che_ocr = ocr_cv.find_text_in_image(img, ["CHE"], region=(440, 0, 260, 42), threshold=75.0, exact_token=True, scale=3.0)
        tpl_che = qt_templates.generate_topbar_league_template("CHE")
        che_tpl = ocr_cv.find_template_in_image(img, tpl_che, region=(440, 0, 260, 42), confidence=0.65)
        print(f"  [Topbar CHE] OCR={che_ocr} | Qt5_tpl={che_tpl}")
        self.assertTrue(che_ocr is not None or che_tpl is not None)

        # 3. Verify CREATE PLAYER button behind popup
        btn_ocr = ocr_cv.find_text_in_image(img, ["CREATE PLAYER"], region=(600, 860, 400, 120), threshold=75.0, scale=2.0)
        print(f"  [CREATE PLAYER btn] OCR={btn_ocr}")
        self.assertIsNotNone(btn_ocr)

    @unittest.skipUnless(os.path.isfile(IMG_LEAGUE_DD), "Screenshot not available")
    def test_detect_edit_in_league_dropdown(self):
        img = cv2.imread(IMG_LEAGUE_DD)
        ocr_hit = ocr_cv.find_text_in_image(img, ["EDIT"], threshold=80.0, exact_token=True, scale=2.0)
        tpl_edit = qt_templates.generate_dropdown_item_template("EDIT")
        tpl_hit = ocr_cv.find_template_in_image(img, tpl_edit, confidence=0.65)
        print(f"\n  [League DD EDIT] OCR={ocr_hit} | Qt5_tpl={tpl_hit}")
        self.assertIsNotNone(ocr_hit)

    @unittest.skipUnless(os.path.isfile(IMG_EDIT_RIGHTS), "Screenshot not available")
    def test_detect_player_edit_controls(self):
        img = cv2.imread(IMG_EDIT_RIGHTS)
        edit_hit = ocr_cv.find_text_in_image(img, ["EDIT"], region=(960, 165, 220, 42), threshold=80.0, exact_token=True, scale=2.5)
        save_hit = ocr_cv.find_text_in_image(img, ["SAVE"], region=(1760, 240, 145, 42), threshold=80.0, exact_token=True, scale=2.5)
        print(f"\n  [Player Edit] EDIT={edit_hit} | SAVE={save_hit}")
        self.assertIsNotNone(edit_hit)
        self.assertIsNotNone(save_hit)

        crop, _, _ = ocr_cv.crop_bgr(img, (1290, 565, 175, 140))
        dets = ocr_cv.ocr_image(crop, scale=2.5)
        labels = [d[1].strip().upper() for d in dets]
        print(f"  [League Rights labels] {labels}")
        self.assertTrue(any("MHF" in lbl for lbl in labels))


class TestDobKeypressSelection(unittest.TestCase):
    def setUp(self):
        self.bot = FHMPlayerCreatorBot(
            config={
                "save_file": "CHE",
                "league_abbr": "CHE",
                "action_delay_sec": 0.0,
                "step_delay_sec": 0.0,
            },
            nations=[],
            templates_by_pos={},
            dry_run=True,
        )
        self.bot._sleep = lambda _sec=None: None

    def test_day_1_uses_home_without_typing_1(self):
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="1"):
            ok = self.bot.select_day_dropdown(DEFAULT_MODAL_ANCHOR, 1)
            self.assertTrue(ok)
            self.assertEqual(mock_gui.click.call_count, 2)
            mock_gui.write.assert_not_called()
            pressed = [c.args[0] for c in mock_gui.press.call_args_list]
            self.assertEqual(pressed, ["home"])
            self.assertNotIn("enter", pressed)

    def test_day_28_types_digits_without_arrow_scroll(self):
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="28"):
            ok = self.bot.select_day_dropdown(DEFAULT_MODAL_ANCHOR, 28)
            self.assertTrue(ok)
            self.assertEqual(mock_gui.click.call_count, 2)
            mock_gui.write.assert_called_once_with("28", interval=0.03)
            pressed = [c.args[0] for c in mock_gui.press.call_args_list]
            self.assertEqual(pressed, ["home"])
            self.assertNotIn("down", pressed)
            self.assertNotIn("enter", pressed)

    def test_month_july_types_unique_prefix_jul(self):
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="July"):
            ok = self.bot.select_month_dropdown(DEFAULT_MODAL_ANCHOR, 7)
            self.assertTrue(ok)
            self.assertEqual(mock_gui.click.call_count, 2)
            mock_gui.write.assert_called_once_with("jul", interval=0.03)
            pressed = [c.args[0] for c in mock_gui.press.call_args_list]
            self.assertEqual(pressed, ["home"])

    def test_hand_and_junior_preference_rules(self):
        # Random -> do nothing
        with patch("fhm_ui.pyautogui") as mock_gui:
            self.assertTrue(self.bot.select_hand_dropdown(DEFAULT_MODAL_ANCHOR, "Random"))
            self.assertTrue(self.bot.select_junior_preference_dropdown(DEFAULT_MODAL_ANCHOR, "Random"))
            mock_gui.click.assert_not_called()

        # Right -> focus + 'r'; Left -> focus + 'l'
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="Right"):
            self.assertTrue(self.bot.select_hand_dropdown(DEFAULT_MODAL_ANCHOR, "Right"))
            self.assertEqual(mock_gui.click.call_count, 2)
            self.assertEqual([c.args[0] for c in mock_gui.press.call_args_list], ["r"])

        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="Left"):
            self.assertTrue(self.bot.select_hand_dropdown(DEFAULT_MODAL_ANCHOR, "Left"))
            self.assertEqual(mock_gui.click.call_count, 2)
            self.assertEqual([c.args[0] for c in mock_gui.press.call_args_list], ["l"])

        # Junior Preference -> focus + starting letter
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="College"):
            self.assertTrue(self.bot.select_junior_preference_dropdown(DEFAULT_MODAL_ANCHOR, "College"))
            self.assertEqual(mock_gui.click.call_count, 2)
            self.assertEqual([c.args[0] for c in mock_gui.press.call_args_list], ["c"])

    def test_ability_whole_and_half_stars(self):
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="1.0"):
            ok = self.bot.select_ability_dropdown(DEFAULT_MODAL_ANCHOR, "current_ability", "1.0")
            self.assertTrue(ok)
            self.assertEqual(mock_gui.click.call_count, 2)
            pressed = [c.args[0] for c in mock_gui.press.call_args_list]
            self.assertEqual(pressed, ["home", "1"])

        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="1.5"):
            ok = self.bot.select_ability_dropdown(DEFAULT_MODAL_ANCHOR, "potential", "1.5")
            self.assertTrue(ok)
            self.assertEqual(mock_gui.click.call_count, 2)
            pressed = [c.args[0] for c in mock_gui.press.call_args_list]
            self.assertEqual(pressed, ["home", "1", "1"])

    def test_secondary_position_excludes_primary_and_goalie(self):
        # Right Defenceman primary -> dynamic list is [None, Left Defenceman, Left Wing, Centre, Right Wing] (idx 4)
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="Right Wing"):
            ok = self.bot.select_secondary_position_dropdown(DEFAULT_MODAL_ANCHOR, "Right Defenceman", "Right Wing")
            self.assertTrue(ok)
            self.assertEqual(mock_gui.click.call_count, 2)
            pressed = [c.args[0] for c in mock_gui.press.call_args_list]
            self.assertEqual(pressed, ["home", "down", "down", "down", "down"])

        # Goalie primary -> skips secondary completely
        with patch("fhm_ui.pyautogui") as mock_gui:
            ok = self.bot.select_secondary_position_dropdown(DEFAULT_MODAL_ANCHOR, "Goalie", "Centre")
            self.assertTrue(ok)
            mock_gui.click.assert_not_called()

    def test_year_1900_types_year_without_arrow_scroll(self):
        with patch("fhm_ui.pyautogui") as mock_gui, patch("fhm_ui.ocr_cv.read_region_text", return_value="1900"):
            ok = self.bot.select_year_dropdown(DEFAULT_MODAL_ANCHOR, 1900)
            self.assertTrue(ok)
            self.assertEqual(mock_gui.click.call_count, 2)
            mock_gui.write.assert_called_once_with("1900", interval=0.03)
            pressed = [c.args[0] for c in mock_gui.press.call_args_list]
            self.assertEqual(pressed, [])
            self.assertNotIn("up", pressed)
            self.assertNotIn("down", pressed)
            self.assertNotIn("enter", pressed)


class TestDateGuardAndPrecheck(unittest.TestCase):
    def test_parse_topbar_date_variants(self):
        self.assertEqual(parse_topbar_date("SUN. JUL. 1 1917"), (7, 1, 1917))
        self.assertEqual(parse_topbar_date("Unemployed SUN UL 1 1917"), (7, 1, 1917))
        self.assertEqual(parse_topbar_date("Unemployed I SUN. SUL 1 1917"), (7, 1, 1917))
        self.assertEqual(parse_topbar_date("MON. JUL. 2 1917"), (7, 2, 1917))
        self.assertEqual(parse_topbar_date("TUE. JUL. 11 1917"), (7, 11, 1917))
        self.assertEqual(parse_topbar_date("SAT. JUN. 1 1917"), (6, 1, 1917))
        self.assertEqual(parse_topbar_date("WED. NOV. 21 1917"), (11, 21, 1917))
        self.assertIsNone(parse_topbar_date("Loading..."))

    @unittest.skipUnless(os.path.isfile(IMG_CREATE_FULL) and os.path.isfile(IMG_EDIT_PLAYER), "Screenshots not available")
    def test_read_topbar_date_real_screenshots(self):
        for path in (IMG_CREATE_FULL, IMG_EDIT_PLAYER):
            img = cv2.imread(path)
            parsed, raw = read_topbar_date_from_image(img)
            print(f"\n  [Topbar Date {os.path.basename(path)[-12:]}] parsed={parsed} raw={raw!r}")
            self.assertEqual(parsed, (7, 1, 1917))

    def test_verify_is_july_first_guard(self):
        bot = FHMPlayerCreatorBot(
            config={"save_file": "CHE", "league_abbr": "CHE", "action_delay_sec": 0.0, "step_delay_sec": 0.0},
            nations=[],
            templates_by_pos={},
            dry_run=True,
        )
        with patch.object(bot, "read_topbar_date", return_value=((7, 1, 1917), "SUN. JUL. 1 1917")):
            ok, label = bot.verify_is_july_first()
            self.assertTrue(ok)
            self.assertEqual(label, "July 1, 1917")

        with patch.object(bot, "read_topbar_date", return_value=((11, 21, 1917), "WED. NOV. 21 1917")):
            with self.assertRaises(NotJulyFirstError):
                bot.verify_is_july_first(retries=1)

        with patch.object(bot, "read_topbar_date", return_value=((7, 12, 1917), "MON. JUL. 12 1917")):
            with self.assertRaises(NotJulyFirstError):
                bot.verify_is_july_first(retries=1)

    def test_enhanced_csv_precheck_and_eta(self):
        assets = os.path.join(PROJECT_ROOT, "assets")
        nations = dr.load_nations(None, os.path.join(assets, "nations_fallback.json"))
        _, templates_by_pos = dr.load_templates(None, os.path.join(assets, "templates_fallback.json"))

        csv_text = (
            "first_name,last_name,main_position,secondary_position,current_ability,potential,dob,main_postion,current_team\n"
            "Jane,Doe,Centre,Centre,4.0,3.0,1910-01-01,typo,Cuba > CHE\n"
            "Alex,Smith,Goalie,None,2.0,3.0,1900-05-05,,Free Agent\n"
            "Alex,Smith,Goalie,None,2.0,3.0,1900-05-05,,Free Agent\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as tmp:
            tmp.write(csv_text)
            tmp_path = tmp.name
        try:
            players, errors, warnings = cl.load_and_validate_players(
                tmp_path, nations, templates_by_pos, reference_year=1917
            )
            self.assertTrue(any("current_team" in e for e in errors))
            self.assertTrue(any("Did you mean 'main_position'" in w for w in warnings))
            self.assertTrue(any("higher than potential" in w for w in warnings))
            self.assertTrue(any("matches main_position" in w for w in warnings))
            self.assertTrue(any("age ~7" in w for w in warnings))
            self.assertTrue(any("duplicate" in w.lower() for w in warnings))
            lo, hi = cl.estimate_runtime_seconds(players, {"action_delay_sec": 0.35, "step_delay_sec": 1.5, "auto_save_on_finish": True})
            self.assertGreater(hi, lo)
            self.assertTrue(cl.format_duration(lo))
        finally:
            os.remove(tmp_path)


class TestCsvRandomizer(unittest.TestCase):
    def setUp(self):
        assets = os.path.join(PROJECT_ROOT, "assets")
        self.nations = dr.load_nations(None, os.path.join(assets, "nations_fallback.json"))
        _, self.templates_by_pos = dr.load_templates(None, os.path.join(assets, "templates_fallback.json"))

    def test_exact_fdg_counts_and_zero_validation_issues(self):
        nw = cr.parse_nationality_spec("Cuba, USA, Canada", self.nations)
        rows = cr.generate_random_players(
            num_f=6,
            num_d=4,
            num_g=2,
            nation_weights=nw,
            templates_by_pos=self.templates_by_pos,
            min_year=1895,
            max_year=1901,
            seed=42,
        )
        self.assertEqual(len(rows), 12)
        f_count = sum(1 for r in rows if r["main_position"] in ("Left Wing", "Centre", "Right Wing"))
        d_count = sum(1 for r in rows if r["main_position"] in ("Left Defenceman", "Right Defenceman"))
        g_count = sum(1 for r in rows if r["main_position"] == "Goalie")
        self.assertEqual((f_count, d_count, g_count), (6, 4, 2))
        allowed_nations = {"Cuba", "The United States", "Canada"}
        self.assertTrue(all(r["nationality"] in allowed_nations for r in rows))

        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as tmp:
            tmp_path = tmp.name
        try:
            total = cr.write_players_csv(rows, tmp_path, append=False)
            self.assertEqual(total, 12)
            players, errors, warnings = cl.load_and_validate_players(
                tmp_path, self.nations, self.templates_by_pos
            )
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])
            self.assertEqual(len(players), 12)
        finally:
            os.remove(tmp_path)

    def test_weighted_nationalities_generated_names_and_append(self):
        nw = cr.parse_nationality_spec("Cuba:90, Canada:10", self.nations)
        rows = cr.generate_random_players(
            num_f=25,
            num_d=15,
            num_g=10,
            nation_weights=nw,
            templates_by_pos=self.templates_by_pos,
            use_fhm_random_name=False,
            seed=123,
        )
        self.assertTrue(all(r["first_name"] and r["last_name"] and r["use_random_name"] == "false" for r in rows))
        cuba_count = sum(1 for r in rows if r["nationality"] == "Cuba")
        self.assertGreater(cuba_count, 30)

        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as tmp:
            tmp_path = tmp.name
        try:
            cr.write_players_csv(rows[:3], tmp_path, append=False)
            total = cr.write_players_csv(rows[3:6], tmp_path, append=True)
            self.assertEqual(total, 6)
        finally:
            os.remove(tmp_path)

    def test_league_primary_nation_and_auto_majority(self):
        sd = dr.resolve_fhm_save_dir("CHE")
        if not sd:
            self.skipTest("CHE.lg not present locally")
        che_nat = dr.read_league_primary_nation(sd, "CHE", "Cuban Hockey Enterprise")
        mhf_nat = dr.read_league_primary_nation(sd, "MHF", "Mesoamerican Hockey Federation")
        self.assertIsNotNone(che_nat)
        self.assertEqual(che_nat["name"], "Cuba")
        self.assertIsNotNone(mhf_nat)
        self.assertEqual(mhf_nat["name"], "Mexico")

        nations_order = dr.parse_nations_file_order(sd)
        nw = cr.parse_nationality_spec("AUTO", self.nations, primary_nation=che_nat, nations_file_order=nations_order, majority_pct=70.0)
        rows = cr.generate_random_players(
            num_f=30,
            num_d=14,
            num_g=6,
            nation_weights=nw,
            templates_by_pos=self.templates_by_pos,
            seed=99,
        )
        cuba_count = sum(1 for r in rows if r["nationality"] == "Cuba")
        self.assertGreaterEqual(cuba_count, 25)

    def test_cli_randomize_end_to_end(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as tmp:
            tmp_path = tmp.name
        try:
            code = app_main.main([
                "--randomize",
                "--forwards", "3",
                "--defensemen", "2",
                "--goalies", "1",
                "--nations", "Cuba,USA",
                "--csv", tmp_path,
                "--seed", "7",
                "--no-pause",
            ])
            self.assertEqual(code, 0)
            players, errors, warnings = cl.load_and_validate_players(
                tmp_path, self.nations, self.templates_by_pos
            )
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])
            self.assertEqual(len(players), 6)
        finally:
            os.remove(tmp_path)


class TestDelayMultipliers(unittest.TestCase):
    def test_sleep_multipliers_and_qt_safety_floors(self):
        cfg_fast = dict(cl.DEFAULT_CONFIG)
        cfg_fast["transition_delay_multiplier"] = 0.5
        cfg_fast["click_delay_multiplier"] = 0.5
        bot_fast = FHMPlayerCreatorBot(cfg_fast, [{"name": "Canada"}], {"Centre": ["Automatic"]}, dry_run=True)

        with patch("fhm_ui.time.sleep") as mock_sleep:
            bot_fast._sleep_transition(1.0)
            mock_sleep.assert_called_with(0.5)
            bot_fast._sleep_click(0.4)
            mock_sleep.assert_called_with(0.2)
            # Qt5 double-click safety floor (>500ms) is preserved even when multiplier < 1.0
            bot_fast._sleep_click(0.55, min_sec=0.52)
            mock_sleep.assert_called_with(0.52)

        cfg_slow = dict(cl.DEFAULT_CONFIG)
        cfg_slow["transition_delay_multiplier"] = 2.0
        cfg_slow["click_delay_multiplier"] = 1.5
        bot_slow = FHMPlayerCreatorBot(cfg_slow, [{"name": "Canada"}], {"Centre": ["Automatic"]}, dry_run=True)

        with patch("fhm_ui.time.sleep") as mock_sleep:
            bot_slow._sleep_transition(1.0)
            mock_sleep.assert_called_with(2.0)
            bot_slow._sleep_click(0.55, min_sec=0.52)
            self.assertAlmostEqual(mock_sleep.call_args[0][0], 0.825, places=6)

        self.assertAlmostEqual(bot_fast._click_interval(0.03), 0.015, places=6)
        self.assertAlmostEqual(bot_slow._click_interval(0.03), 0.045, places=6)

    def test_runtime_estimate_scales_with_multipliers(self):
        players = [cl.PlayerSpec(row_number=1, main_position="Centre")]
        base_cfg = dict(cl.DEFAULT_CONFIG)
        fast_cfg = dict(cl.DEFAULT_CONFIG, transition_delay_multiplier=0.5, click_delay_multiplier=0.5)
        slow_cfg = dict(cl.DEFAULT_CONFIG, transition_delay_multiplier=2.0, click_delay_multiplier=2.0)

        base_min, base_max = cl.estimate_runtime_seconds(players, base_cfg, skip_launch=True)
        fast_min, fast_max = cl.estimate_runtime_seconds(players, fast_cfg, skip_launch=True)
        slow_min, slow_max = cl.estimate_runtime_seconds(players, slow_cfg, skip_launch=True)

        self.assertLess(fast_min, base_min)
        self.assertLess(fast_max, base_max)
        self.assertGreater(slow_min, base_min)
        self.assertGreater(slow_max, base_max)


class TestTimingBenchmark(unittest.TestCase):
    def test_recommended_multiplier_selection(self):
        import benchmark_timing as bt

        # 1.0 and 0.85 pass, 0.70 fails -> recommends 0.85 + 0.05 = 0.90
        res1 = [
            {"multiplier": 1.0, "passed": True},
            {"multiplier": 0.85, "passed": True},
            {"multiplier": 0.70, "passed": False},
        ]
        self.assertEqual(bt.compute_recommended_multiplier(res1), 0.90)

        # All pass down to 0.25 -> recommends 0.25 (no faster failure)
        res2 = [
            {"multiplier": 1.0, "passed": True},
            {"multiplier": 0.25, "passed": True},
        ]
        self.assertEqual(bt.compute_recommended_multiplier(res2), 0.25)

        # 1.0 fails, 1.20 passes -> recommends 1.25 (safety margin above 1.0 failure)
        res3 = [
            {"multiplier": 1.0, "passed": False},
            {"multiplier": 1.20, "passed": True},
        ]
        self.assertEqual(bt.compute_recommended_multiplier(res3), 1.25)

        # All fail -> None
        res4 = [{"multiplier": 1.0, "passed": False}]
        self.assertIsNone(bt.compute_recommended_multiplier(res4))

    def test_benchmark_dry_run_and_config_update(self):
        import json
        import benchmark_timing as bt

        self.assertEqual(bt.main(["--dry-run", "--no-write-config"]), 0)

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(cl.DEFAULT_CONFIG, tmp)
            tmp_path = tmp.name
        try:
            bt.update_config_multipliers(tmp_path, 0.75)
            with open(tmp_path, "r", encoding="utf-8") as fh:
                updated = json.load(fh)
            self.assertEqual(updated["transition_delay_multiplier"], 0.75)
            self.assertEqual(updated["click_delay_multiplier"], 0.75)
        finally:
            os.remove(tmp_path)

    def test_startup_wizard_benchmark_and_csv_batch_loop(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "config.json")
            csv_path = os.path.join(tmpdir, "players.csv")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                import json
                json.dump(cl.DEFAULT_CONFIG, fh)

            self.assertFalse(app_main.has_saved_benchmark(os.path.join(tmpdir, "logs")))

            # Sequence: run benchmark = y, populate CSV = y, after batch 1 = 1 (another), after batch 2 = 2 (proceed)
            with patch("builtins.input", side_effect=["y", "y", "1", "2"]), \
                 patch("benchmark_timing.run_benchmark", return_value=0) as mock_bench, \
                 patch("main.interactive_randomize", return_value=0) as mock_rand:
                _cfg, should_continue = app_main.run_startup_wizard(
                    app_dir=tmpdir,
                    cfg=dict(cl.DEFAULT_CONFIG),
                    cfg_path=cfg_path,
                    csv_path=csv_path,
                    save_dir=None,
                    nations=[],
                    templates_by_pos={},
                )
            self.assertTrue(should_continue)
            mock_bench.assert_called_once()
            self.assertEqual(mock_rand.call_count, 2)

            # Sequence: populate CSV = y, after batch 1 = 3 (exit)
            os.makedirs(os.path.join(tmpdir, "logs"), exist_ok=True)
            with open(os.path.join(tmpdir, "logs", "benchmark_20261222.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
            self.assertTrue(app_main.has_saved_benchmark(os.path.join(tmpdir, "logs")))

            with patch("builtins.input", side_effect=["y", "3"]), \
                 patch("benchmark_timing.run_benchmark") as mock_bench2, \
                 patch("main.interactive_randomize", return_value=0) as mock_rand2:
                _cfg2, should_continue2 = app_main.run_startup_wizard(
                    app_dir=tmpdir,
                    cfg=dict(cl.DEFAULT_CONFIG),
                    cfg_path=cfg_path,
                    csv_path=csv_path,
                    save_dir=None,
                    nations=[],
                    templates_by_pos={},
                )
            self.assertFalse(should_continue2)
            mock_bench2.assert_not_called()
            mock_rand2.assert_called_once()

    def test_checkpoint_save_and_crash_recovery(self):
        cfg = dict(cl.DEFAULT_CONFIG)
        cfg["save_every_n_players"] = 2
        cfg["auto_save_on_finish"] = True
        cfg["launch_game"] = False
        bot = FHMPlayerCreatorBot(cfg, [{"name": "Canada"}], {"Centre": ["Automatic"]}, dry_run=False)
        players = [cl.PlayerSpec(row_number=i, first_name=f"P{i}", last_name="Test", main_position="Centre") for i in range(1, 6)]

        created_order = []
        crash_triggered = {"done": False}
        game_running = {"alive": True}

        def fake_fill(player, _anchor, submit=True):
            created_order.append(player.first_name)
            # Simulate a crash during P4 (after checkpoint save at P2)
            if player.first_name == "P4" and not crash_triggered["done"]:
                crash_triggered["done"] = True
                game_running["alive"] = False
                raise RuntimeError("FHM window vanished")

        def fake_launch(_tpls):
            game_running["alive"] = True
            return True

        with patch("fhm_ui._is_game_running", side_effect=lambda: game_running["alive"]), \
             patch.object(bot, "prepare_qt_templates", return_value={}), \
             patch.object(bot, "verify_is_july_first", return_value=(7, 1, 1917)), \
             patch.object(bot, "open_create_player_popup", return_value=DEFAULT_MODAL_ANCHOR), \
             patch.object(bot, "fill_create_player_form", side_effect=fake_fill), \
             patch.object(bot, "launch_and_login", side_effect=fake_launch) as mock_launch, \
             patch.object(bot, "save_game") as mock_save:
            ok, fail = bot.run_all(players, skip_launch=True)

        self.assertEqual(ok, 5)
        self.assertEqual(fail, 0)
        # P1, P2 -> checkpoint save #1 -> P3, P4 (crash!) -> recover from P3 -> P3, P4 -> checkpoint save #2 -> P5 -> final save #3
        self.assertEqual(created_order, ["P1", "P2", "P3", "P4", "P3", "P4", "P5"])
        mock_launch.assert_called_once()
        self.assertEqual(mock_save.call_count, 3)


class TestUiSkinResolutionAndTemplates(unittest.TestCase):
    def test_normalize_ui_skin_and_example_config(self):
        self.assertEqual(cl.normalize_ui_skin("auto"), "auto")
        self.assertEqual(cl.normalize_ui_skin("DARK"), "dark")
        self.assertEqual(cl.normalize_ui_skin("default"), "default")
        self.assertEqual(cl.normalize_ui_skin("light"), "default")
        self.assertEqual(cl.normalize_ui_skin(""), "auto")
        with self.assertRaises(ValueError):
            cl.normalize_ui_skin("neon")

        cfg, _ = cl.load_config(os.path.join(PROJECT_ROOT, "config.example.json"))
        self.assertEqual(cfg["ui_skin"], "auto")
        self.assertIn("fhm_install_dir", cfg)

    def test_detect_active_fhm_skin_from_settings_dat(self):
        import struct

        def _make_qstring(s: str) -> bytes:
            raw = s.encode("utf-16be")
            return struct.pack(">I", len(raw)) + raw

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_dir = os.path.join(tmpdir, "config")
            os.makedirs(cfg_dir, exist_ok=True)
            settings_path = os.path.join(cfg_dir, "settings.dat")

            # Missing file
            self.assertIsNone(qt_templates.detect_active_fhm_skin(pref_dir=tmpdir))

            # Empty file
            with open(settings_path, "wb") as fh:
                fh.write(b"")
            self.assertIsNone(qt_templates.detect_active_fhm_skin(pref_dir=tmpdir))

            # dark QString
            with open(settings_path, "wb") as fh:
                fh.write(b"\x00\x01\x02\x03" + _make_qstring("dark") + b"\x04\x05")
            self.assertEqual(qt_templates.detect_active_fhm_skin(pref_dir=tmpdir), "dark")

            # default QString
            with open(settings_path, "wb") as fh:
                fh.write(b"\x00\x01\x02\x03" + _make_qstring("default") + b"\x04\x05")
            self.assertEqual(qt_templates.detect_active_fhm_skin(pref_dir=tmpdir), "default")

    def test_load_skin_theme_from_synthetic_qss_and_pngs(self):
        import numpy as np

        def _write_png(path: str, rgb, size=(40, 40), top_rgb=None):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            arr = np.zeros((size[1], size[0], 3), dtype=np.uint8)
            arr[:, :] = (rgb[2], rgb[1], rgb[0])
            if top_rgb is not None:
                arr[:28, :] = (top_rgb[2], top_rgb[1], top_rgb[0])
            ok, enc = cv2.imencode(".png", arr)
            self.assertTrue(ok)
            enc.tofile(path)

        with tempfile.TemporaryDirectory() as tmpdir:
            # Dark skin
            dark_dir = os.path.join(tmpdir, "dark")
            os.makedirs(dark_dir, exist_ok=True)
            _write_png(os.path.join(dark_dir, "buttons", "panel_button_up.png"), (60, 62, 64))
            _write_png(os.path.join(dark_dir, "dialog_buttons", "dialog_btn_up.png"), (58, 59, 60))
            _write_png(os.path.join(dark_dir, "dialog_background", "dialog_background.png"), (40, 41, 42), size=(60, 80), top_rgb=(110, 108, 109))
            _write_png(os.path.join(dark_dir, "upper_area", "top_menu_up.png"), (30, 31, 32))
            with open(os.path.join(dark_dir, "dark.qss"), "w", encoding="utf-8") as fh:
                fh.write(
                    "/* comment */\n"
                    "QMenu#UpperAreaMenu::item\n{\n  background: #999999;\n  color: black;\n}\n"
                    "QPushButton#action_button\n{\n  color: #fefefe;\n  border-image: url([%SKINPATH]/buttons/panel_button_up.png);\n}\n"
                    "QPushButton#dialog_button_ok\n{\n  color: #fefefe;\n  border-image: url([%SKINPATH]/dialog_buttons/dialog_btn_up.png);\n}\n"
                    "QLabel#dialog_header\n{\n  color: #fefefe;\n}\n"
                    "QWidget#Popup\n{\n  border-image: url([%SKINPATH]/dialog_background/dialog_background.png);\n}\n"
                    "QLabel#HeaderLabelBlack\n{\n  color: white;\n}\n"
                    "QPushButton#start_screen_exit\n{\n  background-color: black;\n  color: white;\n}\n"
                )
            dark_theme = qt_templates.load_skin_theme_from_qss("dark", dark_dir, detected_from="config")
            self.assertTrue(dark_theme.is_dark)
            self.assertEqual(dark_theme.button_bg, (60, 62, 64))
            self.assertEqual(dark_theme.button_fg, (254, 254, 254))
            self.assertEqual(dark_theme.list_row_bg, (40, 41, 42))
            self.assertEqual(dark_theme.list_row_fg, (255, 255, 255))
            self.assertEqual(dark_theme.modal_header_bg, (110, 108, 109))

            # Default skin
            def_dir = os.path.join(tmpdir, "default")
            os.makedirs(def_dir, exist_ok=True)
            _write_png(os.path.join(def_dir, "buttons", "panel_button_up.png"), (190, 190, 190))
            _write_png(os.path.join(def_dir, "dialog_background", "dialog_background.png"), (255, 255, 255), size=(60, 80), top_rgb=(0, 0, 0))
            _write_png(os.path.join(def_dir, "upper_area", "top_menu_up.png"), (38, 38, 38))
            with open(os.path.join(def_dir, "default.qss"), "w", encoding="utf-8") as fh:
                fh.write(
                    "QMenu#UpperAreaMenu::item\n{\n  background: #cccccc;\n  color: black;\n}\n"
                    "QPushButton#action_button\n{\n  color: black;\n  border-image: url([%SKINPATH]/buttons/panel_button_up.png);\n}\n"
                    "QPushButton#dialog_button_ok\n{\n  color: black;\n  border-image: url([%SKINPATH]/buttons/panel_button_up.png);\n}\n"
                    "QLabel#dialog_header\n{\n  color: #FEFEF4;\n}\n"
                    "QWidget#Popup\n{\n  border-image: url([%SKINPATH]/dialog_background/dialog_background.png);\n}\n"
                    "QLabel#HeaderLabelBlack\n{\n  color: black;\n}\n"
                    "QPushButton#start_screen_exit\n{\n  background-color: #FEFEF4;\n  color: black;\n}\n"
                )
            def_theme = qt_templates.load_skin_theme_from_qss("default", def_dir, detected_from="config")
            self.assertFalse(def_theme.is_dark)
            self.assertEqual(def_theme.button_bg, (190, 190, 190))
            self.assertEqual(def_theme.button_fg, (0, 0, 0))
            self.assertEqual(def_theme.list_row_bg, (255, 255, 255))
            self.assertEqual(def_theme.list_row_fg, (0, 0, 0))
            self.assertEqual(def_theme.modal_header_bg, (0, 0, 0))
            self.assertEqual(def_theme.modal_header_fg, (254, 254, 244))

    def test_resolve_skin_theme_fallback_and_live_qss(self):
        with patch("qt_templates.find_fhm_install_dir", return_value=None), \
             patch("qt_templates.detect_active_fhm_skin", return_value=None):
            t = qt_templates.resolve_skin_theme("auto")
            self.assertEqual(t.skin_name, "dark")
            self.assertEqual(t.source, "builtin fallback")
            self.assertEqual(t.detected_from, "fallback")

        with patch("qt_templates.find_fhm_install_dir", return_value=None):
            t_def = qt_templates.resolve_skin_theme("default")
            self.assertEqual(t_def.skin_name, "default")
            self.assertFalse(t_def.is_dark)
            self.assertEqual(t_def.detected_from, "config")

        install_dir = qt_templates.find_fhm_install_dir()
        if not install_dir:
            self.skipTest("FHM 11 install directory not present locally")
        live_dark = qt_templates.resolve_skin_theme("dark", fhm_install_dir=install_dir)
        live_default = qt_templates.resolve_skin_theme("default", fhm_install_dir=install_dir)
        self.assertTrue(live_dark.is_dark)
        self.assertIn("dark.qss", live_dark.source.lower())
        self.assertFalse(live_default.is_dark)
        self.assertIn("default.qss", live_default.source.lower())
        # Ensure high foreground/background contrast on key surfaces
        for theme in (live_dark, live_default):
            self.assertGreater(
                abs(qt_templates._rgb_luminance(theme.button_bg) - qt_templates._rgb_luminance(theme.button_fg)),
                80.0,
            )
            self.assertGreater(
                abs(qt_templates._rgb_luminance(theme.list_row_bg) - qt_templates._rgb_luminance(theme.list_row_fg)),
                80.0,
            )

    def test_rendered_templates_reflect_dark_vs_default_luminance(self):
        dark_t = qt_templates.BUILTIN_SKIN_THEMES["dark"]
        def_t = qt_templates.BUILTIN_SKIN_THEMES["default"]

        for fn, arg in (
            (qt_templates.generate_button_template, "CREATE PLAYER"),
            (qt_templates.generate_list_row_template, "MySave"),
        ):
            p_dark = fn(arg, theme=dark_t)
            p_def = fn(arg, theme=def_t)
            img_dark = cv2.imread(p_dark)
            img_def = cv2.imread(p_def)
            self.assertIsNotNone(img_dark)
            self.assertIsNotNone(img_def)
            self.assertLess(float(img_dark.mean()), 128.0)
            self.assertGreater(float(img_def.mean()), 128.0)

    def test_checkbox_polarity_dark_vs_default(self):
        import numpy as np

        bot_dark = FHMPlayerCreatorBot(
            config=dict(cl.DEFAULT_CONFIG, ui_skin="dark"),
            nations=[],
            templates_by_pos={},
            dry_run=True,
        )
        bot_def = FHMPlayerCreatorBot(
            config=dict(cl.DEFAULT_CONFIG, ui_skin="default"),
            nations=[],
            templates_by_pos={},
            dry_run=True,
        )

        # Dark: dark box unchecked (False), bright pixels checked (True)
        dark_unchecked = np.full((14, 14, 3), 45, dtype=np.uint8)
        dark_checked = np.full((14, 14, 3), 45, dtype=np.uint8)
        dark_checked[3:10, 3:10] = 220
        with patch("fhm_ui.ocr_cv.capture_region_bgr", return_value=(dark_unchecked, 0, 0)):
            self.assertFalse(bot_dark.is_checkbox_checked(100, 100))
        with patch("fhm_ui.ocr_cv.capture_region_bgr", return_value=(dark_checked, 0, 0)):
            self.assertTrue(bot_dark.is_checkbox_checked(100, 100))

        # Default: white box unchecked (False), dark interior checked (True)
        def_unchecked = np.full((10, 10, 3), 255, dtype=np.uint8)
        def_checked = np.full((10, 10, 3), 255, dtype=np.uint8)
        def_checked[2:8, 2:8] = 40
        with patch("fhm_ui.ocr_cv.capture_region_bgr", return_value=(def_unchecked, 0, 0)):
            self.assertFalse(bot_def.is_checkbox_checked(100, 100))
        with patch("fhm_ui.ocr_cv.capture_region_bgr", return_value=(def_checked, 0, 0)):
            self.assertTrue(bot_def.is_checkbox_checked(100, 100))


class TestErrorPlayersCsvExport(unittest.TestCase):
    def setUp(self):
        assets = os.path.join(PROJECT_ROOT, "assets")
        self.nations = dr.load_nations(None, os.path.join(assets, "nations_fallback.json"))
        _, self.templates_by_pos = dr.load_templates(None, os.path.join(assets, "templates_fallback.json"))

    def _sample_player(self, row_number: int = 2, **overrides) -> cl.PlayerSpec:
        data = dict(
            row_number=row_number,
            first_name="Mateo",
            last_name="Valdez",
            use_random_name=False,
            main_position="Left Defenceman",
            secondary_position="Right Defenceman",
            template="Defenceman, Two-Way, Physical",
            current_ability="3.5",
            potential="4.5",
            dob_day=28,
            dob_month=6,
            dob_year=1898,
            height_inches=74,
            weight_pounds=208,
            nationality="The United States",
            second_nationality="Cuba",
            third_nationality="None",
            ethnicity="American",
            city_of_birth="Miami",
            junior_preference="College",
            preferred_number=44,
            shoots="Right",
            current_team="Cuba > Cuban Hockey Enterprise > Havana Habaneros",
            contracted_to="Free Agent",
            league_rights={"MHF": "Monterrey Industriales", "CJVC": "Free"},
        )
        data.update(overrides)
        return cl.PlayerSpec(**data)

    def test_write_error_players_csv_roundtrip_and_empty_noop(self):
        import csv

        with tempfile.TemporaryDirectory() as tmpdir:
            err_path = os.path.join(tmpdir, "failed_players_test.csv")
            # Empty list -> no file created, returns None
            self.assertIsNone(cl.write_error_players_csv([], err_path))
            self.assertFalse(os.path.exists(err_path))

            player = self._sample_player(row_number=7)
            written = cl.write_error_players_csv(
                [{"player": player, "stage": "assign_team", "error": "Team not found"}],
                err_path,
            )
            self.assertEqual(written, err_path)
            self.assertTrue(os.path.isfile(err_path))

            with open(err_path, "r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                self.assertEqual(reader.fieldnames, cl.ERROR_CSV_COLUMNS)
                rows = list(reader)
            self.assertEqual(len(rows), 1)
            r = rows[0]
            self.assertEqual(r["first_name"], "Mateo")
            self.assertEqual(r["last_name"], "Valdez")
            self.assertEqual(r["use_random_name"], "false")
            self.assertEqual(r["dob"], "1898-06-28")
            self.assertEqual(r["height_inches"], "74")
            self.assertEqual(r["weight_pounds"], "208")
            self.assertEqual(r["current_team"], "Cuba > Cuban Hockey Enterprise > Havana Habaneros")
            self.assertEqual(r["contracted_to"], "Free Agent")
            self.assertEqual(r["league_rights"], "MHF:Monterrey Industriales|CJVC:Free")
            self.assertEqual(r["source_row"], "7")
            self.assertEqual(r["error_stage"], "assign_team")
            self.assertEqual(r["error_message"], "Team not found")

            # Re-feed straight back into load_and_validate_players with 0 errors and 0 warnings
            reloaded, errs, warns = cl.load_and_validate_players(
                err_path, self.nations, self.templates_by_pos
            )
            self.assertEqual(errs, [])
            self.assertEqual(warns, [])
            self.assertEqual(len(reloaded), 1)
            self.assertEqual(reloaded[0].dob_year, 1898)
            self.assertEqual(reloaded[0].league_rights, {"MHF": "Monterrey Industriales", "CJVC": "Free"})

            # Writing empty list later cleans up the existing file
            self.assertIsNone(cl.write_error_players_csv([], err_path))
            self.assertFalse(os.path.exists(err_path))

    def test_create_player_error_modal_raises_and_exports_csv(self):
        import csv
        from fhm_ui import PlayerCreationError

        cfg = dict(cl.DEFAULT_CONFIG, action_delay_sec=0.0, step_delay_sec=0.0, auto_save_on_finish=False)
        bot = FHMPlayerCreatorBot(cfg, self.nations, self.templates_by_pos, dry_run=False)
        bot._sleep = lambda _sec=None: None
        bot._sleep_transition = lambda _sec=None, **kw: None

        p1 = self._sample_player(row_number=2, first_name="Bad", last_name="Popup", current_team=None, contracted_to=None, league_rights={})
        p2 = self._sample_player(row_number=3, first_name="Good", last_name="Player", current_team=None, contracted_to=None, league_rights={})

        # Direct test: fill_create_player_form raises PlayerCreationError when error modal appears
        with patch("fhm_ui.pyautogui") as mock_gui, \
             patch.object(bot, "set_checkbox"), \
             patch.object(bot, "paste_text_field"), \
             patch.object(bot, "select_dropdown_by_index", return_value=True), \
             patch.object(bot, "select_secondary_position_dropdown", return_value=True), \
             patch.object(bot, "select_ability_dropdown", return_value=True), \
             patch.object(bot, "select_day_dropdown", return_value=True), \
             patch.object(bot, "select_month_dropdown", return_value=True), \
             patch.object(bot, "select_year_dropdown", return_value=True), \
             patch.object(bot, "set_numeric_spinbox"), \
             patch.object(bot, "select_dropdown_by_typing", return_value=True), \
             patch.object(bot, "set_city_of_birth", return_value=True), \
             patch.object(bot, "select_junior_preference_dropdown", return_value=True), \
             patch.object(bot, "select_hand_dropdown", return_value=True), \
             patch.object(bot, "check_and_dismiss_error_modal", return_value="ERROR Invalid player name"):
            with self.assertRaises(PlayerCreationError) as ctx:
                bot.fill_create_player_form(p1, DEFAULT_MODAL_ANCHOR, submit=True)
            self.assertIn("Invalid player name", str(ctx.exception))
            mock_gui.click.assert_called()

        # run_all catches PlayerCreationError, continues to p2, and exports p1 to CSV
        import pyautogui as pg
        with tempfile.TemporaryDirectory() as tmpdir:
            err_csv = os.path.join(tmpdir, "failed.csv")

            def fake_fill(player, _anchor, submit=True):
                if player.first_name == "Bad":
                    raise PlayerCreationError("FHM error popup while creating player: Invalid player name")

            with patch("fhm_ui._is_game_running", return_value=True), \
                 patch("fhm_ui.pyautogui") as mock_gui, \
                 patch.object(bot, "prepare_qt_templates", return_value={}), \
                 patch.object(bot, "verify_is_july_first", return_value=(True, "July 1, 1917")), \
                 patch.object(bot, "open_create_player_popup", return_value=DEFAULT_MODAL_ANCHOR), \
                 patch.object(bot, "fill_create_player_form", side_effect=fake_fill), \
                 patch.object(bot, "dismiss_unexpected_modal", return_value=False):
                mock_gui.FailSafeException = pg.FailSafeException
                ok, fail = bot.run_all([p1, p2], skip_launch=True, error_csv_path=err_csv)

            self.assertEqual((ok, fail), (1, 1))
            self.assertEqual(bot.last_error_csv_path, err_csv)
            with open(err_csv, "r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["first_name"], "Bad")
            self.assertEqual(rows[0]["source_row"], "2")
            self.assertEqual(rows[0]["error_stage"], "create_player")
            self.assertIn("Invalid player name", rows[0]["error_message"])

    def test_team_assignment_failure_exports_csv_and_saves_created_player(self):
        import csv
        from fhm_ui import TeamAssignmentError

        cfg = dict(cl.DEFAULT_CONFIG, action_delay_sec=0.0, step_delay_sec=0.0, auto_save_on_finish=True, save_every_n_players=0)
        bot = FHMPlayerCreatorBot(cfg, self.nations, self.templates_by_pos, dry_run=False)
        bot._sleep = lambda _sec=None: None
        bot._sleep_click = lambda _sec=None, **kw: None
        bot._sleep_transition = lambda _sec=None, **kw: None

        player = self._sample_player(row_number=5, league_rights={"MHF": "Missing Team"})

        def fake_select_team(_xy, spec, max_attempts=2):
            bot._last_team_error = f"Could not find team in '{spec}'"
            return False

        # Direct test: apply_post_creation_edits raises TeamAssignmentError detailing all failures
        with patch("fhm_ui.pyautogui"), \
             patch("fhm_ui.ocr_cv.find_text_on_screen", return_value=None), \
             patch("fhm_ui.ocr_cv.locate_with_fallback", return_value=None), \
             patch("fhm_ui.ocr_cv.capture_region_bgr", return_value=(cv2.UMat(), 0, 0)), \
             patch("fhm_ui.ocr_cv.ocr_image", return_value=[]), \
             patch.object(bot, "_select_cascading_team", side_effect=fake_select_team), \
             patch.object(bot, "confirm_attention_popup", return_value=False):
            with self.assertRaises(TeamAssignmentError) as ctx:
                bot.apply_post_creation_edits(player, {})
            msg = str(ctx.exception)
            self.assertIn("current_team", msg)
            self.assertIn("contracted_to", msg)
            self.assertIn("league_rights", msg)
            self.assertIn("SAVE confirmation", msg)

        # run_all records assign_team failure, exports CSV, and still triggers save_game()
        import pyautogui as pg
        with tempfile.TemporaryDirectory() as tmpdir:
            err_csv = os.path.join(tmpdir, "failed_team.csv")
            with patch("fhm_ui._is_game_running", return_value=True), \
                 patch("fhm_ui.pyautogui") as mock_gui, \
                 patch.object(bot, "prepare_qt_templates", return_value={}), \
                 patch.object(bot, "verify_is_july_first", return_value=(True, "July 1, 1917")), \
                 patch.object(bot, "open_create_player_popup", return_value=DEFAULT_MODAL_ANCHOR), \
                 patch.object(bot, "fill_create_player_form"), \
                 patch.object(bot, "apply_post_creation_edits", side_effect=TeamAssignmentError("Player created, but team/edit assignment failed: current_team missing")), \
                 patch.object(bot, "dismiss_unexpected_modal", return_value=False), \
                 patch.object(bot, "save_game") as mock_save:
                mock_gui.FailSafeException = pg.FailSafeException
                ok, fail = bot.run_all([player], skip_launch=True, error_csv_path=err_csv)

            self.assertEqual((ok, fail), (0, 1))
            mock_save.assert_called_once()
            with open(err_csv, "r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source_row"], "5")
            self.assertEqual(rows[0]["error_stage"], "assign_team")
            self.assertIn("current_team missing", rows[0]["error_message"])

    def test_crash_recovery_clears_error_csv_and_failsafe_exports_aborted(self):
        import csv
        import pyautogui as pg

        cfg = dict(cl.DEFAULT_CONFIG, action_delay_sec=0.0, step_delay_sec=0.0, auto_save_on_finish=False, save_every_n_players=0)
        bot = FHMPlayerCreatorBot(cfg, self.nations, self.templates_by_pos, dry_run=False)
        players = [
            self._sample_player(row_number=2, first_name="P1", current_team=None, contracted_to=None, league_rights={}),
            self._sample_player(row_number=3, first_name="P2", current_team=None, contracted_to=None, league_rights={}),
            self._sample_player(row_number=4, first_name="P3", current_team=None, contracted_to=None, league_rights={}),
        ]

        # 1. Transient error followed by crash recovery that succeeds -> no leftover error CSV
        with tempfile.TemporaryDirectory() as tmpdir:
            err_csv = os.path.join(tmpdir, "transient.csv")
            state = {"crashed": False, "alive": True}

            def fake_fill(player, _anchor, submit=True):
                if player.first_name == "P1" and not state["crashed"]:
                    state["crashed"] = True
                    state["alive"] = False
                    raise RuntimeError("FHM vanished")

            def fake_relaunch(_tpls):
                state["alive"] = True
                return True

            with patch("fhm_ui._is_game_running", side_effect=lambda: state["alive"]), \
                 patch.object(bot, "prepare_qt_templates", return_value={}), \
                 patch.object(bot, "verify_is_july_first", return_value=(True, "July 1, 1917")), \
                 patch.object(bot, "open_create_player_popup", return_value=DEFAULT_MODAL_ANCHOR), \
                 patch.object(bot, "fill_create_player_form", side_effect=fake_fill), \
                 patch.object(bot, "launch_and_login", side_effect=fake_relaunch):
                ok, fail = bot.run_all(players, skip_launch=True, error_csv_path=err_csv)

            self.assertEqual((ok, fail), (3, 0))
            self.assertIsNone(bot.last_error_csv_path)
            self.assertFalse(os.path.exists(err_csv))

        # 2. FailSafe abort exports remaining players as error_stage="aborted"
        with tempfile.TemporaryDirectory() as tmpdir:
            err_csv = os.path.join(tmpdir, "aborted.csv")

            def fake_fill_abort(player, _anchor, submit=True):
                if player.first_name == "P2":
                    raise pg.FailSafeException("corner triggered")

            with patch("fhm_ui._is_game_running", return_value=True), \
                 patch.object(bot, "prepare_qt_templates", return_value={}), \
                 patch.object(bot, "verify_is_july_first", return_value=(True, "July 1, 1917")), \
                 patch.object(bot, "open_create_player_popup", return_value=DEFAULT_MODAL_ANCHOR), \
                 patch.object(bot, "fill_create_player_form", side_effect=fake_fill_abort):
                ok, fail = bot.run_all(players, skip_launch=True, error_csv_path=err_csv)

            self.assertEqual((ok, fail), (1, 2))
            self.assertEqual(bot.last_error_csv_path, err_csv)
            with open(err_csv, "r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["first_name"] for r in rows], ["P2", "P3"])
            self.assertTrue(all(r["error_stage"] == "aborted" for r in rows))


if __name__ == "__main__":
    unittest.main()
