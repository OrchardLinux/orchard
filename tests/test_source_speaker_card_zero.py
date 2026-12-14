"""The speaker card is ALSA's card 0 on every board with several sound cards (docs/buttons.md).

ASoC numbers cards in the order they bind, which changes from boot to boot; the kernel takes a
card's index from its device tree "sound" alias instead (sound/soc/soc-core.c), and every Apple
board with more than one card gives its speaker card sound0. Plain ALSA programs play to card 0,
so the console's default device is the speakers.
"""
import re
import unittest

import kernel_source

DTS = 'arch/arm64/boot/dts/apple/'
# The files that describe more than one sound card of a board, and the name of its speaker card.
BOARDS = {
    's5l8960x-5s.dtsi': 'iPhone Speaker',            # iPhone 5s: speaker, microphone
    's5l8960x-mini2.dtsi': 'iPad mini Speakers',     # iPad mini 2 and 3: speakers, microphones
    't7000-6.dtsi': 'iPhone Speaker',                # iPhone 6 and 6 Plus: speaker, headphones
    't7000-mini4.dtsi': 'Mini4 Speakers',            # iPad mini 4: speakers, microphones
    't7001-air2.dtsi': 'J81 Speakers',               # iPad Air 2: speakers, microphones
    's800x-6s.dtsi': 'iPhone Speaker',               # iPhone 6s and 6s Plus: speaker, headset
    's800x-se.dtsi': 'iPhone Speaker',               # iPhone SE: speaker, headset
    's8001-j127-j128.dtsi': 'S8001 Speakers',        # iPad Pro 9.7-inch: speakers, headphones
    't8010-ipad6.dtsi': None,                        # iPad 6 and 7: speakers, microphones (named per board)
    't8011-pro2.dtsi': None,                         # iPad Pro 2: speakers, headphones, microphones
}


def node(text, label):
    """The text of the node labelled LABEL, braces balanced."""
    start = re.search(rf'^\s*{re.escape(label)}:\s*[\w@,.-]+\s*\{{', text, re.M)
    if not start:
        return None
    depth, index = 0, start.end() - 1
    for index in range(start.end() - 1, len(text)):
        depth += {'{': 1, '}': -1}.get(text[index], 0)
        if depth == 0:
            break
    return text[start.start():index + 1]


class SpeakerCardZero(unittest.TestCase):
    def test_asoc_takes_the_card_index_from_the_sound_alias(self):
        core = kernel_source.read('sound/soc/soc-core.c')
        if 'of_alias_get_id(np, "sound")' not in core:
            self.skipTest('this kernel predates the sound alias (linux#468)')
        new = kernel_source.function(core, 'static int soc_card_new(')
        self.assertIn('of_alias_get_id(np, "sound")', new)
        # A card without an alias stays clear of the aliased indexes.
        self.assertIn('of_alias_get_highest_id("sound")', core)
        bind = kernel_source.function(core, 'static int snd_soc_bind_card(')
        self.assertIn('soc_card_new(card)', bind)
        self.assertNotIn('snd_card_new(card->dev, SNDRV_DEFAULT_IDX1', bind)

    def test_every_board_with_several_cards_makes_its_speakers_card_zero(self):
        core = kernel_source.read('sound/soc/soc-core.c')
        if 'of_alias_get_id(np, "sound")' not in core:
            self.skipTest('this kernel predates the sound alias (linux#468)')
        for name, speakers in BOARDS.items():
            with self.subTest(name):
                text = kernel_source.read(DTS + name)
                alias = re.search(r'^\s*sound0\s*=\s*&(\w+);', text, re.M)
                self.assertIsNotNone(alias, f'{name} has no sound0 alias')
                card = node(text, alias.group(1))
                self.assertIsNotNone(card, f'{name}: sound0 names no node of the file')
                self.assertRegex(card, r'compatible = "(simple-audio-card|audio-graph-card2)"')
                if speakers:
                    self.assertRegex(card, rf'(simple-audio-card,name|label) = "{re.escape(speakers)}"')
                self.assertNotIn('sound1', text)


if __name__ == '__main__':
    unittest.main()
