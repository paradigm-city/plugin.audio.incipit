"""Favourite radio stations: saving a station, the list, playing one (always fresh), renaming and removing."""

import os
import unittest
from unittest import mock

from fake_kodi import kodi
from support import main, plugin_query, service
from test_radio_mode import SONGS, RadioTestCase as RadioBase

SONGS_FIRST = SONGS[0]


class FavouriteIconTest(RadioBase):
    def test_icons(self):
        self.start()
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\x.mp3"}])
        self.menu()
        icons = {item.getLabel(): os.path.basename(item.getArt("icon")) for _url, item, _folder in kodi.directory_items}
        self.assertEqual(icons["Station information"], "icon-info.png")
        self.assertEqual(icons["Save as favourite station"], "icon-favourite.png")
        self.assertEqual(icons["Favourite stations (1)"], "DefaultFolder.png")
        with mock.patch.object(main, "station_fanart", return_value="image://artist.jpg/"):
            self.menu()
        fanarts = {item.getLabel(): item.getArt("fanart") for _url, item, _folder in kodi.directory_items}
        self.assertEqual(set(fanarts.values()), {"image://artist.jpg/"})  # every entry, the folder too
        kodi.directory_items.clear()
        self.run_plugin(action="radio_favourites")
        self.assertEqual([os.path.basename(item.getArt("icon")) for _url, item, _folder in kodi.directory_items],
                         ["icon-radio.png"])
        (item,) = [item for _url, item, _folder in kodi.directory_items]
        self.assertEqual(item.getMusicInfoTag().getAlbum(), item.getLabel2())  # the second line Kodi keeps


class FavouriteArtworkTest(RadioBase):
    def collages(self, name):
        folder = os.path.join(kodi.root, "art")
        os.makedirs(folder, exist_ok=True)
        cover, fanart = os.path.join(folder, f"{name}.jpg"), os.path.join(folder, f"{name}_fanart.jpg")
        for path in (cover, fanart):
            with open(path, "wb") as handle:
                handle.write(name.encode())
        return cover, fanart

    def test_saving_a_station_keeps_its_most_recent_collage(self):
        self.start()
        cover, fanart = self.collages("now")
        main.save_radio_state(dict(self.radio(), station_cover=cover, station_fanart=fanart))
        self.run_plugin(action="radio_save_favourite")
        (favourite,) = main.load_radio_favourites()
        self.assertEqual(open(favourite["fanart"], "rb").read(), b"now")  # a copy: the station's collage changes
        self.assertTrue(os.path.basename(favourite["cover"]).startswith(f"favourite_{favourite['id']}_"))
        kodi.directory_items.clear()
        self.run_plugin(action="radio_favourites")
        (item,) = [item for _url, item, _folder in kodi.directory_items]
        self.assertEqual((item.getArt("thumb"), item.getArt("fanart")), (favourite["cover"], favourite["fanart"]))
        self.run_plugin(action="radio_favourite_info", id=favourite["id"])
        self.assertEqual(kodi.windows[-1].properties["image"], favourite["fanart"])

    def test_a_playing_favourite_keeps_its_stations_newest_artwork(self):
        self.start()
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": self.radio()["seed"]}])
        main.save_radio_state(dict(self.radio(), favourite_id="f1"))
        first_cover, first_fanart = self.collages("first")
        self.assertTrue(main.save_favourite_artwork("f1", first_cover, first_fanart))
        old = main.find_radio_favourite(favourite_id="f1")["fanart"]
        state = self.radio()
        self.assertEqual(main.station_fanart(state), old)  # no collage of its own yet: the favourite's
        newer = self.collages("newer")
        with mock.patch.object(main, "make_station_collages", return_value={"cover": newer[0], "fanart": newer[1]}):
            self.assertTrue(service.refresh_station_artwork(state))
        favourite = main.find_radio_favourite(favourite_id="f1")
        self.assertEqual(open(favourite["fanart"], "rb").read(), b"newer")
        self.assertFalse(os.path.exists(old))  # its earlier artwork is gone

    def test_a_favourite_keeps_its_wide_picture_while_the_station_has_only_a_cover(self):
        self.start()
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": self.radio()["seed"]}])
        main.save_radio_state(dict(self.radio(), favourite_id="f1"))
        self.assertTrue(main.save_favourite_artwork("f1", *self.collages("earlier")))
        earlier = main.find_radio_favourite(favourite_id="f1")
        newer_cover, _fanart = self.collages("newer")  # played again: 4 to 7 covers, a cover but no wide one (F56)
        with mock.patch.object(main, "make_station_collages", return_value={"cover": newer_cover, "fanart": ""}):
            self.assertTrue(service.refresh_station_artwork(self.radio()))
        favourite = main.find_radio_favourite(favourite_id="f1")
        self.assertEqual(open(favourite["cover"], "rb").read(), b"newer")
        self.assertFalse(os.path.exists(earlier["cover"]))
        self.assertEqual(favourite["fanart"], earlier["fanart"])
        self.assertEqual(open(favourite["fanart"], "rb").read(), b"earlier")  # still there
        self.assertEqual(main.station_fanart(self.radio()), favourite["fanart"])  # the station's background

    def test_removing_a_favourite_removes_its_artwork(self):
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\a.mp3"}])
        main.save_favourite_artwork("f1", *self.collages("x"))
        artwork = main.find_radio_favourite(favourite_id="f1")["fanart"]
        kodi.respond("yesno", True)
        self.run_plugin(action="radio_remove_favourite", id="f1")
        self.assertFalse(os.path.exists(artwork))


