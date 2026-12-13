# Findings

Problems found in the add-on code during reviews and testing, with their current status. Ideas for new or changed behaviour are in [roadmap.md](roadmap.md).

How this file is kept up to date:

- Each finding has a permanent number (F1, F2, …). New findings get the next free number.
- A fixed finding moves to **Resolved**, keeping its number, with the commit that fixed it.
- A finding reproduced by a test lists that test under **Test**. Such tests are marked `@unittest.expectedFailure`. `tests/test_findings.py` checks that every one of these tests is listed under **Open**, and that every test listed under **Open** still fails. When a fix makes such a test pass, CI fails until the decorator is removed and the finding is moved to **Resolved**.

Last reviewed: 2026-12-13

## Open

### F69 · Kodi crashes or its Python stops when its music library scan ends and the analysis starts

Found on 2026-12-08 by the listener ("the plugin does not load"), on `fix/keyboard-shortcuts`. Kodi's music library scan at its start ended at 22:04:50 ("My Music: Scanning for music info using worker thread, operation took 24s"); 0.1 s later the service started the sound engine's analysis (`service.run_library_update_tick`, "after Kodi's library scan"). From then on no Python of any add-on ran until Kodi was closed at 22:07:56: "Start Incipit radio" from the context menu (22:05:32), the first screen (`GetDirectory(plugin://plugin.audio.incipit/) failed` at 22:07:07, without a Python error), Artist Slideshow (asked for at 22:06:12). All of them ran at once in the 0.1 s before "Stopping the application...", and the station started while Kodi was closing. The analysis itself had ended at 22:05:03 (nothing to do: 157,204 songs unchanged).

The session before (21:49) ended the same way, with a crash: the scan ended at 21:51:24.4, Kodi crashed in the same second (`kodi_crashlog-…-20261208-215124.dmp`), and the service's "analysis started" line came 1 s later. The crash dump shows an access violation in `kodi.exe+0xef2a30` (reading 0xffffffffffffffff) on a thread without Python. Two older dumps crashed at exactly the same address, on 2026-11-29 at 23:42:07 and 23:44:39, and both times the sound engine's `analysis.log` shows an analysis started within seconds (23:41:58 listed 26 new songs, so after a scan; 23:44:51 after Kodi's next start). The 10 other dumps since October crashed elsewhere. The scheduled analyses (every 8 hours, e.g. 06:33 and 14:33 the same day) caused nothing.

So the trouble comes at the end of Kodi's scan, when the analysis starts. The crash came before the analysis process could read anything (its list of songs was logged 23 s later), so it is not the reading of Kodi's music database by itself. Whether Kodi's scan end alone does it (another add-on reacting to it) or the analysis start right then (a new process, Kodi still writing its music database), the logs don't tell. Not caused by the mix keys or the context entries (F67, F68, I56, I57): the plugin's code never got to run.

Not fixed. A fix: start the analysis some minutes after Kodi's scan, when Kodi is idle (`service.soundprint_analysis_due`). That also tells the two causes apart: if Kodi still crashes when the scan ends, the analysis isn't to blame. Until then, turning off "Analyse new songs by itself" (Settings > Advanced, `soundprint_auto_analyse`) avoids the start after the scan.

### F70 · The keymap names a key Kodi doesn't know ("del")

Found on 2026-12-08 in kodi.log: "Keyboard Translator: Can't find button del", twice each time the keymap is loaded. The keymap (`MUSICIP_KEYMAP_CONTENT` in `main.py` and `service.py`, `resources/keymaps/incipit_mix_editing.xml`) binds both `<delete>` and `<del>`; Kodi knows only `delete`. Harmless (the Del key works through `<delete>`), but it puts errors in the log. Since 62345e8.

Not fixed. A fix: drop the `<del>` lines.

### F17 · A Radio test failed once

`test_radio_mode.StartFromAnySongTest.test_new_station_is_not_mistaken_for_other_playback` failed once on 2026-10-15 during a full test run (`stop_reason` was `''` instead of `external_playback`) and passed in the next 10 runs, alone and in the full suite. It failed once more later the same day (1 of about 20 full runs). On 2026-10-17 another Radio test, `test_radio_mode.TuningTest.test_no_redraw_while_kodi_is_loading_a_list`, failed once in a full run (no redraw where one was expected) and passed alone, in its module and in the next two full runs; likely the same cause. On 2026-10-19 the first test failed once more (1 of 2 full runs after a merge), again with `stop_reason` `''`. On 2026-10-21 two more Radio tests failed once each in full runs, `test_radio_mode.TuningTest.test_no_redraw_while_kodi_is_loading_a_list` (on `main`) and `test_radio_mode.TuningTest.test_the_radio_screen_follows_the_snippets`; both passed alone and in the next runs. On 2026-10-22 `test_no_redraw_while_kodi_is_loading_a_list` failed once more (no redraw, 0 builtins instead of 1) and passed in the next full run. On 2026-10-24 one test failed in a full run after a prompt-only change (`mixassist/checks.py`); the output wasn't kept, so which test is unknown, and the next three full runs passed. Later on 2026-10-24, `test_no_redraw_while_kodi_is_loading_a_list` failed once more in a full run after the listening-perspective change and passed in the next full run. On 2026-10-28 one test failed in a full run after the sound engine's decoding fix (`soundprint/audio.py`, which no Radio test touches); the output wasn't kept, and the next two full runs passed. On 2026-10-29 `test_no_redraw_while_kodi_is_loading_a_list` failed once more (0 builtins instead of 1) in a full run that took 93 s instead of the usual 40 to 60 s, with the fake MusicIP server already replaced by an in-process stand-in (tests/fake_source.py), and passed in the next four full runs; so the server is not the cause. On 2026-10-30 it failed once more (0 builtins instead of 1) in a full run on `feature/mix-mode` (the first screen and Mix mode; no Radio code changed) and passed alone and in the next full runs. After the merge into `main` the same day, `test_radio_mode.StartFromAnySongTest.test_new_station_is_not_mistaken_for_other_playback` failed in 2 of 4 full runs (`stop_reason` not `external_playback`) and passed 5 times alone; the merged change touches no Radio code and no clock. On `feature/radio-batch-size` (same day), `test_no_redraw_while_kodi_is_loading_a_list` and `test_the_radio_screen_follows_the_snippets` failed together in 1 of 5 full runs. On `fix/favourite-keeps-intent` (same day), Radio tests failed in 2 of 4 full runs: once `test_the_radio_screen_follows_the_snippets`, once `test_new_station_is_not_mistaken_for_other_playback` together with `test_no_redraw_while_kodi_is_loading_a_list`. On 2026-11-12, on `fix/years-without-numpy` (no Radio code changed), one test failed in 1 of 3 full runs; the output wasn't kept. The flaky failures are getting more frequent and all sit in the Radio tests. The test uses the fake clock, so the cause is probably state left behind by another test (a background thread or the fake MusicIP server) rather than real time. On 2026-11-20, on `feature/station-settings-at-once`, `test_the_radio_screen_follows_the_snippets` and `test_no_redraw_while_kodi_is_loading_a_list` failed in 4 of about 25 runs of `test_radio_mode` (both are scanning tests; the change touches only a playing station), against 0 of 20 runs on `main`. **Probable cause, found then:** the scanning snippets are drawn with `random.choice` from the library with replacement (`main.build_discovery_queue_from_library`), so the next snippet can be the same song as the playing one; with the tests' 40 songs that is 1 in 40 per skip. The screen is then rightly not redrawn (`service.run_radio_tick` redraws when the snippet's song changes), and both tests fail exactly as seen: forcing the first two snippets to be the same song reproduces `[]` instead of `['Container.Refresh']` every time. Not fixed yet: either the tests make their snippets distinct, or scanning never plays the same song twice in a row (which a listener would notice too). Whether `test_new_station_is_not_mistaken_for_other_playback` has a random cause as well is not known. On 2026-12-03, on `fix/expired-login` (no Radio code changed), a Radio test not seen before failed once in a full run: `test_radio_mix_assist.RadioMixAssistTest.test_a_broad_favourite_chooses_five_songs_for_its_next_start` (`5 != 4` judged songs for the next start); it passed in its module 5 times and in the next three full runs. On 2026-12-13, on `feature/screen-logging` (logging only, no Radio code), it failed once more in a full run and passed 5 times alone and in the next full run.

### F61 · A tick of the radio can undo what the plugin writes into the radio state meanwhile

Found on 2026-11-20 while building F59's fix. The service's radio tick (`service.run_radio_tick`) loads `radio_mode_state.json` at its start and saves it at its end; a refill without the checks (a mix, then the library lookups of its songs) can make that last a few seconds. What the plugin writes into the file in between is lost: a favourite's new name (`main.rename_radio_favourite`), "Save as favourite station" (`main.save_station_as_favourite`: the station would not know it is that favourite, and could be saved twice). Not seen by the listener so far. The settings are safe since F59 (read from the favourites file).

Not fixed. A fix could have the plugin leave such changes to the service (a request it applies at its next tick), or merge on save.

### F3 · "Unknown date" is listed first among saved mix dates

`group_saved_mixes_by_date()` in `main.py` gives "Unknown date" a sort key meant to put it last, but then sorts with `reverse=True`, so it comes first. This only affects mixes whose save time can't be read.

**Test:** `test_main_saved_mixes.OrderingAndCleanupTest.test_unknown_date_group_sorts_last`

### F11 · More unused code in main.py

These plugin functions are never called:

- `get_mix_style_api_value()`; the style value for MusicIP is computed in `get_effective_mix_parameters()` and `normalize_mix_parameters()` instead
- `build_mix_parameter_summary()`; the generate-mix dialog builds its own lines
- `add_discovery_run_action_item()`; the Discovery menu uses `add_discovery_action_item()`

Found on 2026-10-11 while removing the Discovery command channel (F6). They are unrelated to that change.

On 2026-10-31 only `add_discovery_run_action_item()` is left: the other two went with MusicIP's code into `musicip_dormant.py` (3fe67a0).

### F36 · The sound engine can suggest songs that are no longer in the library

Found on 2026-10-28 while planning how to keep the sound prints in step with Kodi's library. The analysis started by the add-on (`soundprint.client.start_analysis`) only adds new and changed songs; it never removes stored songs that Kodi's library no longer lists (`python -m soundprint analyse --prune` would, but nothing passes it). `soundprint.neighbours.nearest` searches every stored song and `main.fetch_sound_mix` doesn't check that the files still exist, so a deleted song, or the old path of a moved or renamed one, can end up in a mix. Kodi then can't play it. Such a song also escapes the "same song only once" rule, because the Kodi lookup finds no artist or title for it. On 2026-11-05, after both databases were repaired by hand (I10), 251 stored songs were no longer in Kodi's library, none of them another spelling of a song Kodi lists.

