"""Recent stations (roadmap I53): the stations played lately, favourites and unsaved ones, each resumed where it left
off; the store they are kept in (recent.py), which the recent mixes are to share."""

import os
import tempfile
import shutil
import unittest

import fake_kodi
from fake_kodi import kodi
from support import load_addon_module, main, plugin_query, service
from test_radio_mode import SONGS, RadioTestCase

recent = load_addon_module("recent")


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


class RecentTestCase(RadioTestCase):
    def setUp(self):
        super().setUp()
        kodi.settings["log_radio"] = "true"  # what the recent stations do is in the Radio log

    def entries(self):
        return recent.entries(main.recent_stations_folder())

    def snapshot(self, entry_id):
        return recent.snapshot(main.recent_stations_folder(), entry_id)

    def listed(self):
        kodi.directory_items.clear()
        self.run_plugin(action="radio_recent")
        return list(kodi.directory_items)

    def play_on(self, position, seconds=0.0):
        """The station's playlist moves on to position, seconds into the song; the service notices."""
        kodi.go_to(position)
        kodi.player.time = float(seconds)
        return self.tick()

    def stop_player(self):
        fake_kodi.Player().stop()
        self.tick()
        return self.tick(3)


class ListTest(RecentTestCase):
    def test_a_playing_station_is_the_first_recent_station(self):
        self.start()
        self.assertIn("Recent stations (1)", self.menu())
        (url, item, is_folder), = self.listed()
        self.assertEqual(item.getLabel(), self.radio()["events"][0]["seed"])  # no AI name: its picked song
        self.assertEqual(item.getLabel2(), f"Playing now: {self.radio()['current_label']}")
        self.assertEqual(os.path.basename(item.getArt("icon")), f"icon-{main.PLAYING_ICON}.png")
        self.assertEqual(plugin_query(url)["action"], "radio_info")  # the playing one: its information
        self.assertFalse(is_folder)
        self.assertEqual([label for label, _action in item.context_menu],  # as the first screen's Current station
                         ["Information", "Save as favourite station", "Scan again", "Stop radio"])
        self.assertEqual(plugin_query(item.getProperty("MusicIP.InfoAction"))["action"], "radio_info")

    def test_a_stopped_station_says_where_it_left_off(self):
        self.start()
        self.play_on(2, 95)
        label = self.radio()["current_label"]
        self.run_plugin(action="radio_stop")
        self.assertEqual(self.menu(), ["Scan stations", "Recent stations (1)"])
        (url, item, _folder), = self.listed()
        self.assertTrue(item.getLabel2().startswith(f"Left off at {label} (1:35) | today "), item.getLabel2())
        self.assertEqual(os.path.basename(item.getArt("icon")), "icon-radio.png")
        self.assertEqual(plugin_query(url)["action"], "radio_resume_recent")
        self.assertEqual([label for label, _action in item.context_menu],
                         ["Resume where it left off", "Play from the start", "Information", "Save as favourite station",
                          "Remove from recent stations"])
        self.assertEqual(plugin_query(item.context_action("Play from the start"))["action"], "radio_restart_recent")
        self.assertEqual(plugin_query(item.getProperty("MusicIP.InfoAction"))["action"], "radio_recent_info")
        (entry,) = self.entries()
        self.assertEqual((entry["ended"], entry["current_seconds"], entry["position"]), ("manual_stop", 95, 2))

    def test_the_most_recent_first_and_each_ending_keeps_its_station(self):
        self.start()
        first = self.radio()["recent_id"]
        self.turn_on()  # Scan again: the playing station is kept before the scan replaces it
        self.assertEqual([entry["id"] for entry in self.entries()], [first])
        self.assertEqual(self.entries()[0]["ended"], "scan_again")
        self.run_plugin(action="radio_play")
        second = self.radio()["recent_id"]
        self.assertNotEqual(first, second)
        self.stop_player()
        self.assertEqual([entry["id"] for entry in self.entries()], [second, first])
        self.assertEqual(self.entries()[0]["ended"], "player_stop")

    def test_a_station_started_from_a_song_replaces_the_playing_one_after_keeping_it(self):
        self.start()
        first = self.radio()["recent_id"]
        self.run_plugin(action="radio_start_seed", seed=SONGS[20])
        self.assertEqual([entry["id"] for entry in self.entries()], [self.radio()["recent_id"], first])
        self.assertEqual(self.entries()[1]["ended"], "replaced")

    def test_a_mix_that_replaces_the_station_keeps_it(self):
        self.start()
        main.play_tracks_as_music_playlist([SONGS[30], SONGS[31]])
        (entry,) = self.entries()
        self.assertEqual(entry["ended"], "mix_started")

    def test_kodis_restart_keeps_the_station_that_played(self):
        self.start()
        self.play_on(1, 42)
        service.reset_radio_mode_on_startup()
        (entry,) = self.entries()
        self.assertEqual((entry["ended"], entry["current_seconds"], entry["position"]), ("startup_reset", 42, 1))

    def test_every_new_song_updates_its_snapshot(self):
        self.start()
        self.play_on(3, 0)
        (entry,) = self.entries()
        self.assertEqual(entry["position"], 3)
        self.assertEqual(self.snapshot(entry["id"])["current_position"], 3)
        self.assertNotIn("ui_refresh_requested", self.snapshot(entry["id"]))  # nothing of the playback that ended

    def test_its_collages_are_kept_when_it_ends(self):
        self.start()
        folder = os.path.join(kodi.root, "art")
        os.makedirs(folder)
        collages = {}
        for kind in ("cover", "fanart"):
            collages[kind] = os.path.join(folder, f"{kind}.jpg")
            with open(collages[kind], "wb") as handle:
                handle.write(kind.encode())
        main.save_radio_state(dict(self.radio(), station_cover=collages["cover"], station_fanart=collages["fanart"]))
        self.run_plugin(action="radio_stop")
        (entry,) = self.entries()
        for kind in ("cover", "fanart"):
            self.assertNotEqual(entry[kind], collages[kind])  # a copy: the next station's collages replace them
            self.assertEqual(read_bytes(entry[kind]), kind.encode())
        (_url, item, _folder), = self.listed()
        self.assertEqual((item.getArt("thumb"), item.getArt("fanart")), (entry["cover"], entry["fanart"]))


