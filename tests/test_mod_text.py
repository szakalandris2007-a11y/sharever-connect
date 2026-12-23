"""A Workshop description cleaned into headings, paragraphs and bullets without AI (23 Dec, the owner: "Mod ID:
839162288 Get the Expansion Mods: https://i.imgur.com/..." as one grey line). Pure string work: real-looking
samples in, plain blocks out, never markup, and only allowlisted addresses left as words."""

import unittest

from sharever_connect.mod_text import BULLETS, HEADING, PARAGRAPH, Block, clean_description, one_line, plain_text

FLAT = ("Mod ID:839162288 Get the Expansion Mods: https://i.imgur.com/abc123.png "
        "https://steamcommunity.com/sharedfiles/filedetails/?id=893735676 Primal Fear is a massive dino mod!!!! "
        "Tame, kill and ride over 200 creatures???? Join discord.gg/primal or https://discord.gg/primal now.")
BBCODE = """[h1]Structures Plus (S+)[/h1]
[img]https://i.imgur.com/x.jpg[/img]
[b]Mod ID:[/b] 731604991

[h2]Features[/h2]
[list]
[*]Snap [i]everything[/i]
[*][url=https://example.com/wiki]Pipes[/url] without [u]limits[/u]
[/list]
[url=https://steamcommunity.com/workshop/filedetails/?id=1]https://steamcommunity.com/workshop/filedetails/?id=1[/url]
[quote=Maker]Thanks all[/quote]
[table][tr][th]Item[/th][th]Cost[/th][/tr][tr][td]Wall[/td][td]10[/td][/tr][/table]
[hr][/hr]
https://images.steamusercontent.com/ugc/1/2/"""
DASHES = """What you get:
- one thing
* another thing
• a third 🦖



==========
Not - a bullet
-not a bullet either
See https://github.com/a/b and https://github.com/a/b/raw/pic.PNG, also www.evil.example/x."""


def kinds(blocks):
    return [block.kind for block in blocks]


