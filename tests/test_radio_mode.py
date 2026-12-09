"""Radio mode: tuning through snippets, starting the endless station, topping it up and stopping it."""

import glob
import os
import sys
import unittest
from unittest import mock

import fake_kodi
from fake_kodi import kodi
from support import SourceTestCase, context_radio, main, plugin_query, service

SONGS = [f"D:\\music\\Artist {n}\\Album\\{n:02d} Song {n}.mp3" for n in range(1, 41)]


class RadioTestCase(SourceTestCase):
    def setUp(self):
        super().setUp()
        self.clock = self.use_clock()
        for n, file in enumerate(SONGS, start=1):
            kodi.library.add_song(file, title=f"Song {n}", artist=f"Artist {n}", duration=240)
        # Each seed's mix: the next four library songs, wrapping around, so the station never runs dry.
        for index, seed in enumerate(SONGS):
            self.source.set_mix(seed, [SONGS[(index + k) % len(SONGS)] for k in range(1, 5)])

    def radio(self):
        return main.get_radio_state()

    def turn_on(self):
        self.run_plugin(action="radio_on")
        return main.get_discovery_state()["current_song"]

    def start(self):
        seed = self.turn_on()
        self.run_plugin(action="radio_play")
        return seed

    def tick(self, seconds=1):
        self.clock.advance(seconds)
        service.run_radio_tick()
        return self.radio()

    def menu(self):
        kodi.directory_items.clear()
        kodi.directory_calls.clear()
        self.run_plugin(action="radio_mode")
        return self.listed_labels()


class RadioMenuTest(RadioTestCase):
    def test_main_menu_has_radio_mode(self):
        self.run_plugin()
        self.assertIn("Radio mode", self.listed_labels())

    def test_off(self):
        self.assertEqual(self.menu(), ["Scan stations"])
        self.assertIn(("setPluginCategory", "Incipit radio"), kodi.directory_calls)

    def test_entries_are_actions_not_folders(self):
        self.menu()
        for url, item, is_folder in kodi.directory_items:
            self.assertFalse(is_folder)
            self.assertEqual(item.getProperty("IsPlayable"), "false")
            self.assertEqual(plugin_query(url)["action"], "radio_on")

    def test_a_redrawn_screen_has_the_same_urls_so_kodi_keeps_the_focus(self):
        self.turn_on()
        self.menu()
        first = [url for url, _item, _folder in kodi.directory_items]
        self.clock.advance(5)  # a later redraw
        self.menu()
        self.assertEqual([url for url, _item, _folder in kodi.directory_items], first)
        self.assertTrue(all("nonce" not in url for url in first))

    def test_icons_like_discovery(self):
        def icons():
            self.menu()
            return {item.getLabel(): os.path.basename(item.getArt("icon")) for _url, item, _folder in kodi.directory_items}

        self.assertEqual(icons()["Scan stations"], "icon-searching.png")
        self.turn_on()
        self.assertEqual(icons(), {"Pick this station": "icon-playing.png", "Skip station": "icon-skip.png",
                                   "Stop radio": "icon-stop.png"})
        main.save_radio_state(dict(self.radio(), phase="playing"))
        playing = icons()
        self.assertEqual((playing["Scan again"], playing["Stop radio"]), ("icon-searching.png", "icon-stop.png"))

    def test_skipping_on_the_radio_screen_keeps_the_focus(self):
        self.turn_on()
        kodi.info_labels["Container.FolderPath"] = "plugin://plugin.audio.incipit/?action=radio_mode&nonce=1"
        kodi.builtins.clear()
        self.run_plugin(action="radio_tune")  # Skip station
        self.assertEqual([command for command in kodi.builtins if command.startswith("Container.")], ["Container.Refresh"])
        kodi.info_labels["Container.FolderPath"] = "plugin://plugin.audio.incipit/"  # from elsewhere: the Radio screen
        kodi.builtins.clear()
        self.run_plugin(action="radio_tune")
        (command,) = [command for command in kodi.builtins if command.startswith("Container.")]
        self.assertTrue(command.startswith("Container.Update(plugin://plugin.audio.incipit/?action=radio_mode"))

    def test_tuning_and_playing(self):
        self.turn_on()
        self.assertEqual(self.menu(), ["Pick this station", "Skip station", "Stop radio"])
        snippet = main.get_discovery_state()["current_label"]
        self.assertIn(("setPluginCategory", f"Radio: scanning - {snippet}"), kodi.directory_calls)

        self.run_plugin(action="radio_play")
        self.assertEqual(self.menu(), ["Scan again", "Station information", "Save as favourite station",
                                       "Recent stations (1)", "Stop radio"])  # the playing one is recent too
        self.assertIn(("setPluginCategory", f"Radio: {self.radio()['current_label']}"), kodi.directory_calls)