class ResumeTest(RecentTestCase):
    def stopped_station(self, position=2, seconds=95):
        self.start()
        self.play_on(position, seconds)
        before = self.radio()
        self.run_plugin(action="radio_stop")
        self.assertEqual(kodi.playlist, [])
        return before

    def resume(self, entry_id=None):
        entry_id = entry_id or self.entries()[0]["id"]
        self.run_plugin(action="radio_resume_recent", id=entry_id)
        return self.radio()

    def test_it_plays_on_from_the_song_it_was_playing_at_the_point_it_had_reached(self):
        before = self.stopped_station()
        state = self.resume()
        self.assertEqual(kodi.playlist_files(), [entry["file"] for entry in before["queue"]])
        self.assertEqual((kodi.player.position, kodi.player.file, kodi.player.time),
                         (2, before["current_song"], 95.0))
        self.assertEqual((state["phase"], state["recent_id"], state["current_position"]),
                         ("playing", before["recent_id"], 2))
        self.assertEqual((state["seen"], state["seeds"], state["played"]), (before["seen"], before["seeds"], before["played"]))
        self.assertEqual(state["events"][-1]["kind"], "resumed")
        self.assertIn("Resumed from the recent stations", main.build_radio_history(state["events"]))
        self.assertNotified("Resuming")
        self.assertIn("Recent stations: resumed", kodi.log_text())
        self.assertEqual(len(self.entries()), 1)  # the same station, not a new one

    def test_it_refills_as_before_without_repeating_its_songs(self):
        before = self.stopped_station()
        self.resume()
        self.play_on(len(kodi.playlist) - 1)
        state = self.radio()
        self.assertGreater(len(state["queue"]), len(before["queue"]) - 2)
        files = [entry["file"] for entry in state["queue"]]
        self.assertEqual(len(files), len(set(files)))

    def test_kodi_starting_the_song_from_its_beginning_is_sought_to_the_point(self):
        self.stopped_station(seconds=120)
        self.resume()
        kodi.player.time = 0.0  # Kodi didn't apply the StartOffset
        self.tick()
        self.assertIn(("seekTime", 120.0), kodi.player.calls)
        self.assertEqual(self.radio()["resume_seconds"], 0)  # once
        kodi.player.calls.clear()
        kodi.player.time = 0.0
        self.tick()
        self.assertNotIn(("seekTime", 120.0), kodi.player.calls)

    def test_no_seek_when_kodi_began_at_the_point(self):
        self.stopped_station(seconds=120)
        self.resume()
        self.tick()
        self.assertFalse([call for call in kodi.player.calls if call[0] == "seekTime"])
        self.assertIn("began at 2:00", kodi.log_text())

    def test_a_song_only_just_begun_starts_from_its_beginning(self):
        self.stopped_station(seconds=6)
        self.resume()
        self.assertEqual((kodi.player.position, kodi.player.time), (2, 0.0))

    def test_a_song_nearly_over_gives_way_to_the_next(self):
        self.stopped_station(position=2, seconds=232)  # the songs are 240 s long
        state = self.resume()
        self.assertEqual((kodi.player.position, kodi.player.time, state["current_position"]), (3, 0.0, 3))

    def test_what_its_checks_turned_down_is_kept(self):
        self.start()
        main.save_radio_state(dict(self.radio(), rejected=["x"], rejected_with="2|0"))
        self.run_plugin(action="radio_stop")
        self.assertEqual(self.snapshot(self.entries()[0]["id"])["rejected"], ["x"])
        self.assertEqual(self.resume()["rejected"], ["x"])

    def test_resuming_replaces_a_playing_station_after_keeping_it(self):
        self.stopped_station()
        resumed = self.entries()[0]["id"]
        self.start()
        other = self.radio()["recent_id"]
        self.resume(resumed)
        self.assertEqual([entry["id"] for entry in self.entries()], [resumed, other])
        self.assertEqual(self.entries()[1]["ended"], "replaced")

    def test_the_playing_station_is_not_resumed_again(self):
        self.start()
        playlist = list(kodi.playlist)
        self.resume(self.radio()["recent_id"])
        self.assertEqual(kodi.playlist, playlist)
        self.assertNotified("Already playing")

    def test_a_station_without_its_snapshot(self):
        self.stopped_station()
        entry_id = self.entries()[0]["id"]
        os.remove(recent.snapshot_path(main.recent_stations_folder(), entry_id))
        self.resume(entry_id)
        self.assertNotified("This station can no longer be resumed.")
        self.assertEqual(self.radio()["phase"], "off")

    def test_it_ends_as_any_station_ends(self):
        self.stopped_station()
        self.resume()
        self.tick(5)
        self.assertEqual(self.stop_player()["stop_reason"], "player_stop")


