"""
main.py
=======
Entry point for the standalone FHM 11 Player Creator.
"""

from __future__ import annotations

# CRITICAL: Load onnxruntime BEFORE PyQt5 on Windows to avoid MSVC/DLL init crash (0xC0000005).
try:
    import onnxruntime  # noqa: F401
except Exception:
    pass

import argparse
import logging
import os
import sys
import time
from datetime import datetime

from config_loader import (
    estimate_runtime_seconds,
    format_duration,
    get_app_dir,
    get_assets_dir,
    load_and_validate_players,
    load_config,
)
from csv_randomizer import (
    generate_random_players,
    interactive_randomize,
    parse_nationality_spec,
    write_players_csv,
)
from fhm_dat_reader import (
    load_nations,
    load_templates,
    parse_nations_file_order,
    read_league_primary_nation,
    read_league_teams,
    read_world_date,
    resolve_fhm_save_dir,
)
from fhm_ui import FHMPlayerCreatorBot, NotJulyFirstError, check_screen_resolution
import qt_templates


def setup_logging(log_dir: str) -> str:
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return log_path


def has_saved_benchmark(logs_dir: str) -> bool:
    """Return True if at least one timing benchmark report (`benchmark_*.json`) exists in `logs_dir`."""
    if not os.path.isdir(logs_dir):
        return False
    return any(
        name.startswith("benchmark_") and name.endswith(".json")
        for name in os.listdir(logs_dir)
    )