Not fixed. The planned fix is the library sync: remove a song's sound print when Kodi removes the song, prune at startup, and leave out stored songs that Kodi doesn't list when searching.

## Resolved

### F74 · The playback screen's upper window flashed now and then as a page turned

Found on 2026-12-13 by the listener, once the page turns played (F73): "some irregular flashing" in the window above
when a transition starts, with "Crossfade with slow zoom" and "Rise with accent sweep", no colour animation. The
likely cause, from Kodi's source (Omega): a control works out its animation, and the picture of it Kodi draws
(`m_cachedTransform`), only while Kodi processes a frame (`CGUIControl::DoProcess`); drawing (`DoRender`) only asks
whether it is visible and not faded out. A control added from Python between a frame's processing and its drawing
is drawn once as it is, at full strength, before its fade-in begins: irregular, as it depends on when the add lands.
The window above shows it most (the artwork, the large title). Not confirmed in Kodi; the cause is read from the
source. A second, smaller jump: with the slow zoom, a page that turned early (a new song) had its picture jump to
its full size as its animations were replaced by the fade-out.

Fixed in 8a375f4 (2026-12-13): a new page is added hidden (`setVisible(False)` before `addControls`, so Kodi makes it
hidden), shown 0.1 s later, and its animations, and the old page's fade-out, wait 0.25 s. Hidden, it isn't drawn;
Kodi still works out its animation, and shown while that waits at its start (nothing to see), Kodi leaves it out
(`m_isCulled`). A picture still growing keeps the size it had reached while it fades. The log says so for each
page. Not yet seen in Kodi.

**Test:** `test_playback_screen.TurnTest.test_a_new_page_is_added_hidden_and_shown_after_a_pause`, `test_playback_screen.TurnTest.test_a_picture_still_growing_keeps_its_size_while_it_fades`, `test_playback_screen.TurnSpecsTest.test_held_animations_start_later`

### F73 · The playback screen's page turns played no animation

Found on 2026-12-13 by the listener: the page turns "appear to be too fast", even with "Crossfade with slow zoom" at
1.5 s. They didn't play at all: the old page vanished and the new one appeared at once. The screen gave each control
"visible" animations and started them with `setVisible(False)` then `setVisible(True)`, and faded the old page out
with a "hidden" animation and `setVisible(False)`. Kodi's source (Omega, `CGUIControl::SetVisible` and
`UpdateVisibility`) plays "visible" and "hidden" only when a skin's visible condition changes; `Control.setVisible`
only forces a control hidden or not, at once. Since the page fade-in (I36, 2026-11-07); the animations of 484978d
made it plain.

Fixed in 2f2a7a3 (2026-12-13): every animation is a "conditional" one with `condition=true`. Kodi checks a
control's conditional animations each frame; one whose condition was never checked before starts from its beginning
the first time it is true, which for a control added to an open window is its first frame (Kodi jumps such an
animation to its end only when a window opens, `SetInitialVisibility`). Set anew on the old page, the fade-out plays
from its start too, and the old page stays visible while it fades. The colour animation's flashes (wash, glow,
sheen) of the page before are dropped rather than faded out: with their animations replaced they would have lit up
once more. Kodi multiplies the fades on one control (`TransformMatrix`: `alpha *= right.alpha`), as the flashes
need. Not yet seen in Kodi.

**Test:** `test_playback_screen.TurnSpecsTest.test_every_animation_is_one_kodi_plays_for_a_control_added_at_runtime`, `test_playback_screen.TurnTest.test_the_flashes_of_the_page_before_do_not_light_up_again`, `test_playback_screen.TurnTest.test_by_default_a_crossfade_over_the_window_that_stays`

### F72 · The playback screen cut a long description into many pages, and their dots ran out of the window

Found on 2026-12-13 by the listener, with Depeche Mode's "Never Let Me Down Again" playing: the artist's
description from Kodi's library (3,676 characters) came as 22 pages of 4 lines each below, and a dot per page: 22
dots at 22 pixels each are wider than the window (`dots` placed them right-aligned with no limit, so they ran over
the kicker and out of the card on the left). A page a minute, the description took 22 minutes. Since the window
below showed the library's descriptions (I36, 2026-11-07).

Fixed in da737c3 (2026-12-13), as the listener suggested: a text longer than the window is one page whose text
Kodi's text box scrolls (`ControlTextBox.autoScroll`), and only a text too long to scroll by within a page's time
("Seconds per page below") comes in parts, each filled up to what scrolls by in that time. Many pages: the dots move
closer; more than fit beside the kicker, a counter ("3 / 20"). The log tells how a page scrolls.

The first pace was a guess, too slow (still for 6 s, a line every 2.5 to 4 s, the end 6 s): at 15 s a page the
listener still got 18 parts of 4 lines, which didn't scroll, and read each one 6 times over in its 15 s (about 0.6 s
a line). Fixed in 536e32b (2026-12-13): still for 3 s, a line every 1 to 2 s, the end stays 2 s, and the parts are
evened out (not a full part and a short rest). Depeche Mode's description: 5 parts of 13 lines at 15 s, 2 at 60 s,
one from 120 s.

**Test:** `test_playback_screen.LibraryTextTest` (`test_at_fifteen_seconds_a_page_the_parts_are_few_even_and_scroll`), `test_playback_screen.LayoutTest.test_the_dots_stay_right_of_the_kicker_however_many_pages`

### F71 · The playback screen's context notes always failed after the merge

Found on 2026-12-09 while adding the album notes to the playback screen. The screen asks Claude for its context notes
with `ask(CONTEXT_PROMPT, CONTEXT_SCHEMA, message, effort="low")`. On `feature/playback-screen` (from 2026-11-05),
`main.mix_assist_ask` returned the CLI's `ask` itself, which takes an effort. Since then, `main` changed
`mix_assist_ask` to choose the model and effort per purpose, and its `ask` took only the prompt, the schema and the
message. The merge of 2026-12-09 (4d0993a) went through without a conflict, and the tests passed because their fake
`ask` takes any arguments. In Kodi every request would have failed with a TypeError ("the context notes ... failed"
in the AI log), so the window below would never have shown the background, era and scene notes.

Fixed in acb0ed2 (2026-12-09): `mix_assist_ask`'s `ask` takes an effort, tools and a timeout of the caller's (the
model stays the checks' choice).

**Test:** `test_playback_screen.ClaudeRequestTest.test_the_screens_requests_reach_claude_with_their_effort_and_tools`

### F68 · The keymap names two windows Kodi doesn't know

Found on 2026-12-08 in kodi.log: at every start Kodi logs "Window Translator: Can't find window MyMusicNav" and
"... MusicFiles" (twice each, for `special://masterprofile` and `special://profile`). Both are names of older Kodi
versions; their sections in the keymap are ignored. The other two sections (`window10502`, `MusicPlaylist`) cover
the same windows, so nothing is lost but the log noise.

Fixed in 675bab4 (2026-12-08): both sections are gone from the keymap (`MUSICIP_KEYMAP_CONTENT` in main.py and
service.py, and the shipped `resources/keymaps/incipit_mix_editing.xml`); the add-on installs the new keymap at its
next call, as it does whenever the keymap changes.

**Test:** `test_main_plugin_routes.KeyboardShortcutTest.test_the_keymap_names_only_windows_kodi_knows`

### F67 · The mix keys take Del (and "m") away from Kodi in its music windows

Found on 2026-12-08 when the listener asked to check the keyboard shortcuts ("the Del key should only work as
'remove from mix' when acting on an actual mix"). The keymap the add-on installs (`MUSICIP_KEYMAP_CONTENT`, in
`special://profile/keymaps/incipit_mix_editing.xml`) binds Del, "m", "l" and "i" in Kodi's Music window (10502, all
library and add-on lists) and in the Now playing playlist (`MusicPlaylist`, 10500). A key in a user keymap replaces
Kodi's own binding for that window, and the handlers (`run_selected_mix_keyboard_action`) only act on a mix track of
the add-on's own listing (`MusicIP.MixAction.*`); everywhere else they show "No 'Remove from mix' action is
available for the selected item." and do nothing else:

- **Del in the Now playing playlist** no longer removes the entry: Kodi binds it there to `Delete` (system
  `keyboard.xml`, `<MusicPlaylist>`). The playlist's entries never carry the add-on's properties
  (`build_mix_playlist_item` sets none, and `remove_track` refuses outside the add-on's lists,
  `ensure_remove_allowed_from_addon_container`), so even a song of the playing mix can't be removed with Del there.
- **"m" in the Music window** no longer opens Kodi's menu (global `<m>Menu</m>`).
- Del and "l" elsewhere in the Music window: Kodi binds nothing there, but every press shows the warning.
- "i" is fine: without an add-on information of its own it passes on to Kodi (`Action(Info)`).

What the listener wants: Del removes from the mix in a mix's listing (quick editing), and in the Now playing
playlist when the selected song belongs to the playing mix; everywhere else Kodi's own key.

Fixed in 675bab4 (2026-12-08): a key that finds nothing of the add-on's own does what Kodi's keymap has it do in the
window (`MIX_KEYS`: `Action(Delete)` in the playlist, `Action(Menu)` for "m" in both windows; Del elsewhere in the
Music window and "l" do nothing), without a warning, and the Mixing log says so. In the Now playing playlist, Del
on a song of the playing mix (`playing_mix_cache_path`; an entry Kodi queued from a mix's listing counts by its
song) removes it from the mix, with its history, and runs Kodi's `Delete`, so the entry goes too (Kodi keeps the
entry that plays: that song plays to its end). "m" and "l" in the playlist stay Kodi's (roadmap I59, I62).

**Test:** `test_main_plugin_routes.KeyboardShortcutTest`, `test_main_plugin_routes.PlaylistDeleteTest`

### F66 · The context menus of stations and mixes differed from list to list

Found on 2026-12-07 when the listener asked to check them. The same kind of item had different menus depending on
where it was listed:

- "Station information" on the Current station and the playing recent station, "Information" in the favourites; a
  recent station that didn't play had no Information at all (nor an Info key action).
- "Start afresh from its picked song" in Recent stations; the favourites only by a click. A favourite's settings and
  Rename only in the favourites list, not for the same favourite in Recent stations or as the Current station.
- A recent station couldn't be saved as a favourite without playing it.
- Mixes: "Open the mix" only in Recent mixes; Rename only inside Checks...; no way to play a saved or current mix
  from its start without opening it; "Save mix" first on the Current mix, Information first elsewhere.
- Removal: "Delete this mix" deleted a saved mix's files without asking, "Remove from favourites" asked, "Remove
  from recent stations/mixes" didn't.
- A favourite that was playing could be clicked in the favourites list and started again, fresh, losing its
  session's place (the recent list sent the playing one to its information).