class FavouriteTest(RecentTestCase):
    def test_a_station_saved_while_it_plays_becomes_the_favourite_in_the_list(self):
        self.start()
        self.run_plugin(action="radio_stop")
        unsaved = self.entries()[0]["id"]
        self.run_plugin(action="radio_resume_recent", id=unsaved)
        self.run_plugin(action="radio_save_favourite")
        (favourite,) = main.load_radio_favourites()
        (entry,) = self.entries()
        self.assertEqual((entry["id"], entry["favourite_id"]), (unsaved, favourite["id"]))
        (_url, item, _folder), = self.listed()
        self.assertEqual(item.getLabel(), main.favourite_title(favourite))

    def test_a_favourite_is_listed_once_with_its_latest_session(self):
        self.start()
        self.run_plugin(action="radio_save_favourite")
        favourite_id = self.radio()["favourite_id"]
        first = self.radio()["recent_id"]
        self.run_plugin(action="radio_play_favourite", id=favourite_id)  # fresh, as from the favourites
        latest = self.radio()["recent_id"]
        self.assertNotEqual(first, latest)
        self.assertEqual([entry["id"] for entry in self.entries()], [latest])
        self.assertFalse(os.path.exists(recent.snapshot_path(main.recent_stations_folder(), first)))

    def test_a_resumed_favourite_follows_its_name_and_settings_as_they_are_now(self):
        self.start()
        self.run_plugin(action="radio_save_favourite")
        favourite_id = self.radio()["favourite_id"]
        self.run_plugin(action="radio_stop")
        stations = main.load_radio_favourites()
        stations[0].update(name="Renamed", drift=2)
        main.save_radio_favourites(stations)
        state = self.resume_first()
        self.assertEqual((state["favourite_id"], state["name"], state["settings"]["drift"]), (favourite_id, "Renamed", 2))
        self.assertEqual(self.listed()[0][1].getLabel(), "1. Renamed")

    def test_a_removed_favourite_resumes_as_an_unsaved_station(self):
        self.start()
        self.run_plugin(action="radio_save_favourite")
        self.run_plugin(action="radio_stop")
        kodi.respond("yesno", True)
        self.run_plugin(action="radio_remove_favourite", id=self.radio()["favourite_id"])
        self.assertEqual(self.resume_first()["favourite_id"], "")
        self.assertIn("was removed meanwhile", kodi.log_text())

    def test_a_favourite_starts_afresh_as_from_the_favourites(self):
        seed = self.start()
        self.run_plugin(action="radio_save_favourite")
        favourite_id = self.radio()["favourite_id"]
        self.play_on(3)
        self.run_plugin(action="radio_stop")
        self.run_plugin(action="radio_restart_recent", id=self.entries()[0]["id"])
        state = self.radio()
        self.assertEqual((state["phase"], state["favourite_id"], state["seed"]), ("playing", favourite_id, seed))
        self.assertEqual(state["current_position"], 0)
        self.assertEqual(len(self.entries()), 1)

    def test_a_station_that_left_off_can_be_saved_as_a_favourite_from_the_list(self):
        self.start()
        self.play_on(2, 40)
        self.run_plugin(action="radio_stop")
        (entry,) = self.entries()
        (_url, item, _folder), = self.listed()
        self.assertEqual(plugin_query(item.context_action("Save as favourite station"))["action"], "radio_save_recent")
        self.run_plugin(action="radio_save_recent", id=entry["id"])
        (favourite,) = main.load_radio_favourites()
        (saved,) = self.entries()  # in its place: it didn't play
        self.assertEqual((saved["id"], saved["favourite_id"], saved["last_ts"]), (entry["id"], favourite["id"], entry["last_ts"]))
        self.assertEqual(self.snapshot(entry["id"])["favourite_id"], favourite["id"])
        self.assertEqual(self.radio()["phase"], "off")  # nothing starts
        self.assertIn("saved as favourite", kodi.log_text())
        (_url, item, _folder), = self.listed()
        self.assertEqual([label for label, _action in item.context_menu],
                         ["Resume where it left off", "Play from the start", "Information", "Station settings...",
                          "Rename", "Remove from recent stations"])
        self.assertEqual(plugin_query(item.context_action("Play from the start"))["action"], "radio_play_favourite")
        self.run_plugin(action="radio_save_recent", id=entry["id"])
        self.assertEqual(len(main.load_radio_favourites()), 1)  # once

    def test_the_favourites_list_resumes_a_favourites_latest_session_too(self):
        self.start()
        self.run_plugin(action="radio_save_favourite")
        favourite_id = self.radio()["favourite_id"]
        kodi.directory_items.clear()
        self.run_plugin(action="radio_favourites")
        (url, item, _folder), = kodi.directory_items
        self.assertEqual(plugin_query(url)["action"], "radio_info")  # it plays: the click opens its information
        self.assertEqual(os.path.basename(item.getArt("icon")), f"icon-{main.PLAYING_ICON}.png")
        self.assertEqual([label for label, _action in item.context_menu],
                         ["Information", "Station settings...", "Rename", "Scan again", "Stop radio"])
        self.run_plugin(action="radio_stop")
        kodi.directory_items.clear()
        self.run_plugin(action="radio_favourites")
        (url, item, _folder), = kodi.directory_items
        self.assertEqual(plugin_query(url)["action"], "radio_play_favourite")
        resume = plugin_query(item.context_action("Resume where it left off"))
        self.assertEqual((resume["action"], resume["id"]), ("radio_resume_recent", self.entries()[0]["id"]))
        self.assertEqual(self.entries()[0]["favourite_id"], favourite_id)

    def resume_first(self):
        self.run_plugin(action="radio_resume_recent", id=self.entries()[0]["id"])
        return self.radio()


