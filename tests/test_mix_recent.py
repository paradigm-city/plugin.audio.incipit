"""Recent mixes (roadmap I54): the mixes played lately, saved and unsaved, each resumed where it left off. The service
follows a playing mix (it has no state of its own) and keeps it on the store the recent stations use (recent.py)."""

import os
import unittest

import fake_kodi
from fake_kodi import kodi
from support import KodiTestCase, load_addon_module, main, plugin_query, service

recent = load_addon_module("recent")

SONGS = [f"D:\\music\\Artist {n}\\Album\\{n:02d} Song {n}.mp3" for n in range(1, 21)]


class RecentMixTestCase(KodiTestCase):
    def setUp(self):
        super().setUp()
        self.clock = self.use_clock()
        kodi.settings["log_mixing"] = "true"  # what the recent mixes do is in the Mixing log
        for n, file in enumerate(SONGS, start=1):
            kodi.library.add_song(file, title=f"Song {n}", artist=f"Artist {n}", duration=240)

    def entries(self):
        return recent.entries(main.recent_mixes_folder())

    def tick(self, seconds=1):
        self.clock.advance(seconds)
        service.run_recent_mix_tick()

    def play(self, cache_path):
        """The mix plays (as after it was made, or played from its listing), and the service notices."""
        main.play_tracks_as_music_playlist(main.load_mix_by_cache_path(cache_path))
        self.tick()

    def play_on(self, position, seconds=0.0):
        kodi.go_to(position)
        kodi.player.time = float(seconds)
        self.tick()

    def stop_player(self):
        fake_kodi.Player().stop()
        self.tick()
        self.tick(3)

    def listed(self):
        kodi.directory_items.clear()
        self.run_plugin(action="mix_recent")
        return list(kodi.directory_items)

    def mix_mode(self):
        kodi.directory_items.clear()
        self.run_plugin(action="mix_mode")
        return self.listed_labels()

    def resume(self, entry_id=None):
        self.run_plugin(action="mix_resume_recent", id=entry_id or self.entries()[0]["id"])


class FollowTest(RecentMixTestCase):
    def test_a_playing_mix_is_the_first_recent_mix(self):
        cache_path = self.save_mix(SONGS[:6])
        self.play(cache_path)
        (entry,) = self.entries()
        self.assertEqual((entry["cache_path"], entry["position"], entry["saved"]), (cache_path, 0, True))
        self.assertIn("Recent mixes (1)", self.mix_mode())
        (url, item, is_folder), = self.listed()
        self.assertEqual(item.getLabel2(), "Playing now: Artist 1 - Song 1")
        self.assertEqual(os.path.basename(item.getArt("icon")), f"icon-{main.PLAYING_ICON}.png")
        self.assertEqual((plugin_query(url)["action"], is_folder), ("browse_saved_mix", True))  # the playing one opens
        self.assertEqual([label for label, _action in item.context_menu],  # as the first screen's Playing mix
                         ["Information", "Checks...", "Rename", "Check consistency"])
        self.assertIn("Recent mixes: added", kodi.log_text())

    def test_each_new_song_and_now_and_then_the_point_it_has_reached(self):
        cache_path = self.save_mix(SONGS[:6])
        self.play(cache_path)
        self.play_on(2, 50)
        self.assertEqual((self.entries()[0]["position"], self.entries()[0]["current_seconds"]), (2, 50))
        kodi.player.time = 79.0
        self.tick(10)
        self.assertEqual(self.entries()[0]["current_seconds"], 50)  # not every second
        kodi.player.time = 80.0
        self.tick(main.RECENT_MIX_NOTE_SECONDS)
        self.assertEqual(self.entries()[0]["current_seconds"], 80)

    def test_a_stopped_mix_says_where_it_left_off(self):
        cache_path = self.save_mix(SONGS[:6])
        self.play(cache_path)
        self.play_on(2, 95)
        self.stop_player()
        (entry,) = self.entries()
        self.assertEqual((entry["ended"], entry["current_seconds"], entry["position"]), ("player_stop", 95, 2))
        (url, item, is_folder), = self.listed()
        self.assertTrue(item.getLabel2().startswith("Left off at Artist 3 - Song 3 (1:35) | today "), item.getLabel2())
        self.assertEqual((plugin_query(url)["action"], is_folder), ("mix_resume_recent", False))
        self.assertEqual([label for label, _action in item.context_menu],
                         ["Resume where it left off", "Play from the start", "Open the mix", "Information", "Checks...",
                          "Rename", "Check consistency", "Remove from recent mixes"])
        self.assertEqual(plugin_query(item.context_action("Play from the start"))["action"], "mix_play")

    def test_a_short_gap_between_songs_is_not_a_stop(self):
        self.play(self.save_mix(SONGS[:6]))
        fake_kodi.Player().stop()
        self.tick()
        kodi.go_to(1)
        self.tick(1)
        self.assertEqual(self.entries()[0]["ended"], "")

    def test_the_radio_or_another_mix_ends_it(self):
        first = self.save_mix(SONGS[:6])
        self.play(first)
        second = self.save_mix(SONGS[10:16])
        self.play(second)
        self.assertEqual([entry["cache_path"] for entry in self.entries()], [second, first])
        self.assertEqual(self.entries()[1]["ended"], "replaced")
        main.save_radio_state({"phase": "playing"})
        self.tick()
        self.assertEqual(self.entries()[0]["ended"], "radio")

    def test_a_mix_played_from_its_listing(self):
        cache_path = self.save_mix(SONGS[:6])
        playlist = fake_kodi.PlayList(0)  # Kodi queues the listing's own entries
        for song in SONGS[:6]:
            playlist.add(main.addon_url(action="play_track", path=song))
        kodi.go_to(3)  # Kodi may say the entry, not the file, plays
        kodi.player.time = 12.0
        self.tick()
        (entry,) = self.entries()
        self.assertEqual((entry["cache_path"], entry["position"], entry["current_song"]), (cache_path, 3, SONGS[3]))
        kodi.player.time = 50.0
        self.tick(main.RECENT_MIX_NOTE_SECONDS)
        self.assertEqual(self.entries()[0]["current_seconds"], 50)

    def test_songs_that_arent_a_mix_are_not_kept(self):
        kodi.play_file(SONGS[0])
        self.tick()
        self.assertEqual(self.entries(), [])

    def test_kodis_end_keeps_the_playing_mix(self):
        self.play(self.save_mix(SONGS[:6]))
        self.play_on(1, 30)
        service.end_recent_mix(main, "kodi_exit")
        self.assertEqual((self.entries()[0]["ended"], self.entries()[0]["current_seconds"]), ("kodi_exit", 30))