def run_startup_wizard(
    app_dir: str,
    cfg: dict,
    cfg_path: str,
    csv_path: str,
    save_dir,
    nations: list,
    templates_by_pos: dict,
    world_date=None,
    majority_pct: float = 70.0,
):
    """
    Interactive startup flow when launched directly via .exe or .bat:
      1. If no saved benchmark exists in `logs/`, explain what the timing benchmark does
         and ask if the user wants to run it now (reloading `config.json` afterward).
      2. Ask if the user wants to populate `players.csv` using the random player generator.
         After each batch, ask whether to add another batch, continue to create players, or exit.
    Returns `(cfg, should_continue)`.
    """
    logs_dir = os.path.join(app_dir, "logs")

    # 1. Check for saved timing benchmark
    if not has_saved_benchmark(logs_dir):
        print("\n" + "-" * 64)
        print("TIMING BENCHMARK (FIRST-TIME SETUP)")
        print(
            "No saved timing benchmark was found on this PC.\n"
            "The benchmark cold-launches FHM 11, tests click & transition speeds\n"
            "down until mistakes appear, reviews the form without saving, and\n"
            "automatically writes the fastest safe multipliers into config.json."
        )
        print("-" * 64)
        try:
            ans = input("Would you like to run the timing benchmark now? [y/N]: ").strip().lower()
        except EOFError:
            ans = ""
        if ans in ("y", "yes"):
            import benchmark_timing

            benchmark_timing.run_benchmark(config_path=cfg_path, write_config=True)
            try:
                cfg, cfg_path = load_config(cfg_path)
                logging.info(
                    "Reloaded config after benchmark (transition=%.2fx, click=%.2fx).",
                    float(cfg.get("transition_delay_multiplier", 1.0)),
                    float(cfg.get("click_delay_multiplier", 1.0)),
                )
            except Exception as exc:
                logging.warning("Could not reload config after benchmark: %s", exc)

    # 2. Ask to populate players.csv using the random player generator
    print("\n" + "-" * 64)
    print(f"PLAYER CSV SETUP ({os.path.basename(csv_path)})")
    print("-" * 64)
    try:
        pop_ans = input("Would you like to populate players.csv using the random player generator? [y/N]: ").strip().lower()
    except EOFError:
        pop_ans = ""

    if pop_ans in ("y", "yes"):
        primary_nation = read_league_primary_nation(
            save_dir,
            str(cfg.get("league_abbr") or ""),
            str(cfg.get("league_full_name") or ""),
        )
        nations_file_order = None
        if save_dir:
            try:
                nations_file_order = parse_nations_file_order(save_dir)
            except Exception:
                nations_file_order = None

        league_teams = read_league_teams(
            save_dir,
            str(cfg.get("league_abbr") or ""),
            str(cfg.get("league_full_name") or ""),
        )
        while True:
            interactive_randomize(
                default_csv_path=csv_path,
                nations=nations,
                templates_by_pos=templates_by_pos,
                config=cfg,
                reference_year=world_date.year if world_date else None,
                primary_nation=primary_nation,
                nations_file_order=nations_file_order,
                majority_pct=majority_pct,
                league_teams=league_teams,
            )
            print("\nBatch finished! What would you like to do next?")
            print("  1) Create another batch of players")
            print("  2) Proceed to create the players in FHM 11")
            print("  3) Exit")
            try:
                choice = input("Choice [2]: ").strip().lower()
            except EOFError:
                choice = "2"
            if choice in ("1", "another", "a"):
                continue
            if choice in ("3", "exit", "q", "quit"):
                logging.info("User chose to exit after populating %s.", csv_path)
                return cfg, False
            break

    return cfg, True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Standalone FHM 11 Player Creator")
    parser.add_argument("--config", default=None, help="Path to config.json")
    parser.add_argument("--csv", default=None, help="Path to players.csv")
    parser.add_argument("--validate", action="store_true", help="Validate config, save metadata, and CSV only")
    parser.add_argument("--dry-run", action="store_true", help="Validate + generate Qt5 templates + print plan (no clicks)")
    parser.add_argument("--skip-launch", action="store_true", help="Assume FHM 11 is already open and logged in")
    parser.add_argument("--start-row", type=int, default=1, help="1-based player index to start from (for resuming)")
    parser.add_argument("--randomize", action="store_true", help="Generate randomized players.csv (interactive or CLI)")
    parser.add_argument("--forwards", type=int, default=None, help="Number of forwards (F) for --randomize")
    parser.add_argument("--defensemen", type=int, default=None, help="Number of defensemen (D) for --randomize")
    parser.add_argument("--goalies", type=int, default=None, help="Number of goalies (G) for --randomize")
    parser.add_argument("--nations", default="AUTO", help="AUTO (league majority), ALL, comma-separated, or Nation:Weight")
    parser.add_argument("--majority-pct", type=float, default=70.0, help="Primary nation percentage when --nations AUTO (default 70)")
    parser.add_argument("--min-year", type=int, default=1895, help="Minimum birth year for --randomize")
    parser.add_argument("--max-year", type=int, default=1901, help="Maximum birth year for --randomize")
    parser.add_argument("--min-ability", type=float, default=1.5, help="Minimum current ability (0.5-5.0)")
    parser.add_argument("--max-ability", type=float, default=3.5, help="Maximum current ability (0.5-5.0)")
    parser.add_argument("--min-potential", type=float, default=2.5, help="Minimum potential (0.5-5.0)")
    parser.add_argument("--max-potential", type=float, default=5.0, help="Maximum potential (0.5-5.0)")
    parser.add_argument("--append", action="store_true", help="Append generated players instead of overwriting CSV")
    parser.add_argument("--team", default="", help="Team spec ('Region > League > Team', 'Free Agent', or 'RANDOM')")
    parser.add_argument("--contracted-to", default="", help="Contracted-to team spec (defaults to --team when set)")
    parser.add_argument("--generated-names", action="store_true", help="Populate first/last names instead of FHM random toggle")
    parser.add_argument("--seed", type=int, default=None, help="Optional RNG seed for reproducible --randomize")
    parser.add_argument("--no-wizard", action="store_true", help="Skip the interactive benchmark/CSV startup wizard")
    parser.add_argument("--skin", choices=("auto", "dark", "default"), default=None, help="Override UI skin from config.json (auto, dark, or default)")
    parser.add_argument("--error-csv", default=None, help="Output path for failed-players CSV (auto-named next to players.csv if any player errors)")
    parser.add_argument("--no-pause", action="store_true", help="Do not wait for Enter on exit")
    args = parser.parse_args(argv)

    app_dir = get_app_dir()
    assets_dir = get_assets_dir()
    log_path = setup_logging(os.path.join(app_dir, "logs"))
    interactive = (
        argv is None
        and not args.validate
        and not args.dry_run
        and not args.no_pause
    )

    def _finish(code: int) -> int:
        if interactive:
            try:
                input("\nPress Enter to exit...")
            except EOFError:
                pass
        return code

    print("=" * 64)
    print("       FHM 11 STANDALONE PLAYER CREATOR (OFFLINE)")
    print("=" * 64)

    try:
        cfg, cfg_path = load_config(args.config)
        logging.info("Loaded config: %s", cfg_path)
    except Exception as exc:
        logging.error("Failed to load config.json: %s", exc)
        return _finish(1)

    if args.skin:
        cfg["ui_skin"] = args.skin
    skin_theme = qt_templates.resolve_skin_theme(
        requested_skin=str(cfg.get("ui_skin") or "auto"),
        fhm_install_dir=str(cfg.get("fhm_install_dir") or ""),
        detected_from_override=("cli" if args.skin else None),
    )
    qt_templates.set_active_skin_theme(skin_theme)
    logging.info(
        "UI skin: %s (config=%s, via %s, source=%s)",
        skin_theme.skin_name,
        cfg.get("ui_skin", "auto"),
        skin_theme.detected_from,
        skin_theme.source,
    )

    csv_path = args.csv or cfg.get("players_csv") or "players.csv"
    if not os.path.isabs(csv_path):
        csv_path = os.path.join(app_dir, csv_path)

    save_dir = resolve_fhm_save_dir(str(cfg.get("save_file") or ""), str(cfg.get("fhm_save_root") or ""))
    world_date = None
    if save_dir:
        logging.info("Resolved FHM save directory: %s", save_dir)
        world_date = read_world_date(save_dir)
        if world_date:
            logging.info("On-disk save date (world.dat): %s", world_date.strftime("%B %d, %Y"))
            if (world_date.month, world_date.day) != (7, 1):
                logging.warning(
                    "Save on-disk date is %s (NOT July 1st). In-game date will be re-checked after login.",
                    world_date.strftime("%B %d, %Y"),
                )
    else:
        logging.warning("Save directory not found locally for '%s'; using bundled fallback tables.", cfg.get("save_file"))

    res_ok, (sw, sh) = check_screen_resolution()
    if not res_ok:
        logging.warning(
            "Current primary screen resolution is %dx%d (coordinates are calibrated for 1920x1080).",
            sw, sh,
        )

    try:
        nations = load_nations(save_dir, os.path.join(assets_dir, "nations_fallback.json"))
        templates_raw, templates_by_pos = load_templates(save_dir, os.path.join(assets_dir, "templates_fallback.json"))
        logging.info("Loaded %d nations and %d player templates.", len(nations), len(templates_raw))
    except Exception as exc:
        logging.error("Failed to load FHM nations/templates metadata: %s", exc)
        return _finish(1)

    if interactive and not args.randomize and not args.no_wizard:
        cfg, should_continue = run_startup_wizard(
            app_dir=app_dir,
            cfg=cfg,
            cfg_path=cfg_path,
            csv_path=csv_path,
            save_dir=save_dir,
            nations=nations,
            templates_by_pos=templates_by_pos,
            world_date=world_date,
            majority_pct=args.majority_pct,
        )
        if not should_continue:
            return _finish(0)

    if args.randomize:
        primary_nation = read_league_primary_nation(
            save_dir,
            str(cfg.get("league_abbr") or ""),
            str(cfg.get("league_full_name") or ""),
        )
        nations_file_order = None
        if save_dir:
            try:
                nations_file_order = parse_nations_file_order(save_dir)
            except Exception:
                nations_file_order = None
        if primary_nation:
            logging.info("Detected league primary nation: %s", primary_nation["name"])

        league_teams = read_league_teams(
            save_dir,
            str(cfg.get("league_abbr") or ""),
            str(cfg.get("league_full_name") or ""),
        )
        if league_teams:
            logging.info("Detected %d team(s) in league '%s'.", len(league_teams), cfg.get("league_abbr"))

        cli_counts_given = any(v is not None for v in (args.forwards, args.defensemen, args.goalies))
        if not cli_counts_given:
            code = interactive_randomize(
                default_csv_path=csv_path,
                nations=nations,
                templates_by_pos=templates_by_pos,
                config=cfg,
                reference_year=world_date.year if world_date else None,
                primary_nation=primary_nation,
                nations_file_order=nations_file_order,
                majority_pct=args.majority_pct,
                league_teams=league_teams,
            )
            return _finish(code)
        try:
            nf = args.forwards or 0
            nd = args.defensemen or 0
            ng = args.goalies or 0
            nation_weights = parse_nationality_spec(
                args.nations,
                nations,
                primary_nation=primary_nation,
                nations_file_order=nations_file_order,
                majority_pct=args.majority_pct,
            )
            team_arg = (args.team or "").strip()
            contracted_arg = (args.contracted_to or "").strip() or team_arg
            rows = generate_random_players(
                num_f=nf,
                num_d=nd,
                num_g=ng,
                nation_weights=nation_weights,
                templates_by_pos=templates_by_pos,
                min_year=args.min_year,
                max_year=args.max_year,
                min_ability=args.min_ability,
                max_ability=args.max_ability,
                min_potential=args.min_potential,
                max_potential=args.max_potential,
                use_fhm_random_name=not args.generated_names,
                current_team=team_arg,
                contracted_to=contracted_arg,
                team_pool=league_teams,
                seed=args.seed,
            )
            total_rows = write_players_csv(rows, csv_path, append=args.append)
            val_players, val_errors, val_warnings = load_and_validate_players(
                csv_path, nations, templates_by_pos, reference_year=world_date.year if world_date else None
            )
            for w in val_warnings:
                logging.warning(w)
            if val_errors:
                for err in val_errors:
                    logging.error("  - %s", err)
                return _finish(1)
            eta_min, eta_max = estimate_runtime_seconds(val_players, cfg, skip_launch=args.skip_launch)
            logging.info(
                "Generated %d random player(s) (%d F, %d D, %d G) -> %s (total rows: %d, ETA: ~%s - %s).",
                len(rows), nf, nd, ng, csv_path, total_rows, format_duration(eta_min), format_duration(eta_max),
            )
            return _finish(0)
        except Exception as exc:
            logging.error("Failed to generate randomized CSV: %s", exc)
            return _finish(1)

    try:
        players, errors, warnings = load_and_validate_players(
            csv_path,
            nations,
            templates_by_pos,
            reference_year=world_date.year if world_date else None,
        )
    except Exception as exc:
        logging.error("Failed to read players CSV (%s): %s", csv_path, exc)
        return _finish(1)

    for w in warnings:
        logging.warning(w)
    if errors:
        logging.error("CSV validation failed with %d error(s):", len(errors))
        for err in errors:
            logging.error("  - %s", err)
        return _finish(1)

    if not players:
        logging.warning("No player rows found in %s.", csv_path)
        return _finish(0)

    if args.start_row > 1:
        if args.start_row > len(players):
            logging.error("--start-row %d is greater than player count (%d).", args.start_row, len(players))
            return _finish(1)
        players = players[args.start_row - 1 :]
        logging.info("Resuming from player #%d (%d player(s) remaining).", args.start_row, len(players))

    skip_launch = args.skip_launch or (not bool(cfg.get("launch_game", True)))
    edit_count = sum(1 for p in players if p.has_post_creation_edits)
    eta_min, eta_max = estimate_runtime_seconds(players, cfg, skip_launch=skip_launch)
    print("-" * 64)
    print(f"PRE-CHECK SUMMARY")
    print(f"  Save / League     : {cfg.get('save_file')} / {cfg.get('league_abbr')} ({cfg.get('league_full_name')})")
    print(f"  Launch Game       : {'Yes' if not skip_launch else 'No (starts directly on League Edit page)'}")
    print(f"  Commissioner      : {cfg.get('commish_name')} (password {'set' if cfg.get('commish_password') else 'none'})")
    print(f"  Screen Resolution : {sw}x{sh}{' (OK)' if res_ok else ' (WARNING: expected 1920x1080)'}")
    print(f"  UI Skin           : {skin_theme.skin_name} (mode: {cfg.get('ui_skin', 'auto')}, via {skin_theme.detected_from})")
    if world_date:
        tag = "OK - July 1st" if (world_date.month, world_date.day) == (7, 1) else "WARNING - NOT July 1st"
        print(f"  Save Date (disk)  : {world_date.strftime('%B %d, %Y')} ({tag})")
    print(f"  Players to Create : {len(players)} ({edit_count} with post-creation edits)")
    print(f"  Warnings          : {len(warnings)}")
    print(f"  Estimated Runtime : ~{format_duration(eta_min)} - {format_duration(eta_max)}")
    print("-" * 64)

    if args.validate:
        logging.info("Validation passed! Log saved to %s", log_path)
        return 0

    bot = FHMPlayerCreatorBot(cfg, nations, templates_by_pos, dry_run=args.dry_run)
    if args.dry_run:
        bot.run_all(players, skip_launch=True)
        logging.info("Dry run complete! Log saved to %s", log_path)
        return 0

    countdown_secs = 5 if skip_launch else 3
    print(f"\nReady to create {len(players)} player(s) in league '{cfg.get('league_abbr')}' (save: '{cfg.get('save_file')}').")
    if skip_launch:
        print("Launch skipped: switch to FHM 11 on the League Edit page now!")
    print(f"Estimated runtime: ~{format_duration(eta_min)} - {format_duration(eta_max)}")
    print("ABORT TIP: Move mouse to the TOP-LEFT corner of your screen or press Ctrl+C anytime.")
    if interactive:
        try:
            input("\nPress Enter to start the countdown (or Ctrl+C to cancel)...")
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled before starting.")
            return _finish(0)
    for sec in range(countdown_secs, 0, -1):
        print(f"Starting in {sec}...")
        time.sleep(1)

    if args.error_csv:
        error_csv_path = args.error_csv if os.path.isabs(args.error_csv) else os.path.join(app_dir, args.error_csv)
    else:
        error_csv_path = os.path.join(
            os.path.dirname(os.path.abspath(csv_path)),
            f"failed_players_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )

    try:
        ok, fail = bot.run_all(players, skip_launch=skip_launch, error_csv_path=error_csv_path)
    except NotJulyFirstError as date_err:
        print("\n" + "!" * 64)
        print("  STOPPED: PLAYERS CAN ONLY BE CREATED/EDITED ON JULY 1ST")
        print(f"  Detected in-game date: {date_err.detected_text}")
        print("  Advance/load your save to July 1st and run again.")
        print("!" * 64)
        logging.error("%s", date_err)
        return _finish(3)

    print("\n" + "=" * 64)
    print(f"DONE  |  Created: {ok}  |  Failed: {fail}  |  Log: {log_path}")
    if bot.last_error_csv_path:
        msg = f"ERROR CSV: {bot.last_error_csv_path} ({len(bot.error_records)} player(s) for manual review)"
        print(msg)
        logging.warning(msg)
    print("=" * 64)
    return _finish(0 if fail == 0 else 2)


if __name__ == "__main__":
    raise SystemExit(main())