class FavouriteNumberTest(RadioBase):
    def picture(self, name, size):
        from PIL import Image
        folder = os.path.join(kodi.root, "art")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{name}.jpg")
        Image.new("RGB", size, (0, 0, 0)).save(path)
        return path

    def use_font(self):
        font = next((path for path in (r"C:\Program Files\Kodi\media\Fonts\arial.ttf", r"C:\Windows\Fonts\arial.ttf",
                                       "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf") if os.path.isfile(path)), "")
        if not font:
            self.skipTest("no font")
        patcher = mock.patch.object(main, "chart_font_path", return_value=font)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stations_saved_before_numbers_are_numbered_in_the_order_they_were_saved(self):
        main.save_radio_favourites([{"id": "b", "name": "Later", "seed": "D:\\b.mp3", "saved_ts": 20},
                                    {"id": "a", "name": "Earlier", "seed": "D:\\a.mp3", "saved_ts": 10}])
        self.assertEqual({station["id"]: station["number"] for station in main.load_radio_favourites()}, {"a": 1, "b": 2})
        stored = main.load_json_file(main.radio_favourites_path())["stations"]
        self.assertEqual([station["number"] for station in stored], [2, 1])  # kept
        kodi.directory_items.clear()
        self.run_plugin(action="radio_favourites")
        self.assertEqual(self.listed_labels(), ["1. Earlier", "2. Later"])  # in their order

    def test_numbers_only_go_up_and_are_never_given_twice(self):
        main.save_radio_favourites([{"id": "a", "name": "A", "seed": "D:\\a.mp3", "number": 1},
                                    {"id": "c", "name": "C", "seed": "D:\\c.mp3", "number": 3}])
        self.assertEqual(main.next_favourite_number(main.load_radio_favourites()), 4)  # not the gap
        kodi.respond("yesno", True)
        self.run_plugin(action="radio_remove_favourite", id="c")  # the highest
        self.assertEqual(main.next_favourite_number(main.load_radio_favourites()), 4)  # not 3 again
        self.start()
        self.run_plugin(action="radio_save_favourite")
        self.assertEqual([station["number"] for station in main.load_radio_favourites()], [1, 4])

    def test_removing_the_highest_before_any_other_save_keeps_its_number_taken(self):
        main.save_json_file(main.radio_favourites_path(), {"stations": [  # saved before "last_number" was kept
            {"id": "a", "name": "A", "seed": "D:\a.mp3", "number": 1},
            {"id": "b", "name": "B", "seed": "D:\b.mp3", "number": 2}]})
        kodi.respond("yesno", True)
        self.run_plugin(action="radio_remove_favourite", id="b")
        self.assertEqual(main.next_favourite_number(main.load_radio_favourites()), 3)

    def test_the_number_is_drawn_into_the_artwork(self):
        self.use_font()
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\a.mp3", "number": 7}])
        cover, fanart = self.picture("c", (800, 800)), self.picture("f", (1920, 960))
        self.assertTrue(main.save_favourite_artwork("f1", cover, fanart))
        favourite = main.find_radio_favourite(favourite_id="f1")
        self.assertEqual(favourite["artwork_mark"], main.favourite_number_mark(7))
        from PIL import Image
        for kind in ("cover", "fanart"):
            image = Image.open(favourite[kind]).convert("L")
            box = image.point(lambda value: 255 if value > 40 else 0).getbbox()  # where the number is
            self.assertIsNotNone(box, kind)
            left, top, right, bottom = box
            self.assertAlmostEqual((bottom - top) / image.height, main.FAVOURITE_NUMBER_HEIGHT, delta=0.02)
            self.assertGreater(left, image.width / 2)  # lower right
            self.assertGreater(top, image.height / 2)
            # white, see-through: the number's typical brightness (JPEG lets single edge pixels overshoot; with
            # GitHub's fonts the brightest one was 167 instead of 153)
            drawn = sorted(value for value in image.crop(box).getdata() if value > 40)
            self.assertAlmostEqual(drawn[len(drawn) // 2], round(255 * main.FAVOURITE_NUMBER_OPACITY), delta=12)
        self.assertEqual(Image.open(fanart).convert("L").getbbox(), None)  # the station's own collage stays as it is

    def test_artwork_saved_before_numbers_gets_its_number(self):
        self.use_font()
        fanart = self.picture("f", (1920, 960))
        old = os.path.join(main.get_profile_dir(), "covers", "favourite_f1_1_fanart.jpg")
        os.makedirs(os.path.dirname(old), exist_ok=True)
        os.replace(fanart, old)
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\a.mp3", "fanart": old}])
        (favourite,) = main.load_radio_favourites()
        self.assertNotEqual(favourite["fanart"], old)  # a new file: Kodi caches pictures by path
        self.assertFalse(os.path.exists(old))
        self.assertEqual(favourite["artwork_mark"], main.favourite_number_mark(1))
        from PIL import Image
        self.assertIsNotNone(Image.open(favourite["fanart"]).convert("L").point(lambda v: 255 if v > 40 else 0).getbbox())
        self.assertEqual(main.load_radio_favourites()[0]["fanart"], favourite["fanart"])  # once

    def test_a_changed_look_of_the_number_is_drawn_anew_from_the_artwork_without_it(self):
        self.use_font()
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\a.mp3", "number": 7}])
        main.save_favourite_artwork("f1", self.picture("c", (800, 800)), self.picture("f", (1920, 960)))
        before = main.find_radio_favourite(favourite_id="f1")
        from PIL import Image
        self.assertIsNone(Image.open(before["fanart_plain"]).convert("L").getbbox())  # kept without the number
        with mock.patch.object(main, "FAVOURITE_NUMBER_HEIGHT", 0.1):
            (after,) = main.load_radio_favourites()
            self.assertNotEqual(after["fanart"], before["fanart"])
            self.assertFalse(os.path.exists(before["fanart"]))
            image = Image.open(after["fanart"]).convert("L")
            left, top, right, bottom = image.point(lambda value: 255 if value > 40 else 0).getbbox()
            self.assertAlmostEqual((bottom - top) / image.height, 0.1, delta=0.02)  # once, the new height
            self.assertEqual(main.load_radio_favourites()[0]["fanart"], after["fanart"])  # not again

    def test_artwork_saved_without_the_number_by_older_code_gets_it(self):
        self.use_font()
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\a.mp3", "number": 10}])
        main.save_favourite_artwork("f1", self.picture("c", (800, 800)), "")
        stations = main.load_radio_favourites()
        newer = os.path.join(main.get_profile_dir(), "covers", "favourite_f1_99.jpg")  # what a service still running
        os.replace(self.picture("n", (800, 800)), newer)  # the code from before the numbers saved: no number, no
        stations[0]["cover"] = newer  # original, the look of the number unchanged
        main.save_json_file(main.radio_favourites_path(), {"stations": stations})
        (favourite,) = main.load_radio_favourites()
        from PIL import Image
        self.assertNotEqual(favourite["cover"], newer)
        self.assertIsNotNone(Image.open(favourite["cover"]).convert("L").point(lambda v: 255 if v > 40 else 0).getbbox())
        self.assertEqual(favourite["cover_plain"], main.plain_favourite_artwork_path(favourite["cover"]))
        self.assertEqual(main.load_radio_favourites()[0]["cover"], favourite["cover"])  # once

    def test_the_playing_favourites_name_has_its_number(self):
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\a.mp3", "number": 4}])
        self.assertEqual(main.station_name({"favourite_id": "f1", "name": "Night Drive"}), "4. Night Drive")


class FavouriteInfoTest(RadioBase):
    def test_information_shows_the_station_not_a_music_file(self):
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\air.mp3", "seed_label": "Air - La femme",
                                     "intent": "dreamy downtempo", "saved_ts": 1792000000, "openness": 3, "drift": 2}])
        self.run_plugin(action="radio_favourites")
        (item,) = [item for _url, item, _folder in kodi.directory_items]
        self.assertEqual(item.context_menu[1][0], "Information")  # after "Play from the start"
        self.assertEqual(item.getMusicInfoTag().getTitle(), "")  # no title: Kodi adds no "Information" for a music file
        self.run_plugin(action="radio_favourite_info", id="f1")
        window = kodi.windows[-1]
        self.assertEqual((window.properties["heading"], window.properties["facts"]),
                         ("1. Night Drive", "Favourite station | Open | Wander freely"))
        self.assertTrue(window.properties["text"].startswith("Picked song: Air - La femme"))
        window.onFocus(202)
        self.assertEqual(window.properties["text"], "dreamy downtempo")

    def test_the_info_key_opens_the_favourites_information(self):
        main.save_radio_favourites([{"id": "f1", "name": "Night Drive", "seed": "D:\\air.mp3"}])
        self.run_plugin(action="radio_favourites")
        (item,) = [item for _url, item, _folder in kodi.directory_items]
        kodi.info_labels["ListItem.Property(MusicIP.InfoAction)"] = item.getProperty("MusicIP.InfoAction")
        self.run_plugin(action="keyboard_info")
        self.assertEqual(kodi.windows[-1].properties["heading"], "1. Night Drive")

    def test_the_info_key_on_the_radio_entries_opens_the_playing_stations_information(self):
        self.start()
        kodi.directory_items.clear()
        self.run_plugin()  # the first screen
        radio = {item.getLabel(): item for _url, item, _folder in kodi.directory_items}["Radio mode"]
        self.assertEqual(plugin_query(radio.getProperty("MusicIP.InfoAction"))["action"], "radio_info")
        for _url, item, _folder in self.listed("radio_mode"):
            self.assertEqual(plugin_query(item.getProperty("MusicIP.InfoAction"))["action"], "radio_info")
        kodi.info_labels["ListItem.Property(MusicIP.InfoAction)"] = radio.getProperty("MusicIP.InfoAction")
        self.run_plugin(action="keyboard_info")
        self.assertEqual(kodi.windows[-1].properties["tab1"], "Overview")

    def listed(self, action):
        kodi.directory_items.clear()
        self.run_plugin(action=action)
        return list(kodi.directory_items)

    def test_a_removed_favourite(self):
        self.run_plugin(action="radio_favourite_info", id="gone")
        self.assertNotified("This favourite station no longer exists.")