class ResumeTest(RecentMixTestCase):
    def stopped_mix(self, position=2, seconds=95, saved=True):
        cache_path = self.save_mix(SONGS[:6], saved=saved)
        self.play(cache_path)
        self.play_on(position, seconds)
        self.stop_player()
        kodi.playlist.clear()
        return cache_path

    def test_it_plays_from_the_song_it_was_playing_at_the_point_it_had_reached(self):
        cache_path = self.stopped_mix()
        kodi.builtins.clear()
        self.resume()
        self.assertEqual(kodi.playlist_files(), SONGS[:6])
        self.assertEqual((kodi.player.position, kodi.player.time), (2, 95.0))
        self.assertNotified("Resuming")
        self.assertBuiltin("Container.Update(plugin://plugin.audio.incipit/?action=browse_saved_mix")
        history = main.build_mix_history_text(main.get_saved_mix_metadata(cache_path))
        self.assertIn("Resumed from the recent mixes: Artist 3 - Song 3 at 1:35", history)
        self.assertIn("Recent mixes: resumed", kodi.log_text())
        self.assertEqual(len(self.entries()), 1)

    def test_kodi_starting_the_song_from_its_beginning_is_sought_to_the_point(self):
        self.stopped_mix(seconds=120)
        self.resume()
        kodi.player.time = 0.0  # Kodi didn't apply the StartOffset
        self.tick()
        self.assertIn(("seekTime", 120.0), kodi.player.calls)
        self.assertFalse(os.path.exists(main.recent_mix_resume_path()))  # once

    def test_a_song_nearly_over_gives_way_to_the_next(self):
        self.stopped_mix(seconds=232)
        self.resume()
        self.assertEqual((kodi.player.position, kodi.player.time), (3, 0.0))

    def test_it_plays_the_mix_as_it_is_now(self):
        cache_path = self.stopped_mix(position=2)
        tracks = main.load_mix_by_cache_path(cache_path)
        del tracks[2]  # the song it was playing left the mix since
        with open(cache_path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(tracks))
        self.resume()
        self.assertEqual(kodi.playlist_files(), tracks)
        self.assertEqual((kodi.player.position, kodi.player.time), (2, 0.0))  # the song now in its place
        self.assertIn("is no longer in the mix", kodi.log_text())

    def test_an_unsaved_mix_a_new_one_replaced_is_restored_as_the_current_mix(self):
        first = self.save_mix(SONGS[:6], saved=False)
        self.play(first)
        self.play_on(3, 40)
        second = self.save_mix(SONGS[10:16], saved=False)  # deletes the first, as a new mix does
        self.assertFalse(os.path.exists(first))
        self.play(second)
        self.assertEqual([entry["cache_path"] for entry in self.entries()], [second, first])
        (_url, item, _folder), = [listed for listed in self.listed() if listed[1].getLabel2().startswith("Left")]
        self.assertTrue(item.getLabel2().endswith("| not saved"))
        self.assertEqual([label for label, _action in item.context_menu],
                         ["Resume where it left off", "Play from the start", "Remove from recent mixes"])  # nothing to open
        self.assertEqual(plugin_query(item.context_action("Play from the start"))["start"], "1")  # restored first
        self.resume(main.recent_mix_id(first))
        self.assertEqual(main.load_mix_by_cache_path(first), SONGS[:6])
        self.assertEqual(main.get_current_mix_cache_path(), first)
        self.assertFalse(main.is_mix_saved(main.load_json_file(main.mix_meta_path_from_cache_path(first))))
        self.assertFalse(os.path.exists(second))  # unsaved, replaced by the restored one
        self.assertEqual((kodi.player.position, kodi.player.time), (3, 40.0))
        self.assertIn("Restored from the recent mixes",
                      main.build_mix_history_text(main.get_saved_mix_metadata(first)))

    def test_a_mix_saved_later_is_the_saved_mix_in_the_list(self):
        cache_path = self.stopped_mix(saved=False)
        self.resume()
        main.save_current_mix(cache_path, "Night Drive")
        (entry,) = self.entries()
        (_url, item, _folder), = self.listed()
        self.assertEqual(item.getLabel(), "Night Drive")
        self.assertFalse(item.getLabel2().endswith("not saved"))
        self.assertEqual(entry["id"], main.recent_mix_id(cache_path))

    def test_the_playing_mix_is_not_resumed_again(self):
        cache_path = self.save_mix(SONGS[:6])
        self.play(cache_path)
        self.play_on(2, 10)
        self.resume()
        self.assertNotified("Already playing")
        self.assertEqual(kodi.player.position, 2)

    def test_play_from_the_start(self):
        cache_path = self.stopped_mix(position=3, seconds=60)
        kodi.builtins.clear()
        self.run_plugin(action="mix_play", cache_path=cache_path)
        self.assertEqual(kodi.playlist_files(), SONGS[:6])
        self.assertEqual((kodi.player.position, kodi.player.time), (0, 0.0))
        self.assertNotified("Playing")
        self.assertBuiltin("Container.Update(plugin://plugin.audio.incipit/?action=browse_saved_mix")
        self.assertIn("Play from the start:", kodi.log_text())
        self.tick()
        self.assertEqual((self.entries()[0]["position"], self.entries()[0]["ended"]), (0, ""))

    def test_play_from_the_start_of_a_mix_whose_files_are_gone(self):
        first = self.save_mix(SONGS[:6], saved=False)
        self.play(first)
        self.play_on(3, 40)
        second = self.save_mix(SONGS[10:16], saved=False)
        self.play(second)
        self.run_plugin(action="mix_resume_recent", id=main.recent_mix_id(first), start="1")
        self.assertEqual(main.get_current_mix_cache_path(), first)
        self.assertEqual((kodi.player.position, kodi.player.time), (0, 0.0))
        self.assertNotIn("Resumed from the recent mixes",
                         main.build_mix_history_text(main.get_saved_mix_metadata(first)))

    def test_the_playing_mix_isnt_played_again(self):
        cache_path = self.save_mix(SONGS[:6])
        self.play(cache_path)
        self.play_on(2, 10)
        self.run_plugin(action="mix_play", cache_path=cache_path)
        self.assertNotified("Already playing")
        self.assertEqual(kodi.player.position, 2)

    def test_rename_from_the_menu(self):
        cache_path = self.stopped_mix()
        kodi.respond("keyboard", "Night Drive")
        self.run_plugin(action="mix_rename", cache_path=cache_path)
        self.assertEqual(main.mix_name(main.get_saved_mix_metadata(cache_path)), "Night Drive")
        self.assertEqual(self.listed()[0][1].getLabel(), "Night Drive")

    def test_resuming_ends_a_playing_station(self):
        self.stopped_mix()
        main.save_radio_state({"phase": "playing", "queue": [{"file": SONGS[19], "label": "x"}], "seed": SONGS[19]})
        self.resume()
        self.assertEqual(main.get_radio_state()["stop_reason"], "mix_started")