class TuningTest(RadioTestCase):
    def test_turn_on_plays_snippets(self):
        self.turn_on()
        self.assertEqual(self.radio()["phase"], "seeking")
        discovery = main.get_discovery_state()
        self.assertTrue(discovery["enabled"])
        self.assertEqual(discovery["owner"], "radio")
        self.assertEqual(kodi.player.time, float(discovery["queue"][0]["offset"]))
        self.assertNotified("Scanning stations.")
        self.assertEqual(plugin_query(kodi.builtins[-1])["action"], "radio_mode")

    def test_the_radio_screen_follows_the_snippets(self):
        self.turn_on()
        kodi.info_labels["Container.FolderPath"] = "plugin://plugin.audio.incipit/?action=radio_mode&nonce=1"
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        service.refresh_radio_menu_if_visible()
        kodi.builtins.clear()
        self.tick()
        service.refresh_radio_menu_if_visible()
        self.assertEqual(kodi.builtins, [])  # same snippet: no redraw
        main.skip_discovery_song()  # the next snippet
        self.tick()
        service.refresh_radio_menu_if_visible()
        self.assertEqual(kodi.builtins, ["Container.Refresh"])

    def test_no_redraw_while_kodi_is_loading_a_list(self):
        self.turn_on()
        kodi.info_labels["Container.FolderPath"] = "plugin://plugin.audio.incipit/?action=radio_mode&nonce=1"
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        service.refresh_radio_menu_if_visible()
        main.skip_discovery_song()
        self.tick()
        kodi.builtins.clear()
        kodi.conditions["Container.IsUpdating"] = True
        service.refresh_radio_menu_if_visible()
        self.assertEqual(kodi.builtins, [])  # postponed, not dropped
        kodi.conditions["Container.IsUpdating"] = False
        kodi.conditions["Window.IsActive(busydialog)"] = True
        service.refresh_radio_menu_if_visible()
        self.assertEqual(kodi.builtins, [])
        kodi.conditions.clear()
        service.refresh_radio_menu_if_visible()
        self.assertEqual(len(kodi.builtins), 1)

    def test_the_radio_screen_is_not_redrawn_elsewhere(self):
        self.turn_on()
        kodi.info_labels["Container.FolderPath"] = "plugin://plugin.audio.incipit/?action=saved_mixes"
        kodi.builtins.clear()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        service.refresh_radio_menu_if_visible()
        self.assertEqual(kodi.builtins, [])

    def test_turn_on_without_songs(self):
        kodi.library.songs.clear()
        self.turn_on()
        self.assertEqual((self.radio()["phase"], self.radio()["stop_reason"]), ("off", "tuning_failed"))

    def test_next_station(self):
        self.turn_on()
        self.run_plugin(action="radio_tune")
        self.assertEqual(kodi.player.position, 1)
        self.assertEqual(main.get_discovery_state()["current_playlist_position"], 1)
        self.assertEqual(self.radio()["phase"], "seeking")

    def test_tuning_ends_when_its_snippets_stop(self):
        self.turn_on()
        state = main.get_discovery_state()
        state.update({"enabled": False, "stop_reason": "player_stop"})
        main.save_discovery_state(state)
        radio = self.tick(service.RADIO_STOP_GRACE_SECONDS)
        self.assertEqual((radio["phase"], radio["stop_reason"]), ("off", "player_stop"))
        self.assertTrue(radio["ui_refresh_requested"])

    def test_tuning_is_given_time_to_start(self):
        # The plugin marks the radio as tuning just before it starts the snippets.
        main.save_radio_state({"phase": "seeking", "tuning_started_ts": int(self.clock.now)})
        self.assertEqual(self.tick()["phase"], "seeking")
        self.assertEqual(self.tick(service.RADIO_STOP_GRACE_SECONDS)["phase"], "off")


class StartRadioTest(RadioTestCase):
    def test_start_plays_the_station_without_a_dialog(self):
        kodi.settings.update({"playlist_size": "10", "radio_variety": "3", "mix_variety": "7"})
        seed = self.start()

        self.assertEqual([call for call in kodi.dialog_calls if not call[0].startswith("progress")], [])  # no questions
        query = self.source.mix_requests()[0]
        self.assertEqual((query["song"], query["size"], query["variety"]), (seed, "10", "3"))

        radio = self.radio()
        self.assertEqual(radio["phase"], "playing")
        index = SONGS.index(seed)
        expected = [seed] + [SONGS[(index + k) % len(SONGS)] for k in range(1, 5)]
        self.assertEqual(kodi.playlist_files(), expected)
        self.assertEqual([entry["file"] for entry in radio["queue"]], expected)
        self.assertEqual((kodi.player.position, kodi.player.file), (0, seed))
        self.assertEqual(radio["seeds"], [seed])
        self.assertNotified("Station picked.")

        discovery = main.get_discovery_state()
        self.assertEqual((discovery["enabled"], discovery["stop_reason"]), (False, "radio_started"))

    def test_opening_a_station_shows_progress(self):
        seed = self.turn_on()
        kodi.dialog_calls.clear()
        self.run_plugin(action="radio_play")
        index = SONGS.index(seed) + 1
        calls = [call for call in kodi.dialog_calls if call[0].startswith("progress")]
        self.assertEqual(calls[0], ("progress.create", (f"Opening Artist {index} - Song {index}...", ""), {}))
        self.assertEqual(calls[-1][0], "progress.close")

    def test_labels_have_no_numbers_and_no_snippet_title(self):
        seed = self.start()
        index = SONGS.index(seed)
        first = self.radio()["queue"][0]["label"]
        self.assertFalse(first[:1].isdigit())
        self.assertNotIn(" - Artist ", first)  # not the snippet's "Artist - Title" player title
        self.assertEqual(kodi.playlist[0][1].getLabel(), first)
        self.assertEqual(first, f"Artist {index + 1} - Song {index + 1}")  # from the library

    def test_station_is_not_a_mix(self):
        self.start()
        self.assertEqual(glob.glob(os.path.join(main.get_profile_dir(), "mix_*.m3u")), [])
        self.assertEqual(main.get_current_mix_cache_path(), "")

    def test_server_error_keeps_tuning(self):
        self.turn_on()
        self.source.mix_status = 500
        self.run_plugin(action="radio_play")
        self.assertEqual(self.radio()["phase"], "seeking")
        discovery = main.get_discovery_state()
        self.assertTrue(discovery["enabled"])
        self.assertFalse(discovery["mix_dialog_active"])
        self.assertNotified("Radio could not start: The sound engine failed: server error")

    def test_start_only_while_tuning(self):
        self.run_plugin(action="radio_play")
        self.assertEqual(self.source.mix_requests(), [])
        self.assertEqual(self.radio().get("phase", "off"), "off")

    def test_the_log_has_the_stations_parameters(self):
        kodi.settings.update({"playlist_size": "10", "radio_variety": "3", "log_radio": "true"})
        self.start()
        (line,) = [message for message, _level in kodi.logs if "Radio mode: station parameters:" in message]
        self.assertIn("new station | mix: size 10, variety 3, artists may repeat", line)
        self.assertIn("checks: off", line)


