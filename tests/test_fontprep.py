import sys, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont, TTCollection, newTable
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import shfontpack as m

def tiny_font(path,name,unicode):
    glyph=TTGlyphPen(None).glyph()
    builder=FontBuilder(1000,isTTF=True)
    builder.setupGlyphOrder([".notdef","x"])
    builder.setupCharacterMap({unicode:"x"})
    builder.setupGlyf({".notdef":glyph,"x":glyph})
    builder.setupHorizontalMetrics({".notdef":(500,0),"x":(500,0)})
    builder.setupHorizontalHeader(ascent=800,descent=-200)
    builder.setupNameTable({"familyName":name,"styleName":"Regular","uniqueFontIdentifier":name,"fullName":name,"psName":name})
    builder.setupOS2(sTypoAscender=800,sTypoDescender=-200,usWinAscent=800,usWinDescent=200)
    builder.setupPost()
    builder.save(path)

class Tests(unittest.TestCase):
    def test_size_exact(self):
        for n in (1,15,16,17,102399,102400,102401,204800):
            self.assertEqual(len(m.make_font0(b"x"*n,b"k"*32)),m.encrypted_font_size(n))
    def test_boundary(self):
        n=m.max_plain_size()
        self.assertEqual(n,26004527)
        self.assertLessEqual(m.encrypted_font_size(n),m.MEASURED_FONT0_LIMIT)
        self.assertGreater(m.encrypted_font_size(n+1),m.MEASURED_FONT0_LIMIT)
    def test_nonlatin_name(self):
        self.assertEqual(len(m.pick_name("全中文字型",12)),12)
    def test_collection(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d)
            tiny_font(d/"a.ttf","Alpha",0x4e00)
            tiny_font(d/"b.ttf","Beta",0x9f8d)
            collection=TTCollection()
            collection.fonts=[TTFont(d/"a.ttf"),TTFont(d/"b.ttf")]
            collection.save(d/"test.ttc");collection.close()
            selected,family,_,glyphs,chars=m.prepare_font(str(d/"test.ttc"),str(d),face=1)
            self.assertEqual(family,"Beta")
            self.assertEqual((glyphs,chars),(2,1))
            with TTFont(selected) as output:
                self.assertEqual(set(output.getBestCmap()),{0x9f8d})
            self.assertNotEqual(Path(selected).read_bytes()[:4],b"ttcf")
            with self.assertRaises(ValueError):
                m.prepare_font(str(d/"test.ttc"),str(d),face=2)
    def test_face_choice_default_and_retry(self):
        with patch.object(m.sys.stdin,"isatty",return_value=True):
            with patch("builtins.input",return_value=""):
                self.assertEqual(m.choose_collection_face(2),0)
            with patch("builtins.input",side_effect=["YaHei","9","１"]):
                self.assertEqual(m.choose_collection_face(2),1)
            with patch("builtins.input",side_effect=EOFError):
                self.assertEqual(m.choose_collection_face(2),0)
            with patch("builtins.input",return_value="Q"):
                with self.assertRaises(SystemExit) as exc:
                    m.choose_collection_face(2)
                self.assertEqual(exc.exception.code,0)
        with patch.object(m.sys.stdin,"isatty",return_value=False):
            self.assertEqual(m.choose_collection_face(2),0)
        self.assertEqual(m.choose_collection_face(1),0)

    def test_large_preflight(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"large.ttf"
            tiny_font(p,"Large",0x4e00)
            with TTFont(p) as f:
                f["ZZZZ"]=newTable("ZZZZ");f["ZZZZ"].data=b"x"*26_100_000
                f.save(p)
            self.assertEqual(m.main([str(p),"--inspect"]),0)
            with self.assertRaises(SystemExit):
                m.main([str(p)])
    def test_experiment_install_block(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"small.ttf";tiny_font(p,"Small",0x4e00)
            with self.assertRaises(SystemExit):
                m.main([str(p),"--experimental-over-limit","--install"])

if __name__=="__main__":unittest.main()
