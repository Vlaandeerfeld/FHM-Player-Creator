"""
benchmark_timing.py
===================
Automated lockstep timing benchmark for the standalone FHM 11 Player Creator.

Starts with FHM 11 closed, launches it, times each major transition (launch,
save load + manager login, league -> EDIT -> CREATE PLAYER), fills a deterministic
test player without submitting, OCR-verifies every field, cancels the modal, and
closes FHM without saving.

Sweeps `transition_delay_multiplier` and `click_delay_multiplier` together in
lockstep (default: 1.0 -> 0.85 -> 0.70 -> 0.55 -> 0.40 -> 0.25) until mistakes
appear. If 1.0 fails, automatically steps slower (1.20 -> 1.40 -> 1.65) to find
a reliable baseline. Writes the winning multipliers (with safety margin) into
`config.json` and saves a detailed JSON report under `logs/`.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import config_loader as cl
import fhm_dat_reader as dr
import fhm_ui

logger = logging.getLogger("fhm_player_creator.benchmark")

DEFAULT_DOWN_STEPS = [1.0, 0.85, 0.70, 0.55, 0.40, 0.25]
DEFAULT_UP_STEPS = [1.20, 1.40, 1.65]
SAFETY_MARGIN = 0.05


def build_benchmark_test_player(current_game_year: Optional[int] = None) -> cl.PlayerSpec:
    """Deterministic test player exercising text, dropdowns, stars, DOB, spinboxes, and hand."""
    birth_year = (current_game_year - 19) if current_game_year else 1900
    return cl.PlayerSpec(
        row_number=1,
        first_name="Bench",
        last_name="Marker",
        use_random_name=False,
        main_position="Centre",
        secondary_position="Right Wing",
        template="Centre, Two-Way",
        current_ability="3.0",
        potential="4.5",
        dob_day=15,
        dob_month=7,
        dob_year=birth_year,
        height_inches=73,
        weight_pounds=198,
        nationality="Canada",
        junior_preference="College",
        preferred_number=42,
        shoots="Left",
    )


def wait_for_fhm_closed(timeout_sec: float = 30.0, force_kill: bool = True) -> bool:
    """Wait for fhm11.exe to exit; optionally force-kill if it hangs on exit."""
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if not fhm_ui._is_game_running():
            return True
        time.sleep(0.5)
    if force_kill and fhm_ui._is_game_running():
        logger.warning("fhm11.exe still running after %.0fs; terminating via taskkill.", timeout_sec)
        try:
            subprocess.run(
                ["taskkill", "/F", "/IM", "fhm11.exe"],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except Exception as exc:
            logger.warning("taskkill failed: %s", exc)
        time.sleep(2.0)
    return not fhm_ui._is_game_running()


def compute_recommended_multiplier(
    results: List[Dict[str, Any]],
    safety_margin: float = SAFETY_MARGIN,
) -> Optional[float]:
    """
    Compute the recommended multiplier from completed benchmark iterations.
    - If any iteration passed and a faster one failed, returns `round(fastest_passing + safety_margin, 2)`.
    - If all iterations passed (including the fastest step), returns `round(fastest_passing, 2)`.
    - If no iteration passed, returns None.
    """
    passing = [r["multiplier"] for r in results if r.get("passed")]
    if not passing:
        return None
    fastest_pass = min(passing)
    any_faster_failed = any((not r.get("passed")) and r["multiplier"] < fastest_pass for r in results)
    if any_faster_failed:
        return round(fastest_pass + safety_margin, 2)
    return round(fastest_pass, 2)


def update_config_multipliers(config_path: str, multiplier: float) -> None:
    """Write recommended `transition_delay_multiplier` and `click_delay_multiplier` into config.json."""
    with open(config_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    data["transition_delay_multiplier"] = multiplier
    data["click_delay_multiplier"] = multiplier
    with open(config_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=4)
        fh.write("\n")


def run_single_iteration(
    multiplier: float,
    base_config: Dict[str, Any],
    nations: List[Dict[str, Any]],
    templates_by_pos: Dict[str, List[str]],
    game_year: Optional[int],
) -> Dict[str, Any]:
    """
    Run one full cold-launch -> login -> open CREATE PLAYER -> fill -> OCR review -> cancel -> exit cycle
    at `multiplier`, returning a structured timing & accuracy record.
    """
    iter_cfg = dict(base_config)
    iter_cfg["transition_delay_multiplier"] = multiplier
    iter_cfg["click_delay_multiplier"] = multiplier
    iter_cfg["launch_game"] = True
    iter_cfg["auto_save_on_finish"] = False
    iter_cfg["close_game_on_finish"] = True

    bot = fhm_ui.FHMPlayerCreatorBot(iter_cfg, nations, templates_by_pos, dry_run=False)
    bot.current_game_year = game_year
    tpls = bot.prepare_qt_templates()
    test_player = build_benchmark_test_player(game_year)

    timings: Dict[str, float] = {}
    mismatches: List[Dict[str, str]] = []
    error_msg: Optional[str] = None
    anchor: Optional[Tuple[int, int]] = None

    logger.info("=" * 64)
    logger.info("BENCHMARK STEP: multiplier = %.2fx", multiplier)
    logger.info("=" * 64)

    if fhm_ui._is_game_running():
        logger.info("Closing existing fhm11.exe before cold launch...")
        wait_for_fhm_closed(timeout_sec=5.0, force_kill=True)

    t_iter_start = time.perf_counter()
    try:
        # 1. Cold launch + load save + manager login
        t0 = time.perf_counter()
        bot.launch_and_login(tpls)
        timings["launch_and_login_sec"] = round(time.perf_counter() - t0, 2)

        # 2. Verify July 1st
        t0 = time.perf_counter()
        bot.verify_is_july_first()
        timings["verify_date_sec"] = round(time.perf_counter() - t0, 2)

        # 3. Open <League> -> EDIT -> CREATE PLAYER
        t0 = time.perf_counter()
        anchor = bot.open_create_player_popup(tpls, already_on_league_edit=False)
        timings["open_create_player_sec"] = round(time.perf_counter() - t0, 2)

        # 4. Fill form WITHOUT clicking OK
        t0 = time.perf_counter()
        bot.fill_create_player_form(test_player, anchor, submit=False)
        timings["fill_form_sec"] = round(time.perf_counter() - t0, 2)

        # 5. Full OCR review of all filled fields
        t0 = time.perf_counter()
        raw_mismatches = bot.verify_create_player_form(test_player, anchor)
        timings["verify_form_sec"] = round(time.perf_counter() - t0, 2)
        for field_name, expected, detected in raw_mismatches:
            mismatches.append({"field": field_name, "expected": expected, "detected": detected})
            logger.warning(
                "  [MISMATCH] %s: expected='%s', saw='%s'",
                field_name,
                expected,
                detected,
            )
    except Exception as exc:
        error_msg = f"{type(exc).__name__}: {exc}"
        logger.error("Benchmark step %.2fx failed with exception: %s", multiplier, error_msg)
    finally:
        # 6. Always cancel modal (if open) and close FHM without saving
        try:
            if anchor is not None and fhm_ui._is_game_running():
                bot.cancel_create_player_form(anchor)
        except Exception as exc:
            logger.warning("Cancel modal cleanup warning: %s", exc)
        try:
            if fhm_ui._is_game_running():
                t0 = time.perf_counter()
                bot.exit_game()
                wait_for_fhm_closed(timeout_sec=20.0, force_kill=True)
                timings["exit_game_sec"] = round(time.perf_counter() - t0, 2)
        except Exception as exc:
            logger.warning("Exit cleanup warning: %s", exc)
            wait_for_fhm_closed(timeout_sec=5.0, force_kill=True)

    timings["total_iteration_sec"] = round(time.perf_counter() - t_iter_start, 2)
    passed = (error_msg is None) and (len(mismatches) == 0)
    logger.info(
        "STEP %.2fx RESULT: %s | total=%.1fs | mismatches=%d",
        multiplier,
        "PASS" if passed else "FAIL",
        timings["total_iteration_sec"],
        len(mismatches),
    )
    return {
        "multiplier": multiplier,
        "passed": passed,
        "error": error_msg,
        "mismatches": mismatches,
        "timings": timings,
    }


def run_benchmark(
    config_path: Optional[str] = None,
    steps: Optional[List[float]] = None,
    write_config: bool = True,
    dry_run: bool = False,
) -> int:
    cfg, resolved_cfg_path = cl.load_config(config_path)
    save_dir = dr.resolve_fhm_save_dir(cfg["save_file"], cfg.get("fhm_save_root", ""))
    assets_dir = cl.get_assets_dir()
    nations = dr.load_nations(save_dir, os.path.join(assets_dir, "nations_fallback.json"))
    _, templates_by_pos = dr.load_templates(save_dir, os.path.join(assets_dir, "templates_fallback.json"))
    world_dt = dr.read_world_date(save_dir) if save_dir else None
    game_year = world_dt.year if world_dt else None

    down_steps = steps or list(DEFAULT_DOWN_STEPS)
    logger.info("FHM 11 Timing Benchmark")
    logger.info("  Config     : %s", resolved_cfg_path)
    logger.info("  Save/League: %s / %s", cfg["save_file"], cfg["league_abbr"])
    logger.info("  Step Plan  : %s (auto-slowdown %s if 1.0 fails)", down_steps, DEFAULT_UP_STEPS)
    logger.info("  Write Cfg  : %s", "Yes" if write_config else "No")

    if dry_run:
        logger.info("[DRY RUN] Benchmark plan validated; skipping live FHM launch.")
        return 0

    if fhm_ui._is_game_running():
        logger.error("FHM 11 is already running! Please close FHM 11 before starting the timing benchmark.")
        return 2

    print("\nStarting FHM 11 Timing Benchmark in 3 seconds... Move mouse to TOP-LEFT corner to abort.")
    for i in (3, 2, 1):
        print(f"  {i}...")
        time.sleep(1.0)

    results: List[Dict[str, Any]] = []

    # First step (typically 1.0)
    first_res = run_single_iteration(down_steps[0], cfg, nations, templates_by_pos, game_year)
    results.append(first_res)

    if first_res["passed"]:
        # Step faster until mistakes appear
        for mult in down_steps[1:]:
            res = run_single_iteration(mult, cfg, nations, templates_by_pos, game_year)
            results.append(res)
            if not res["passed"]:
                logger.info("First mistake appeared at %.2fx; stopping speed-up sweep.", mult)
                break
    else:
        # 1.0 failed -> step slower until a clean pass is found
        logger.warning("Baseline %.2fx failed; stepping slower to find a reliable speed.", down_steps[0])
        for mult in DEFAULT_UP_STEPS:
            res = run_single_iteration(mult, cfg, nations, templates_by_pos, game_year)
            results.append(res)
            if res["passed"]:
                logger.info("Found reliable slower speed at %.2fx; stopping slow-down sweep.", mult)
                break

    recommended = compute_recommended_multiplier(results)

    # Save report
    logs_dir = os.path.join(cl.get_app_dir(), "logs")
    os.makedirs(logs_dir, exist_ok=True)
    report_path = os.path.join(logs_dir, f"benchmark_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    report = {
        "timestamp": datetime.now().isoformat(),
        "config_path": resolved_cfg_path,
        "recommended_multiplier": recommended,
        "results": results,
    }
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)

    logger.info("=" * 64)
    logger.info("BENCHMARK SUMMARY")
    for r in results:
        t = r["timings"]
        logger.info(
            "  %.2fx -> %-4s | launch/login=%.1fs | open=%.1fs | fill=%.1fs | mismatches=%d",
            r["multiplier"],
            "PASS" if r["passed"] else "FAIL",
            t.get("launch_and_login_sec", 0.0),
            t.get("open_create_player_sec", 0.0),
            t.get("fill_form_sec", 0.0),
            len(r["mismatches"]),
        )
    logger.info("Report saved to: %s", report_path)

    if recommended is not None:
        logger.info(
            "Recommended multipliers: transition_delay_multiplier=%.2f, click_delay_multiplier=%.2f",
            recommended,
            recommended,
        )
        if write_config:
            update_config_multipliers(resolved_cfg_path, recommended)
            logger.info("Updated %s with recommended multipliers.", resolved_cfg_path)
    else:
        logger.error("No benchmark step passed cleanly; config.json was left unchanged.")
        return 1

    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="FHM 11 Player Creator Timing Benchmark")
    parser.add_argument("--config", default=None, help="Path to config.json")
    parser.add_argument(
        "--steps",
        default=None,
        help="Comma-separated multiplier steps (default: 1.0,0.85,0.70,0.55,0.40,0.25)",
    )
    parser.add_argument("--no-write-config", action="store_true", help="Do not overwrite config.json")
    parser.add_argument("--dry-run", action="store_true", help="Validate plan without launching FHM")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    steps = None
    if args.steps:
        steps = [float(x.strip()) for x in args.steps.split(",") if x.strip()]

    return run_benchmark(
        config_path=args.config,
        steps=steps,
        write_config=not args.no_write_config,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    sys.exit(main())
