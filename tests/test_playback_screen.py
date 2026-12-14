"""The playback screen (I36, prototype): two windows laid onto Kodi's full-screen music screen while a station or a
mix plays, "On air" above (what is played) and "Context" below (beyond it), each turning its pages in place."""

import json
import os
import shutil
import tempfile
from unittest import mock

import fake_kodi
from fake_kodi import kodi
from support import SourceTestCase, load_addon_module, main, service
from test_discogs import FakeDiscogs, answers_for

playback_screen = load_addon_module("playback_screen")
REAL_MIX_ASSIST_ASK = main.mix_assist_ask
VIS = playback_screen.VISUALISATION_WINDOW
UPPER, LOWER = playback_screen.UPPER_SECONDS, playback_screen.LOWER_SECONDS

SONGS = [f"D:\\music\\Artist {n}\\Album\\{n:02d} Song {n}.mp3" for n in range(1, 21)]
NOTES = {"notes": [{"kind": "background", "headline": "Born in Basildon", "text": "Synth-pop from Essex."},
                   {"kind": "era", "headline": "The mid-eighties", "text": "Cold war, warm synths."},
                   {"kind": "scene", "headline": "Mute Records", "text": "Daniel Miller's label."}]}
NOT_FOUND = {"found": False, "text": "", "sources": []}
DISCOGS_BIO = ("Electronic duo of [a=Vince Clarke (2)] and [a1458], on [l7801] since 1985. [b]Members:[/b] both.\n"
               "See [url=https://www.discogs.com/artist/1]Discogs[/url].")
DISCOGS_NAMES = {"a1458": "Andy Bell", "l7801": "Mute"}
ALBUM_NOTE = {"found": True, "text": "Recorded in Berlin in 1976 with Conny Plank. Their third album.",
              "sources": ["Wikipedia", "Discogs"]}


class ScreenCase(SourceTestCase):
    """A library, a station's mixes, a song playing; the screen and its helpers."""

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
        self.asked = []
        self.album_asked = []  # (message, the request's options)
        self.album_answer = NOT_FOUND
        patcher = mock.patch.object(main, "mix_assist_ask", lambda: self.fake_ask)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.discogs = FakeDiscogs(answers_for(DISCOGS_NAMES))  # never the real Discogs
        patcher = mock.patch.object(playback_screen.discogs, "urlopen", self.discogs)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.screen = playback_screen.PlaybackScreen(service.load_plugin_module)
        playback_screen.RATINGS.clear()

    def fake_ask(self, prompt, schema, message, **kwargs):
        if prompt == playback_screen.ALBUM_PROMPT:
            self.album_asked.append((message, kwargs))
            return self.album_answer
        self.asked.append(message)
        return NOTES

    def start_station(self):
        self.run_plugin(action="radio_on")
        self.run_plugin(action="radio_play")
        self.clock.advance(5)
        service.run_radio_tick()

    def tick(self, seconds=1):
        self.clock.advance(seconds)
        self.screen.tick()
        for thread in (self.screen.context.thread, self.screen.albums.thread, self.screen.names.thread):
            if thread:
                thread.join(5)

    def next_lower(self):
        """On to the window below's next page: it may wait a few seconds for the one above (never both at once)."""
        shown = self.screen.lower.shown_ts
        self.tick(LOWER)
        for _ in range(playback_screen.QUIET_SECONDS + 1):
            if self.screen.lower.shown_ts != shown:
                return
            self.tick()
        self.fail("the window below didn't turn")

    def window_texts(self, which):
        controls = getattr(self.screen, which).controls
        return [control.args[0] if isinstance(control, fake_kodi.ControlLabel) else control.text
                for control in controls if not isinstance(control, fake_kodi.ControlImage)]

    def dots(self, which):
        """The window's page dots, ● for the shown page (in the highlight colour), ○ for the others."""
        return "".join("●" if control.kwargs.get("colorDiffuse") == self.screen.accent else "○"
                       for control in getattr(self.screen, which).controls
                       if isinstance(control, fake_kodi.ControlImage) and control.args[0] == playback_screen.DOT_IMAGE)

    def kicker(self, which):
        return self.window_texts(which)[0]

    def rate(self, path, **values):
        """Character's rating of the song's album, as a check would have stored it."""
        unit = main.mix_assist_library.resolve([path], main.execute_jsonrpc, {})[0]
        store = main.mix_assist_cache.RatingCache(main.mix_assist_cache_path())
        rating = dict(dict.fromkeys(main.mix_assist_dimensions.SCALE_KEYS, 5.0), sounding_year=1985.0,
                      description="Rated by test")
        rating.update(values)
        store.put(unit["key"], rating, "test", "test")
        store.close()

    def add_event(self, **event):
        state = main.get_radio_state()
        state["events"] = state.get("events", []) + [dict(event, ts=int(self.clock.now))]
        main.save_radio_state(state)