class SizeTest(RecentMixTestCase):
    def test_the_setting_says_how_many_are_kept(self):
        kodi.settings["mix_recent_size"] = "2"
        mixes = [self.save_mix(SONGS[start:start + 5]) for start in (0, 5, 10)]
        for cache_path in mixes:
            self.play(cache_path)
        self.assertEqual([entry["cache_path"] for entry in self.entries()], mixes[:0:-1])
        self.assertIn("left the list: more than 2 kept", kodi.log_text())

    def test_none_are_kept_at_0(self):
        kodi.settings["mix_recent_size"] = "0"
        self.play(self.save_mix(SONGS[:6]))
        self.assertEqual(self.entries(), [])
        self.assertNotIn("Recent mixes (1)", " ".join(self.mix_mode()))

    def test_removing_one(self):
        self.play(self.save_mix(SONGS[:6]))
        self.stop_player()
        entry_id = self.entries()[0]["id"]
        self.run_plugin(action="mix_remove_recent", id=entry_id)  # it asks first: No
        self.assertEqual(len(self.entries()), 1)
        self.assertIn("The saved mix stays.", kodi.dialog_calls[-1][1][1])
        kodi.respond("yesno", True)
        self.run_plugin(action="mix_remove_recent", id=entry_id)
        self.assertEqual(self.entries(), [])
        self.assertBuiltin("Container.Refresh")


if __name__ == "__main__":
    unittest.main()
