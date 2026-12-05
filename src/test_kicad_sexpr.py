from __future__ import annotations

import unittest

from easyeda_assist.kicad_sexpr import parse, quoted, replace


class KiCadSexprTests(unittest.TestCase):
    def test_parses_quoted_escapes_and_preserves_source_spans(self):
        source = '(root (name "R\\"1") (x 10) (nested (value 42)))\n'
        root = parse(source)
        self.assertEqual(root.kind, "root")
        self.assertEqual(root.children("name")[0].value(), 'R"1')
        atom = root.one("x").atom()
        changed = replace(source, [(atom.start, atom.end, "11")])
        self.assertEqual(changed, source.replace("(x 10)", "(x 11)"))
        self.assertEqual(parse(changed).one("x").value(), "11")

    def test_rejects_malformed_bounded_and_overlapping_input(self):
        for value in ("", "(root", "(root) (extra)", '(root "unterminated)'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse(value)
        with self.assertRaises(ValueError):
            replace("(x 1)", [(3, 4, "2"), (2, 5, "3")])

    def test_quotes_control_characters_and_unicode(self):
        source = "前板\n\\\""
        self.assertEqual(parse("(root " + quoted(source) + ")").value(), source)


if __name__ == "__main__":
    unittest.main()