class FavouriteStationsTest(RadioBase):
    def favourites(self):
        return main.load_radio_favourites()

    def save_playing_station(self):
        seed = self.start()
        self.run_plugin(action="radio_save_favourite")
        return seed

    def test_saving_the_playing_station(self):
        seed = self.save_playing_station()
        (favourite,) = self.favourites()
        self.assertEqual(favourite["seed"], seed)
        self.assertEqual(favourite["name"], self.radio()["events"][0]["seed"])  # no AI name: the picked song
        self.assertNotified(f"Saved as favourite station: 1. {favourite['name']}")
        self.assertEqual(self.radio()["favourite_id"], favourite["id"])
        self.assertEqual(self.menu(), ["Scan again", "Station information", "Favourite stations (1)",
                                       "Recent stations (1)", "Stop radio"])

    def test_a_station_is_saved_once(self):
        self.save_playing_station()
        state = self.radio()
        state["favourite_id"] = ""  # e.g. after it was removed and added again elsewhere
        main.save_radio_state(state)
        self.run_plugin(action="radio_save_favourite")
        self.assertEqual(len(self.favourites()), 1)
        self.assertNotified("Already a favourite")

    def test_the_station_name_becomes_the_favourites_name(self):
        self.start()
        main.save_radio_state(dict(self.radio(), name="Bombastic Heroic Metal"))
        self.run_plugin(action="radio_save_favourite")
        self.assertEqual(self.favourites()[0]["name"], "Bombastic Heroic Metal")

    def test_a_favourite_starts_fresh_from_its_picked_song(self):
        seed = self.save_playing_station()
        favourite = self.favourites()[0]
        kodi.go_to(3)
        self.run_plugin(action="radio_stop")
        requests = len(self.source.mix_requests())
        self.run_plugin(action="radio_play_favourite", id=favourite["id"])
        radio = self.radio()
        self.assertEqual((radio["phase"], radio["seed"], radio["favourite_id"], radio["name"]),
                         ("playing", seed, favourite["id"], favourite["name"]))
        self.assertEqual(self.source.mix_requests()[requests]["song"], seed)
        self.assertEqual(kodi.player.file, seed)  # no songs chosen in advance yet (without the checks: never)
        self.assertIn(("setPluginCategory", f"Radio: 1. {favourite['name']}"), self.menu_calls())

    def play_favourite(self, favourite_id="f1"):
        self.run_plugin(action="radio_play_favourite", id=favourite_id)
        return kodi.player.file

    def openers(self):
        return [entry["file"] for entry in self.favourites()[0].get("recent_openers") or []]

    def save_favourite(self, chosen=(), **extra):
        """Favourite f1 from SONGS[10]; chosen: the songs its previous start chose in advance, with today's settings."""
        favourite = dict({"id": "f1", "number": 1, "name": "Night Drive", "seed": SONGS[10],
                          "seed_label": "Artist 11 - Song 11"}, **extra)
        if chosen:
            favourite.update(next_openers=[{"file": path, "label": os.path.basename(path)} for path in chosen],
                             next_openers_key=main.next_openers_key(favourite), next_openers_ts=1800000000)
        main.save_radio_favourites([favourite])
        return favourite

    def test_saving_notes_the_song_the_session_opened_with(self):
        seed = self.save_playing_station()
        self.assertEqual(self.favourites()[0]["recent_openers"], [{"file": seed, "label": self.radio()["opener"]["label"]}])

    def test_a_favourite_opens_with_the_songs_its_previous_start_chose(self):
        kodi.settings["log_radio"] = "true"
        seed = SONGS[10]
        self.save_favourite(chosen=[SONGS[20], SONGS[30]])
        self.assertEqual(self.play_favourite(), SONGS[20])
        # Then the picked song's mix, without the picked song (and without the openers).
        self.assertEqual(kodi.playlist_files(), [SONGS[20], SONGS[30]] + SONGS[11:15])
        request = self.source.mix_requests()[-1]
        self.assertEqual(request["song"], seed)
        self.assertEqual(request["leave_out"], sorted(path.replace("\\", "/") for path in (SONGS[20], SONGS[30])))
        queue = self.radio()["queue"]
        self.assertEqual([(entry.get("checked"), entry.get("opener")) for entry in queue[:3]],
                         [(True, True), (True, True), (None, None)])
        self.assertEqual(self.radio()["seed"], seed)  # still the station's song
        favourite = self.favourites()[0]
        self.assertNotIn("next_openers", favourite)  # used up
        self.assertEqual(self.openers(), [SONGS[20], SONGS[30]])
        started = self.radio()["events"][0]
        self.assertEqual(started["seed"], "Artist 11 - Song 11")  # the picked song, though it didn't play
        self.assertEqual(started["openers"], [queue[0]["label"], queue[1]["label"]])
        lines = main.format_radio_event(started)
        self.assertEqual(lines, ["Station picked: Artist 11 - Song 11",
                                 f"Opened with: {queue[0]['label']}, {queue[1]['label']}, chosen and checked in advance "
                                 f"by the favourite's previous start"])
        overview = main.build_radio_overview(self.radio(), self.radio()["events"])
        self.assertIn(f"Opened with: {queue[0]['label']}, {queue[1]['label']} (chosen and checked in advance", overview)
        self.assertIn("Radio mode: favourite '1. Night Drive' starts; \"Vary first song\" Narrow (2 songs chosen in "
                      "advance); it opens with the 2 song(s) its previous start chose and checked in advance for it",
                      kodi.log_text())

    def test_without_songs_chosen_in_advance_it_opens_with_the_picked_song(self):
        self.save_favourite()
        self.assertEqual(self.play_favourite(), SONGS[10])
        self.assertEqual(self.openers(), [SONGS[10]])
        started = self.radio()["events"][0]
        self.assertIn("no songs chosen in advance yet", started["openers_why"])
        self.assertTrue(main.format_radio_event(started)[1].startswith("Opened with the picked song: no songs chosen"))

    def test_songs_chosen_with_other_settings_are_not_used(self):
        favourite = self.save_favourite(chosen=[SONGS[20], SONGS[30]], openness=1)
        main.save_radio_favourites([dict(favourite, openness=3)])  # Character changed since they were chosen
        self.assertEqual(self.play_favourite(), SONGS[10])
        self.assertIn("judged with another Character", self.radio()["events"][0]["openers_why"])
        favourite = self.save_favourite(chosen=[SONGS[20], SONGS[30]], intent="cold synths")
        main.save_radio_favourites([dict(favourite, intent="warm synths")])  # a new description
        self.assertEqual(self.play_favourite(), SONGS[10])
        self.assertIn("another the saved description", self.radio()["events"][0]["openers_why"])
        self.save_favourite(chosen=[SONGS[20], SONGS[30]], variety=0)
        main.save_radio_favourites([dict(self.favourites()[0], variety=5)])  # variety doesn't change a verdict
        self.assertEqual(self.play_favourite(), SONGS[20])

    def test_a_station_from_a_favourites_picked_song_opens_with_that_song(self):
        seed = SONGS[10]
        self.save_favourite(chosen=[SONGS[20], SONGS[30]],
                            recent_openers=[{"file": SONGS[11], "label": "b"}, {"file": seed, "label": "a"}])
        self.run_plugin(action="radio_start_seed", seed=seed)  # the listener picked the song
        self.assertEqual(kodi.player.file, seed)
        self.assertEqual(self.radio()["favourite_id"], "f1")
        self.assertEqual(self.openers(), [SONGS[11], seed])  # it moves to the latest
        self.assertEqual(len(self.favourites()[0]["next_openers"]), 2)  # kept for its next start from the list

    def test_a_favourite_notes_the_songs_its_last_three_starts_opened_with(self):
        for number in range(4):
            self.save_favourite(chosen=[SONGS[20 + 2 * number], SONGS[21 + 2 * number]],
                                recent_openers=self.favourites()[0].get("recent_openers") if number else [])
            self.play_favourite()
        self.assertEqual(self.openers(), SONGS[22:28])  # 3 starts of 2 songs

    def test_a_broad_favourite_opens_with_five_songs_and_notes_its_last_three_starts(self):
        for number in range(4):
            self.save_favourite(chosen=SONGS[20 + 5 * number:25 + 5 * number], vary_opener=2,
                                recent_openers=self.favourites()[0].get("recent_openers") if number else [])
            self.assertEqual(self.play_favourite(), SONGS[20 + 5 * number])
            self.assertEqual([entry["file"] for entry in self.radio()["queue"][:5]], SONGS[20 + 5 * number:25 + 5 * number])
        self.assertEqual(self.openers(), SONGS[25:40])  # 3 starts of 5 songs

    def test_a_narrow_favourite_uses_the_first_two_of_five_songs_chosen_while_it_was_broad(self):
        self.save_favourite(chosen=SONGS[20:25], vary_opener=1)
        self.play_favourite()
        self.assertEqual(self.radio()["events"][0]["openers"], ["Artist 21 - Song 21", "Artist 22 - Song 22"])
        self.assertNotIn("next_openers", self.favourites()[0])  # used up

    def test_a_favourite_saved_before_the_three_levels_keeps_what_it_had(self):
        self.assertEqual(main.station_opener_level(main.favourite_settings({"vary_opener": True})), 1)  # Narrow
        self.assertEqual(main.station_opener_level(main.favourite_settings({"vary_opener": False})), 0)  # Off
        kodi.settings["radio_vary_opener"] = "true"  # Radio's setting, from before
        self.assertEqual((main.station_opener_level(), main.station_opener_count()), (1, 2))
        kodi.settings["radio_vary_opener"] = "false"
        self.assertEqual((main.station_opener_level(), main.station_opener_count()), (0, 0))
        kodi.settings["radio_vary_opener"] = "2"
        self.assertEqual((main.station_opener_level(), main.station_opener_count()), (2, 5))
        kodi.settings["radio_vary_opener"] = "7"
        self.assertEqual(main.station_opener_level(), 2)

    def test_with_vary_first_song_off_a_favourite_opens_with_its_picked_song(self):
        self.save_favourite(chosen=[SONGS[20], SONGS[30]], vary_opener=False)
        self.assertEqual(self.play_favourite(), SONGS[10])
        self.assertEqual(self.play_favourite(), SONGS[10])  # every time
        self.assertEqual(self.openers(), [SONGS[10]])  # still noted
        self.assertNotIn("openers_why", self.radio()["events"][0])

    def test_a_new_favourite_takes_radios_value_and_keeps_it(self):
        kodi.settings["radio_vary_opener"] = "0"
        seed = self.save_playing_station()
        self.assertEqual(self.favourites()[0]["vary_opener"], 0)
        kodi.settings["radio_vary_opener"] = "2"  # Radio's value changes later: the favourite keeps its own
        self.run_plugin(action="radio_stop")
        self.assertEqual(self.play_favourite(self.favourites()[0]["id"]), seed)

    def test_a_favourite_without_its_own_value_follows_radios(self):
        self.save_favourite(chosen=[SONGS[20], SONGS[30]])  # saved before the setting
        kodi.settings["radio_vary_opener"] = "0"
        self.assertEqual(self.play_favourite(), SONGS[10])
        kodi.settings["radio_vary_opener"] = "1"
        self.assertEqual(self.play_favourite(), SONGS[20])

    def test_vary_first_song_in_the_station_settings(self):
        kodi.settings["log_radio"] = "true"
        self.save_favourite()
        kodi.respond("select", 6, 0)  # Vary first song -> Off
        self.run_plugin(action="radio_favourite_settings", id="f1")
        _method, (heading, options), _kwargs = kodi.dialogs("select")[-1]
        self.assertEqual(heading, "Vary first song of 1. Night Drive")
        self.assertEqual(options, [
            "Off: Always opens with its picked song",
            "Narrow: Opens with a short run of songs close to its picked song",
            "Broad: Opens with a longer run of songs close to its picked song, and they repeat less often"])
        self.assertEqual(self.favourites()[0]["vary_opener"], 0)
        self.assertIn("Vary first song: Off", [line for line, _key in main.favourite_setting_lines(self.favourites()[0])])
        self.assertIn("'1. Night Drive' has \"Vary first song\" Off (was Narrow): it always opens with its picked song "
                      "from its next start on.", kodi.log_text())
        self.run_plugin(action="radio_favourite_info", id="f1")
        overview = kodi.windows[-1].properties["text"]
        self.assertIn("Vary first song: Off", overview)
        self.assertIn("It always opens with its picked song", overview)

    def test_broad_in_the_station_settings(self):
        kodi.settings["log_radio"] = "true"
        self.save_favourite(chosen=[SONGS[20], SONGS[30]])
        kodi.respond("select", 6, 2)  # Vary first song -> Broad
        self.run_plugin(action="radio_favourite_settings", id="f1")
        self.assertEqual(self.favourites()[0]["vary_opener"], 2)
        self.assertIn("Vary first song: Broad", [line for line, _key in main.favourite_setting_lines(self.favourites()[0])])
        self.assertIn("has \"Vary first song\" Broad (was Narrow): it opens with 5 songs chosen and checked in advance "
                      "from its next start on (songs chosen earlier for 2 still open its next start; the start after it "
                      "has 5).", kodi.log_text())
        self.run_plugin(action="radio_favourite_info", id="f1")
        overview = kodi.windows[-1].properties["text"]
        self.assertIn("Vary first song: Broad (5 songs chosen in advance)", overview)
        self.assertIn("Opens with a longer run of songs close to its picked song, and they repeat less often: each "
                      "start chooses 5 songs", overview)
        self.assertEqual(self.play_favourite(), SONGS[20])  # the 2 chosen earlier open it

    def test_the_favourites_information_says_what_its_next_start_opens_with(self):
        self.save_favourite(chosen=[SONGS[20], SONGS[30]],
                            recent_openers=[{"file": SONGS[10], "label": "A - One"}, {"file": SONGS[11], "label": "B - Two"}])
        self.run_plugin(action="radio_favourite_info", id="f1")
        overview = kodi.windows[-1].properties["text"]
        self.assertIn(f"Next start opens with: {os.path.basename(SONGS[20])}, {os.path.basename(SONGS[30])} (chosen ",
                      overview)
        self.assertIn("Opened recently with (the latest last): A - One, B - Two", overview)
        self.save_favourite()
        self.run_plugin(action="radio_favourite_info", id="f1")
        self.assertIn("Next start opens with its picked song: no songs chosen in advance yet",
                      kodi.windows[-1].properties["text"])

    def test_opening_a_favourite_shows_progress_at_once(self):
        self.save_playlist_and_stop()
        favourite = self.favourites()[0]
        kodi.dialog_calls.clear()
        self.run_plugin(action="radio_play_favourite", id=favourite["id"])
        calls = [call for call in kodi.dialog_calls if call[0].startswith("progress")]
        self.assertEqual(calls[0], ("progress.create", (f"Opening 1. {favourite['name']}...", ""), {}))
        texts = [call[1][2] for call in calls if call[0] == "progress.update"]
        self.assertEqual([text for text in texts if text in ("Looking for songs that sound alike", "Starting playback")],
                         ["Looking for songs that sound alike", "Starting playback"])
        self.assertEqual(calls[-1][0], "progress.close")
        self.assertNotified(f"Playing 1. {favourite['name']}.")

    def save_playlist_and_stop(self):
        self.save_playing_station()
        self.run_plugin(action="radio_stop")

    def menu_calls(self):
        self.menu()
        return kodi.directory_calls

    def test_the_list_and_its_context_menu(self):
        self.save_playing_station()
        self.run_plugin(action="radio_stop")
        self.assertEqual(self.menu(), ["Scan stations", "Favourite stations (1)", "Recent stations (1)"])
        kodi.directory_items.clear()
        self.run_plugin(action="radio_favourites")
        (url, item, is_folder), = kodi.directory_items
        self.assertEqual(item.getLabel(), f"1. {self.favourites()[0]['name']}")
        self.assertFalse(is_folder)
        self.assertEqual([label for label, _action in item.context_menu],
                         ["Resume where it left off", "Play from the start", "Information", "Station settings...",
                          "Rename", "Remove from favourite stations"])  # it was played: its recent session resumes
        self.assertTrue(item.getLabel2().endswith("| Balanced | Drift slowly"))

    def test_a_favourite_keeps_the_settings_it_was_saved_with(self):
        kodi.settings.update({"mix_assist_station_strictness": "3", "mix_assist_radio_drift": "2"})
        self.save_playing_station()
        favourite = self.favourites()[0]
        self.assertEqual((favourite["openness"], favourite["drift"]), (3, 2))
        self.assertEqual(self.radio()["settings"], {"variety": 0, "rejectsize": 0, "openness": 3, "drift": 2,
                                                    "perspective": 0, "borderline": False,
                                                    "vary_opener": 1})

    def test_a_favourite_keeps_its_own_variety_artist_rule_and_borderline(self):
        kodi.settings.update(radio_variety="5", radio_reject_size="4", radio_intent_borderline="true",
                             mix_assist_radio_drift="1")
        self.save_playing_station()
        favourite = self.favourites()[0]
        self.assertEqual((favourite["variety"], favourite["rejectsize"], favourite["borderline"]), (5, 4, True))
        kodi.settings.update(radio_variety="0", radio_reject_size="0", radio_intent_borderline="false")
        settings = main.favourite_settings(favourite)
        self.assertEqual(main.radio_mix_parameters(75, settings), {"size": 75, "variety": 5, "rejectsize": 4})
        self.assertEqual(main.get_station_strictness(settings), (1.2, True))
        self.assertEqual(main.radio_mix_parameters(75, {}), {"size": 75, "variety": 0, "rejectsize": 0})

    def test_the_station_settings_list_changes_one_of_them(self):
        self.save_playing_station()
        favourite_id = self.favourites()[0]["id"]
        kodi.respond("select", 0)  # Variety
        kodi.respond("numeric", "7")
        self.run_plugin(action="radio_favourite_settings", id=favourite_id)
        _method, (heading, lines), _kwargs = kodi.dialogs("select")[0]
        self.assertEqual(heading, f"Settings of 1. {self.favourites()[0]['name']}")
        self.assertEqual(lines, ["Variety: 0", "Artists: may repeat", "Character: Balanced", "Drift: Drift slowly",
                                 "Intent: Mixed", "Accept borderline: off", "Vary first song: Narrow"])
        self.assertEqual(self.favourites()[0]["variety"], 7)
        self.assertEqual(self.radio()["settings"]["variety"], 7)  # the playing favourite follows
        kodi.respond("select", 5, 1)  # Accept borderline -> On
        self.run_plugin(action="radio_favourite_settings", id=favourite_id)
        self.assertIs(self.favourites()[0]["borderline"], True)
        kodi.respond("select", 1)
        kodi.respond("numeric", "3")
        self.run_plugin(action="radio_favourite_settings", id=favourite_id)
        self.assertEqual(self.favourites()[0]["rejectsize"], 3)
        self.assertIn("Artists: no repeat within 3 songs", main.favourite_setting_lines(self.favourites()[0])[1][0])

    def test_changing_a_favourites_settings(self):
        self.save_playing_station()
        favourite_id = self.favourites()[0]["id"]
        kodi.respond("select", 1)  # Focused, after Off
        self.run_plugin(action="radio_favourite_setting", id=favourite_id, setting="openness")
        self.assertEqual(self.favourites()[0]["openness"], 0)
        self.assertEqual(self.radio()["settings"]["openness"], 0)  # the playing favourite follows
        kodi.respond("select", 2)  # Wander freely
        self.run_plugin(action="radio_favourite_setting", id=favourite_id, setting="drift")
        self.assertEqual(self.favourites()[0]["drift"], 2)
        self.assertEqual(kodi.dialogs("select")[-1][1][0], f"Drift of 1. {self.favourites()[0]['name']}")

    def test_a_favourites_perspective(self):
        kodi.settings["mix_assist_station_perspective"] = "3"
        self.save_playing_station()
        favourite_id = self.favourites()[0]["id"]
        self.assertEqual(self.favourites()[0]["perspective"], 3)
        kodi.respond("select", 5)  # Functional, after Off
        self.run_plugin(action="radio_favourite_setting", id=favourite_id, setting="perspective")
        _method, (heading, options), _kwargs = kodi.dialogs("select")[-1]
        self.assertEqual(heading, f"Intent of 1. {self.favourites()[0]['name']}")
        self.assertEqual(options[:1] + options[4:5], ["Off: no AI judgement", "Cultural: where it comes from (default)"])
        self.assertEqual((self.favourites()[0]["perspective"], self.radio()["settings"]["perspective"]), (4, 4))
        self.assertEqual(main.favourite_perspective_label(self.favourites()[0]), "Functional")

    def test_a_playing_favourite_follows_a_changed_setting_at_once(self):
        kodi.settings["log_radio"] = "true"
        self.save_playing_station()
        favourite_id = self.favourites()[0]["id"]
        self.tick()
        queued = self.files()
        fresh = [song for song in SONGS if song not in queued][:6]
        self.source.set_mix(queued[0], fresh)
        kodi.respond("select", 0)  # Variety
        kodi.respond("numeric", "7")
        self.run_plugin(action="radio_favourite_settings", id=favourite_id)
        radio = self.tick()  # no checks here: the refill comes at once, with the new variety
        self.assertEqual(self.source.mix_requests()[-1]["variety"], "7")
        self.assertEqual(self.files(), queued[:1] + fresh)  # the songs chosen with variety 0 left
        self.assertEqual(kodi.playlist_files(), self.files())
        event = next(event for event in radio["events"] if event["kind"] == "settings_changed")
        self.assertEqual((event["changes"], event["outdated"]), (["Variety: 0 » 7"], len(queued) - 1))
        self.assertIn("Source: sound engine, variety 7", main.build_radio_overview(radio, radio["events"]))
        self.assertIn("(a favourite; its own: variety, the rest Radio's): Variety: 0 » 7.", kodi.log_text())

    def test_a_favourites_change_is_not_lost_when_a_tick_saves_the_state_meanwhile(self):
        self.save_playing_station()
        favourite_id = self.favourites()[0]["id"]
        self.tick()
        earlier = self.radio()  # as a tick loaded it, before the change
        kodi.respond("select", 1)  # Focused, after Off
        self.run_plugin(action="radio_favourite_setting", id=favourite_id, setting="openness")
        main.save_radio_state(earlier)  # the tick saves what it loaded: the plugin's write is undone (F59)
        radio = self.tick()
        self.assertEqual(radio["settings"]["openness"], 0)  # read from the favourite
        self.assertEqual(radio["applied_settings"]["openness"], 0)
        self.assertTrue(any(event["kind"] == "settings_changed" for event in radio["events"]))

    def files(self):
        return [entry["file"] for entry in self.radio()["queue"]]

    def test_older_favourites_follow_the_global_settings(self):
        main.save_radio_favourites([{"id": "old", "name": "Old", "seed": SONGS_FIRST}])
        kodi.settings["mix_assist_station_strictness"] = "4"
        self.assertEqual(main.favourite_setting_labels(self.favourites()[0]), ("Adventurous", "Drift slowly"))
        self.assertEqual(main.favourite_settings(self.favourites()[0]), {})

    def test_rename_and_remove(self):
        self.save_playing_station()
        favourite_id = self.favourites()[0]["id"]
        kodi.respond("keyboard", "  Night   Drive ")
        self.run_plugin(action="radio_rename_favourite", id=favourite_id)
        self.assertEqual(self.favourites()[0]["name"], "Night Drive")
        self.assertEqual(self.radio()["name"], "Night Drive")
        kodi.respond("yesno", False)
        self.run_plugin(action="radio_remove_favourite", id=favourite_id)
        self.assertEqual(len(self.favourites()), 1)
        kodi.respond("yesno", True)
        self.run_plugin(action="radio_remove_favourite", id=favourite_id)
        self.assertEqual(self.favourites(), [])
        self.assertEqual(self.radio()["favourite_id"], "")

    def test_picking_a_favourites_song_while_scanning_is_that_favourite(self):
        seed = self.save_playing_station()
        favourite = self.favourites()[0]
        self.run_plugin(action="radio_stop")
        self.run_plugin(action="radio_start_seed", seed=seed)
        self.assertEqual((self.radio()["favourite_id"], self.radio()["name"]), (favourite["id"], favourite["name"]))

    def test_a_missing_favourite(self):
        self.run_plugin(action="radio_play_favourite", id="gone")
        self.assertNotified("This favourite station no longer exists.")
        self.assertFalse(os.path.exists(main.radio_favourites_path()))


if __name__ == "__main__":
    unittest.main()