Fixed in 545cd9f (2026-12-07, roadmap I55): one menu builder each for stations and mixes, the same entries in the
same order wherever they apply, every removal asks, the playing item is marked and opens instead of restarting.

**Test:** `test_radio_recent.FavouriteTest`, `test_radio_recent.InformationTest`, `test_mix_recent.ResumeTest`,
`test_main_plugin_routes.SavedMixListingTest.test_cleanup_actions`

### F65 · A stop of the ratings could end in CancelledError instead of its reason

Found on 2026-12-03 while testing F64's fix. When a rating request hit the usage limit, `rating.rate_missing` cancelled the requests not yet started, but `as_completed` hands back cancelled futures too, and their `result()` raised `CancelledError`, which left the function in place of the usage-limit error: the work was abandoned without the listener's message. It only happened with more batches pending than run in parallel (3), e.g. a large mix's albums. Cancelled futures are now skipped. **Test:** `test_mixassist_tidy_up.RatingTest.test_an_expired_login_stops_the_ratings_too` (four batches, one at a time).

Fixed in fix/expired-login (2026-12-03).

### F64 · An expired Claude login was reported as "usage limit reached"

Found on 2026-12-03 in Kodi's log. Every AI request at 23:20 and 23:25 failed with Claude's message "Failed to authenticate: this login reached its time limit and cannot be renewed. Run `claude auth login` to sign in again …", and the add-on logged and showed it as `usage_limit`: a 5-second notification "Checks: Claude's usage limit is reached. Please try again later." Waiting did not help; the login had to be renewed, and the listener had not logged out. The checks simply stopped working, with little to say why.

Cause: `classify_failure()` in `mixassist/claude.py` tested for a usage limit first, by the words "limit" plus "reached" (or "usage", "hit your"), and the expired-login message contains "time limit" and "reached". The login test after it would not have matched either: it looked for "authentication", and the message says "authenticate".

Now the status codes come first (401 login, 429 usage limit), then the login's words (`LOGIN_FAILURES`: also "failed to authenticate", "auth login", "oauth token"), and only then the usage limit's. A missing or expired login says "Checks paused: Claude Code's login has expired or is missing. Run "claude auth login" in a terminal to log in again." Failures of the account (`STOPS_ALL`: login, usage limit) stay on screen for 20 s instead of 5 (`main.notify_mix_assist_error`), and the ratings stop at the first one, as they did for a usage limit. **Test:** `test_mixassist_core.CliCallTest.test_failures_are_classified` (the log's message), `test_main_mix_assist` (the message and its time, on demand and in the background), `test_mixassist_tidy_up.RatingTest.test_an_expired_login_stops_the_ratings_too`. A lasting sign that the checks are paused, and a login that does not expire, are I52.

Fixed in fix/expired-login (2026-12-03).

### F63 · Radio's "Vary a favourite's first song" loses an Off saved as the old toggle

Found on 2026-11-29 while checking the refills of favourite 28 ("Spliff - Deja Vu"). Since 631481b (2026-11-29) `radio_vary_opener` is a list (0 Off, 1 Narrow, 2 Broad) instead of a toggle. The listener's add-on settings still hold the toggle's `false`, which Kodi can't read as a number: it logs `failed to load value "false" for setting radio_vary_opener` (and `unable to read value of setting`) at every settings read, from the plugin and the service alike, and uses the default, Narrow. `main.station_opener_level` would read `false` as Off, but Kodi never hands it over. So Radio's value is Narrow instead of the listener's Off: a favourite saved now takes Narrow, and a favourite without its own value (saved before I49) varies its first song. Favourites with their own value are not affected (favourite 28 is Off, its own since 18:58).

Fixed in 165b5e2 (2026-11-29): at its start the service rewrites a `true` or `false` of `radio_vary_opener` that Kodi stored as the list's value, `false` as 0 (Off) and `true` as 1 (Narrow, the 2 songs it opened with until then), and logs it (`service.migrate_vary_opener`, like the excerpt steps' migration; a number is left alone, so it runs once in effect). Kodi reads the setting again and the warnings stop. A `true` that is Kodi's default may stay in the file until Kodi saves the settings next (Narrow is the default anyway).

**Test:** `test_settings_layout.VaryOpenerToggleTest.test_an_off_saved_as_the_old_toggle_stays_off`

### F62 · A station plays its picked song again in other editions

