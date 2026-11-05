"""The playback screen (I36, prototype): a feed of stories laid onto Kodi's full-screen music screen while a station
or a mix plays."""

import fake_kodi
from fake_kodi import kodi
from support import SourceTestCase, load_addon_module, main, service

playback_screen = load_addon_module("playback_screen")
VIS = playback_screen.VISUALISATION_WINDOW

SONGS = [f"D:\\music\\Artist {n}\\Album\\{n:02d} Song {n}.mp3" for n in range(1, 21)]


class PlaybackScreenTest(SourceTestCase):
    def setUp(self):
        super().setUp()
        self.clock = self.use_clock()
        for n, file in enumerate(SONGS, start=1):
            kodi.library.add_song(file, title=f"Song {n}", artist=f"Artist {n}", duration=240)
        for index, seed in enumerate(SONGS):
            self.source.set_mix(seed, [SONGS[(index + k) % len(SONGS)] for k in range(1, 5)])
        kodi.info_labels.update({"MusicPlayer.Title": "Song 1", "MusicPlayer.Artist": "Artist 1",
                                 "MusicPlayer.Album": "Album", "MusicPlayer.Year": "1977",
                                 "MusicPlayer.Cover": "D:\\music\\Artist 1\\Album\\folder.jpg",
                                 "MusicPlayer.offset(1).Title": "Song 2", "MusicPlayer.offset(1).Artist": "Artist 2"})
        self.screen = playback_screen.PlaybackScreen(service.load_plugin_module)
        playback_screen.RATINGS.clear()

    def start_station(self):
        self.run_plugin(action="radio_on")
        self.run_plugin(action="radio_play")
        self.clock.advance(5)
        service.run_radio_tick()

    def tick(self, seconds=1):
        self.clock.advance(seconds)
        self.screen.tick()

    def controls(self):
        return kodi.window_controls.get(VIS, [])

    def texts(self):
        return [control.args[0] if isinstance(control, fake_kodi.ControlLabel) else control.text
                for control in self.controls() if not isinstance(control, fake_kodi.ControlImage)]

    def test_nothing_outside_the_full_screen_music_screen(self):
        self.start_station()
        self.tick()
        self.assertEqual(self.controls(), [])

    def test_a_station_gets_its_feed_starting_with_the_song(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        texts = self.texts()
        self.assertEqual(texts[:3], ["[B]NOW PLAYING[/B]", "Song 1", "Artist 1"])
        self.assertIn("Album · 1977", texts)
        animated = [control for control in self.controls() if control.animations]
        self.assertTrue(animated and all(control.visible for control in animated))  # the front card fades in
        x, _y, width, _height = self.controls()[0].rect
        self.assertEqual(x + width, 1920 - playback_screen.MARGIN)

    def kickers(self):
        return [text for text in self.texts() if text.startswith("[B]")]

    def rate(self, path, **values):
        """Character's rating of the song's album, as a check would have stored it."""
        unit = main.mix_assist_library.resolve([path], main.execute_jsonrpc, {})[0]
        store = main.mix_assist_cache.RatingCache(main.mix_assist_cache_path())
        rating = dict(dict.fromkeys(main.mix_assist_dimensions.SCALE_KEYS, 5.0), sounding_year=1985.0,
                      description="Rated by test")
        rating.update(values)
        store.put(unit["key"], rating, "test", "test")
        store.close()

    def add_check(self, **event):
        state = main.get_radio_state()
        state["events"] = state.get("events", []) + [dict(event, ts=int(self.clock.now))]
        main.save_radio_state(state)

    def test_the_stories_rotate_and_go_down_the_feed(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        first = list(self.controls())
        self.tick(playback_screen.ROTATE_SECONDS - 2)
        self.assertEqual(self.controls(), first)  # not yet
        self.tick(2)
        texts = self.texts()
        self.assertEqual(texts[0], "[B]WHY THIS SONG[/B]")
        self.assertIn("Song 1", texts[-1:])  # now a small card below
        self.assertFalse(any(control in self.controls() for control in first))
        self.tick(playback_screen.ROTATE_SECONDS)
        self.assertEqual(self.kickers(), ["[B]ON AIR[/B]", "[B]WHY THIS SONG[/B]", "[B]NOW PLAYING[/B]"])
        for _ in range(4):
            self.tick(playback_screen.ROTATE_SECONDS)
        self.assertEqual(len(self.kickers()), 1 + playback_screen.EARLIER)

    def test_a_new_song_brings_every_card_up_to_date(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.tick(playback_screen.ROTATE_SECONDS)
        self.tick(playback_screen.ROTATE_SECONDS)  # On air in front, Why this song and Now playing below
        self.rate(kodi.playlist[1][0], energy=9.0)
        kodi.go_to(1)
        kodi.info_labels["MusicPlayer.Title"] = "Song 2"
        self.tick()
        texts = self.texts()
        self.assertEqual(texts[:2], ["[B]NOW PLAYING[/B]", "Song 2"])
        self.assertEqual(self.kickers()[1:], ["[B]ON AIR[/B]", "[B]WHY THIS SONG[/B]"])
        self.assertEqual(texts[-1], "Rated by test")  # the small card is the new song's, not the old one's

    def test_why_this_song_from_the_checks(self):
        self.start_station()
        self.rate(kodi.player.file, energy=7.5, mood=2.5, production=9.0, sounding_year=1987.0)
        self.add_check(kind="refill", profile=dict(energy=7.0, mood=3.0, production=4.0, sounding_year=1988,
                                                   description="Dark, driving synth anthems"),
                       removed=[{"track": "Suede - She", "reason": "Mid-90s guitar Britpop, wrong era"}])
        stories = {item["kind"]: item for item in playback_screen.build_stories(main, self.clock.now)}
        why = stories["judgement"]
        self.assertEqual(why["title"], "Rated by test")
        self.assertIn("Like the station: energy driving, mood brooding", why["body"])
        self.assertIn("sounds like 1987", why["body"])
        self.assertIn("Apart: production glossy, where the station is natural.", why["body"])
        self.assertTrue(why["meta"].startswith("The picked song"))  # the station's first song
        self.assertEqual(stories["sound"]["title"], "Dark, driving synth anthems")
        self.assertEqual(stories["sound"]["body"],
                         "energy driving · mood brooding · production natural · sounds like 1988")
        turned = stories["turned_down"]
        self.assertEqual((turned["title"], turned["body"]), ("Suede - She", "Mid-90s guitar Britpop, wrong era"))
        self.assertEqual([item["kind"] for item in playback_screen.build_stories(main, self.clock.now)],
                         [kind for kind in playback_screen.ORDER if kind in stories])

    def test_leaving_the_screen_takes_the_feed_away(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        kodi.window_id = 10502
        self.tick()
        self.assertEqual(self.controls(), [])
        kodi.window_id = VIS
        self.tick()
        self.assertTrue(self.controls())
        kodi.window_controls[VIS] = []  # Kodi unloaded the window when it was left: the controls went with it
        kodi.window_id = 10000
        self.tick()
        self.assertEqual(self.screen.controls, [])

    def test_music_that_is_neither_a_station_nor_a_mix_gets_none(self):
        kodi.play_file(SONGS[0])
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.controls(), [])

    def test_a_mix_gets_its_own_story(self):
        kodi.play_file(SONGS[0])
        kodi.respond("select", 0)
        self.run_plugin(action="generate_current_mix")
        kodi.window_id = VIS
        self.tick()
        self.tick(playback_screen.ROTATE_SECONDS)
        self.assertEqual(self.texts()[:3],
                         ["[B]WHY THIS SONG[/B]", "Not rated yet", "Character Balanced · Intent Mixed"])
        self.tick(playback_screen.ROTATE_SECONDS)
        texts = self.texts()
        self.assertEqual(texts[0], "[B]MIX[/B]")
        self.assertIn("Created ", " ".join(texts))

    def test_a_station_that_ends_takes_its_feed_with_it(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        main.end_playing_station("manual_stop")
        self.tick(playback_screen.ROTATE_SECONDS)
        self.assertEqual(self.controls(), [])


class LayoutTest(SourceTestCase):
    def test_a_long_story_stays_in_its_column_and_on_the_screen(self):
        front = playback_screen.story("source", "On air", "A very long station name that needs two lines",
                                      "word " * 200, "Picked song: X", image="cover.jpg")
        earlier = [playback_screen.story("now_playing", "Now playing", "Song " * 20)] * 2
        specs = playback_screen.feed_layout(1920, front, earlier)
        left, right = 1920 - playback_screen.MARGIN - playback_screen.COLUMN_WIDTH, 1920 - playback_screen.MARGIN
        for spec in specs:
            self.assertGreaterEqual(spec["x"], left)
            self.assertLessEqual(spec["x"] + spec["w"], right)
        self.assertLessEqual(max(spec["y"] + spec["h"] for spec in specs), 1080)

    def test_shorten_ends_at_a_sentence_or_a_word(self):
        self.assertEqual(playback_screen.shorten("One two three. Four five six.", 20), "One two three.")
        self.assertEqual(playback_screen.shorten("alpha beta gamma delta epsilon", 18), "alpha beta gamma …")
        self.assertEqual(playback_screen.shorten("  short\n text ", 50), "short text")