class StationStartDescriptionTest(RadioTestCase):
    def params(self):
        return main.get_effective_mix_parameters(size_override=6)

    def test_with_ai_mix_assist_its_settings(self):
        text = main.describe_station_start(self.params(), None, True)
        self.assertIn("new station | mix: size 6, ", text)
        self.assertIn(f"checks: on, {main.ai_choice_text()} |", text)  # the models and efforts set for each purpose
        self.assertIn(f"ratings {main.mix_assist_claude.DEFAULT_MODEL} at ", text)
        self.assertIn("Character Balanced (setting; limit 1.2) | Intent: borderline rejected", text)
        self.assertIn("drift Drift slowly (setting; half-life 60 songs)", text)

    def test_a_favourites_own_settings(self):
        favourite = {"id": "abc", "name": "Night Drive", "openness": 4, "drift": 0}
        text = main.describe_station_start(self.params(), favourite, True)
        self.assertIn("favourite 'Night Drive' (abc) | mix:", text)
        self.assertIn("Character Adventurous (favourite's own; limit 1.5) | Intent: borderline rejected", text)
        self.assertIn("drift Stay close to the picked song (favourite's own; no drift)", text)


class StartFromAnySongTest(RadioTestCase):
    """"Start MusicIP radio" from the library context menu: plugin action radio_start_seed."""

    def start_from(self, seed):
        self.run_plugin(action="radio_start_seed", seed=seed)
        return self.radio()

    def test_starts_a_station_without_tuning(self):
        kodi.settings["playlist_size"] = "10"
        radio = self.start_from(SONGS[5])
        self.assertEqual(radio["phase"], "playing")
        self.assertEqual(radio["seeds"], [SONGS[5]])
        self.assertEqual(kodi.playlist_files()[0], SONGS[5])
        self.assertEqual((kodi.player.position, kodi.player.file), (0, SONGS[5]))
        self.assertEqual(self.source.mix_requests()[0]["size"], "10")
        self.assertEqual([call for call in kodi.dialog_calls if not call[0].startswith("progress")], [])  # no questions
        self.assertNotified("Station picked.")
        self.assertFalse(main.get_discovery_state().get("enabled"))

    def test_the_current_view_stays(self):
        self.start_from(SONGS[5])
        self.assertFalse([command for command in kodi.builtins if command.startswith("Container.Update(")])
        self.assertTrue(self.radio()["ui_refresh_requested"])  # an open Radio screen is refreshed

    def test_replaces_a_discovery_session(self):
        self.run_plugin(action="discovery_start")
        radio = self.start_from(SONGS[5])
        discovery = main.get_discovery_state()
        self.assertEqual((discovery["enabled"], discovery["stop_reason"]), (False, "radio_started"))
        self.assertEqual(kodi.playlist_files()[0], SONGS[5])
        self.assertEqual(radio["phase"], "playing")

    def test_replaces_the_radio_while_tuning(self):
        self.turn_on()
        self.start_from(SONGS[5])
        self.assertEqual(self.radio()["phase"], "playing")
        self.assertEqual(main.get_discovery_state()["stop_reason"], "radio_started")

    def test_replaces_a_playing_station(self):
        first_seed = self.start()
        started_ts = self.radio()["started_ts"]
        self.clock.advance(60)
        new_seed = SONGS[(SONGS.index(first_seed) + 20) % len(SONGS)]
        radio = self.start_from(new_seed)
        self.assertEqual(radio["seeds"], [new_seed])
        self.assertEqual(radio["started_ts"], started_ts)
        self.assertEqual(kodi.playlist_files()[0], new_seed)
        self.assertEqual(self.tick()["phase"], "playing")

    def test_new_station_is_not_mistaken_for_other_playback(self):
        self.start()
        # The service may look before Kodi has switched to the new station's first song.
        elsewhere = "D:\\music\\Elsewhere\\01 Other.mp3"  # not in the playlist: the playlist isn't the station's
        main.save_radio_state(dict(self.radio(), queue=[{"file": elsewhere, "label": "x"}], playing_started_ts=int(self.clock.now)))
        self.assertEqual(self.tick()["phase"], "playing")
        self.assertEqual(self.tick(service.RADIO_STOP_GRACE_SECONDS)["stop_reason"], "external_playback")

    def test_from_the_context_menu_entry(self):
        with mock.patch.object(sys, "listitem", self.selected(SONGS[7]), create=True):
            context_radio.main()
        self.run_plugin(**plugin_query(kodi.builtins[-1]))
        self.assertEqual(self.radio()["seeds"], [SONGS[7]])
        self.assertEqual(kodi.player.file, SONGS[7])

    def selected(self, url):
        item = fake_kodi.ListItem("song")
        item.getMusicInfoTag().setURL(url)
        return item

    def test_server_error_changes_nothing(self):
        self.source.mix_status = 500
        self.start_from(SONGS[5])
        self.assertEqual(self.radio().get("phase", "off"), "off")
        self.assertEqual(kodi.playlist, [])
        self.assertNotified("Radio could not start: The sound engine failed: server error")

    def test_no_seed(self):
        self.run_plugin(action="radio_start_seed")
        self.assertNotified("No song was supplied to start the radio from.")
        self.assertEqual(self.source.mix_requests(), [])