class InformationTest(RecentTestCase):
    def test_a_station_that_left_off_shows_where_it_left_off(self):
        self.start()
        self.play_on(2, 95)
        label = self.radio()["current_label"]
        self.run_plugin(action="radio_stop")
        self.run_plugin(action="radio_recent_info", id=self.entries()[0]["id"])
        window = kodi.windows[-1]
        self.assertTrue(window.properties["facts"].startswith("Picked song: "), window.properties["facts"])
        self.assertIn("| today ", window.properties["facts"])
        self.assertIn(f"Left off at: {label} (1:35)", window.properties["text"])
        self.assertIn("Last played: ", window.properties["text"])
        self.assertNotIn("Now playing", window.properties["text"])

    def test_the_playing_one_shows_the_station_as_it_plays(self):
        self.start()
        self.run_plugin(action="radio_recent_info", id=self.entries()[0]["id"])
        self.assertIn("Now playing: ", kodi.windows[-1].properties["text"])


class StartAfreshTest(RecentTestCase):
    def test_an_unsaved_station_starts_anew_from_its_picked_song(self):
        seed = self.start()
        self.play_on(3)
        self.run_plugin(action="radio_stop")
        earlier = self.entries()[0]["id"]
        self.run_plugin(action="radio_restart_recent", id=earlier)
        state = self.radio()
        self.assertEqual((state["phase"], state["seed"], state["current_position"]), ("playing", seed, 0))
        self.assertEqual([entry["id"] for entry in self.entries()], [state["recent_id"], earlier])


