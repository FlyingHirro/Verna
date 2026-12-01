"""Colour themes of the full-screen app: DESIGN.md's Grafite (dark) and Papel (light) tokens."""
import unittest


def _luminance(colour: str) -> float:
    colour = colour.lstrip('#')[:6]
    channels = []
    for i in (0, 2, 4):
        c = int(colour[i:i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio between two #rrggbb colours."""
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class ThemeTests(unittest.TestCase):
    def test_dark_tokens(self):
        from App.tui.app import VERNA_DARK
        self.assertEqual(VERNA_DARK.background, '#181b20')
        self.assertEqual(VERNA_DARK.foreground, '#e9e7e2')
        self.assertEqual(VERNA_DARK.primary, '#acbafa')
        self.assertEqual(VERNA_DARK.variables['verna-faint'], '#8a90a3')
        self.assertEqual(VERNA_DARK.variables['verna-dock'], '#1e2229')
        self.assertEqual(VERNA_DARK.variables['verna-sheet'], '#20252e')
        self.assertEqual(VERNA_DARK.variables['mode-plan'], VERNA_DARK.warning)

    def test_light_tokens(self):
        from App.tui.app import VERNA_LIGHT
        self.assertEqual(VERNA_LIGHT.background, '#faf9f6')
        self.assertEqual(VERNA_LIGHT.primary, '#4e5ea3')
        self.assertEqual(VERNA_LIGHT.variables['verna-faint'], '#666b78')

    def test_faint_meets_aa_everywhere(self):
        from App.tui.app import VERNA_DARK, VERNA_LIGHT
        for theme in (VERNA_DARK, VERNA_LIGHT):
            v = theme.variables
            for bg in (theme.background, v['verna-dock'], v['verna-sheet']):
                self.assertGreaterEqual(contrast(v['verna-faint'], bg), 4.5, (theme.name, bg))
            self.assertGreaterEqual(contrast(v['verna-muted'], v['verna-highlight']), 4.5, theme.name)

    def test_mode_colours_follow_semantics(self):
        from App.tui.app import THEMES
        for theme in THEMES.values():
            self.assertEqual(theme.variables['mode-chat'], theme.primary, theme.name)
            self.assertEqual(theme.variables['mode-auto'], theme.success, theme.name)
            self.assertEqual(theme.variables['mode-plan'], theme.warning, theme.name)

    def test_every_theme_has_the_shared_variables(self):
        from App.tui.app import THEMES
        names = {'verna-text', 'verna-muted', 'verna-faint', 'verna-dock', 'verna-sheet', 'verna-highlight',
                 'mode-chat', 'mode-auto', 'mode-plan', 'diff-add', 'diff-del'}
        for theme in THEMES.values():
            self.assertLessEqual(names, set(theme.variables), theme.name)


if __name__ == '__main__':
    unittest.main()
