"""
Vega Pixel, the launcher's own pixel font: drawn from scratch on a 7-row grid, in capitals only.
Its trait: the top-left and bottom-right corners are cut. Sharpest at sizes that are a multiple of 10.

Rebuild after changing a letter:  uvx --with skia-pathops --from fonttools python vega_pixel/build.py
"""
import os
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
import pathops
P=100; G={}
def g(ch,rows): G[ch]=(rows.split("/"),0)
g("A",".######/#######/##...##/#######/#######/##...##/##...##")
g("B","#####./######/##..##/#####./##..##/######/#####.")
g("C",".######/#######/##...../##...../##...../#######/######.")
g("D","######./#######/##...##/##...##/##...##/#######/######.")
g("E","######/######/##..../#####./##..../######/######")
g("F","######/######/##..../#####./#####./##..../##....")
g("G",".######/#######/##...../##..###/##...##/#######/######.")
g("H","##...##/##...##/##...##/#######/#######/##...##/##...##")
g("I","####/####/.##./.##./.##./####/####")
g("J","..####/..####/....##/....##/##..##/######/#####.")
g("K","##..##/##.###/#####./####../#####./##.###/##..##")
g("L","##..../##..../##..../##..../##..../######/######")
g("M","##....##/###..###/########/########/##.##.##/##....##/##....##")
g("N","##...##/###..##/####.##/#######/##.####/##..###/##...##")
g("O",".#####./#######/##...##/##...##/##...##/#######/.#####.")
g("P","#####./######/##..##/######/#####./##..../##....")
g("Q",".#####./#######/##...##/##...##/##.#.##/#######/.####.#")
g("R","#####./######/##..##/######/#####./##.###/##..##")
g("S",".#####/######/##..../######/....##/######/#####.")
g("T","######/######/..##../..##../..##../..##../..##..")
g("U","##...##/##...##/##...##/##...##/##...##/#######/######.")
g("V","##...##/##...##/##...##/###.###/.#####./..###../...#...")
g("W","##....##/##....##/##.##.##/########/########/###..###/##....##")
g("X","##...##/###.###/.#####./..###../.#####./###.###/##...##")
g("Y","##...##/###.###/.#####./..###../..###../..###../..###..")
g("Z","######/######/...###/..###./.###../######/######")
g("0",".####./######/##..##/##..##/##..##/######/.####.")
g("1","..##../.###../####../..##../..##../######/######")
g("2","#####./######/....##/.#####/##..../######/######")
g("3","#####./######/....##/..####/....##/######/#####.")
g("4","##..##/##..##/##..##/######/######/....##/....##")
g("5","######/######/##..../#####./....##/######/#####.")
g("6",".#####/######/##..../######/##..##/######/#####.")
g("7","######/######/...###/..###./.###../.##.../.##...")
g("8",".#####./##...##/##...##/.#####./##...##/##...##/.#####.")
g("9",".#####/######/##..##/######/....##/######/#####.")
g("&",".####.../##..##../.####.../.###..##/##.####./##..##../.####.##")
g(".","../../../../../##/##"); g(":","../##/##/../../##/##"); g("!","##/##/##/##/../##/##")
g(",","../../../../../##/##/#."); g("-","..../..../..../####/####/..../....")
g("+","....../..##../..##../######/######/..##../..##.."); g("'","##/##/#./../../../..")
g("/","....##/...##./...##./..##../.##.../.##.../##....")
g("?","#####./######/....##/..####/..##../....../..##..")
g("(",".##/##./##./##./##./##./.##"); g(")","##./.##/.##/.##/.##/.##/##.")
g("%","##...#/##..##/...##./..##../.##.../##..##/#...##")
g("i",".##./..../####/.##./.##./####/####")
g("_","....../....../....../....../....../....../######")
def mark(b,top=None,bot=None):
    r=list(G[b][0]); w=len(r[0]); up=0
    if top: t=[("."*((w-len(x))//2)+x).ljust(w,".") for x in top.split("/")]; r=t+["."*w]+r; up=len(t)+1
    if bot: r=r+[("."*((w-len(x))//2)+x).ljust(w,".") for x in bot.split("/")]
    return r,up
G["Ç"]=mark("C",bot="..##../.##..."); G["Ş"]=mark("S",bot="..##../.##...")
G["Ğ"]=mark("G",top="##...##/.#####."); G["Ü"]=mark("U",top="##...##/##...##"); G["Ö"]=mark("O",top="##...##/##...##"); G["İ"]=mark("I",top="##/##")
for a,b in zip("çşğüö","ÇŞĞÜÖ"): G[a]=G[b]
G["ı"]=G["I"]
for c in "ABCDEFGHJKLMNOPQRSTUVWXYZ": G[c.lower()]=G[c]
order=[".notdef","space"]; cmap={32:"space",160:"space"}; gl={}; adv={}
def draw(rows,up):
    path=pathops.Path(); pen=path.getPen()
    for y,r in enumerate(rows):
        for x,c in enumerate(r):
            if c=="#":
                X,Y=x*P,(7+up-1-y)*P
                pen.moveTo((X,Y)); pen.lineTo((X,Y+P)); pen.lineTo((X+P,Y+P)); pen.lineTo((X+P,Y)); pen.closePath()
    path.simplify(fix_winding=True,keep_starting_points=False); t=TTGlyphPen(None); path.draw(t); return t.glyph()
e=TTGlyphPen(None).glyph(); gl["space"]=e; adv["space"]=(300,0)
gl[".notdef"]=draw(["######","#....#","#....#","#....#","#....#","#....#","######"],0); adv[".notdef"]=(700,0)
for ch,(rows,up) in G.items():
    assert len({len(r) for r in rows})==1,ch
    n=f"uni{ord(ch):04X}"; order.append(n); cmap[ord(ch)]=n; gl[n]=draw(rows,up); adv[n]=(len(rows[0])*P+P,0)
fb=FontBuilder(1000,isTTF=True); fb.setupGlyphOrder(order); fb.setupCharacterMap(cmap); fb.setupGlyf(gl)
adv={n:(a,gl[n].xMin if gl[n].numberOfContours else 0) for n,(a,_) in adv.items()}
fb.setupHorizontalMetrics(adv); fb.setupHorizontalHeader(ascent=1000,descent=-200)
fb.setupNameTable({"familyName":"Vega Pixel","styleName":"Regular","copyright":"Copyright 2027 Arcturus"}); fb.setupOS2(sTypoAscender=1000,sTypoDescender=-200,usWinAscent=1000,usWinDescent=200,sCapHeight=700,usWeightClass=700); fb.setupPost(); fb.save(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "fonts", "VegaPixel.ttf"))
print(len(G),"characters")