class SizeTest(RecentTestCase):
    def station(self, index):
        self.run_plugin(action="radio_start_seed", seed=SONGS[index])
        return self.radio()["recent_id"]

    def test_the_setting_says_how_many_are_kept(self):
        kodi.settings["radio_recent_size"] = "2"
        first, second, third = self.station(0), self.station(10), self.station(20)
        self.assertEqual([entry["id"] for entry in self.entries()], [third, second])
        self.assertFalse(os.path.exists(recent.snapshot_path(main.recent_stations_folder(), first)))
        self.assertIn("left the list: more than 2 kept", kodi.log_text())

    def test_a_lowered_setting_shortens_the_list(self):
        ids = [self.station(index) for index in (0, 10, 20)]
        kodi.settings["radio_recent_size"] = "1"
        self.assertEqual(self.menu()[-2:], ["Recent stations (1)", "Stop radio"])
        self.assertEqual([entry["id"] for entry in self.entries()], [ids[-1]])

    def test_none_are_kept_at_0(self):
        kodi.settings["radio_recent_size"] = "0"
        self.start()
        self.run_plugin(action="radio_stop")
        self.assertEqual(self.entries(), [])
        self.assertEqual(self.menu(), ["Scan stations"])

    def test_removing_one(self):
        self.station(0)
        self.run_plugin(action="radio_stop")
        entry_id = self.entries()[0]["id"]
        (_url, item, _folder), = self.listed()
        self.assertEqual(plugin_query(item.context_action("Remove from recent stations"))["id"], entry_id)
        self.run_plugin(action="radio_remove_recent", id=entry_id)  # it asks first: No
        self.assertEqual(len(self.entries()), 1)
        self.assertIn("It can't be resumed then.", kodi.dialog_calls[-1][1][1])
        kodi.respond("yesno", True)
        self.run_plugin(action="radio_remove_recent", id=entry_id)
        self.assertEqual(self.entries(), [])
        self.assertBuiltin("Container.Refresh")


