"""Синтетические снимки, без чтения пользовательского медиаархива."""
import json
import unittest
from unittest.mock import patch
from PIL import Image,ImageDraw
from random import Random
from tempfile import TemporaryDirectory
from pathlib import Path
from rema_parser import archive_audit, photo_matches, property_insights
from rema_parser.media_store import listing_folder

def scene(seed):
    rng = Random(seed)
    im = Image.new("RGB",(640,480),"#9bb2bf")
    draw=ImageDraw.Draw(im)
    for i in range(50):
        x,y = rng.randrange(0,600),rng.randrange(0,430)
        color = tuple(rng.randrange(20,240) for _ in range(3))
        draw.rectangle((x,y,x+rng.randrange(20,185),y+rng.randrange(20,100)),fill=color,outline='black')
    return im

def cropped(src, margins=(78,36,55,47)):
    dst=src.crop((margins[0],margins[1],640-margins[2],480-margins[3])).resize((342,268))
    wm=Image.new("RGBA",dst.size)
    text=ImageDraw.Draw(wm)
    text.rectangle((212,220,340,267),fill=(255,255,255,140))
    text.text((220,230),"EXAMPLE", fill=(30,30,30,210),font_size=22)
    dst.paste(wm,mask=wm.getchannel('A'))
    return dst

def listing(identifier,folder,sources,**kw):
    d=listing_folder(folder,"ru09",str(identifier))
    d.mkdir(exist_ok=True,parents=True)
    for i,pic in enumerate(sources,1):
        pic.save(d/f'photo-{i:02}.webp',format="WEBP",quality=75)
    return dict(id=identifier,ext=str(identifier),site="Ру09",op="sale",category="Коммерческая",town="Томск",active=True,**kw)

class PhotoMatchingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.a = scene(0)
        self.b = scene(1)

    def audit(self):
        return archive_audit.inventory(self.root,self.root/"audit.json")

    def test_crop_scale_watermark_and_evidence_without_merging(self):
        rows = [listing(101,self.root,[self.a,self.b],area=115,grp=1),
                listing(102,self.root,[cropped(self.b),cropped(self.a)],area=110,grp=2)]
        audit = self.audit()
        archive_audit.enrich(rows,audit)
        info = property_insights.enrich(rows,audit,self.root)
        self.assertEqual(info,dict(inspected=4,pending=0,errors=0,pairs=1))
        self.assertEqual([r["grp"] for r in rows],[1,2])
        for row,other in ((rows[0],102),(rows[1],101)):
            self.assertEqual(row["similar"],[other])
            item, = row["photo_matches"]
            self.assertEqual(item["id"],other)
            self.assertEqual(sorted(item["photos"]),[[1,2],[2,1]])
        self.assertNotIn(str(self.root),json.dumps(rows))

    def test_rejects_repeated_views_single_photo_and_flat_placeholders(self):
        plain = Image.new("RGB",(640,480),"white")
        rows = [listing(101,self.root,[self.a,self.a,self.b,plain]),
                listing(102,self.root,[cropped(self.a),self.a,plain]),
                listing(103,self.root,[scene(5),scene(7),plain])]
        result = photo_matches.enrich(rows,self.audit(),self.root)
        self.assertEqual(result["pairs"],0)
        self.assertTrue(all("similar" not in row for row in rows))

    def test_metadata_boundaries_and_common_advertising(self):
        rows = [listing(i,self.root,[self.a,self.b]) for i in range(100,111)]
        audit = self.audit()
        stats = photo_matches.enrich(rows,audit,self.root)
        self.assertEqual(stats["inspected"],2)
        self.assertEqual(stats["pairs"],0)
        a,b = rows[:2]
        for fields in (dict(op="rent"),dict(town="Северск"),dict(category="Земля"),
                       dict(active=False),dict(grp=10),dict(area=500)):
            left,right = dict(a,area=100,grp=10),dict(b,**fields)
            with self.subTest(fields=fields):
                self.assertEqual(photo_matches.enrich([left,right],audit,self.root)["pairs"],0)

    def test_cache_keys_budget_and_changed_files(self):
        rows = [listing(101,self.root,[self.a,self.b]),listing(102,self.root,[cropped(self.a),cropped(self.b)])]
        audit = self.audit()
        stats = photo_matches.enrich(rows,audit,self.root,limit=2)
        self.assertEqual((stats["inspected"],stats["pending"]),(2,2))
        stats = photo_matches.enrich(rows,audit,self.root,limit=2)
        self.assertEqual((stats["inspected"],stats["pairs"]),(2,1))
        with patch.object(photo_matches,"_signatures",side_effect=AssertionError("cache missed")):
            stats = photo_matches.enrich(rows,audit,self.root)
        self.assertEqual(stats["inspected"],0)
        self.assertEqual([len(r["photo_matches"]) for r in rows],[1,1])
        rows[0]["similar"].append(321)
        listing(102,self.root,[scene(5),cropped(self.b)])
        stats = photo_matches.enrich(rows,self.audit(),self.root)
        self.assertEqual((stats["inspected"],stats["pairs"]),(1,0))
        self.assertEqual(rows[0]["similar"],[321])
        self.assertNotIn("similar",rows[1])
        self.assertTrue(all("photo_matches" not in row for row in rows))
        cache = self.root/"photo-signatures.json"
        cache.write_text("{",encoding="utf-8")
        self.assertEqual(photo_matches.enrich(rows,self.audit(),self.root)["inspected"],4)

    def test_missing_stale_and_untrusted_paths_not_read(self):
        row = listing(101,self.root,[self.a,self.b])
        audit = self.audit()
        del audit["index"]["ru09/01/101/photo-02.webp"]
        audit["index"]["ru09/01/101/photo-01.webp"][1] -= 50
        self.assertEqual(photo_matches.enrich([row],audit,self.root)["errors"],1)
        with patch.object(photo_matches,"_signatures",side_effect=AssertionError("unsafe path")):
            stats = photo_matches.enrich([dict(row,ext="../101"),dict(row,site="../ru09")],audit,self.root)
        self.assertEqual(stats["inspected"],0)