class CleanDescription(unittest.TestCase):
    def test_a_flattened_one_liner_loses_its_mod_id_pictures_and_runs(self):
        blocks = clean_description(FLAT, "Primal Fear")
        self.assertEqual(kinds(blocks), [PARAGRAPH])
        text = blocks[0].text
        self.assertNotIn("839162288", text)
        self.assertNotIn("Mod ID", text)
        self.assertNotIn("imgur", text)
        self.assertNotIn("discord", text)
        self.assertNotIn("!!", text)
        self.assertNotIn("??", text)
        self.assertIn("Primal Fear is a massive dino mod! Tame, kill and ride over 200 creatures?", text)
        self.assertIn("https://steamcommunity.com/sharedfiles/filedetails/?id=893735676", text,
                      "an allowlisted address stays, as words")

    def test_bbcode_becomes_headings_bullets_rows_and_never_markup(self):
        blocks = clean_description(BBCODE, "Structures Plus (S+)")
        self.assertEqual(blocks, [
            Block(HEADING, "Features"),
            Block(BULLETS, items=("Snap everything", "Pipes without limits")),
            Block(PARAGRAPH, "https://steamcommunity.com/workshop/filedetails/?id=1"),
            Block(PARAGRAPH, "Thanks all"),
            Block(PARAGRAPH, "Item | Cost\nWall | 10"),
        ])
        whole = plain_text(blocks)
        for mark in ("[", "]", "imgur", "example.com", "731604991", "steamusercontent"):
            self.assertNotIn(mark, whole)

    def test_every_steam_tag_is_dropped_and_its_text_kept(self):
        text = ("[b]Bold[/b] [i]it[/i] [u]under[/u] [strike]gone[/strike] [spoiler]boo[/spoiler] "
                "[noparse]plain[/noparse] [code]x = 1[/code] [h3]Small[/h3] [olist][*]first[*]second[/olist] "
                "[previewyoutube=abc;full][/previewyoutube] [img]https://steamuserimages-a.akamaihd.net/1.png[/img] "
                "[url=https://ark.wiki.gg/wiki/Mods]the wiki[/url] [S+] [WIP]")
        blocks = clean_description(text)
        whole = plain_text(blocks)
        for word in ("Bold", "it", "under", "gone", "boo", "plain", "x = 1", "the wiki", "[S+]", "[WIP]"):
            self.assertIn(word, whole)
        self.assertIn(Block(HEADING, "Small"), blocks)
        self.assertIn(Block(BULLETS, items=("first", "second")), blocks)
        for mark in ("[b]", "[/", "[*]", "[img", "[url", "youtube", "akamaihd", "wiki.gg"):
            self.assertNotIn(mark, whole)

    def test_dash_star_and_dot_lines_are_one_list_and_blank_lines_squeeze(self):
        blocks = clean_description(DASHES)
        self.assertEqual(blocks[0], Block(PARAGRAPH, "What you get:"))
        self.assertEqual(blocks[1], Block(BULLETS, items=("one thing", "another thing", "a third 🦖")))
        self.assertEqual(kinds(blocks), [PARAGRAPH, BULLETS, PARAGRAPH], "the row of ===== and the blank lines go")
        last = blocks[2].text.split("\n")
        self.assertEqual(last[:2], ["Not - a bullet", "-not a bullet either"], "line breaks are kept")
        self.assertIn("https://github.com/a/b", last[2])
        self.assertNotIn("pic.PNG", last[2], "a picture goes even from an allowlisted site")
        self.assertNotIn("evil.example", last[2])

    def test_the_mods_own_title_at_the_start_goes(self):
        text = "Awesome SpyGlass\n\nSee everything 🔭👨\u200d👩\u200d👧 !!!\nWorkshop ID - 1404697612."
        self.assertEqual(clean_description(text, "Awesome Spyglass!"),
                         [Block(PARAGRAPH, "See everything 🔭👨\u200d👩\u200d👧!")])
        self.assertEqual(clean_description("[h1]Awesome Spyglass![/h1]\nSee far.", "Awesome Spyglass!"),
                         [Block(PARAGRAPH, "See far.")])
        self.assertEqual(plain_text(clean_description("Primal Fear - The biggest dino mod.", "Primal Fear")),
                         "The biggest dino mod.")
        self.assertEqual(plain_text(clean_description("Primal Fear is big.", "Primal Fear")), "Primal Fear is big.",
                         "a sentence that only begins with the name stays whole")
        self.assertEqual(plain_text(clean_description("Dino Storage", "Other mod")), "Dino Storage")

    def test_mod_id_notes_go_in_every_spelling(self):
        for note in ("Mod ID: 839162288", "MOD ID:839162288", "ModID = 839162288", "mod id 839162288.",
                     "Mod-ID: 839162288", "Workshop ID: 839162288"):
            self.assertEqual(plain_text(clean_description(f"{note}\nAdds dinos.")), "Adds dinos.", note)
        self.assertEqual(plain_text(clean_description("Costs 500000 metal.")), "Costs 500000 metal.")

    def test_addresses_only_allowlisted_ones_stay(self):
        kept = ("https://steamcommunity.com/sharedfiles/filedetails/?id=1", "https://ark.wiki.gg/wiki/Mods",
                "https://github.com/a/b", "https://www.curseforge.com/ark", "https://sharever.app/help")
        for url in kept:
            self.assertEqual(plain_text(clean_description(f"More: {url}")), f"More: {url}")
        gone = ("http://steamcommunity.com/x", "https://steamcommunity.com:8443/x", "https://a.com@steamcommunity.com/x",
                "https://steamcommunity.com.evil.example/x", "https://i.imgur.com/a.png", "https://ibb.co/abc",
                "https://steamuserimages-a.akamaihd.net/ugc/1/", "https://discord.gg/abc", "www.patreon.com/x",
                "https://github.com/a/b/pic.gif", "https://github.com/a/../b", "i.imgur.com/abc.jpg",
                "https://youtu.be/xyz", "https://paypal.me/x")
        for url in gone:
            cleaned = plain_text(clean_description(f"Dinos for all. {url} And more."))
            self.assertEqual(cleaned, "Dinos for all. And more.", url)
        self.assertEqual(clean_description("Get the pictures here: https://i.imgur.com/a.png"), [],
                         "a label whose address went goes too")
        self.assertEqual(plain_text(clean_description("Wiki (https://example.com/w) here.")), "Wiki here.")

    def test_runs_emoji_and_odd_input(self):
        self.assertEqual(plain_text(clean_description("WOW!!!!!! Really????\n\n\n\n\nYes 🦖🔥")),
                         "WOW! Really?\n\nYes 🦖🔥")
        self.assertEqual(clean_description(None), [])
        self.assertEqual(clean_description("   \n\n "), [])
        self.assertEqual(clean_description("!!!! ----- ====="), [])
        self.assertEqual(plain_text(clean_description("a\r\nb\rc\x00d")), "a\nb\nc d")
        self.assertEqual(plain_text(clean_description("<b>bold</b> <img src=x>")), "<b>bold</b> <img src=x>",
                         "HTML is only ever words: the views show it in PlainText labels")

    def test_the_length_is_capped(self):
        long = "\n\n".join(f"Paragraph {index} " + "word " * 60 for index in range(40))
        self.assertLessEqual(len(plain_text(clean_description(long)).replace("\n", "")), 4000)
        short = clean_description(long, limit=600)
        self.assertLessEqual(sum(len(block.text) for block in short), 600)
        self.assertTrue(short)
        self.assertEqual(clean_description("x" * 10, limit=0), [])

    def test_a_cards_one_line(self):
        self.assertEqual(one_line(BBCODE, "Structures Plus (S+)"), "Snap everything")
        line = one_line(FLAT, "Primal Fear")
        self.assertNotIn("http", line)
        self.assertNotIn("839162288", line)
        self.assertNotIn("\n", line)
        self.assertEqual(one_line("Primal Fear: a made-up summary.", "Primal Fear"), "Primal Fear: a made-up summary.")
        self.assertEqual(one_line("", "x"), "")
        self.assertLessEqual(len(one_line("word " * 500)), 200)


if __name__ == "__main__":
    unittest.main()