class ChangeStationTest(RadioTestCase):
    def test_change_station_goes_back_to_tuning(self):
        seed = self.start()
        started_ts = self.radio()["started_ts"]
        self.tick(30)
        self.run_plugin(action="radio_retune")

        radio = self.radio()
        self.assertEqual(radio["phase"], "seeking")
        self.assertEqual(radio["started_ts"], started_ts)
        self.assertEqual(radio["tuning_started_ts"], int(self.clock.now))
        discovery = main.get_discovery_state()
        self.assertEqual((discovery["enabled"], discovery["owner"]), (True, "radio"))
        self.assertEqual(kodi.playlist_files(), [entry["file"] for entry in discovery["queue"]])
        self.assertEqual(kodi.player.time, float(discovery["queue"][0]["offset"]))
        self.assertNotified("Scanning stations.")
        self.assertEqual(self.menu(), ["Pick this station", "Skip station", "Stop radio"])

    def test_new_station_after_changing(self):
        self.start()
        self.run_plugin(action="radio_retune")
        self.run_plugin(action="radio_tune")
        new_seed = main.get_discovery_state()["current_song"]
        self.run_plugin(action="radio_play")
        radio = self.radio()
        self.assertEqual(radio["phase"], "playing")
        self.assertEqual(radio["seeds"], [new_seed])
        self.assertEqual(kodi.playlist_files()[0], new_seed)

    def test_service_keeps_the_radio_while_tuning_again(self):
        self.start()
        self.run_plugin(action="radio_retune")
        for _ in range(5):
            radio = self.tick()
        self.assertEqual(radio["phase"], "seeking")

    def test_change_station_only_while_playing(self):
        self.run_plugin(action="radio_retune")
        self.assertEqual(self.radio().get("phase", "off"), "off")
        self.assertFalse(kodi.player.playing)