class StoreTest(unittest.TestCase):
    """recent.py on its own: the shared store of the recent stations and, later, the recent mixes."""

    def setUp(self):
        self.folder = os.path.join(tempfile.mkdtemp(prefix="incipit-recent-"), "store")
        self.addCleanup(shutil.rmtree, os.path.dirname(self.folder), True)

    def ids(self):
        return [entry["id"] for entry in recent.entries(self.folder)]

    def test_the_most_recent_first_and_at_most_size(self):
        for entry_id in ("a", "b", "c"):
            recent.remember(self.folder, {"id": entry_id}, {"state": entry_id}, size=2)
        self.assertEqual(self.ids(), ["c", "b"])
        self.assertEqual(recent.snapshot(self.folder, "b"), {"state": "b"})
        self.assertEqual(recent.snapshot(self.folder, "a"), {})  # gone with its entry
        recent.remember(self.folder, {"id": "b", "more": 1}, None, size=2)  # again: first, its snapshot kept
        self.assertEqual(self.ids(), ["b", "c"])
        self.assertEqual((recent.find(self.folder, "b")["more"], recent.snapshot(self.folder, "b")), (1, {"state": "b"}))

    def test_an_entry_can_replace_others(self):
        recent.remember(self.folder, {"id": "a", "favourite_id": "f"}, {}, size=5)
        recent.remember(self.folder, {"id": "b"}, {}, size=5)
        left = recent.remember(self.folder, {"id": "c", "favourite_id": "f"}, {}, size=5,
                               replaces=lambda other: other.get("favourite_id") == "f")
        self.assertEqual(self.ids(), ["c", "b"])
        self.assertEqual([entry["id"] for entry in left], ["a"])

    def test_size_0_keeps_none(self):
        recent.remember(self.folder, {"id": "a"}, {"x": 1}, size=3)
        recent.remember(self.folder, {"id": "b"}, {"x": 2}, size=0)
        self.assertEqual(self.ids(), [])
        self.assertEqual(os.listdir(self.folder), [recent.INDEX])

    def test_update_remove_and_trim(self):
        for entry_id in ("a", "b", "c"):
            recent.remember(self.folder, {"id": entry_id}, {}, size=5)
        self.assertEqual(recent.update(self.folder, "b", name="B")["name"], "B")
        self.assertEqual(self.ids(), ["c", "b", "a"])  # in its place
        self.assertIsNone(recent.update(self.folder, "x", name="X"))
        self.assertEqual(recent.remove(self.folder, "c")["id"], "c")
        self.assertEqual([entry["id"] for entry in recent.trim(self.folder, 1)], ["a"])
        self.assertEqual(self.ids(), ["b"])

    def test_ids_must_be_safe_file_names(self):
        with self.assertRaises(ValueError):
            recent.remember(self.folder, {"id": "../x"}, {}, size=3)
        self.assertEqual(recent.snapshot(self.folder, "../x"), {})

    def test_pictures_are_copies_and_a_kind_without_a_new_one_keeps_its_last(self):
        source = os.path.join(os.path.dirname(self.folder), "source")
        os.makedirs(source)
        paths = {}
        for name in ("cover1", "fanart1", "cover2"):
            paths[name] = os.path.join(source, f"{name}.jpg")
            with open(paths[name], "wb") as handle:
                handle.write(name.encode())
        first = recent.keep_pictures(self.folder, "a", paths["cover1"], paths["fanart1"])
        second = recent.keep_pictures(self.folder, "a", paths["cover2"], "")
        self.assertNotEqual(second["cover"], first["cover"])  # a new name: Kodi caches by path
        self.assertFalse(os.path.exists(first["cover"]))
        self.assertEqual(second["fanart"], first["fanart"])  # no new wide picture: the last one stays
        self.assertEqual(read_bytes(second["cover"]), b"cover2")
        self.assertEqual(sorted(recent.picture_files(self.folder, "a")), sorted(second.values()))
        recent.remove_files(self.folder, "a")
        self.assertEqual(recent.picture_files(self.folder, "a"), [])

    def test_a_damaged_index_counts_as_empty(self):
        os.makedirs(self.folder)
        with open(os.path.join(self.folder, recent.INDEX), "w") as handle:
            handle.write("{not json")
        self.assertEqual(recent.entries(self.folder), [])
        recent.remember(self.folder, {"id": "a"}, {}, size=3)
        self.assertEqual(self.ids(), ["a"])


if __name__ == "__main__":
    unittest.main()