class PlaybackScreenTest(ScreenCase):
    def test_nothing_outside_the_full_screen_music_screen(self):
        self.start_station()
        self.tick()
        self.assertEqual(kodi.window_controls.get(VIS, []), [])

    def test_a_station_gets_both_windows(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        upper = self.window_texts("upper")
        self.assertEqual(upper[0], "[B]NOW PLAYING[/B]")
        self.assertEqual(self.dots("upper"), "●○○○")  # the pages (song, why, on air, up next) and which one this is
        self.assertEqual(upper[1:3], ["Song 1", "Artist 1"])
        self.assertEqual(self.kicker("lower"), "[B]THE STATION'S JOURNEY[/B]")
        self.assertEqual(len(kodi.window_controls[VIS]), len(self.screen.controls))
        _x, upper_y, _w, upper_h = self.screen.upper.controls[0].rect
        _x, lower_y, _w, _h = self.screen.lower.controls[0].rect
        self.assertEqual(lower_y, upper_y + upper_h + playback_screen.GAP)

    def test_the_window_above_turns_its_pages_in_place(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        kickers = [self.kicker("upper")]
        for _ in range(4):
            self.tick(UPPER)
            kickers.append(self.kicker("upper"))
        self.assertEqual(kickers, ["[B]NOW PLAYING[/B]", "[B]WHY THIS SONG[/B]", "[B]ON AIR[/B]", "[B]UP NEXT[/B]",
                                   "[B]NOW PLAYING[/B]"])
        self.assertEqual(len(kodi.window_controls[VIS]), len(self.screen.controls))  # the old pages are gone

    def test_a_new_song_starts_the_window_above_again(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.tick(UPPER)
        lower = list(self.screen.lower.controls)
        kodi.go_to(1)
        kodi.info_labels["MusicPlayer.Title"] = "Song 2"
        self.tick()
        self.assertEqual(self.window_texts("upper")[:2], ["[B]NOW PLAYING[/B]", "Song 2"])
        self.assertEqual(self.dots("upper"), "●○○○")
        self.assertEqual(self.screen.lower.controls, lower)  # the context stays

    def test_the_context_comes_from_claude_once_and_turns_slowly(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()  # shown: the notes are asked for in the background
        self.assertEqual(len(self.asked), 1)
        self.assertIn("Seed: ", self.asked[0])
        self.next_lower()
        self.assertEqual(self.kicker("lower"), "[B]BACKGROUND[/B]")
        self.assertEqual(self.window_texts("lower")[1:3], ["Born in Basildon", "Synth-pop from Essex."])
        for expected in ("[B]THE ERA[/B]", "[B]THE SCENE[/B]", "[B]THE STATION'S JOURNEY[/B]"):
            self.next_lower()
            self.assertEqual(self.kicker("lower"), expected)
        self.assertEqual(len(self.asked), 1)
        stored = json.load(open(os.path.join(main.get_profile_dir(), playback_screen.CONTEXT_FILE), encoding="utf-8"))
        self.assertEqual(len(stored), 1)

    def test_the_two_windows_never_change_at_once(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        changes = []
        for _ in range(3 * LOWER):
            before = (self.screen.upper.shown_ts, self.screen.lower.shown_ts)
            self.tick()
            after = (self.screen.upper.shown_ts, self.screen.lower.shown_ts)
            changes.append((after[0] != before[0], after[1] != before[1]))
        self.assertNotIn((True, True), changes)
        self.assertGreaterEqual(sum(lower for _upper, lower in changes), 2)

    def test_nothing_about_what_wont_be_heard(self):
        self.start_station()
        self.add_event(kind="refill", seed="Artist 3 - Song 3", checked=True, added=["Artist 4 - Song 4"],
                       removed=[{"track": "Suede - She", "reason": "Mid-90s guitar Britpop"}],
                       skipped=[{"track": "Blur - Girls", "reason": "Too cheerful"}])
        upper, lower = playback_screen.build_pages(main, self.clock.now)
        refills = next(item for item in lower if item["kind"] == "refills")
        self.assertEqual((refills["title"], refills["body"]),
                         ("1 song added from Artist 3 - Song 3", "Artist 4 - Song 4"))
        everything = json.dumps(upper + lower)
        self.assertNotIn("Suede", everything)
        self.assertNotIn("Blur", everything)

    def test_why_this_song_from_the_checks(self):
        self.start_station()
        self.rate(kodi.player.file, energy=7.5, mood=2.5, production=9.0, sounding_year=1987.0)
        self.add_event(kind="refill", profile=dict(energy=7.0, mood=3.0, production=4.0, sounding_year=1988,
                                                   description="Dark, driving synth anthems"))
        upper, _lower = playback_screen.build_pages(main, self.clock.now)
        pages = {item["kind"]: item for item in upper}
        why = pages["judgement"]
        self.assertEqual(why["title"], "Rated by test")
        self.assertIn("Like the station: energy driving, mood brooding", why["body"])
        self.assertIn("sounds like 1987", why["body"])
        self.assertIn("Apart: production glossy, where the station is natural.", why["body"])
        self.assertTrue(why["meta"].startswith("The picked song"))  # the station's first song
        self.assertEqual(pages["sound"]["title"], "Dark, driving synth anthems")
        self.assertEqual(pages["sound"]["body"],
                         "energy driving · mood brooding · production natural · sounds like 1988")
        self.assertEqual([item["kind"] for item in upper],
                         [kind for kind in playback_screen.UPPER_ORDER if kind in pages])

    def test_leaving_the_screen_takes_the_windows_away(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        kodi.window_id = 10502
        self.tick()
        self.assertEqual(kodi.window_controls[VIS], [])
        kodi.window_id = VIS
        self.tick()
        self.assertTrue(kodi.window_controls[VIS])
        kodi.window_controls[VIS] = []  # Kodi unloaded the window when it was left: the controls went with it
        kodi.window_id = 10000
        self.tick()
        self.assertEqual(self.screen.controls, [])

    def test_music_that_is_neither_a_station_nor_a_mix_gets_none(self):
        kodi.play_file(SONGS[0])
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(kodi.window_controls.get(VIS, []), [])

    def test_a_mix_gets_its_own_pages(self):
        kodi.play_file(SONGS[0])
        kodi.respond("select", 0)
        self.run_plugin(action="generate_current_mix")
        kodi.window_id = VIS
        self.tick()
        self.tick(UPPER)
        self.assertEqual(self.window_texts("upper")[:3],
                         ["[B]WHY THIS SONG[/B]", "Not rated yet", "Character Balanced · Intent Mixed"])
        self.assertEqual(self.dots("upper"), "○●○○")
        self.tick(UPPER)
        texts = self.window_texts("upper")
        self.assertEqual(texts[0], "[B]MIX[/B]")
        self.assertIn("Created ", " ".join(texts))

    def test_a_station_that_ends_takes_its_windows_with_it(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        main.end_playing_station("manual_stop")
        self.tick(UPPER)
        self.assertEqual(kodi.window_controls[VIS], [])

    def test_without_claude_the_context_is_what_the_station_knows(self):
        def no_cli():
            raise main.mix_assist_claude.ClaudeError(main.mix_assist_claude.NOT_FOUND, "The Claude CLI was not found.")

        with mock.patch.object(main, "mix_assist_ask", no_cli):
            self.start_station()
            kodi.window_id = VIS
            self.tick()
            self.next_lower()
        self.assertEqual(self.kicker("lower"), "[B]THE STATION'S JOURNEY[/B]")
        self.assertEqual(self.asked, [])


class LibraryTextTest(ScreenCase):
    # about as long as Depeche Mode's description in the listener's library (3,676 characters)
    BIO = ("Depeche Mode are an English electronic band formed in Basildon in 1980. " * 3
           + "\n\nShort second paragraph.\nAnd a third one."
           + "\n\n" + "A very long paragraph about the later years, sentence after sentence. " * 45)
    SHORT_BIO = (("Depeche Mode are an English electronic band formed in Basildon in 1980. " * 4).strip()
                 + "\n\nShort second paragraph.\nAnd a third one.")

    def setUp(self):
        super().setUp()
        kodi.info_labels.update({"MusicPlayer.Property(Artist_Description)": self.BIO,
                                 "MusicPlayer.Property(Album_Description)": "Their sixth album."})

    def scrolled_by(self, item, seconds=LOWER):
        """When the page's text has scrolled by to its end, in ms after it is shown (0 for a text that fits)."""
        visible = playback_screen.lower_visible_lines(item["title"])
        timing = playback_screen.scroll_timing(item["body"], visible, seconds)
        if not timing:
            return 0
        lines = playback_screen.lines_needed(item["body"], playback_screen.WRAP_CHARS)
        return timing[0] + (lines - visible) * timing[1]

    def test_a_long_description_scrolls_on_a_page_of_its_own(self):
        kodi.info_labels["MusicPlayer.Property(Artist_Description)"] = self.SHORT_BIO
        pages = playback_screen.library_pages()
        artist = [item for item in pages if item["kind"] == "artist"]
        self.assertEqual(len(artist), 1)  # not cut into pages: it scrolls
        self.assertEqual(artist[0]["meta"], "From Kodi's library")
        self.assertEqual(artist[0]["body"], self.SHORT_BIO.replace("\n\n", "\n"))
        self.assertGreater(self.scrolled_by(artist[0]), 0)
        self.assertLessEqual(self.scrolled_by(artist[0]), (LOWER - playback_screen.SCROLL_END) * 1000)
        album = [item for item in pages if item["kind"] == "album"]
        self.assertEqual([(item["title"], item["body"], item["meta"]) for item in album],
                         [("Album (1977)", "Their sixth album.", "From Kodi's library")])
        self.assertEqual(self.scrolled_by(album[0]), 0)  # it fits: it stands still

    def test_the_window_below_scrolls_a_long_text(self):
        kodi.info_labels["MusicPlayer.Property(Artist_Description)"] = self.SHORT_BIO
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.kicker("lower"), "[B]THE ARTIST[/B]")
        box = next(control for control in self.screen.lower.controls
                   if isinstance(control, fake_kodi.ControlTextBox) and control.scroll)
        self.assertEqual(box.text, self.SHORT_BIO.replace("\n\n", "\n"))  # all of it, nothing cut off
        delay, line, end = box.scroll
        self.assertEqual((delay, end), (playback_screen.SCROLL_DELAY * 1000, playback_screen.SCROLL_END * 1000))
        self.assertLessEqual(line, playback_screen.SCROLL_LINE_SLOW * 1000)
        visible = playback_screen.lower_visible_lines("Artist 1")
        self.assertEqual(box.rect[3], visible * playback_screen.LINE["body"])  # as high as the window shows
        card = self.screen.lower.controls[0].rect
        self.assertLessEqual(box.rect[1] + box.rect[3], card[1] + card[3])
        self.assertTrue(self.dots("lower").startswith("●○"))  # the artist's one page, then the album's ...

    def test_only_a_very_long_description_comes_in_parts_each_scrolled_by_in_time(self):
        pages = playback_screen.library_pages()
        artist = [item for item in pages if item["kind"] == "artist"]
        self.assertTrue(2 <= len(artist) <= 4, len(artist))  # before: 22 parts of 4 lines
        self.assertTrue(all(item["title"] == "Artist 1" for item in artist))
        self.assertEqual(artist[0]["meta"], f"From Kodi's library · 1 of {len(artist)}")
        for item in artist:
            self.assertLessEqual(self.scrolled_by(item), (LOWER - playback_screen.SCROLL_END) * 1000, item["body"])
        self.assertIn("Short second paragraph.\nAnd a third one.", artist[0]["body"])  # together
        self.assertTrue(artist[0]["body"].startswith("Depeche Mode are"))
        self.assertTrue(all(item["body"].endswith(".") for item in artist))  # at sentences, not mid-sentence
        self.assertEqual(" ".join(" ".join(item["body"].split()) for item in artist),
                         " ".join(self.BIO.split()))  # nothing cut off
        slow = [item for item in playback_screen.library_pages(seconds=300) if item["kind"] == "artist"]
        self.assertEqual(len(slow), 1)  # five minutes a page: time enough for all of it
        self.assertLessEqual(self.scrolled_by(slow[0], 300), (300 - playback_screen.SCROLL_END) * 1000)
        quick = [item for item in playback_screen.library_pages(seconds=15) if item["kind"] == "artist"]
        self.assertGreater(len(quick), len(artist))
        for item in quick:
            self.assertLessEqual(self.scrolled_by(item, 15), (15 - playback_screen.SCROLL_END) * 1000)

    def test_at_fifteen_seconds_a_page_the_parts_are_few_even_and_scroll(self):
        # the listener, 2026-12-13: at 15 s 18 parts of 4 lines, none scrolling, each read 6 times over in its time
        parts = [item for item in playback_screen.library_pages(seconds=15) if item["kind"] == "artist"]
        self.assertLessEqual(len(parts), 5)
        lengths = [playback_screen.lines_needed(item["body"], playback_screen.WRAP_CHARS) for item in parts]
        self.assertLessEqual(max(lengths) - min(lengths), 2, lengths)  # not a full part and a short rest
        visible = playback_screen.lower_visible_lines("Artist 1")
        for item in parts:
            delay, line, end = playback_screen.scroll_timing(item["body"], visible, 15)  # each one scrolls
            self.assertGreaterEqual(line, playback_screen.SCROLL_LINE_FAST * 1000)
            self.assertLessEqual(self.scrolled_by(item, 15), (15 - playback_screen.SCROLL_END) * 1000)

    def test_the_parts_follow_the_pace_set(self):
        kodi.settings["playback_screen_lower_seconds"] = "300"
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.window_texts("lower")[-1], "From Kodi's library")  # one page, no "1 of"

    def test_a_new_song_turns_the_window_below_to_its_artist(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.kicker("lower"), "[B]THE ARTIST[/B]")
        self.next_lower()
        self.assertEqual(self.kicker("lower"), "[B]THE ARTIST[/B]")  # its second part
        self.assertIn("2 of", self.window_texts("lower")[-1])
        kodi.go_to(1)
        kodi.info_labels.update({"MusicPlayer.Title": "Song 2", "MusicPlayer.Artist": "Artist 2"})
        self.tick()
        self.assertEqual(self.window_texts("upper")[1], "Song 2")
        self.assertIn("2 of", self.window_texts("lower")[-1])  # not at the same moment
        for _ in range(playback_screen.QUIET_SECONDS):
            self.tick()
        self.assertEqual(self.window_texts("lower")[:2], ["[B]THE ARTIST[/B]", "Artist 2"])
        self.assertIn("1 of", self.window_texts("lower")[-1])

    def test_a_sentence_too_long_for_a_part_goes_on_in_the_next(self):
        sentence = "The line-up consisted of " + ", ".join(f"member {n} (keyboards)" for n in range(30)) + "."
        parts = playback_screen.chunks(sentence, 4)
        self.assertGreater(len(parts), 1)
        self.assertEqual(" ".join(parts), sentence)  # nothing cut off
        self.assertTrue(all(playback_screen.lines_needed(part) <= 4 for part in parts))

    def test_the_same_artist_goes_on_where_it_was(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.next_lower()
        self.assertIn("2 of", self.window_texts("lower")[-1])
        kodi.go_to(1)
        kodi.info_labels["MusicPlayer.Title"] = "Song 2"  # the same artist
        self.tick()
        for _ in range(playback_screen.QUIET_SECONDS):
            self.tick()
        self.assertIn("2 of", self.window_texts("lower")[-1])

    def test_without_descriptions_a_new_song_leaves_the_window_below_alone(self):
        kodi.info_labels.update({"MusicPlayer.Property(Artist_Description)": "",
                                 "MusicPlayer.Property(Album_Description)": ""})
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        shown = self.screen.lower.shown_ts
        kodi.go_to(1)
        self.tick()
        for _ in range(playback_screen.QUIET_SECONDS + 1):
            self.tick()
        self.assertEqual(self.screen.lower.shown_ts, shown)


class LayoutTest(SourceTestCase):
    def test_both_windows_stay_in_their_column_and_on_the_screen(self):
        long = playback_screen.page("source", "On air", "A very long station name that needs two lines or more",
                                    "word " * 200, "Picked song: X", image="cover.jpg")
        left, right = 1920 - playback_screen.MARGIN - playback_screen.COLUMN_WIDTH, 1920 - playback_screen.MARGIN
        for which in ("upper", "lower"):
            specs = playback_screen.window_layout(1920, which, long, 0, 5, "cover.jpg")
            card = specs[0]
            for spec in specs:
                self.assertGreaterEqual(spec["x"], left)
                self.assertLessEqual(spec["x"] + spec["w"], right)
                self.assertLessEqual(spec["y"] + spec["h"], card["y"] + card["h"], spec)
            self.assertLessEqual(card["y"] + card["h"], 1080)

    def test_the_dots_stay_right_of_the_kicker_however_many_pages(self):
        left, right = 1920 - playback_screen.MARGIN - playback_screen.COLUMN_WIDTH, 1920 - playback_screen.MARGIN
        for count in (2, 5, 12, 17, 22, 40):
            for kicker in ("The artist", "The station's journey"):
                item = playback_screen.page("artist", kicker, "Depeche Mode", "Text.", "From Kodi's library")
                specs = playback_screen.window_layout(1920, "lower", item, 1, count)
                kicker_end = left + playback_screen.PAD + len(kicker) * playback_screen.KICKER_CHAR
                marks = [spec for spec in specs if spec.get("dot") or spec.get("align") == "right"]
                self.assertTrue(marks)
                for spec in marks:
                    self.assertGreaterEqual(spec["x"], kicker_end, (count, kicker))  # beside the kicker, not on it
                    self.assertLessEqual(spec["x"] + spec["w"], right - playback_screen.PAD)
                dots = [spec for spec in marks if spec.get("dot")]
                if dots:
                    self.assertEqual(len(dots), count)
                    self.assertEqual([spec["color"] == "accent" for spec in dots].index(True), 1)
                else:  # too many for dots: a counter
                    self.assertEqual([spec["text"] for spec in marks], [f"2 / {count}"])
        many = playback_screen.window_layout(1920, "lower", item, 2, 40)
        self.assertNotIn(True, [spec.get("dot", False) for spec in many])

    def test_the_counter_is_right_aligned_in_kodi(self):
        screen = playback_screen.PlaybackScreen(lambda: None)
        pages = [playback_screen.page("artist", "The artist", "Depeche Mode", f"Part {n}.", "") for n in range(40)]
        screen.show(screen.lower, pages, 2, 0.0)
        counter = [control for control in screen.lower.controls
                   if isinstance(control, fake_kodi.ControlLabel) and control.args[0] == "3 / 40"]
        self.assertEqual(len(counter), 1)
        self.assertEqual(counter[0].kwargs["alignment"], playback_screen.XBFONT_RIGHT)

    def test_shorten_and_fit_lines(self):
        self.assertEqual(playback_screen.shorten("One two three. Four five six.", 20), "One two three.")
        self.assertEqual(playback_screen.shorten("alpha beta gamma delta epsilon", 18), "alpha beta gamma …")
        self.assertEqual(playback_screen.shorten("  short\n text ", 50), "short text")
        self.assertEqual(playback_screen.fit_lines("a\nb\nc\nd", 2), "a\nb")
        fitted = playback_screen.fit_lines("word " * 100, 2)
        self.assertLessEqual(len(fitted), 2 * playback_screen.BODY_CHARS + 2)  # with " …"


class TurnSpecsTest(SourceTestCase):
    """How a page turns, as specs (turn_specs): each Settings > Screen choice (the listener, 2026-12-13)."""
    ITEM = playback_screen.page("song", "Now playing", "Never Let Me Down Again", "Depeche Mode", "1987")

    def turn(self, page="crossfade", colour="none", transition=0.9, art="", stay_ms=15000, which="upper"):
        specs = playback_screen.window_layout(1920, which, self.ITEM, 0, 4, "cover.jpg" if which == "upper" else "")
        look = playback_screen.Look(page, colour, transition)
        backing, content = playback_screen.turn_specs(specs, look, art, stay_ms)
        return backing, content, {spec["role"]: spec for spec in content}

    def test_the_window_itself_stays_and_only_the_page_turns(self):
        backing, content, _parts = self.turn()
        self.assertEqual([spec["role"] for spec in backing], ["card", "bar"])
        self.assertEqual([spec["role"] for spec in content], ["hero", "kicker", "dots", "dots", "dots", "dots",
                                                            "title", "body", "meta"])

    def test_each_page_turn(self):
        _b, content, _p = self.turn("none")
        self.assertTrue(all(spec["anim"] == [] for spec in content))
        self.assertIsNone(playback_screen.page_out(playback_screen.Look("none", "none", 0.9)))
        _b, content, _p = self.turn("fade")
        self.assertTrue(all(spec["anim"] == [("conditional", "effect=fade start=0 end=100 time=900 condition=true")] for spec in content))
        self.assertIsNone(playback_screen.page_out(playback_screen.Look("fade", "none", 0.9)))  # the old one: at once
        _b, content, _p = self.turn("crossfade", transition=1.5)
        self.assertTrue(all(spec["anim"] == [("conditional", "effect=fade start=0 end=100 time=1500 condition=true")] for spec in content))
        self.assertEqual(playback_screen.page_out(playback_screen.Look("crossfade", "none", 1.5)),
                         ("conditional", "effect=fade start=100 end=0 time=1200 condition=true"))  # a little quicker than the new one
        _b, _c, parts = self.turn("rise")
        self.assertEqual(parts["title"]["anim"], [
            ("conditional", "effect=fade start=0 end=100 time=900 condition=true"),
            ("conditional", "effect=slide start=0,14 end=0,0 time=900 tween=cubic easing=out condition=true")])
        _b, _c, parts = self.turn("stagger")
        delays = [parts[role]["anim"][0][1].partition("delay=")[2].split()[:1] for role in
                  ("hero", "kicker", "title", "body")]
        delays = [delay[0] if delay else "" for delay in delays]
        self.assertEqual(delays, ["", "72", "144", "216"])  # one after another
        backing, content, _p = self.turn("sweep")
        self.assertNotIn("bar", [spec["role"] for spec in backing])  # the edge comes in with each page
        bar = next(spec for spec in content if spec["role"] == "bar")
        self.assertIn("effect=zoom start=100,0 end=100,100", bar["anim"][-1][1])
        _b, _c, parts = self.turn("zoom", stay_ms=15000)
        self.assertEqual(parts["hero"]["anim"][-1],
                         ("conditional", "effect=zoom start=97 end=100 center=auto time=15000 condition=true"))  # while the page stays
        _b, _c, parts = self.turn("zoom", which="lower")
        self.assertNotIn("hero", parts)  # below: no picture, a crossfade

    def test_each_colour_turn(self):
        _b, content, _p = self.turn(colour="wash")
        self.assertEqual((content[0]["role"], content[0]["color"]), ("wash", "accent"))  # under the page
        self.assertEqual(content[0]["anim"], [("conditional", "effect=fade start=0 end=16 time=378 condition=true"),
                                              ("conditional", "effect=fade start=100 end=0 delay=378 time=882 condition=true")])
        backing, content, _p = self.turn(colour="glow")
        glow = [spec for spec in backing if spec["role"] == "glow"]
        self.assertEqual([(spec["file"], spec["color"]) for spec in glow],
                         [(playback_screen.GLOW_IMAGE, "accent@35")])  # at rest, in the window
        self.assertEqual((content[0]["role"], content[0]["anim"][0][1]),
                         ("glow", "effect=fade start=0 end=60 time=432 condition=true"))  # brighter as a page turns
        _b, content, _p = self.turn(colour="sheen")
        self.assertEqual((content[-1]["role"], content[-1]["file"]), ("sheen", playback_screen.SHEEN_IMAGE))  # over it
        backing, _c, _p = self.turn(colour="breathe")
        bar = next(spec for spec in backing if spec["role"] == "bar")
        self.assertEqual(bar["anim"], [("conditional", "effect=fade start=100 end=45 time=2600 condition=true "
                                                       "pulse=true")])
        _b, content, _p = self.turn(colour="artwork", art="E6381616")
        self.assertEqual((content[0]["role"], content[0]["color"], content[0]["anim"]),
                         ("tint", "E6381616", [("conditional", "effect=fade start=0 end=100 time=900 condition=true")]))
        _b, content, _p = self.turn(colour="artwork", art="")
        self.assertNotIn("tint", [spec["role"] for spec in content])  # no colour found: the plain window
        card = self.turn(colour="artwork", art="E6381616")[0][0]
        tint = self.turn(colour="artwork", art="E6381616")[1][0]
        self.assertEqual([tint[key] for key in "xywh"], [card[key] for key in "xywh"])

    def test_every_animation_is_one_kodi_plays_for_a_control_added_at_runtime(self):
        # Kodi plays "visible" and "hidden" only when a skin condition changes, not for Control.setVisible (F73):
        # every page turn and colour animation must be a conditional one that is always true.
        for page in playback_screen.PAGE_TURNS:
            for colour in playback_screen.COLOUR_TURNS:
                backing, content, _p = self.turn(page, colour, art="E6381616", stay_ms=15000)
                look = playback_screen.Look(page, colour, 0.9)
                anims = [anim for spec in backing + content for anim in spec["anim"]]
                anims += [playback_screen.page_out(look)] if playback_screen.page_out(look) else []
                for event, attributes in anims:
                    self.assertEqual(event, "conditional", (page, colour, attributes))
                    self.assertIn(" condition=true", attributes, (page, colour))

    def test_held_animations_start_later(self):
        anims = [("conditional", "effect=fade start=0 end=100 time=900 condition=true"),
                 ("conditional", "effect=slide start=0,14 end=0,0 time=900 tween=cubic easing=out delay=72 "
                                 "condition=true"),
                 ("conditional", "effect=fade start=100 end=45 time=2600 condition=true pulse=true")]
        self.assertEqual(playback_screen.held(anims, 250), [
            ("conditional", "effect=fade start=0 end=100 time=900 delay=250 condition=true"),
            ("conditional", "effect=slide start=0,14 end=0,0 time=900 tween=cubic easing=out delay=322 "
                            "condition=true"),
            ("conditional", "effect=fade start=100 end=45 time=2600 delay=250 condition=true pulse=true")])
        self.assertEqual(playback_screen.held(anims, 0), anims)

    def test_the_glow_and_the_sheen_pictures_are_there(self):
        for path in (playback_screen.GLOW_IMAGE, playback_screen.SHEEN_IMAGE):
            self.assertTrue(os.path.isfile(path), path)


class ArtworkColourTest(SourceTestCase):
    def setUp(self):
        super().setUp()
        playback_screen.ARTWORK_COLOURS.clear()
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)

    def picture(self, name, colour):
        from PIL import Image
        path = os.path.join(self.folder, name)
        Image.new("RGB", (40, 40), colour).save(path)
        return path

    def test_a_dark_quiet_shade_of_the_pictures_colour(self):
        self.assertEqual(playback_screen.artwork_colour(self.picture("red.png", (220, 30, 30))), "381616")

    def test_none_for_a_picture_without_colour_or_one_that_isnt_there(self):
        self.assertEqual(playback_screen.artwork_colour(self.picture("grey.png", (120, 120, 120))), "")
        self.assertEqual(playback_screen.artwork_colour(os.path.join(self.folder, "missing.jpg")), "")

    def test_kodis_image_address_is_read_as_the_file_in_it(self):
        path = self.picture("blue.png", (30, 60, 200))
        address = "image://" + path.replace(":", "%3a").replace("\\", "%5c") + "/"
        self.assertEqual(playback_screen.readable_picture(address), path)
        self.assertTrue(playback_screen.artwork_colour(address))


class TurnTest(ScreenCase):
    """Pages turning on the screen, as Settings > Screen says."""

    def leaving(self, which="upper"):
        return getattr(self.screen, which).leaving

    def test_by_default_a_crossfade_over_the_window_that_stays(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.screen.turn, playback_screen.Look("crossfade", "none", 0.9))
        card = self.screen.upper.controls[0]
        old = list(self.screen.upper.content)
        self.tick(UPPER)
        self.assertIs(self.screen.upper.controls[0], card)  # the window stays
        self.assertEqual(self.leaving(), old)  # the page before fades out under the new one
        # Played from its start as it is set (Kodi plays "hidden" only when a skin condition changes, F73); the
        # control stays visible while it fades.
        self.assertTrue(all(control.animations == [("conditional", "effect=fade start=100 end=0 time=720 "
                                                                   "delay=250 condition=true")]
                            and control.visible for control in old))
        self.assertTrue(set(old) <= set(kodi.window_controls[VIS]))
        new = self.screen.upper.content
        self.assertTrue(all(control.animations == [("conditional", "effect=fade start=0 end=100 time=900 "
                                                                   "delay=250 condition=true")]
                            for control in new))
        # Added hidden, shown after a pause (F74): never drawn before Kodi has worked out its animation.
        self.assertTrue(all(control.visible_when_added is False and control.visible for control in new))
        self.assertGreater(kodi.window_controls[VIS].index(new[0]), kodi.window_controls[VIS].index(old[-1]))
        self.tick()  # a second later it is gone
        self.assertEqual(self.leaving(), [])
        self.assertFalse(set(old) & set(kodi.window_controls[VIS]))
        self.assertEqual(len(kodi.window_controls[VIS]), len(self.screen.controls))

    def test_the_flashes_of_the_page_before_do_not_light_up_again(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        for colour, role in (("1", "wash"), ("3", "glow"), ("4", "sheen")):
            kodi.settings["playback_screen_colour_turn"] = colour
            self.tick(UPPER)  # a page with the flash
            roles = dict(zip(self.screen.upper.content, self.screen.upper.roles))
            flash = next(control for control, name in roles.items() if name == role)
            self.tick(UPPER)
            self.assertNotIn(flash, self.leaving(), role)  # dropped, not faded out from full again
            self.assertNotIn(flash, kodi.window_controls[VIS], role)
            self.assertTrue(self.leaving(), role)  # the page itself still fades out

    def test_a_new_page_is_added_hidden_and_shown_after_a_pause(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        sleeps = kodi.sleeps
        self.tick(UPPER)
        self.assertEqual(kodi.sleeps, sleeps + 1)  # SETTLE_MS, once for the page that turned
        self.assertTrue(all(control.visible_when_added is False and control.visible
                            for control in self.screen.upper.content))
        kodi.settings["playback_screen_page_turn"] = "0"  # no animation: no pause
        self.tick()
        sleeps = kodi.sleeps
        self.tick(UPPER)
        self.assertEqual(kodi.sleeps, sleeps)
        self.assertTrue(all(control.visible for control in self.screen.upper.content))

    def test_a_picture_still_growing_keeps_its_size_while_it_fades(self):
        kodi.settings["playback_screen_page_turn"] = "6"  # crossfade with slow zoom
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        hero = next(control for control, role in zip(self.screen.upper.content, self.screen.upper.roles)
                    if role == "hero")
        self.tick(4)
        kodi.go_to(1)
        kodi.info_labels["MusicPlayer.Title"] = "Song 2"
        self.tick()  # a new song: the page turns 5 s after it came, its picture a third grown
        self.assertIn(hero, self.leaving())
        self.assertEqual(hero.animations[0], ("conditional", "effect=zoom start=98.0 end=98.0 center=auto time=1 "
                                                             "condition=true"))
        self.assertIn("effect=fade start=100 end=0", hero.animations[1][1])
        others = [control for control in self.leaving() if control is not hero]
        self.assertTrue(all(len(control.animations) == 1 for control in others))

    def test_without_animation_the_page_before_goes_at_once(self):
        kodi.settings["playback_screen_page_turn"] = "0"
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        old = list(self.screen.upper.content)
        self.tick(UPPER)
        self.assertEqual(self.leaving(), [])
        self.assertFalse(set(old) & set(kodi.window_controls[VIS]))
        self.assertTrue(all(control.animations == [] for control in self.screen.upper.content))

    def test_the_settings_are_read_and_kept_in_their_range(self):
        kodi.settings.update({"playback_screen_page_turn": "3", "playback_screen_colour_turn": "1",
                              "playback_screen_transition": "1.5"})
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.screen.turn, playback_screen.Look("rise", "wash", 1.5))
        kodi.settings.update({"playback_screen_page_turn": "9", "playback_screen_colour_turn": "-1",
                              "playback_screen_transition": "5"})
        self.tick()
        self.assertEqual(self.screen.turn, playback_screen.Look("crossfade", "none", 2.0))
        kodi.settings["playback_screen_transition"] = "nonsense"
        self.tick()
        self.assertEqual(self.screen.turn.transition, 0.9)

    def test_a_changed_window_is_drawn_anew(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        card = self.screen.upper.controls[0]
        kodi.settings["playback_screen_colour_turn"] = "3"  # the glow: part of the window
        kodi.window_id = 10140
        self.tick()
        kodi.window_id = VIS
        self.tick()
        self.assertIsNot(self.screen.upper.controls[0], card)
        glow = [control for control in self.screen.upper.backing if control.args[0] == playback_screen.GLOW_IMAGE]
        self.assertEqual([control.kwargs["colorDiffuse"] for control in glow],
                         [playback_screen.faded(self.screen.accent, 35)])

    def test_the_window_takes_the_artworks_colour(self):
        from PIL import Image
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        cover = os.path.join(folder, "folder.png")
        Image.new("RGB", (40, 40), (220, 30, 30)).save(cover)
        kodi.info_labels["MusicPlayer.Cover"] = cover
        kodi.settings["playback_screen_colour_turn"] = "2"
        playback_screen.ARTWORK_COLOURS.clear()
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        for which in ("upper", "lower"):
            tint = getattr(self.screen, which).content[0]
            self.assertEqual((tint.args[0], tint.kwargs["colorDiffuse"]), (playback_screen.WHITE, "E6381616"))
        kodi.settings["playback_screen_page_turn"] = "0"  # at once: the colour still crosses over
        self.tick()
        old_tint = self.screen.upper.content[0]
        self.tick(UPPER)
        self.assertEqual(self.leaving(), [old_tint])


class DiscogsTextTest(ScreenCase):
    """Discogs's markup in a description from Kodi's library: readable at once, the names behind its numbers shown as
    soon as Discogs gave them."""

    def body(self):
        return self.window_texts("lower")[2]

    def test_readable_at_once_and_again_with_the_names(self):
        kodi.settings["log_screen"] = "true"
        kodi.info_labels["MusicPlayer.Property(Artist_Description)"] = DISCOGS_BIO
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.kicker("lower"), "[B]THE ARTIST[/B]")
        self.assertEqual(self.body(), "Electronic duo of Vince Clarke and, on since 1985. Members: both.\n"
                                      "See Discogs.")
        self.assertEqual([path for path, _agent in self.discogs.asked], ["artists/1458", "labels/7801"])
        self.tick(playback_screen.QUIET_SECONDS)  # the names came in: the same page again, with them
        self.assertEqual(self.body(), "Electronic duo of Vince Clarke and Andy Bell, on Mute since 1985. Members: "
                                      "both.\nSee Discogs.")
        self.assertIn("its names came in from Discogs", kodi.log_text())
        shown = self.screen.lower.shown_ts
        self.tick(playback_screen.QUIET_SECONDS)
        self.assertEqual(self.screen.lower.shown_ts, shown)  # once
        self.assertEqual(len(self.discogs.asked), 2)

    def test_not_looked_up_when_the_listener_says_so(self):
        kodi.settings["playback_screen_discogs"] = "false"
        kodi.info_labels["MusicPlayer.Property(Artist_Description)"] = DISCOGS_BIO
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.body(), "Electronic duo of Vince Clarke and, on since 1985. Members: both.\n"
                                      "See Discogs.")
        self.assertEqual(self.discogs.asked, [])

    def test_the_albums_description_too(self):
        kodi.info_labels["MusicPlayer.Property(Album_Description)"] = "Released on [l7801].[3]"
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        pages = playback_screen.library_pages(seconds=LOWER, names=lambda text, about: self.screen.names.readable(
            text, about))
        self.assertEqual([item["body"] for item in pages if item["kind"] == "album"], ["Released on Mute."])


class ScreenLogTest(ScreenCase):
    def test_the_screen_logs_in_its_own_area(self):
        kodi.settings["log_screen"] = "false"
        self.start_station()
        kodi.logs.clear()
        kodi.window_id = VIS
        self.tick()
        self.assertFalse([message for message, _level in kodi.logs if "Playback screen" in message
                          and "[ai]" not in message])  # off: nothing, though "general" is on
        kodi.settings["log_screen"] = "true"
        self.tick(UPPER)
        screen = [message for message, _level in kodi.logs if "Playback screen" in message and "[ai]" not in message]
        self.assertTrue(screen)
        self.assertTrue(all(message.startswith("[plugin.audio.incipit] [screen] ") for message in screen))


class ScreenSettingTest(ScreenCase):
    def test_the_screen_can_be_turned_off_and_on(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertTrue(kodi.window_controls[VIS])
        kodi.settings["playback_screen"] = "false"
        self.tick()
        self.assertEqual(kodi.window_controls[VIS], [])
        self.tick(UPPER)
        self.assertEqual(kodi.window_controls[VIS], [])
        kodi.settings["playback_screen"] = "true"
        self.tick()
        self.assertTrue(kodi.window_controls[VIS])

    def test_off_from_the_start_nothing_is_shown_or_asked(self):
        kodi.settings["playback_screen"] = "false"
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.tick(LOWER)
        self.assertEqual(kodi.window_controls.get(VIS, []), [])
        self.assertEqual((self.asked, self.album_asked), ([], []))

    def test_the_pages_turn_at_the_pace_set(self):
        kodi.settings["playback_screen_upper_seconds"] = "30"
        kodi.settings["playback_screen_lower_seconds"] = "120"
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        upper, lower = self.screen.upper.shown_ts, self.screen.lower.shown_ts
        self.tick(UPPER)  # the default time: nothing turns
        self.assertEqual(self.screen.upper.shown_ts, upper)
        self.tick(30 - UPPER)
        self.assertNotEqual(self.screen.upper.shown_ts, upper)
        self.assertEqual(self.screen.lower.shown_ts, lower)
        self.tick(LOWER - 30)
        self.assertEqual(self.screen.lower.shown_ts, lower)
        for _ in range(120 - LOWER + playback_screen.QUIET_SECONDS + 1):
            self.tick()
        self.assertNotEqual(self.screen.lower.shown_ts, lower)

    def lower_turns_after(self, extra):
        """How long the first page below stays when the random part of its time is extra (the window above turns
        after 50 s, so it doesn't hold the one below back)."""
        kodi.settings["playback_screen_upper_seconds"] = "50"
        with mock.patch.object(playback_screen.random, "uniform", mock.Mock(return_value=extra)) as uniform:
            self.start_station()
            kodi.window_id = VIS
            self.tick()
            shown = self.screen.lower.shown_ts
            self.assertEqual(self.screen.lower.extra, extra)
            for _ in range(LOWER + playback_screen.QUIET_SECONDS + 5):
                self.tick()
                if self.screen.lower.shown_ts != shown:
                    break
        uniform.assert_called_with(0, playback_screen.LOWER_JITTER)
        self.assertEqual(self.screen.upper.extra, 0.0)  # the window above keeps its pace exactly
        return self.screen.lower.shown_ts - shown

    def test_each_page_below_stays_up_to_two_seconds_longer_at_random(self):
        self.assertEqual(playback_screen.LOWER_JITTER, 2.0)
        self.assertEqual(self.lower_turns_after(2.0), LOWER + 2)

    def test_without_the_random_part_the_page_below_turns_at_its_pace(self):
        self.assertEqual(self.lower_turns_after(0.0), LOWER)

    def test_both_paces_go_in_steps_of_five_seconds(self):
        from xml.etree import ElementTree
        root = ElementTree.parse(os.path.join(fake_kodi.ADDON_DIR, "resources", "settings.xml")).getroot()
        steps = {node.get("id"): node.findtext("constraints/step") for node in root.iter("setting")}
        self.assertEqual((steps["playback_screen_upper_seconds"], steps["playback_screen_lower_seconds"]), ("5", "5"))

    def test_the_defaults_are_the_settings_defaults(self):
        from xml.etree import ElementTree
        root = ElementTree.parse(os.path.join(fake_kodi.ADDON_DIR, "resources", "settings.xml")).getroot()
        defaults = {node.get("id"): node.findtext("default") for node in root.iter("setting")}
        self.assertEqual((defaults["playback_screen_upper_seconds"], defaults["playback_screen_lower_seconds"],
                          defaults["playback_screen_opacity"], defaults["playback_screen_content_opacity"]),
                         (str(UPPER), str(LOWER), str(playback_screen.OPACITY), str(playback_screen.CONTENT_OPACITY)))

    def cards(self):
        """The colour of each window's card (its first control)."""
        return [window.controls[0].kwargs["colorDiffuse"] for window in (self.screen.upper, self.screen.lower)]

    def test_how_opaque_the_windows_are_is_a_setting(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.cards(), ["E6101318", "E6101318"])  # 90 % by default, as before
        kodi.settings["playback_screen_opacity"] = "40"  # in the settings, away from the screen
        kodi.window_id = 10140
        self.tick()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.cards(), ["66101318", "66101318"])  # both windows: Kodi's artwork shows through
        kodi.settings["playback_screen_opacity"] = "0"
        self.tick(UPPER)
        self.assertEqual(self.cards()[0], "00101318")  # the next page drawn has it
        texts = [control for control in self.screen.upper.controls if not isinstance(control, fake_kodi.ControlImage)]
        self.assertTrue(texts)  # the text stays
        self.assertEqual(playback_screen.card_colour(100), "FF101318")
        self.assertEqual(playback_screen.card_colour(150), "FF101318")

    def text_colours(self, which):
        """Each text's colour, and each page dot's, in the window."""
        return [control.kwargs.get("textColor") or control.kwargs.get("colorDiffuse")
                for control in getattr(self.screen, which).controls
                if not isinstance(control, fake_kodi.ControlImage) or control.args[0] == playback_screen.DOT_IMAGE]

    def test_how_opaque_the_text_and_artwork_are_is_a_setting(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        full = self.text_colours("upper")
        self.assertIn("FFFFFFFF", full)  # the headline, at full strength by default
        self.assertIn(self.screen.accent, full)  # the kicker and the shown page's dot
        kodi.settings["playback_screen_content_opacity"] = "50"
        kodi.window_id = 10140
        self.tick()
        kodi.window_id = VIS
        self.tick()
        for which in ("upper", "lower"):
            half = self.text_colours(which)
            self.assertTrue(half)
            for colour in half:  # every one at half its own alpha, its colour kept
                self.assertIn(colour[2:], {"FFFFFF", self.screen.accent[2:]})
            self.assertIn("80FFFFFF", half)  # the headline: FF at 50 %
            self.assertIn("70FFFFFF", half + self.text_colours("lower"))  # the body: E0 at 50 %
        self.assertEqual(self.cards(), ["E6101318", "E6101318"])  # the windows stay as they were
        cover = [control for control in self.screen.upper.controls if isinstance(control, fake_kodi.ControlImage)
                 and control.args[0] not in (playback_screen.WHITE, playback_screen.DOT_IMAGE)]
        self.assertEqual([control.kwargs["colorDiffuse"] for control in cover], ["80FFFFFF"])  # the artwork too
        kodi.settings["playback_screen_content_opacity"] = "0"  # below the slider's least: 20 %
        self.tick(UPPER)
        self.assertIn("33FFFFFF", self.text_colours("upper"))
        self.assertEqual(playback_screen.faded("E0FFFFFF", 50), "70FFFFFF")


class AlbumNoteTest(ScreenCase):
    def album_note_path(self):
        return os.path.join(main.get_profile_dir(), playback_screen.ALBUM_FILE)

    def test_an_album_kodi_knows_nothing_of_is_looked_up_on_the_web_once(self):
        self.album_answer = ALBUM_NOTE
        self.start_station()
        kodi.window_id = VIS
        self.tick()  # shown: the album is looked up in the background
        self.assertEqual(len(self.album_asked), 1)
        message, options = self.album_asked[0]
        self.assertIn("Album: Album", message)
        self.assertIn("Year (in the listener's library): 1977", message)
        self.assertEqual(options["tools"], main.mix_assist_claude.WEB_TOOLS)
        self.assertEqual(options["effort"], "low")
        for _ in range(playback_screen.QUIET_SECONDS + 1):  # the note came in: the window below turns to it
            self.tick()
        self.assertEqual(self.window_texts("lower"), ["[B]THE ALBUM[/B]", "Album (1977)", ALBUM_NOTE["text"],
                                                      "From the web by Claude: Wikipedia, Discogs"])
        kodi.go_to(1)  # another song of the same album
        self.tick(UPPER)
        stored = json.load(open(self.album_note_path(), encoding="utf-8"))
        self.assertEqual(list(stored), ["artist 1|album"])
        later = playback_screen.PlaybackScreen(service.load_plugin_module)  # after Kodi's next start: from the file
        later.tick()
        self.assertEqual(len(self.album_asked), 1)

    def test_an_album_with_a_description_in_kodis_library_is_not_looked_up(self):
        kodi.info_labels["MusicPlayer.Property(Album_Description)"] = "Their sixth album."
        self.album_answer = ALBUM_NOTE
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(self.album_asked, [])
        album = [item for item in playback_screen.library_pages() if item["kind"] == "album"]
        self.assertEqual(album[0]["meta"], "From Kodi's library")

    def test_an_album_the_web_knows_nothing_of_gets_no_page_and_no_second_request(self):
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.assertEqual(len(self.album_asked), 1)
        _upper, lower = playback_screen.build_pages(main, self.clock.now, albums=self.screen.albums)
        self.assertNotIn("album", [item["kind"] for item in lower])
        self.assertEqual(json.load(open(self.album_note_path(), encoding="utf-8"))["artist 1|album"]["found"], False)
        self.tick(UPPER)
        self.assertEqual(len(self.album_asked), 1)

    def test_no_look_up_when_the_listener_turned_it_off(self):
        kodi.settings["playback_screen_album_web"] = "false"
        self.album_answer = ALBUM_NOTE
        self.start_station()
        kodi.window_id = VIS
        self.tick()
        self.tick(LOWER)
        self.assertEqual(self.album_asked, [])

    def test_a_failed_look_up_is_tried_again_later(self):
        def failing(prompt, schema, message, **kwargs):
            if prompt == playback_screen.ALBUM_PROMPT:
                self.album_asked.append((message, kwargs))
                raise main.mix_assist_claude.ClaudeError(main.mix_assist_claude.TIMEOUT, "Claude did not answer.")
            return NOTES

        with mock.patch.object(main, "mix_assist_ask", lambda: failing):
            self.start_station()
            kodi.window_id = VIS
            self.tick()
            self.tick(UPPER)
            self.assertEqual(len(self.album_asked), 1)
            self.assertFalse(os.path.exists(self.album_note_path()))
        self.album_answer = ALBUM_NOTE
        self.clock.advance(playback_screen.ALBUM_RETRY_SECONDS)
        self.tick(UPPER)
        self.assertEqual(len(self.album_asked), 2)


class ClaudeRequestTest(ScreenCase):
    def test_the_screens_requests_reach_claude_with_their_effort_and_tools(self):  # F71
        calls = []

        def fake_claude_ask(cli, system_prompt, schema, message, **kwargs):
            calls.append(kwargs)
            return NOT_FOUND

        with mock.patch.object(main.mix_assist_claude, "find_cli", lambda configured="": "claude.exe"), \
                mock.patch.object(main.mix_assist_claude, "ask", fake_claude_ask):
            ask = REAL_MIX_ASSIST_ASK()  # main.mix_assist_ask as it is (ScreenCase replaces it with a fake)
            ask(playback_screen.ALBUM_PROMPT, playback_screen.ALBUM_SCHEMA, "Album: X", effort="low",
                tools=main.mix_assist_claude.WEB_TOOLS, timeout=playback_screen.ALBUM_TIMEOUT)
            ask(playback_screen.CONTEXT_PROMPT, playback_screen.CONTEXT_SCHEMA, "Seed: X", effort="low")
        self.assertEqual((calls[0]["effort"], calls[0]["tools"], calls[0]["timeout"]),
                         ("low", main.mix_assist_claude.WEB_TOOLS, playback_screen.ALBUM_TIMEOUT))
        self.assertEqual((calls[1]["effort"], calls[1]["tools"]), ("low", ()))
        self.assertEqual(calls[0]["model"], main.ai_model("checks"))
