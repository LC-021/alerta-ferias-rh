# Gera assets/logo_grupo_studio.svg e assets/icone.png (fonte Source Sans 3 Itálico, OFL). Rodar só se quiser redesenhar a logo.
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
SRC="/usr/share/fonts/truetype/google-fonts/ofl/sourcesans3/SourceSans3-Italic[wght].ttf"
def inst(w): return instantiateVariableFont(TTFont(SRC), {"wght": w})
def run(font, text, size, x0, y0, sx=0.86, track=0.0):
    gs=font.getGlyphSet(); cmap=font.getBestCmap(); upm=font["head"].unitsPerEm; s=size/upm
    paths=[]; x=x0
    for ch in text:
        g=cmap[ord(ch)]; pen=SVGPathPen(gs)
        gs[g].draw(TransformPen(pen,(s*sx,0,0,-s,x,y0)))
        paths.append(pen.getCommands()); x+=gs[g].width*s*sx+track*size
    return " ".join(paths), x
fg=inst(500); fs=inst(600); fp=inst(420)
# layout (unidades do viewBox)
p_grupo, xg = run(fg,"Grupo",46, 40, 52)
p_studio, xs = run(fs,"Studio",104, 6, 140, track=-0.01)
p_plus, _ = run(fp,"+",80, xs-12, 80, sx=1.0)
W=int(xs+40); H=150
def svg(fill, nome):
    out=f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="Grupo Studio+"><g fill="{fill}"><path d="{p_grupo}"/><path d="{p_studio}"/><path d="{p_plus}"/></g></svg>'
    open(nome,"w").write(out); return out
svg("currentColor","/home/claude/alerta-ferias-rh/assets/logo_grupo_studio.svg")
svg("#1D2433","/tmp/teste/logo_claro.svg"); svg("#E6EAF0","/tmp/teste/logo_escuro.svg")
# ícone "S+" para a aba do navegador
pS, xS = run(fs,"S",150, 18, 150, sx=0.95); pP,_=run(fp,"+",100, xS-6, 78, sx=1.0)
ico=f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180"><rect width="180" height="180" rx="36" fill="#1F2A3A"/><g fill="#FFFFFF"><path d="{pS}"/><path d="{pP}"/></g></svg>'
open("/tmp/teste/icone.svg","w").write(ico)
print(W,H)