Seen by the listener on 2026-11-23 (favourite 29, "Cheeky Cockney New Wave", picked song Ian Dury "Wake Up and Make Love With Me" from a compilation). The library holds the same recording on several albums (the compilation, *New Boots and Panties*, *Jukebox Dury*). A station knows its songs by path (`normalize_track_identity`), so the other editions count as other songs: the sound engine finds them as the picked song's nearest neighbours, and the start check chose both ("fits: the seed song, original album version"), so they played one after the other right after the opener (the listener took the second one out). The favourite's earlier start had opened with one of them too (I49's "a song near it" was the picked song again, from another album). The sound engine can tell the same recording already (`years.same_recordings`: cosine ≥ 0.993, used to give undated songs a year), but a station and its search don't use it. Related: roadmap I10 (songs listed twice).

Fixed in a21a5c3 (2026-11-23): the sound engine leaves out, besides the same song by artist and title, every song that is the same recording as the seed, as a song already in the mix, or as one of the songs left out (a station's songs and the songs it turned down): cosine ≥ 0.993 (`soundprint.neighbours.same_recording`, `SAME_RECORDING`), without asking for the same artist, as editions are often credited differently ("Ian Dury & The Blockheads"). The add-on always asks for it (`--distinct-recordings`), for mixes and stations alike, so it reaches the start check's and the openers' candidates too; the sound engine's mix log counts what it left out. Not covered: an edition of a song the station played long ago that has left its memory (5,000 songs).

**Test:** `test_soundprint.NearestTest.test_other_editions_are_left_out_with_distinct_recordings`, `test_main_fetch_mix.FetchMixTest.test_fetches_mix_with_seed_first`

### F60 · A station turned off its checks while one ran never refilled again

Found on 2026-11-20 with F59. A check's result is applied only while the checks are on (`service.apply_radio_check`), and no refill starts while a result waits (`radio_check_busy`). Turned off ("Keep Radio on track", or Character and Intent off) while a check ran, the station played out its queue and ended with the player's stop.

Fixed in f0917d8 (2026-11-20): with the checks off, a result left over is dropped (`service.drop_check_left_over`); the change itself stops the check at its next step, and the station refills unchecked at once.

**Test:** `test_radio_mix_assist.RadioMixAssistTest.test_checks_turned_off_while_one_runs_let_the_station_refill`

### F59 · A playing favourite's changed setting could be lost

Found on 2026-11-20 while making a playing station follow its settings at once (the listener's wish: a change should apply without starting the station again). "Station settings..." saved the favourite and wrote its settings into the radio state; the service's tick, which loads that state at its start and saves it at its end, wrote its own copy back when the change came meanwhile, so the station played on with the old settings until it was started again (F61 is the same window for other writes).

Fixed in f0917d8 (2026-11-20): the tick reads a playing favourite's settings from the favourites file whenever it has changed (`service.follow_favourite_settings`), and applies them at once (`service.follow_station_settings`).

**Test:** `test_radio_favourites.FavouriteStationsTest.test_a_favourites_change_is_not_lost_when_a_tick_saves_the_state_meanwhile`, `test_radio_favourites.FavouriteStationsTest.test_a_playing_favourite_follows_a_changed_setting_at_once`

### F58 · A new station's checks waited for the old station's check

Found on 2026-11-20 by the listener: after a station seeded from "Mr. Bloe - Groovin' With Mr.Bloe" had played a while, a new station was started from another song in the playlist (Dunkelziffer - Keine Python), and the log went on with "Checks against the seed Mr. Bloe ...". The old station's seed was not active again: its refill check had started 30 s before the new station (22:32:08) and ran on in the background for 128 s, asking the AI in 4 batches, although its result was then dropped ("the check was made for an earlier station"). Only one check runs at a time (`service.RADIO_CHECK`), so the new station's start check began only after it, 100 s late (22:34:16). By then the first song was about to end, so the start check left the next song alone (`RADIO_START_KEEP_NEXT_SECONDS`): Donna Summer's "Love to Love You Baby", which it had found not to fit ("1975 commercial disco"), played anyway. The same happened when the radio ended during a check: it ran to its end.

Fixed in 8e70358 (2026-11-20): each tick asks a running check whose station has gone (another station plays, or the radio is off) to stop at its next step (`service.stop_stale_radio_check`), and logs that once; the AI request under way finishes first, so the wait is one request (about 10 to 20 s) instead of the whole check. The stopped check is logged as "check stopped after N s" and its result dropped as before.

**Test:** `test_radio_mix_assist.RadioMixAssistTest.test_a_check_for_an_earlier_station_stops_at_its_next_step`, `test_radio_mix_assist.RadioMixAssistTest.test_a_check_stops_when_the_radio_ends`, `test_radio_mix_assist.RadioMixAssistTest.test_the_playing_stations_check_goes_on`

### F57 · Four tests failed after the AI-requests change

Found on 2026-11-13 after `feature/ai-requests` was merged into `main` (1f3abd8, merge 332ee48): GitHub's test run failed, and the same four tests fail on 1f3abd8 alone, so the merge itself is not the cause. The code works as intended; the tests still expected what came before: the AI log's cost line now ends with the request's fingerprint, the station's start line names a model and effort for ratings and for checks, Settings > Advanced has four new settings (`mix_assist_rating_model`, `mix_assist_rating_effort`, `mix_assist_check_model`, `mix_assist_check_effort`), and these are read by name from `main.AI_PURPOSE_SETTINGS`, which the check for unused settings didn't see.

Fixed in 095aca8 (2026-11-13): the four tests follow the change; the check for unused settings counts the settings named in `AI_PURPOSE_SETTINGS`.

**Test:** `test_logs.AiLogTest.test_requests_and_answers_go_to_the_log_under_ai`, `test_packaging.SettingsXmlTest.test_every_declared_setting_is_used`, `test_radio_mode.StationStartDescriptionTest.test_with_ai_mix_assist_its_settings`, `test_settings_layout.LayoutTest.test_the_sound_engine_and_claude_code_are_advanced`

### F56 · A favourite lost its background when it was played again

Found on 2026-11-13 by the listener ("artwork for the radio station is not being generated"). A playing favourite keeps its station's newest collages (`main.keep_favourite_artwork`). A station draws its cover collage from 4 covers but its wide background only from 8, so for its first songs it has a cover and no background; saving that cover deleted all of the favourite's earlier pictures, its background too, and left the favourite pointing at the deleted file. So a favourite played again lost its background until 8 songs with readable covers had played, and the Radio screen showed the playing song's artist image instead. 5 of the 22 favourites pointed at a background that was gone.

Fixed in 040b22b (2026-11-13): a kind of picture not drawn this time keeps its earlier one. The backgrounds already lost stay lost until each favourite is played long enough again.

**Test:** `test_radio_favourites.FavouriteArtworkTest.test_a_favourite_keeps_its_wide_picture_while_the_station_has_only_a_cover`

### F55 · A station's collage waited for the next song when the playing song's cover wasn't read yet

Found on 2026-11-13 with F56. A station's collages are drawn when its playback history grows, from the covers Kodi can give as files (`main.cover_image_file`: its cached copy; a cover from the internet or embedded in the file is cached only once Kodi has shown it). The playing song's cover is often cached a moment after the song starts, after the service's tick tried. An attempt short of covers was never repeated for the same history, so the collage waited for the next song: on 2026-11-13 a station had 4 readable covers after its fifth song (one song has no cover at all) but got its first collage only after the sixth, 6 minutes later. Nothing was logged about attempts short of covers.

Fixed in 040b22b (2026-11-13): an attempt short of covers is repeated every 15 s, at most 4 times per song, and draws again only when more covers can be read; a collage drawn again under the same name is dropped from Kodi's picture cache. The radio log says how many covers of how many songs could be read and how many each collage needs.

**Test:** `test_radio_mode.StationArtworkTest.test_a_cover_read_after_the_song_started_is_taken_in_soon`, `test_a_collage_short_of_covers_is_tried_again_only_a_few_times`, `test_a_collage_drawn_again_with_more_covers_is_not_shown_from_kodis_cache`

### F54 · Every AI check failed with "No module named 'numpy'"

Seen by the listener on 2026-11-12: a station's "What it is about" stayed at "Not worked out yet". The log: "Radio mode: start check failed after 6 s" and "the checks check failed: No module named 'numpy'". Since F52's fix (54aab28, 2026-11-10) the AI checks read the sound engine's years (`soundprint/years.py`'s cache, `years.pickle`) in Kodi's own Python, where there is no numpy; the era hints added the same day (6682197) were kept in that cache as numpy arrays, so unpickling it failed. `years.load` caught only some errors, and the ImportError broke the units' resolution, so every check failed: a station's start check and refills, a mix's tidy-up. It struck once an Epoch search had made the cache; here the trial runs of 2026-11-10 had made it, so any station failed, whatever its perspective. Not caught by the tests, which run with numpy.

Fixed in 9d23fdc (2026-11-12): the hints are kept as tuples of ints (cache version 5, so an older cache is made anew by the next Epoch search), and `years.load` returns no years for a cache it can't read. Test: `test_soundprint_years.SongYearsTest.test_kodis_python_reads_the_kept_years_without_numpy` reads the cache in a Python without numpy (fails with the old code). On the PC, the old cache was moved aside (`years.pickle.with-numpy.bak` in the sound engine's folder) so the checks work again at once.

### F53 · The sound engine's years took a compilation dated song by song for one date

Found on 2026-11-10 by the listener's remark that compilation songs carry original dates from MusicBrainz, set through Picard. The years for Epoch's window (`soundprint/years.py`, first built the same day) took a song's album date before the song's own, so every song on a compilation dated song by song got the one date Kodi gives such an album (one of its songs'): "Welcome To Rock Heaven Vol. 32" made Dream Theater's "Pull Me Under" (1992) and A Flock of Seagulls' "I Ran" (1982) songs of 1978. The trust check (more than a third of late songs) then threw these compilations out as wrongly dated, so their songs had no year at all. 31,669 compilation songs in this library carry a date of their own that differs from the album's.

Fixed in 6682197 (2026-11-10): a compilation whose songs carry different dates is taken song by song (325 compilations, 36,474 songs), and the same song elsewhere takes the date too; dated songs went from 82,954 to 116,267.

### F52 · The AI's "compilation of" can come from a compilation dated wrongly

Found on 2026-11-10 while building Epoch's time window (concept_epoch.md, *The window built*). Some compilations are dated decades before their songs by their tags ("Welcome To Rock Heaven Vol. 32", a series of today, is dated 1978 and holds Dream Theater and Volbeat). The sound engine's years leave such compilations out (`soundprint.years.trusted_compilations`), but the AI's lines (F51, `mixassist.library.Library.song_years`) take the earliest compilation that holds a song, trusted or not, and say "compilation of 1978": the AI is told the song came out in 1978 or earlier. It knows Volbeat and Dream Theater, but not every band on such a series.

Fixed in 54aab28 (2026-11-10): the AI's lines take a compilation track's year from the sound engine's years where they are kept (`main.sound_engine_year`, reading `soundprint/years.py`'s cache; one rule for both: trusted compilations only, recordings matched by sound), and say "year unknown" when no compilation's date can be trusted; the look-up in Kodi's library stays for songs the sound engine doesn't know, or before its years are kept (they are made by the first search within a time). Epoch's rule tells the AI that a track it can't date is at most borderline.

### F51 · The AI sees a compilation's year as the song's year

Found on 2026-11-10 while working out the Epoch perspective (concept_epoch.md). The checks show the AI each track as "artist – title (album, year)" (`mixassist.checks.track_line`), and the year is Kodi's, which for a song on a compilation is the compilation's release year, not the song's. In this library 73,393 of 155,819 songs are on compilations, most of them dated in the 2000s to 2020s; of the 6,440 that can be matched by artist and title to the artist's own album, 3,125 carry a compilation year more than 3 years later than the album's. The rating takes the same year (`mixassist.library`, `mixassist.rating`). The AI knows the year of a well-known song anyway, but for a little-known one the wrong year can mislead whatever judges time: Cultural's era, the rating's sounding year, and Epoch, which would depend on it. Effect on verdicts not measured.

Fixed in 1d4caa8 (2026-11-10): a compilation track takes its year from the same song (artist and title) on the artist's own album in Kodi's library, the earliest one (`mixassist.library.Library.song_years`); without one, its year is left open and the AI is told the earliest compilation that has it, as "compilation of 1994" in the checks' lines (`checks.year_text`, explained in `TRACK_LINES_NOTE`) and as `compilation_year` in the rating's (the song came out then or earlier). Normal albums need nothing: Kodi's year of an album is already its original release (checked on Blood, Sweat & Tears, released 1969, original 1968: Kodi says 1968). A look-up takes about 0.2 s and is kept for the process (`KNOWN_YEARS`). On 40 random compilation songs of the real library: 4 got their own album's year (new musik "Living by Numbers" 1980, Fields of the Nephilim "Laura II" 1987), 35 a compilation's year, often an era's own compilation (1966, 1980, 1981, 1983, 1985), 1 nothing. Limits: an own album without its original date counts by its release (Meat Loaf "Bat Out of Hell" 2003); songs the library has only on compilations wait for MusicBrainz (concept_epoch.md). Ratings made before keep their values.

### F49 · Kodi crashed when "Generate mix from playing audio" started its mix

On 2026-11-01 at 13:40:28 Kodi crashed (dump `kodi_crashlog-21.3 Git_20251031-a3a448d26b-20261101-134028.dmp`) right after the mix of "Generate mix from playing audio" started to play: the log ends with the first song's "PAPlayer::PrepareStream - Ready". The action was started from a test (JSON-RPC `Addons.ExecuteAddon`, which Kodi ran as a folder request of the music window, as the add-on's menu runs it, F8), its confirmation dialog was answered, the mix came from the sound engine and the add-on cleared the playlist, played the mix and ended the playing station (F48). The stack isn't resolved yet (Kodi 21.3's symbols, see F14). It matches F14's pattern: slow work and a dialog inside a folder request, with Kodi's screen changing meanwhile. F14's next step applies: make the mix in a `RunPlugin` action, outside a listing.