class StopRadioTest(RadioTestCase):
    def test_stop_while_tuning(self):
        self.turn_on()
        self.run_plugin(action="radio_stop")
        self.assertEqual((self.radio()["phase"], self.radio()["stop_reason"]), ("off", "manual_stop"))
        self.assertFalse(main.get_discovery_state()["enabled"])
        self.assertFalse(kodi.player.playing)
        self.assertNotified("Radio stopped.")

    def test_stop_while_playing(self):
        self.start()
        self.run_plugin(action="radio_stop")
        self.assertEqual(self.radio()["phase"], "off")
        self.assertFalse(kodi.player.playing)
        self.assertEqual(kodi.playlist, [])

    def test_player_stop_stops_the_radio(self):
        self.start()
        self.tick(5)
        fake_kodi.Player().stop()
        self.assertEqual(self.tick()["phase"], "playing")  # not yet: could be the gap between songs
        radio = self.tick(3)
        self.assertEqual((radio["phase"], radio["stop_reason"]), ("off", "player_stop"))
        self.assertTrue(radio["ui_refresh_requested"])

    def test_short_gap_between_songs_does_not_stop(self):
        self.start()
        self.tick(5)
        kodi.player.playing = False
        self.tick()
        kodi.player.playing = True
        self.tick(5)
        self.assertEqual(self.radio()["phase"], "playing")
        self.assertEqual(self.radio()["not_playing_since"], 0)

    def test_pause_does_not_stop(self):
        # Kodi reports a paused player as playing audio.
        self.start()
        for _ in range(10):
            self.tick(5)
        self.assertEqual(self.radio()["phase"], "playing")

    def test_other_playback_stops_the_radio_but_keeps_playing(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        kodi.play_file("D:\\music\\Elsewhere\\song.mp3")
        radio = self.tick()
        self.assertEqual((radio["phase"], radio["stop_reason"]), ("off", "external_playback"))
        self.assertTrue(kodi.player.playing)

    def test_kodi_restart_switches_the_radio_off(self):
        main.save_radio_state({"phase": "playing", "queue": []})
        service.reset_radio_mode_on_startup()
        self.assertEqual((self.radio()["phase"], self.radio()["stop_reason"]), ("off", "startup_reset"))


class StationTest(RadioTestCase):
    def test_no_top_up_while_enough_songs_remain(self):
        self.start()
        self.tick()
        self.assertEqual(len(self.source.mix_requests()), 1)

    def test_tops_up_from_the_last_queued_song(self):
        self.start()
        kodi.go_to(3)  # one song left after this one
        radio = self.tick()
        last_before = radio["seeds"][-1]
        self.assertEqual(self.source.mix_requests()[-1]["song"], last_before)
        self.assertEqual(len(radio["queue"]), 9)
        self.assertEqual(kodi.playlist_files(), [entry["file"] for entry in radio["queue"]])
        self.assertEqual(len(set(kodi.playlist_files())), 9)  # nothing repeats
        self.assertFalse(kodi.playlist[-1][1].getLabel()[:1].isdigit())

    def others(self):
        """Library songs that aren't the station's (its seed is drawn at random)."""
        return [song for song in SONGS if song not in kodi.playlist_files()]

    def test_a_playlist_cut_short_by_the_listener_is_topped_up(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        cut = kodi.playlist_files()[2:]
        del kodi.playlist[2:]  # 5 songs cut to 2 in Kodi's playlist (2026-11-01)
        kodi.go_to(1)  # the last song plays
        radio = self.tick()
        self.assertEqual(radio["phase"], "playing")
        self.assertEqual(kodi.playlist_files(), [entry["file"] for entry in radio["queue"]])
        self.assertGreater(len(radio["queue"]), 2)  # the 2 left and a refill
        self.assertFalse(set(cut) & set(kodi.playlist_files()[2:]))  # what was cut doesn't come back
        self.assertTrue({main.normalize_track_identity(path) for path in cut} <= set(radio["seen"]))
        self.assertTrue({main.normalize_track_identity(path) for path in cut}
                        <= set(self.source.mix_requests()[-1]["leave_out"]))
        edited = [event for event in radio["events"] if event["kind"] == "playlist_edited"]
        self.assertEqual(len(edited[0]["removed"]), 3)
        self.assertIn("You took 3 song(s) out of the playlist", dict(main.radio_info_pages(radio))["History (3)"])

    def test_a_new_order_is_followed(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        kodi.playlist[3], kodi.playlist[4] = kodi.playlist[4], kodi.playlist[3]
        radio = self.tick()
        self.assertEqual(radio["phase"], "playing")
        self.assertEqual([entry["file"] for entry in radio["queue"]], kodi.playlist_files())
        self.assertNotIn("playlist_edited", [event["kind"] for event in radio["events"]])

    def test_a_song_queued_from_the_library_ends_the_station(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        fake_kodi.PlayList(0).add(self.others()[0], index=2)  # "Play next": the station's context may be tainted
        radio = self.tick()
        self.assertEqual((radio["phase"], radio["stop_reason"]), ("off", "songs_added"))
        self.assertTrue(kodi.player.playing)  # Kodi plays on
        self.assertEqual(len(kodi.playlist), 6)

    def test_a_new_playlist_that_holds_a_station_song_ends_the_station(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        album = [kodi.playlist[1]] + [(song, None) for song in self.others()[:2]]  # the album of a song the station played
        kodi.playlist[:] = album
        kodi.go_to(1)
        self.assertEqual(self.tick()["stop_reason"], "songs_added")

    def test_a_mix_of_the_addon_ends_the_station(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        main.play_tracks_as_music_playlist([kodi.playlist_files()[0]] + self.others()[:3])  # seeded from the playing song
        self.assertEqual((self.radio()["phase"], self.radio()["stop_reason"]), ("off", "mix_started"))
        self.assertNotIn("rejected", self.radio())
        self.assertEqual(self.tick()["stop_reason"], "mix_started")

    def test_a_video_ends_the_station_at_once(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        kodi.play_video("D:\\videos\\film.mkv")
        self.assertEqual((self.tick()["phase"], self.radio()["stop_reason"]), ("off", "other_media"))

    def test_a_playlist_without_the_stations_songs_is_left_alone(self):
        self.start()
        self.tick(service.RADIO_STOP_GRACE_SECONDS)
        queue = self.radio()["queue"]
        kodi.playlist[:] = [("D:\\music\\Elsewhere\\song.mp3", None)]
        self.assertEqual(service.follow_playlist_edits(self.radio()), "")
        self.assertEqual(self.radio()["queue"], queue)

    def test_songs_are_labelled_with_their_artists(self):
        self.start()
        kodi.go_to(3)
        radio = self.tick()  # adds songs the metadata cache has never seen
        labels = [entry["label"] for entry in radio["queue"]]
        self.assertTrue(all(label.startswith("Artist ") for label in labels), labels)
        self.assertEqual([item.getLabel() for _url, item in kodi.playlist], labels)

    def test_the_station_keeps_a_history_without_ai_mix_assist(self):
        self.start()
        kodi.go_to(1)
        self.tick()
        kodi.go_to(3)
        radio = self.tick()
        self.assertEqual([event["kind"] for event in radio["events"]], ["started", "refill"])
        self.assertEqual(radio["played"], 3)
        pages = dict(main.radio_info_pages(radio))
        self.assertIn("Checks: off for this station", pages["Overview"])
        self.assertIn("Songs played: 3", pages["Overview"])
        self.assertIn("Drift is measured when the station's songs are checked", pages["Drift"])
        self.assertIn("unchecked (checks off)", pages["History (2)"])

    def test_station_information_needs_a_playing_station(self):
        self.run_plugin(action="radio_info")
        self.assertNotified("No station is playing.")

    def test_current_song_is_tracked(self):
        self.start()
        kodi.go_to(2)
        radio = self.tick()
        self.assertEqual(radio["current_position"], 2)
        self.assertEqual(radio["current_song"], kodi.player.file)
        self.assertEqual(radio["current_label"], kodi.playlist[2][1].getLabel())

    def test_empty_mix_tries_an_earlier_song(self):
        self.start()
        last, before = self.radio()["queue"][-1]["file"], self.radio()["queue"][-2]["file"]
        self.source.set_mix(last, [])
        kodi.go_to(3)
        radio = self.tick()
        self.assertEqual([query["song"] for query in self.source.mix_requests()[1:]], [last, before])
        self.assertEqual(radio["seeds"][-1], before)
        self.assertGreater(len(radio["queue"]), 5)

    def test_nothing_new_waits_before_retrying(self):
        seed = self.start()
        for file in [entry["file"] for entry in self.radio()["queue"]]:
            self.source.set_mix(file, [seed])  # only songs already heard
        kodi.go_to(3)
        radio = self.tick()
        self.assertEqual(len(self.source.mix_requests()), 1 + service.RADIO_REFILL_SEEDS)
        self.assertGreater(radio["next_refill_ts"], int(self.clock.now))

        self.tick(10)
        self.assertEqual(len(self.source.mix_requests()), 1 + service.RADIO_REFILL_SEEDS)
        self.tick(service.RADIO_REFILL_RETRY_SECONDS)
        self.assertGreater(len(self.source.mix_requests()), 1 + service.RADIO_REFILL_SEEDS)

    def test_server_error_waits_before_retrying(self):
        self.start()
        self.source.mix_status = 500
        kodi.go_to(3)
        radio = self.tick()
        self.assertEqual(len(self.source.mix_requests()), 3)  # the last song, then the one before it; no more
        self.assertEqual(radio["next_refill_ts"], int(self.clock.now) + service.RADIO_REFILL_RETRY_SECONDS)
        self.assertEqual((radio["phase"], radio["musicip_failures"]), ("playing", 1))
        self.assertEqual(radio["events"][-1]["kind"], "musicip_failed")
        self.assertIn("The sound engine failed", radio["events"][-1]["error"])
        self.assertEqual(len([m for m in kodi.notification_messages() if "The sound engine can't make mixes" in m]), 1)

    def test_a_source_failing_again_and_again_is_asked_less_often(self):
        self.start()
        self.source.mix_status = 500
        kodi.go_to(3)
        waits = []
        for _ in range(6):
            radio = self.tick(max(0, int(self.radio().get("next_refill_ts") or 0) - int(self.clock.now)))
            waits.append(radio["next_refill_ts"] - int(self.clock.now))
        self.assertEqual(waits, [60, 120, 240, 480, 600, 600])
        self.assertEqual(len([m for m in kodi.notification_messages() if "The sound engine can't make mixes" in m]), 1)
        self.assertEqual([event["kind"] for event in radio["events"]].count("musicip_failed"), 1)

        self.source.mix_status = 200
        radio = self.tick(radio["next_refill_ts"] - int(self.clock.now))
        self.assertEqual(radio["musicip_failures"], 0)
        self.assertIn("musicip_back", [event["kind"] for event in radio["events"]])
        self.assertGreater(len(radio["queue"]), 5)
        self.assertIn("Mixes can be made again", main.build_radio_history(radio["events"]))

    def test_a_song_the_source_fails_on_is_passed_over(self):
        self.start()
        last, before = self.radio()["queue"][-1]["file"], self.radio()["queue"][-2]["file"]
        self.source.failing_seeds = {last}
        kodi.go_to(3)
        radio = self.tick()
        self.assertEqual([query["song"] for query in self.source.mix_requests()[1:]], [last, before])
        self.assertEqual(radio["seeds"][-1], before)
        self.assertNotIn("musicip_failed", [event["kind"] for event in radio["events"]])
        self.assertEqual(int(radio.get("musicip_failures") or 0), 0)

    def test_the_playing_station_follows_radios_settings_at_once(self):
        self.start()
        radio = self.tick(service.RADIO_STOP_GRACE_SECONDS)
        kodi.go_to(1)
        self.tick()
        queued = [entry["file"] for entry in radio["queue"]]
        fresh = self.others()[:6]
        self.source.set_mix(queued[1], fresh)
        kodi.settings.update(radio_variety="5", radio_reject_size="3")
        radio = self.tick()  # no checks: the refill comes at once, from the playing song, with the new settings
        request = self.source.mix_requests()[-1]
        self.assertEqual((request["song"], request["variety"], request["rejectsize"]), (queued[1], "5", "3"))
        self.assertEqual([entry["file"] for entry in radio["queue"]], queued[:2] + fresh)
        self.assertEqual(kodi.playlist_files(), queued[:2] + fresh)
        self.assertTrue(kodi.player.playing)
        self.assertEqual(kodi.player.position, 1)  # the playing song plays on
        (event,) = [event for event in radio["events"] if event["kind"] == "settings_changed"]
        self.assertEqual(event["changes"], ["Variety: 0 » 5", "Artists: may repeat » no repeat within 3 songs"])
        self.assertIn("Source: sound engine, variety 5, no artist repeat within 3 tracks",
                      main.build_radio_overview(radio, radio["events"]))

    def test_a_station_from_before_follows_its_settings_from_now_on(self):
        self.start()
        radio = self.tick()
        main.save_radio_state({key: value for key, value in radio.items() if key != "applied_settings"})
        kodi.settings["radio_variety"] = "5"
        radio = self.tick()  # nothing to compare with yet
        self.assertEqual(radio["applied_settings"]["variety"], 5)
        self.assertNotIn("settings_changed", [event["kind"] for event in radio["events"]])

    def test_old_songs_are_removed_from_the_playlist(self):
        self.start()
        for _ in range(14):
            kodi.go_to(len(kodi.playlist) - 1)
            self.tick()
        radio = self.radio()
        self.assertLessEqual(kodi.player.position, service.RADIO_BACKLOG_SIZE)
        self.assertEqual(kodi.playlist_files(), [entry["file"] for entry in radio["queue"]])
        self.assertEqual(radio["current_position"], kodi.player.position)


class StationArtworkTest(RadioTestCase):
    def setUp(self):
        super().setUp()
        from PIL import Image
        folder = os.path.join(kodi.root, "art")
        os.makedirs(folder, exist_ok=True)
        self.cover_count = None  # None: one cover per song; a number: that many covers, whatever played

        def covers(tracks):
            files = []
            for index in range(len(tracks) if self.cover_count is None else self.cover_count):
                path = os.path.join(folder, f"{index}.jpg")
                if not os.path.exists(path):
                    Image.new("RGB", (60, 60), (index * 10, 50, 90)).save(path)
                files.append(path)
            return files

        patcher = mock.patch.object(main, "cover_files_for_tracks", side_effect=covers)
        self.cover_files = patcher.start()
        self.addCleanup(patcher.stop)

    def play_through(self, count):
        for position in range(1, count + 1):
            kodi.go_to(min(position, len(kodi.playlist) - 1))
            radio = self.tick()
        return radio

    def test_scanning_shows_the_snippets_artist_image(self):
        self.turn_on()
        snippet = main.get_discovery_state()["current_song"]
        kodi.info_labels["Player.Filenameandpath"] = snippet
        kodi.info_labels["Player.Art(fanart)"] = "https://assets.fanart.tv/fanart/snippet.jpg"
        kodi.directory_calls.clear()
        self.menu()
        self.assertIn(("setPluginFanart", {"image": "https://assets.fanart.tv/fanart/snippet.jpg"}), kodi.directory_calls)
        self.assertEqual({item.getArt("fanart") for _url, item, _folder in kodi.directory_items},
                         {"https://assets.fanart.tv/fanart/snippet.jpg"})

    def test_the_playback_history_grows_with_every_song(self):
        self.start()
        radio = self.tick()
        self.assertEqual(radio["history"], [radio["current_song"]])  # the first song
        radio = self.play_through(3)
        self.assertEqual(len(radio["history"]), 4)
        self.assertEqual(main.station_history_files(radio)[0], radio["current_song"])  # the most recent first

    def test_a_collage_once_enough_songs_have_played_then_now_and_then(self):
        self.start()
        radio = self.tick()
        self.assertEqual(self.cover_files.call_args[0][0], [radio["current_song"]])
        self.assertEqual(radio["station_fanart"], "")  # one song: too few covers
        radio = self.play_through(3)  # 4 songs: a 2 x 2 cover, still no wide one (needs 8)
        self.assertTrue(os.path.isfile(radio["station_cover"]))
        calls = self.cover_files.call_count
        radio = self.play_through(1)
        self.assertEqual(self.cover_files.call_count, calls + 1)  # no wide one yet: tried with every song

    def test_a_cover_read_after_the_song_started_is_taken_in_soon(self):
        self.cover_count = 3  # too few for a collage: the playing song's cover not read by Kodi yet (F55)
        self.start()
        radio = self.play_through(3)
        self.assertEqual(radio["station_cover"], "")
        calls = self.cover_files.call_count
        radio = self.tick()
        self.assertEqual(self.cover_files.call_count, calls)  # not straight away
        self.cover_count = 4  # Kodi has shown it now
        radio = self.tick(service.STATION_ARTWORK_RETRY_SECONDS)
        self.assertTrue(os.path.isfile(radio["station_cover"]))
        self.assertEqual(radio["station_fanart"], "")  # the wide one needs 8

    def test_a_collage_short_of_covers_is_tried_again_only_a_few_times(self):
        self.cover_count = 3
        self.start()
        self.play_through(3)
        calls = self.cover_files.call_count
        for _ in range(service.STATION_ARTWORK_RETRIES + 3):
            radio = self.tick(service.STATION_ARTWORK_RETRY_SECONDS)
        self.assertEqual(self.cover_files.call_count, calls + service.STATION_ARTWORK_RETRIES)
        self.assertEqual(radio["station_cover"], "")

    def test_a_collage_drawn_again_with_more_covers_is_not_shown_from_kodis_cache(self):
        self.cover_count = 4
        self.start()
        radio = self.play_through(3)
        cover = radio["station_cover"]
        self.assertTrue(os.path.isfile(cover))
        self.cover_count = 5
        with mock.patch.object(main, "forget_cached_image") as forget:
            radio = self.tick(service.STATION_ARTWORK_RETRY_SECONDS)
        self.assertEqual(radio["station_cover"], cover)  # the same history: the same file, drawn again
        self.assertIn(mock.call(cover), forget.call_args_list)

    def test_the_most_recent_collage_is_the_background(self):
        self.cover_count = 20
        self.start()
        radio = self.tick()
        first = radio["station_fanart"]
        self.assertTrue(os.path.isfile(first))
        kodi.directory_calls.clear()
        self.menu()
        self.assertIn(("setPluginFanart", {"image": first}), kodi.directory_calls)
        radio = self.play_through(1)
        self.assertEqual(radio["station_fanart"], first)  # it has one: the next only after a while
        radio = self.tick(service.STATION_ARTWORK_INTERVAL_SECONDS)
        self.assertNotEqual(radio["station_fanart"], first)
        self.assertFalse(os.path.exists(first))  # the older one is gone
        self.assertTrue(radio["ui_refresh_requested"])

    def test_without_a_collage_the_playing_songs_artist_image(self):
        self.cover_count = 0
        self.start()
        radio = self.tick()
        with mock.patch.object(main, "get_track_metadata", return_value={"fanart": "image://fanart.jpg/"}):
            self.assertEqual(main.station_fanart(radio), "image://fanart.jpg/")

    def test_the_players_fanart_first(self):
        self.cover_count = 0
        self.start()
        radio = self.tick()
        kodi.info_labels["Player.Filenameandpath"] = radio["current_song"]
        kodi.info_labels["Player.Art(fanart)"] = "https://assets.fanart.tv/fanart/artist.jpg"
        self.assertEqual(main.station_fanart(radio), "https://assets.fanart.tv/fanart/artist.jpg")


class RadioServiceIntegrationTest(RadioTestCase):
    def test_the_visible_root_follows_the_radio(self):
        for folder in ("plugin://plugin.audio.incipit/", "plugin://plugin.audio.incipit", "plugin://plugin.audio.incipit/?"):
            with self.subTest(folder=folder):
                kodi.builtins.clear()
                main.save_radio_state({"phase": "playing", "ui_refresh_requested": True})
                kodi.info_labels["Container.FolderPath"] = folder
                service.refresh_radio_menu_if_visible()
                self.assertEqual(kodi.builtins, ["Container.Refresh"])
        self.assertFalse(service.is_addon_root("plugin://plugin.audio.incipit/?action=saved_mixes"))
        self.assertFalse(service.is_addon_root("plugin://plugin.audio.other/"))

    def test_visible_radio_screen_is_refreshed_once(self):
        main.save_radio_state({"phase": "off", "ui_refresh_requested": True})
        folder = "plugin://plugin.audio.incipit/?action=radio_mode&nonce=1"
        kodi.info_labels["Container.FolderPath"] = folder
        service.refresh_radio_menu_if_visible()
        service.refresh_radio_menu_if_visible()
        self.assertEqual(kodi.builtins, ["Container.Refresh"])  # keeps the focused item

    def test_hidden_radio_screen_is_not_refreshed(self):
        main.save_radio_state({"phase": "off", "ui_refresh_requested": True})
        service.refresh_radio_menu_if_visible()
        self.assertEqual(kodi.builtins, [])

    def test_service_loop_runs_the_radio(self):
        self.start()
        fake_kodi.Player().stop()
        kodi.abort_after_waits = 6

        def wait_one_second(monitor, timeout=0):
            self.clock.advance(1)
            kodi.waits += 1
            return kodi.waits >= kodi.abort_after_waits

        with mock.patch.object(service.xbmc.Monitor, "waitForAbort", side_effect=wait_one_second, autospec=True):
            with mock.patch.object(service, "reset_radio_mode_on_startup"):
                service.main()
        self.assertEqual((self.radio()["phase"], self.radio()["stop_reason"]), ("off", "player_stop"))

    def test_missing_file_search_waits_while_the_radio_is_on(self):
        self.turn_on()
        self.assertTrue(service.radio_is_active())
        kodi.add_media(SONGS[0])
        cache_path = self.save_mix([SONGS[0], "D:\\music\\gone\\gone.mp3"])
        state = main.get_discovery_state()
        state["enabled"] = False  # only the radio is on
        main.save_discovery_state(state)
        service.run_consistency_check()
        self.assertNotIn("missing_file_search", self.read_json(main.mix_meta_path_from_cache_path(cache_path)))


if __name__ == "__main__":
    unittest.main()
