================================================================
  FHM 11 STANDALONE PLAYER CREATOR (OFFLINE)
================================================================

NO PYTHON REQUIRED! Everything needed is bundled in this folder.

HOW TO USE
----------
1. Keep ALL files and the "_internal" folder together inside this
   one folder. Do not drag FHMPlayerCreator.exe out by itself.

2. Open "config.json" in Notepad to set:
     - save_file          : Your save name (without .lg), e.g. "CHE"
     - league_abbr        : Top-bar league abbreviation, e.g. "CHE"
     - league_full_name   : Full league name, e.g. "Cuban Hockey Enterprise"
     - commish_name       : Commissioner name in Select Manager
     - commish_password   : Commissioner password (leave "" if none)
     - ui_skin            : "auto" (detects FHM 11's active skin from settings.dat), "dark", or "default"
     - fhm_install_dir    : Optional override path to FHM 11 install folder (leave "" to auto-locate)
     - auto_save_on_finish: true or false
     - transition_delay_multiplier : Speed multiplier for major screen/modal transitions (default 1.0; e.g. 0.7 = faster, 1.5 = slower)
     - click_delay_multiplier      : Speed multiplier for clicks, typing, and dropdowns (default 1.0; e.g. 0.7 = faster, 1.5 = slower)

3. Open "players.csv" in Excel or Notepad and add one row per player.
   - Required column: main_position
     (Goalie, Left Defenceman, Right Defenceman, Left Wing, Centre, Right Wing
      — US spellings and abbreviations like LD, RD, C, LW, RW, G also work!)
   - Set use_random_name to true to let FHM pick the name.
   - Optional fields can be left blank to keep FHM's default.
   - Height accepts inches (74) OR feet-inches (6'2").
   - DOB accepts YYYY-MM-DD, MM/DD/YYYY, or DD-MMM-YYYY.
   - Ability / Potential: 0.5 to 5.0 in 0.5 increments.
   - Post-creation EDIT fields (optional — leave blank to skip):
       * current_team   : "Free Agent" or "Nation > League > Team"
       * contracted_to  : "Free Agent" or "Nation > League > Team"
       * league_rights  : "MHF:Team Name|CJVC:Free"

4. Make sure FHM 11 is set to 1920x1080 fullscreen/borderless windowed.

5. Double-click "FHMPlayerCreator.exe"!
   - It validates config.json and players.csv BEFORE launching FHM.
   - You get a 3-second countdown before mouse/keyboard control starts.
   - EMERGENCY STOP: Move your mouse to the TOP-LEFT corner of your
     screen or press Ctrl+C in the window.

6. Logs are saved automatically in the "logs" subfolder.
   If any player fails during creation or team/contract/rights assignment,
   all of that player's details plus source_row, error_stage, and error_message
   are saved to "failed_players_<timestamp>.csv" for manual review or re-running.

TIPS
----
- If you want to generate a randomized players.csv (specify F/D/G counts
  and nationalities), double-click Generate_Random_CSV.bat or run:
      FHMPlayerCreator.exe --randomize
      FHMPlayerCreator.exe --randomize --forwards 6 --defensemen 4 --goalies 2 --nations "Cuba,Canada,USA"
- If you want to test your CSV without clicking anything, open a
  Command Prompt in this folder and run:
      FHMPlayerCreator.exe --validate
      FHMPlayerCreator.exe --dry-run
- If FHM 11 is already open and logged in on the main screen, run:
      FHMPlayerCreator.exe --skip-launch
- To override the active UI skin without editing config.json:
      FHMPlayerCreator.exe --skin default
      FHMPlayerCreator.exe --skin dark
      FHMPlayerCreator.exe --skin auto
- To customize the output path for the failed-players error CSV:
      FHMPlayerCreator.exe --error-csv my_errors.csv
- To resume an interrupted large batch starting from player #N:
      FHMPlayerCreator.exe --start-row N