Fixed in a062eba (2026-11-01): "Generate mix from playing audio" is an action now, not a folder (as Radio mode's entries are): Kodi runs it without waiting for a listing, so the dialog, the mix, its start and the switch to the new mix happen while no folder request is pending. What goes wrong is notified ("Mix failed: …", "Mix playback failed: …") instead of listed. Mix mode's Discovery entries, which also make a mix and switch screens, became actions too (F8). Tested in Kodi the same day (through JSON-RPC, with the analysis running): the entry is no folder, the dialog was answered after 10 s, the new mix played and its screen came; a second time the screen was changed five times (Mix mode in and out, the first screen's entries) while the mix was being made, and the new mix's screen came after it. Kodi kept running both times.

### F8 · Menu actions are folders but return no listing

In the main menu and the Discovery menu, these entries are added as folders, but their actions never call `endOfDirectory()`. They switch screens with `Container.Update(…,replace)` instead:

- **Generate mix from playing audio** (`generate_current_mix`, on success)
- **Start discovery mode**, **Skip to next discovery song**, **Stop discovery mode**, **Create mix from current discovery song** (`discovery_start`, `discovery_next`, `discovery_stop`, `discovery_mix_current`)

For **Settings** the same pattern produced `XFILE::CDirectory::GetDirectory - Error getting plugin://plugin.audio.musicip/?action=open_settings` in `kodi.log` (fixed in dd92060). For these entries no such error has been seen in `kodi.log` so far, likely because the screen switch cancels Kodi's pending folder request.

Fixed in a062eba (2026-11-01, with F49): these entries are actions now, not folders, so Kodi expects no listing from them; the folders left in the menus (Mix mode, Radio mode, Saved mixes) all end their listing.

**Test:** `test_main_plugin_routes.FolderEntriesTest.test_folder_entries_end_their_directory`, `test_the_menus_actions_are_not_folders`

### F50 · A song's old path spelling comes back in mixes, next to the song itself

Found on 2026-11-01 while testing Radio in Kodi: a station started from "Bonfire - Rock Me Now" began with that song twice, once as `d:\music\…` (Kodi's spelling) and once as `D:\music\…`; the same happened with "Bonfire - Never Mind". The sound engine's store holds both spellings of 19,970 songs (of 174,272 rows): F45 took each song over to Kodi's new spelling and left the old row in place for a later library sync. The old spelling has the same vector, so it is the seed's nearest song (similarity 1.0) and the near twin of every other such song; Kodi's library doesn't know it, so it has no artist or title, and neither the same-song rule nor the artist rule catch it; the add-on's own check for the seed (`prepend_seed_track`) and the station's songs (`normalize_track_identity`, the sound engine's `leave_out`) compare paths with case. So mixes and stations can play a song twice, the start check then takes one copy out (Station information: "removed Bonfire - Rock Me Now" while it stays), and a station's songs can come back under their other spelling. Fixed in c5ba28f (2026-11-01): the search takes a file once, whatever the case of its path (`soundprint.neighbours.file_key`; Windows' paths ignore case, so only there), never the seed's other spelling, and of two spellings the one Kodi knows (the other has no artist or title); both count under "the same song again". The songs a station leaves out are compared the same way. On the real library, the station's seed "Bonfire - Rock Me Now" now gives 75 songs with no spelling twice and none without artist and title (25 left out as the same song, 1.05 s). The old rows stay in the store; removing them is F36's library sync.

### F48 · A station didn't follow edits of its playlist, and a new playlist didn't always end it

Found on 2026-11-01 by the listener: a station's playlist of 5 songs, cut to 2 in Kodi's playlist, played its last song, and no songs were queued; the station stopped with the playlist (`player_stop`). The service decides on a refill from the station's own queue (`state["queue"]`), which still held the 5 songs: at the second, it counted 3 songs to come, no fewer than the refill threshold of 3. Looked at with the listener's rules for a playing station (Stop, a song played from the library, other media: each ends it), more turned up: a new playlist that still held one of the station's songs (the album of the playing song, a mix seeded from it with "Generate mix from playing audio") didn't end the station until a song of its own played, and until then the station could add its refills to it; the add-on's own mixes never ended a station; a video ended it only as a stop, after the grace of 3 s.

Fixed in 1dc04d5 (2026-11-01; tested in Kodi the same day: taking songs out, moving them, queuing a library song, playing an album, a mix, a video, a single file and Stop): each tick of a playing station reads Kodi's playlist (`Playlist.GetItems`, `service.follow_playlist_edits`). Songs taken out or moved: the queue becomes the playlist, so the next refill comes when the edited playlist runs low; the songs taken out stay seen, so they don't come back (the sound engine leaves them out, roadmap I34). Songs that aren't the station's (queued or played next from the library, a new playlist, a mix): the station ends (`songs_added`), its context may be tainted (the listener's decision), and Kodi plays on. A playlist without any of the station's songs is other playback, as before (`external_playback` when it plays). The add-on's own mixes end a playing station as they start (`mix_started`, `main.end_playing_station`); a video ends it at once (`other_media`). Station information's history says "You took 3 song(s) out of the playlist", with the songs; the radio log lists them, and the songs that ended a station.

### F47 · The sound engine's analysis ran at normal priority

Found on 2026-11-01 by the listener: the sound engine's processes ran at normal priority, although the analysis is meant to run at idle priority. `soundprint.analyse.lower_priority` called `SetPriorityClass(GetCurrentProcess(), IDLE)` through ctypes without declaring the types: ctypes returned the current-process handle (-1) as a 32-bit int and passed it back zero-extended, a handle that names no process, so the call failed, and the error was swallowed. The main process and its four workers ran at normal priority since the sound engine was built (2026-10-28); the environment's launcher (`Scripts\python.exe`, which starts the real interpreter as its child) was never lowered at all. The search for a mix and the set-up ran at normal priority by design.

Fixed in 5e8b9fd (2026-11-01): the add-on starts the analysis and the set-up with `IDLE_PRIORITY_CLASS` and a search with `BELOW_NORMAL_PRIORITY_CLASS` (ahead of the analysis, behind Kodi); Windows passes an idle or below-normal class on to every process started from there, the launcher, the interpreter and the workers (tested). `soundprint.state.lower_priority` passes a proper handle, also sets a very low I/O priority (`NtSetInformationProcess`, ProcessIoPriority, as psutil's ionice), runs in the analysis, its workers and the set-up, and says in the analysis log what it set ("idle CPU priority, very low I/O priority") or why it couldn't. On Linux and macOS it stays `nice 19`, which also lowers the I/O priority.

### F46 · The sound engine's analysis went on after Kodi had closed

Found on 2026-10-31 by the listener: after quitting Kodi, the analysis's Python processes (one main process and its workers, at idle priority) kept running until the analysis was done. This was by design until now: `soundprint.client.start_analysis` starts the analysis detached and breaks it away from Kodi's job object, so that Kodi neither waits for it nor kills it halfway, and the setting's help said it "goes on even when Kodi is closed". Nothing told the analysis that Kodi had gone.

Fixed in 9352fbd (2026-10-31): the add-on passes Kodi's process number (`--kodi-pid`; the add-on runs inside Kodi's process), and the analysis follows that process (`soundprint.state.Watched`, which on Windows holds a handle so the number can't pass to another process). Once Kodi has ended, the analysis stops the way the stop file stops it: after the songs in hand, with the store committed and the workers ended; its status says `"stopped_by": "kodi_closed"` and the log says so. Two minutes after Kodi's next start the service starts it again, as it does for an analysis that ended without finishing (killed, or the computer switched off); this is looked at once per start. An analysis stopped by hand waits for its usual time.

### F45 · The sound engine analyses a song again when only the case of its path changes

Found on 2026-10-31 by the listener: after about 10 new albums, the analysis took on 19,423 songs instead of about 80. The sound store (`soundprint/store.py`) keys a song by its path exactly as Kodi lists it, and `soundprint.analyse.plan` treats a path it doesn't know as a new song. Another add-on had started Kodi scans with lower-cased folders (`d:\music\#modernrock\`, from `os.path.normcase`; fixed there since). Kodi compares paths with case, so it moved about 16,000 songs of three genre folders (#modernrock, #hardrock, #metalcore_modern) to the `d:\` spelling and listed about 3,850 of them twice, under both spellings. For the sound engine every `d:\` path was new, although the file, its size and its change time were the same. The run started at 12:48 analyses them again (about 2 hours), and the old `D:\` rows stay in the store (F36): a song stored under both spellings has the same sound print twice and can come twice into a mix, since the `D:\` copy isn't found in Kodi's library for the "same song only once" rule.

Fixed in 6a1bde6 (2026-10-31): when a path is new but a stored path names the same file (equal under `os.path.normcase`, so differing only in case on Windows) with the same size, change time and analysis version, `soundprint.analyse.plan` takes its row over (`Store.take_over`) instead of analysing the file again; a failure is taken over too, unless failures are tried again. The analysis logs every song taken over and counts them in its first line and in the sound engine's status. The old spelling's row stays; removing it is F36's library sync.

### F44 · A favourite station played like an unknown one

Found on 2026-10-30 by the listener: a favourite station (saved on purpose, perhaps renamed) kept its name and settings, but at every start its Station information said what it is about was "Not worked out yet", and its first check asked the AI to describe the picked song again, as for a station never heard before. The favourite had saved that description (`intent` in `radio_favourites.json`) since 2026-10-17, but only its own information window used it.

Fixed in f0a1617 (2026-10-30): a favourite starts with its saved description (`intent` and `saved_intent` in the station's state), Station information shows it from the start ("The picked song, as saved with the favourite"), and its first check judges the songs against it instead of describing the song again (`intent` through `check_radio_start`, `check_radio_refill` and `choose_additions`). Choosing another perspective for the favourite drops the description, which came from the old one. A favourite saved without a description is described by the AI as before.

### F43 · A test wrote its Windows paths with stray escape sequences

Found on 2026-10-30: `test_main_root_status.RootStatusTest.test_album_and_year_follow_the_song` wrote `"D:\air.mp3"`, `"D:\moby.mp3"` and `"D:\other.mp3"` with single backslashes, so Python read `\a` as the bell character and warned about `\m` and `\o` (SyntaxWarning, shown once the test file is compiled anew). The test still passed, since the same strings were used on both sides, but its paths were not the Windows paths it meant.

Fixed on 2026-10-30 on `feature/mix-mode` (ef4b684): the paths are written `"D:\\air.mp3"` etc.

### F42 · An edited mix no longer counted as playing

Found on 2026-10-30 by the listener, on `feature/mix-mode` (the first screen shows the playing mix): after "More like this" on a song of the playing current mix, "Current mix" left the first screen for Mix mode, although the mix still played. `playing_mix_cache_path()` took a mix as playing only when Kodi's music playlist was exactly its songs, but "More like this", "Less like this" and "Remove from mix" change the mix and not the playlist, and a tidy-up leaves the playing song and the next one in it. A mix whose listing Kodi queued (a song of the listing played) never matched either: the playlist then holds the listing's `plugin://...?action=play_track&path=...` entries, not the files. The same test chose the background of the add-on's screens while a mix plays.

Fixed on 2026-10-30 on `feature/mix-mode` (28dc2c4): a mix plays when at least 80 % of the playlist's songs are in it and at least 50 % of its songs are in the playlist (one library song that is also in a mix is not that mix); the listing's entries count as their songs; the current mix wins a tie with a saved mix of the same songs; while the radio or Discovery runs, the playlist is theirs. **Tests:** `test_main_current_mix.WhatPlaysTest` (`test_an_edited_mix_still_plays`, `test_the_listing_queued_by_kodi_is_the_mix`, `test_a_library_song_that_is_in_a_mix_is_not_the_mix`, `test_a_station_with_the_mix_s_songs_is_the_station`)

### F41 · The tests failed on GitHub

Found on 2026-10-29, at the first push since 2026-10-14 (main had been local for 96 commits, the work on `ai-mix-assist` for 257). On GitHub's runners (Windows, Python 3.8 and 3.x), 27 tests failed: Pillow and numpy were not installed there (the collages, charts and favourite numbers are drawn with Pillow, which Kodi's own Python has; the sound engine's tests need numpy), `test_mixassist_usage` used a dict union (`|`, Python 3.9), which Kodi's Python 3.8 doesn't know, and once Pillow was there, `test_the_number_is_drawn_into_the_artwork` measured the favourite number's brightness by its brightest pixel, which JPEG lifts to 167 instead of 153 with the runner's fonts. Locally every test had passed.

Fixed on 2026-10-29: the workflow installs Pillow and numpy (9e23ef4), the test builds its dict without `|` (8737555), and the number's brightness is its typical pixel (c8977b4). Both runs pass since. The add-on's own code had no Python 3.9 feature: the 3.8 run passes in full.

### F40 · AI Mix Assist's profile check is measured against the candidate list itself

Found on 2026-10-29 while widening the sound engine's variety, so that loose mixes cross genres and AI Mix Assist keeps them consistent. `assist.analyze` scales every dimension by the spread of the list it checks (`fit.mix_spreads`) and calls a track off when its misfit is more than 1.2 × the list's median misfit. So the looser the list, the more of it passes than its distance from the seed warrants. Only the second rule (a single dimension off by 5 points or 25 years) is absolute. On mixes of 25 from the whole library (`tools/style_pilot/data/variety_2026-10-29/variety_scale.txt`; the seeds Kraftwerk, Holdsworth, Machacek), 59 / 75 / 70% pass at variety 0 and 34 / 44 / 29% at variety 9. On a fixed scale taken from the seed's 35 nearest songs, 59 / 56 / 30% fit at variety 0 and 19 / 30 / 24% at variety 9. Within a rank band the gap is larger: of the songs ranked 3,000 to 10,000 for Allan Holdsworth, 24% fit on the fixed scale and 46% on their own (`variety_survey.txt`).

This was calibrated on MusicIP's mixes, which are close to their seed anyway. With loose candidate lists, the profile check gets more lenient just when it should hold the mix together, and more of the consistency rests on the AI's verdict. Fixed on 2026-10-29 (6bab5b8, tests dcd5f64): Character, as the profile check is called now, is measured on a fixed scale for each seed: the spreads and the typical misfit of its nearest 120 songs by sound that have a rating (at most 35 units, `main.character_reference`, `mixassist.assist.character_scale`), the same scale the measurements above call fixed. With fewer than 5 rated songs near the seed it falls back to the list's own scale, and the AI log says which one was used.

### F39 · The service ignored settings changed while Kodi runs

Found on 2026-10-29: the user chose the sound engine in the settings after Kodi had started, with MusicIP shut down. Radio's first songs came from the sound engine (the plugin reads the settings anew on every call), but the service's start check and every refill still asked MusicIP, failed ("Could not reach MusicIP server"), and the station ran dry after one song; the service also tried MusicIP's library reload. Kodi gives every `xbmcaddon.Addon` its own copy of the settings, read when it is made, and the service made its copies once at start: its own `ADDON`, the plugin module's (loaded by the service) and the logging switches' (`logs.ADDON`). So any setting changed while Kodi runs (logging switches, intervals, AI Mix Assist settings, the engine) reached the service only after a restart.

Fixed on 2026-10-29 (c4a98e7, tests 07c49c5): `ServiceMonitor.onSettingsChanged` calls `service.reload_settings()`, which makes all three anew and logs "Settings changed: the service reads them again. Mixes come from … (before: …)" and the logging switches.

**Test:** `test_soundprint_client.SettingsChangeTest.test_the_service_reads_changed_settings_again`

### F38 · The AI judge turned down little-known music for an intent it read from a guessed description

Found by the user on 2026-10-29 in the sound engine pilot (Kraftwerk "Vitamin", Emotional). The rating guesses a description for music it doesn't know (familiarity 0), from the names, the album and the genre, and the judge took such guesses as fact. It turned down three little-known 80s synth tracks for their intent: Satellite & Atom Cristal "Boulevard Circulaire" (outlier, "eighties synthpop going for pop appeal"), Tara Cross "City Limit" (borderline, "leans toward pop mood over concept") and Paul Nagle "Journey" (borderline, "more style exercise than statement"). The user hears all three as fitting. An intent can't be told from names; only the fourth, Im Namen des Volkes "Haushaltsmaschine" (borderline, retro Kraftwerk/DAF homage), was turned down for a reason the user shares (X or b), though for its style rather than its emotion.

Fixed on 2026-10-29 (c4a98e7, tests 07c49c5): `checks.track_line` marks lines of music the rating didn't know with "(little known)", and the note every check prompt ends with says such a description is a guess; the judge is not to turn such a track down only because the guess suggests another intent (pop appeal, nostalgia, pastiche, a use), only when what is known clearly clashes. On the pilot's 5 lists (175 verdicts) the little-known units went from 16 fits / 19 borderline / 14 outliers to 32 / 9 / 8, the others from 44 / 38 / 44 to 48 / 45 / 33 (the judge's run-to-run variance is of that size). All four tracks above now fit, Haushaltsmaschine included, which the user would turn down. Little-known tracks that clearly clash stay out, for example J. P. & Company's boogie soul and a smooth-jazz cover of "Aja" on the Machacek lists. Still to check by ear: whether the rule now lets in too much (`tools/style_pilot/data/soundprint_pilot_2026-10-29/compare_little_known.txt`).

**Test:** `test_mixassist_tidy_up.ChecksTest.test_music_the_rating_did_not_know_is_marked_as_little_known`

### F37 · The sound engine's analysis couldn't read 68 songs

The first full analysis (2026-10-28, 152,975 songs) failed on 68 files that Kodi plays:

- 44 MP3s inside a WAV file with an ID3 tag in front, and 5 Musepack files (`.mpc`) with an ID3 tag in front: FFmpeg doesn't look for the RIFF or Musepack header behind the tag (`InvalidDataError`);
- 6 MP3s with an ID3 tag over 1 MB (a large cover): FFmpeg found no audio in them (`InvalidDataError`, once `IndexError`);
- 12 damaged MP3s (from 1 to 1,663 damaged packets): a false frame start in the damage decodes as a frame of another sample rate or channel layout, and the resampler refuses it (`ValueError: Frame does not match AudioResampler setup`).

Fixed in dfd4698 (2026-10-28) in `soundprint/audio.py`: a file FFmpeg finds no audio in is opened again from where its ID3 tag ends (`opened`, `tag_end`, `FileFrom`), and frames of another sample rate or layout than the song's are left out. Songs that failed stay failed until their file changes, so `python -m soundprint analyse --retry-failed` analyses them again; that run read all 68 (62 by seeking, 6 whole). The damaged-frame rule was checked on the 12 files, not by a test.

**Test:** `test_soundprint.TagTest`, `test_soundprint.DecodingTest.test_a_wave_file_behind_an_id3_tag_is_read_after_the_tag`, `test_soundprint.PlanTest.test_songs_that_failed_before_are_analysed_again_when_asked`

### F35 · Radio gives the AI's "fits" reason for songs the profile check turned down

Seen on 2026-10-25 in the log of "Cold Precision Electro" (Emotional). A song is added only when both signals say it fits (`assist.passes`). When the AI says "fits" but the profile check doesn't, `choose_additions` records the AI's reason in `not_fitting`, so the Radio log shows `doesn't fit: 'Jeff Mills - DNA': Stripped hypnotic techno, machine precision and repetition`, which reads like a fit. The `[ai]` trace has the real cause ("clearly off in production"), the Radio lines don't. The station's memory of turned-down songs also keeps these songs, so they are not checked again while it plays, even if the station drifts towards them.

In that session the profile check overruled 5 of the AI's 14 fits, all for one dimension clearly off in production (the single-dimension rule): Cinephile "One", Human League "All I Ever Wanted (Minimal Demo)", Symboter "Silent Storm", Jeff Mills "DNA" and "Solid Sleep". Emotional's prompt says production doesn't matter unless it carries the statement; the profile check weighed it the same for every perspective.

Fixed in 476c940 (2026-10-25): `assist.turned_down_reason` gives the profile's reason when the AI would have taken the song ("the AI says it fits, but its profile is clearly off in production (production: natural vs. glossy; …)"), in the Radio log, the trace and the station's skipped songs. Emotional leaves production out of the profile check (`assist.PROFILE_LEAVES_OUT`); replayed on that session, 3 of the 5 songs pass (see `concept_ai_mix_assist.md`, *Emotional leaves production out of the profile check*).

**Test:** `test_mixassist_tidy_up.AssistTest.test_a_song_the_ai_would_take_is_turned_down_with_the_profiles_reason`, `test_mixassist_tidy_up.AssistTest.test_emotional_leaves_production_out_of_the_profile`

### F34 · A station whose first MusicIP list mostly doesn't fit runs dry

Seen by the user on 2026-10-24 with the favourite "Cold Precision Electro" (seed: Kraftwerk, "Vitamin"; drift "Stay close to the picked song"). The refill checks chose 0 of 6 songs three times in a row. MusicIP's list for "Vitamin" is mostly lounge, nu-jazz and downtempo (Thievery Corporation, dZihan & Kamien, Beanfield), which every perspective rejects. The AI accepted 2 of 144 candidates with Mixed (Close), 19 of 216 with Cultural (Close) and 9 of 216 with Emotional (5 of 72 at Close, 4 of 144 at Balanced). The checks were counted with the AI log; the perspective is not the cause.

Two things in the search make it worse:

- **Balanced examines fewer songs than Close.** `RADIO_CHECK_BATCHES` gives Focused 6 batches of 18, Close 4 and Balanced 2, because a stricter station needs more to choose from. When the list is mostly misfits, a station set to Balanced examines 36 songs and finds nothing, where the same station at Close examines 72.
- **The check stays on the first list.** `radio_more_candidates` brings MusicIP's lists for the songs that fit only when the first list runs out. That list has more than 70 candidates, so the batch limit always ends the check first ("2 batch(es) and 1 list(s)"). The songs that did fit, for example Fred und Luna's "Monotonikum", would seed better lists. With "Stay close", every refill asks MusicIP about "Vitamin" again and gets much the same list.

The same misfits were also judged again and again: that evening, 797 rejections were of only 534 different songs (Jazz Liberatorz' "Always Something" 7 times). Since 2026-10-24 a playing station remembers the songs its checks turned down and leaves them out of later checks, so a check reaches new songs sooner (see `concept_radio_mode.md`).

Still open: move on to the next list when a batch brings almost nothing (for example 0 or 1 of 18), and give a check that keeps choosing too little more batches. Not decided yet.

On 2026-10-25, with Emotional from the artist's side, the same station got 7 songs from 4 checks (2, 1, 1 and 3 of about 70 examined each, always from 1 list). The user reproduced the thin suggestions in MusicIP itself, and added compilations and fringe music to the library in the hope of better lists. A second limit showed in that log: see F35. MusicIP was then scanning the new folders, so later lists for this seed may differ; the counts above are from before.

Closed on 2026-10-31: obsolete. Since 3fe67a0 (2026-10-29) the sound engine makes the lists instead of MusicIP. For "Vitamin" about a third of its nearest songs fit (pilot of 2026-10-29: 31 % with Emotional, MusicIP 11 %), and a station that stays close draws its lists at variety 2 or more, so they don't repeat. The rule that was still open (move on to the next list when a batch brings almost nothing) is kept as an idea: [roadmap.md](roadmap.md), I32.

### F32 · A favourite station's artwork could stay without its number

Found by the user on 2026-10-24: station 10's artwork had no number. While it played on 2026-10-23, the background service was still running the add-on code from before favourites had numbers (the service loads `main.py` once, at Kodi's start) and saved the station's newest collage without the number. The check for artwork to (re)draw only compared the stored look of the number (`artwork_mark`), which that save had left in place, so the unnumbered picture was taken as done.

Fixed on 2026-10-24: a favourite's picture counts as numbered only when its original (without the number) is the one saved with it (`plain_favourite_artwork_path`); any other picture gets the number on the next load. Station 10 was redrawn that way.

**Test:** `test_radio_favourites.FavouriteNumberTest.test_artwork_saved_without_the_number_by_older_code_gets_it`

### F31 · MusicIP doesn't notice changed tags

Reported by the user on 2026-10-22: MusicIP's library reload (`/server/reload`, run by the service every 8 hours and after Kodi's music library scan) takes in new files, but it doesn't notice changed tags in files it already knows, even when the file's date has changed. MusicIP then keeps a song's old artist, album, title and genre while Kodi's library has the new ones.

Why it matters: good tags make good mixes. MusicIP uses its own copy of the tags, for example for "no artist repeat within N tracks" and for its filters, while the add-on and AI Mix Assist read Kodi's tags (labels, genre hints for the AI's ratings). Songs whose tags were corrected stay wrong on MusicIP's side, and the two libraries drift apart.

Not solved. Still to find out: whether MusicIP can be made to read a file's tags again (an API call, a setting, or removing the song from its library and taking it in again), and how the add-on could find the songs whose tags changed (for example Kodi's library dates against the time of the last reload). Taking in a song takes MusicIP minutes, one song at a time, so any fix has to touch only the changed songs and wait while Radio or Discovery plays.

Closed on 2026-10-31: obsolete. Since 3fe67a0 (2026-10-29) MusicIP no longer makes mixes. The sound engine reads no tags (the add-on takes artist, album and title from Kodi's library), and a file whose tags change gets a new size or change time, so it is analysed again.

### F30 · Tests wrote a usage.db into the working directory

Found on 2026-10-22: after a full test run from `tests/`, an untracked `tests/profile/addon_data/plugin.audio.musicip/mixassist/usage.db` appeared (from the repository root it lands in `profile/`, which `.gitignore` had been hiding). The mixassist tests report usage events (`mixassist.usage.emit`) while no test Kodi is set up; importing `main.py` had registered its sink, and the fake Kodi then translated `special://profile` with an empty root, into a relative path.

Fixed in the test fakes: `fake_kodi` refuses `special://` paths outside a test's Kodi, so such events are dropped (`emit` never fails the work it reports).

### F29 · "Settings" on the first screen has "Play" in its context menu

Found by the user on 2026-10-21: the context menu of "Settings" shows Play, Play using..., Play next, Queue item, Information and Add to favourites, like a song; the other entries of the first screen (folders) show only "Add to favourites". Kodi gives every entry that is not a folder its play entries, and an add-on can't remove Kodi's entries (only add its own).

"Settings" is an action, not a folder, since dd92060 (2026-10-10): as a folder Kodi expected a listing from it, logged an error, and the Back key could open the settings again. Options looked at on 2026-10-21: a folder again (brings those problems back), or taking "Settings" off the first screen (the add-on's settings stay reachable through Kodi's add-on menu). Kept as it is for now.

Closed on 2026-10-31 as won't fix, with the listener: Kodi adds these entries to every entry that is not a folder, and the add-on can't remove them; both ways out are worse (see above).

### F28 · Saved mixes had "Information" twice in the context menu

Found by the user on 2026-10-20: since saved mixes are listed as albums (2026-10-19), their context menu showed "Information" twice: the add-on's own (the mix information) and Kodi's. Kodi adds its "Information" to every entry whose music tag is a song, an album, an artist or "music" (`CMusicInfoBase`), and it takes an entry with an artist for a song (`ListItem.DBType` "song"), whatever the add-on sets. With the song type came the song context items too, this add-on's "Create MusicIP mix" and "Start MusicIP radio" among them, on every menu entry and saved mix. Checked in the running Kodi with test entries: only entries without artist and without media type have an empty type, and get none.

Fixed in 3939672 (2026-10-20): menu entries and saved mixes have no artist and no media type; their second lines come from the album field (label2 mask `%B`, see F27). Two earlier attempts did not work: d8c68e0 dropped the media type "album" (Kodi then saw a song), 3cbf077 set the media type "music" (which has its own "Information").

### F27 · The add-on's second texts (Label2) were never shown

Found by the user on 2026-10-19: the first screen's Discovery and Radio entries showed "Folder" under their names instead of what they were doing. Kodi rewrites the Label2 of every add-on entry from the listing's label masks; without a sort method of the add-on's own, folders get none and files their duration. So every `setLabel2()` of the add-on was lost: the first screen's status texts, the saved mixes' seed song, a missing track's "Missing file", the tracks' origins. Arctic Fuse then shows a fallback ("Folder"). Checked in the running Kodi with a test listing: the Label2 stayed empty with the default masks and with `%h`.

Fixed in 43212c9 (2026-10-19): listings with second lines (the first screen, the saved mixes of a date) put them in the entries' artist field as well and ask for `%A` as the second label (`keep_second_lines()`), so skins that show the artist (Arctic Fuse) and skins that show Label2 both show them. A track's origin is shown after its name (a file's second label stays its duration). Still to be seen in Kodi.

### F26 · Drawing a mix's collage could delete another mix's collage

Found on 2026-10-19 while adding the fanart collage: `make_mix_collage()` removed the mix's older collages by the beginning of their file name. Mix files can be named `mix_<id>.m3u` and `mix_<id>_<time>.m3u`, so the first mix's name begins the second's, and drawing its collage deleted the other's. The service then drew that one again, and so on.

Fixed in c6d690b (2026-10-19), before it reached a user: older collages are matched by their exact name (`<mix>_<12 hex digits>[_fanart].jpg`). `test_main_mix_album.MixCollageTest.test_another_mixs_collages_are_left_alone` covers it.

### F25 · A redraw after "Refresh mix" asked for a new mix again

Found on 2026-10-18 while changing new mixes to the current mix. "Refresh mix" opens the mix with a URL that has `refresh=1`, and that URL stays the folder's URL. Kodi runs it again whenever the folder is redrawn: `Container.Refresh` after "Check consistency", or the service's redraw once background metadata has been looked up (`Container.Update(<folder>,replace)`), which often follows right after a new mix. Each redraw showed the generate dialog again and, when confirmed, made yet another mix. With the current mix the redraw could also fail: refreshing a current mix that wasn't saved deletes it, and the redraw then opened the deleted mix ("No stored mix found").

Fixed in 789eced (2026-10-18): the current mix remembers the nonce of the "Refresh mix" URL that made it, and a redraw with that nonce shows that mix. **Test:** `test_main_current_mix.RefreshRedrawTest`

### F24 · Redrawing the Radio and Discovery screens moved the focus to the first entry

Found by the user on 2026-10-18: while scanning, the Radio screen is redrawn with every snippet (F20), and the focus jumped back to the first entry each time, for example from "Skip station" to "Pick this station". Two causes: every entry's URL carried a new nonce on each redraw, so Kodi couldn't find the focused entry again, and the service redrew with `Container.Update(...,replace)`, which starts the screen afresh.

Fixed in af61f96 on `main`, 126d927 on `ai-mix-assist` (2026-10-18): the entries of both screens have the same URL on every redraw, and the service redraws with `Container.Refresh`, which keeps the focused entry. `test_radio_mode.RadioMenuTest` and `test_main_discovery.DiscoveryMenuFocusTest` check the stable URLs; that Kodi then keeps the focus is Kodi's behaviour and needs a look in Kodi.

### F23 · The information window left two errors in Kodi's log

Found in the log on 2026-10-18: each time the information window opened, Kodi logged "Control 201 in window 13000 has been asked to focus, but it can't" (the first tab was hidden until the window's properties were set, so the window opened without focus), and some 10 to 40 seconds after it closed, "EXCEPTION: Window id does not exist" (a focus change reported while the window closed reached a window that was gone).

Fixed in e1321be (2026-10-18): the first tab is always shown, and focus changes on a closing window are ignored. `test_main_plugin_routes.MixInfoTest` covers both.

### F22 · Radio asked a failing MusicIP every minute, silently

Found on 2026-10-18 from the log: MusicIP answered every mix with HTTP 500 ("MusicIP API error - invalid request or internal error"), for every song, while it still knew the songs (`/api/getSong` worked). A restart of the MusicIP server is the remedy; the add-on can't repair it. But the station asked again every minute, each time with a server reload, and nothing told the listener; the station would simply have run dry.

Fixed in e1321be (2026-10-18): a refill whose song fails tries the song before it, without another reload (a single song may be the problem). When that fails too, the station waits 1, 2, 4, 8, then 10 minutes between tries, shows one notification ("MusicIP can't make mixes right now ... restart the MusicIP server") and records the outage, and MusicIP's return, in "Station information". `test_radio_mode.StationTest` covers it.

### F21 · Estuary's Noto Sans draws broken glyphs in Pillow

Found on 2026-10-17 while building the information window: text drawn into the charts with Estuary's `NotoSans-Regular.ttf` came out with parts of the glyphs missing ("Polished" looked like "Folished", 9 like a reversed c), in Pillow 12 (FreeType 2.14) as well, with both layout engines. Kodi itself draws the font correctly. Kodi's own `media/Fonts/arial.ttf` (DejaVu Sans), which every Kodi installation has, draws correctly.

Avoided in e566303 (2026-10-17), before it reached a user: the charts use `special://xbmc/media/Fonts/arial.ttf`.

Not enough, found by the user on 2026-10-21: the Radio screen's own actions (Skip station, Pick this station, ...) still redrew it with `Container.Update` and a new URL, so after every skip the focus was back on the first entry. Fixed in b353f8e (2026-10-21): on the Radio screen itself they refresh it (`replace_with_radio_mode_menu()`). The Discovery screen's actions are folders (F8) and still jump to the first entry.

### F20 · The Radio screen kept the first snippet's title while scanning

Found by the user on 2026-10-17: while scanning, the Radio screen's title ("Radio: scanning - <song>") showed the first snippet correctly but was not updated when the next snippet started. The screen was only rebuilt after an action on it.

Fixed in a03ba20 (2026-10-17): the service requests a redraw whenever the snippet changes, if the Radio screen is open. `test_radio_mode.TuningTest.test_the_radio_screen_follows_the_snippets` covers it.

### F19 · AI Mix Assist judged replacement candidates several times

Found by the user on 2026-10-17: tidying up a new 40-track mix showed "asking the AI about 300 tracks". The mix had 7 gaps; gaps that share a submix seed share one larger submix (F16), but the shared list was added to the round's candidates once per gap. Rating was not affected (each album is rated once), but the AI's judging call got the same tracks two or three times: slower and costlier, with the same result.

Fixed in 982a7a6 (2026-10-17): the candidates are deduplicated. `test_mixassist_tidy_up.AssistTest.test_gaps_sharing_a_submix_seed_share_one_larger_submix` counts the tracks the AI judges.

### F18 · Radio songs were labelled "(Unknown Artist)"

Found by the user on 2026-10-15: a new station's playlist showed many songs as "(Unknown Artist) - <file name>". Starting a station and topping it up built the labels from the metadata cache only (`allow_live_lookup=False`), and a station's songs are mostly new to that cache. A Radio test even expected the unknown artist.

Fixed in b71f766 (2026-10-15): both look the songs up in the Kodi library. `test_radio_mode.StationTest.test_songs_are_labelled_with_their_artists` and `StartRadioTest.test_labels_have_no_numbers_and_no_snippet_title` cover it.

### F16 · AI Mix Assist left new mixes shorter than requested

Found by the user on 2026-10-15: two new 40-track mixes ended with 36 tracks after AI Mix Assist (4 replaced, 4 removed). The log showed why: gaps that shared a submix seed fetched the same 15 tracks again and competed for them, and the fallback asked the master seed for 45 tracks, most of which were already in the mix.

Fixed in 26ae462 (2026-10-15): gaps sharing a submix seed share one submix, every request asks MusicIP for 75 tracks and keeps the closest new ones, a gap may use any candidate of its round, and gaps still open get a second round of submixes from other clearly fitting tracks. `test_mixassist_tidy_up.AssistTest.test_gaps_sharing_a_submix_seed_share_one_larger_submix` and `test_open_gaps_get_submixes_from_other_fitting_tracks` cover it.

### F15 · Esc in "Edit what this mix is about" changed the intent

Found by the user on 2026-10-15: closing the editor with Esc showed "Saved. Tidy up the mix to apply it." `Dialog().input()` returns "" when cancelled, which the editor took as "go back to the AI's statement".

Fixed in 26ae462 (2026-10-15) with the keyboard dialog, as for F2. `test_main_mix_assist.EditIntentTest` covers it.

### F14 · Kodi crashes while a mix listing is being built

Kodi crashed (access violation) twice while the add-on was building a folder listing:

- 2026-10-15, right after a new mix was generated inside the mix listing (`browse_mix`): in `xbmcplugin.addDirectoryItem()` → `CPluginDirectory::AddItem` → `CFileItemList::Add`, while copying a song's music tag.
- 2026-10-11: in `xbmcplugin.setPluginCategory()` → `CPluginDirectory::SetProperty`, the first call of a listing.

- 2026-10-17, opening a stored mix (`browse_mix`, "Loaded stored mix from cache"), about 0.1 s into adding its tracks: again in `xbmcplugin.addDirectoryItem()` → `CPluginDirectory::AddItem` → `CFileItemList::Add`, this time while inserting into the list's lookup map. No mix was being generated, so the listing itself was fast.

- 2026-10-25, during Radio playback: `kodi.old.log` ends at 09:58:18, right after a song change ("now playing 'Extrawelt - Zu Fuss'", no check running, no listing being built). Kodi left no crash dump this time, so the cause is unknown and may not be this pattern.

All three stacks were resolved with Kodi 21.3's debug symbols (`kodi-21.3-Omega-x64.pdb` from mirrors.kodi.tv matches the installed build). In all cases Kodi's object for the pending folder request was no longer valid when the add-on called into it. This happens when Kodi gives up a folder request while the add-on is still working on it, for example when the screen changes (`Container.Update`, `Container.Refresh`, Back) during a slow listing. Generating a mix inside a listing takes several seconds (MusicIP reload, the confirmation dialog, the mix itself), which leaves a wide window. F8 is the same pattern from the other side: actions run as folder requests that switch screens instead of returning a listing.

The add-on can't check whether Kodi still waits for a listing. The 2026-10-17 crash shows that a slow listing is not required: the add-on adds tracks one call at a time (40 calls for a 40-track mix), and the crash hits during that loop. Adding all items in one call (`xbmcplugin.addDirectoryItems`) would shrink that window to a single call. A likely fix is to stop doing slow work and dialogs inside folder requests: generate mixes in a `RunPlugin` action, then show the stored mix with `Container.Update`, whose listing is fast.

Mitigated in 6f6ba14 (2026-10-17), not fixed (the fault is in Kodi): listings are handed to Kodi in one call (`addDirectoryItems`), and screen redraws from the background (the service, AI Mix Assist's tidy-up) wait while Kodi is loading a list (`Container.IsUpdating`, busy dialog). If it happens again, the next step is the one above: generate mixes outside a listing.

Step taken in a062eba (2026-11-01) after F49: the menus' entries that make a mix or switch screens are actions, not folders (F8). A mix's refresh still makes its new mix inside the listing (`browse_mix`).

Closed on 2026-10-31: not seen again. The last crash dump Kodi wrote is from 2026-10-18 12:06, a day after the mitigation (its stack was not resolved); the end of 2026-10-25 left none, and Kodi hasn't crashed in the 13 days since. Since 2026-10-29 mixes come from the sound engine (about a second) instead of MusicIP, so listings that make a mix are shorter still. If it happens again, open a new finding and take the next step above.

### F13 · Saved mixes had two context menu entries for the same information

The context menu of a saved mix listed both **Information** and **Show mix information**, which ran the same action. Found by the user on 2026-10-15.

Fixed in 10fd43d (2026-10-15): only **Information** is left. `test_main_plugin_routes` checks the menu.

### F2 · Cancelling the filter input clears the mix filter

In the generate-mix dialog, `edit_mix_generation_parameter()` in `main.py` only ignored `None` from `Dialog().input()`. Kodi returns `""` when that dialog is cancelled, so cancelling replaced the filter with an empty one.

Fixed in 10fd43d (2026-10-15): text input uses Kodi's keyboard dialog (`xbmc.Keyboard`), whose `isConfirmed()` tells "cancelled" apart from "cleared on purpose", so no extra "Clear filter" choice is needed. `test_main_mix_parameters.ConfirmMixGenerationDialogTest.test_cancelling_the_filter_input_keeps_the_filter` and `test_the_filter_can_be_cleared` cover it.

### F12 · Seeds with characters outside ISO-8859-1 couldn't be mixed

`build_musicip_parameter_query()` in `main.py` percent-encoded the seed path as ISO-8859-1 with `errors="replace"`. The MusicIP server on Windows expects the Windows code page (cp1252), which also contains characters that ISO-8859-1 lacks, such as œ, Š, ’, “ ”, –, … and €. For a seed whose path contained one of them, the add-on sent `?` instead, and MusicIP answered HTTP 500, so no mix could be created from that track. Found on 2026-10-13 during the style pilot's replacement dry run, with `Jazz Liberatorz – Clin d'œil` (ISO-8859-1 and UTF-8: HTTP 500; cp1252: a mix).

The seed is now encoded as cp1252. MusicIP's responses were never affected.

Fixed in 351c23a (2026-10-13). `test_main_mix_parameters.ParameterQueryTest.test_seed_outside_latin_1_is_encoded_as_cp1252` covers it; the fake MusicIP server decodes the seed as cp1252, like the real one.

### F6 · The service's Discovery commands were never sent

The service still read and handled `start`, `stop` and `next` commands from `discovery_mode_command.json`, but nothing wrote that file any more: the plugin starts, stops and skips Discovery mode directly, and the service runs it through the shared state file. Inside that dead code, the branch that would adopt an already-started playlist could never run.

The command channel is removed: the command handling in `run_discovery_tick()`, `read_discovery_command()`, `command_is_stale_for_state()`, `start_discovery_playlist()`, `discovery_command_path()` in both modules, and the startup step that deleted a stale command file. A leftover command file from an older version is ignored.

Fixed in bf07e7c (2026-10-11). Service tests now start Discovery mode through the plugin; `test_service_discovery.LeftoverCommandFileTest` covers the leftover file.

### F10 · A music source that was never scanned counted as part of the library

Kodi lists every configured music source, including sources that were never scanned into the library, and "Update library" does not cover those. The disk search skipped all configured sources, so a file moved into a never-scanned source was not reported, and repair readiness said "ready" although the file could never reach the library. Seen on 2026-10-10 with `#jazz_fusion_progressive`, `#jazz_general` and `#jazz_nordic_ambient`; the fixed search finds 31 of the 34 missing files there.

A source now counts as part of the library only if the library holds songs below it. The search walks the other sources like any folder. A missing file found in a never-scanned source triggers a notification naming the source, and readiness becomes **Scan music source before repair**, which asks whether to scan the source and starts the scan. Readiness checks the source live, so it clears once the source has library songs.

Fixed in e4d1501 (2026-10-10). Covered by `test_repair_sources.UnscannedSourceTest`.

### F9 · Repair readiness could stay blocked although the library was up to date

Readiness used to compare Kodi's library timestamps with the latest time the add-on detected a missing track. When the library was updated before the check noticed, later scans changed nothing, the timestamps never moved, and repair stayed blocked. On 2026-10-10 this blocked 18 mixes after three library scans.

Readiness now asks the Kodi library about each missing file (`evaluate_repair_readiness()` in `main.py`, also used by the service). Repair is ready once the library no longer lists any of them. If it still lists some, **Update library before repair** names them, and repair is not offered if the library cannot be queried. Timestamps are no longer used. The concept doc and the readiness flow diagram describe the new rule.

Fixed in 7de4f3b (2026-10-10). Covered by `test_main_saved_mixes.RepairReadinessDeadlockTest` and `RepairReadinessTest`.

### F7 · The service start message showed the add-on prefix twice

`main()` in `service.py` passed a message that already started with `[plugin.audio.musicip]` to `log()`, which added the prefix again. The start line now has a single prefix, and it is always logged at info level, also without extended service logging.

Fixed in e37c424 (2026-10-10).

### F1 · The background consistency check and automatic repair never ran

`run_consistency_check()` in `service.py` only logged "Consistency service check skipped in this build branch.", so saved mixes were never checked in the background and the consistency settings had no effect.

It now runs on the configured interval: it checks every saved mix for missing files, records consistency and repair readiness in the mix's sidecar, and, with **Enable automatic mix repair** on and the library newer than the inconsistency, repairs tracks that have a unique high-confidence candidate. Covered by `test_service_metadata.BackgroundConsistencyCheckTest`.

Fixed in c3b09df (2026-10-10).

### F5 · Unused code

Functions nothing called were removed:

- `main.py`: `write_discovery_command`, `discovery_mode_is_active`, `discovery_current_song`, `discovery_mode_url`, `refresh_discovery_mode_menu`, `discovery_status_label`.
- `service.py`: `start_discovery_song`, `play_discovery_file_at_offset`, `correct_discovery_seek_position`, `seek_discovery_player_to_offset`, `jsonrpc_time_from_seconds`, `request_discovery_menu_refresh`, and the second, identical definition of `get_song_duration_seconds()`.

The unused auto-repair functions were kept for F1.

Fixed in 45746d8 (2026-10-10).

### F4 · A track without artist was labelled "1. - Title"

With Kodi's default track format `[%N. ]%A - %T`, `format_mix_track_label()` left the separator in place when the artist was missing. Missing artists and titles now show as `(Unknown Artist)` and `(Unknown Title)`. The file name is still used as the title when there is one.

Fixed in 5d1e1b6 (2026-10-10).
