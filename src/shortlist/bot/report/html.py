"""Zero-dep HTML assembly. Every interpolated value goes through HtmlBuilder.esc().

The visual design system lives entirely in `_CSS` below (a self-contained, inline
stylesheet so the document renders offline as a single file — it is delivered to
Telegram via sendDocument and opened cold on a phone). The data-driven heatmap
colors still come from `theme.score_to_rgb` via inline styles in `sections.py`;
this file owns the *chrome* palette (background, surfaces, type, accents).
"""
from __future__ import annotations

import html as _html
import re

_ISO_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


class HtmlBuilder:
    """Tiny tag helper with a single escaping choke-point. No templating engine."""

    def esc(self, s) -> str:
        return _html.escape("" if s is None else str(s), quote=True)

    def _attrs(self, attrs: dict) -> str:
        return "".join(f' {k.lstrip("_").replace("_", "-")}="{self.esc(v)}"' for k, v in attrs.items())

    def tag(self, name: str, text: str = "", **attrs) -> str:
        return f"<{name}{self._attrs(attrs)}>{self.esc(text)}</{name}>"

    def raw(self, name: str, inner_html: str, **attrs) -> str:
        """Wrap already-safe inner HTML (built from other esc'd pieces)."""
        return f"<{name}{self._attrs(attrs)}>{inner_html}</{name}>"


# A small inline radar/scope mark for brand character — pure SVG, no deps.
_LOGO = (
    '<svg class="mark" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" '
    'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">'
    '<circle cx="12" cy="12" r="9" opacity=".35"/>'
    '<circle cx="12" cy="12" r="5" opacity=".55"/>'
    '<circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none"/>'
    '<path d="M12 12 L20 6" opacity=".9"/></svg>'
)


_CSS = """
:root{
  --bg:#0e131d; --surface:#171d2a; --raised:#232b3c; --line:#303a4e;
  --text:#edf0f6; --text-2:#b6bfd1; --text-3:#98a3b8;
  --tap:#8db4ff;
  --bull:#5ad79c; --bear:#f5867f; --flag:#f4c074;
  --radius:16px; --r-sm:12px;
  --font:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
  --t-title:28px; --t-head:20px; --t-body:16px; --t-small:14px;
}

*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0; padding:0 14px 56px; background:var(--bg); color:var(--text);
  font:400 var(--t-body)/1.5 var(--font); overflow-wrap:break-word}
.wrap{max-width:680px; margin:0 auto}
h1,h2,p,ul{margin:0} ul{padding:0; list-style:none}
b{font-weight:600}
a{color:var(--tap)}
.muted,.card p.muted{color:var(--text-3); font-size:var(--t-small)}

/* ---- page frame ---- */
.masthead{display:flex; align-items:center; justify-content:space-between; padding:16px 2px 0;
  color:var(--text-3); font-size:var(--t-small)}
.brand{display:flex; align-items:center; gap:8px; font-weight:600}
.sec{margin:24px 0 0}
.sec-label{margin:0 2px 10px; font-size:var(--t-head); font-weight:700}
.card,.call-row,.cov{background:var(--surface); border-radius:var(--radius); padding:18px 16px;
  margin:12px 0}
.card h2{font-size:var(--t-head); line-height:1.3; font-weight:700; margin:0 0 12px}
.card p{margin:8px 0}
.card>:last-child,.card>.block:last-child>:last-child{margin-bottom:0}

/* ---- everything that opens ----
   One rule for the reader: a raised row with an arrow opens. Down means open, up means close.
   Keep the raised fill and the --tap color off everything that does not react to a tap. */
summary{cursor:pointer; list-style:none; position:relative;
  -webkit-tap-highlight-color:transparent; touch-action:manipulation}
summary::-webkit-details-marker{display:none}
summary::after{content:""; position:absolute; right:18px; top:50%; width:9px; height:9px;
  margin-top:-7px; border:solid var(--tap); border-width:0 2px 2px 0; transform:rotate(45deg)}
details[open]>summary::after{margin-top:-2px; transform:rotate(-135deg)}
summary:active{opacity:.65}
summary:focus-visible,a:focus-visible{outline:2px solid var(--tap); outline-offset:2px;
  border-radius:var(--r-sm)}

details.fold,details.code,details.group{margin:8px 0; background:var(--raised);
  border-radius:var(--r-sm)}
details.fold>summary,details.code>summary,details.group>summary{min-height:48px;
  padding:12px 46px 12px 14px; font-weight:600}
details.fold>:not(summary),details.code>:not(summary),details.group>:not(summary){
  margin-left:14px; margin-right:14px}
details.fold[open],details.code[open],details.group[open]{padding-bottom:12px}
details.code.gate>summary::before{content:"⛔ "}
details.code.warn>summary::before{content:"⚠️ "}
details.code>p{margin-top:0; color:var(--text-2); overflow-wrap:anywhere}

/* the full research: the whole card opens, and its title stays in reach to close it */
details.depth{padding:0}
details.depth:not([open]){background:var(--raised)}
details.depth>summary{padding:18px 46px 18px 16px; border-radius:var(--radius)}
details.depth>summary h2,details.depth>summary p{margin:0}
details.depth[open]{padding-bottom:16px}
details.depth[open]>summary{position:sticky; top:0; z-index:5; padding-top:14px;
  padding-bottom:14px; background:var(--surface); border-bottom:1px solid var(--line);
  border-radius:var(--radius) var(--radius) 0 0}
details.depth[open]>summary p{display:none}
details.depth>:not(summary){margin-left:16px; margin-right:16px}

/* a number inside an open question */
details.num{border-top:1px solid var(--line)}
details.num>summary{display:flex; justify-content:space-between; align-items:center; gap:12px;
  min-height:48px; padding:8px 26px 8px 0}
details.num>summary::after{right:4px}
details.num .k{color:var(--text-2)}
details.num .v{font-weight:600; text-align:right; flex:none; max-width:55%}
.v.pos{color:var(--bull)} .v.neg{color:var(--bear)}
.card details.num>p{margin:0 0 12px; color:var(--text-2); font-size:var(--t-small)}

/* a small button inside running text */
details.ev,details.more{margin:6px 0 4px}
details.ev>summary,details.more>summary{display:inline-flex; align-items:center; gap:10px;
  min-height:36px; padding:4px 14px 4px 12px; border-radius:var(--r-sm); background:var(--raised);
  color:var(--text-2); font-size:var(--t-small); font-weight:600}
details.more>summary{text-transform:capitalize}
details.ev>summary::after,details.more>summary::after{position:static; width:7px; height:7px;
  margin-top:-4px}
details.ev[open]>summary::after,details.more[open]>summary::after{margin-top:3px}
details.fold details.ev>summary,details.fold details.more>summary{background:var(--line)}
details.ev blockquote{margin:6px 0 0; padding-left:12px; border-left:2px solid var(--line);
  color:var(--text-2); font-size:var(--t-small)}
details.ev .src{display:block; margin-top:4px; color:var(--text-3); font-size:var(--t-small)}

/* ---- one stock ---- */
.stock{margin:0 0 44px}
.stock>h1{margin:0 2px; font-size:var(--t-title); line-height:1.2; font-weight:700;
  display:flex; align-items:baseline; gap:4px 10px; flex-wrap:wrap}
.stock>h1 .nm{font-size:var(--t-body); font-weight:400; color:var(--text-2)}
.stock .facts{margin:4px 2px 14px; color:var(--text-2)}
.call{display:flex; align-items:center; gap:6px 10px; flex-wrap:wrap}
.pill{padding:6px 12px; border-radius:8px; font-weight:700; line-height:1.2}
.call.big{margin:4px 0 12px} .call.big .pill{font-size:var(--t-head)}
.conv{color:var(--text-2)}
.card p.meaning{font-size:var(--t-head); line-height:1.35; font-weight:600}
.card p.change{color:var(--text-2)}
.card p.flagline{color:var(--flag); font-weight:600}

.block,.callout{margin:20px 0}
.block>b,.callout>b{display:block; margin-bottom:4px; font-weight:700}
.block>p,.callout>p{margin:0}
.callout.bull>b{color:var(--bull)} .callout.bear>b{color:var(--bear)}
li{position:relative; padding:4px 0 4px 18px}
li::before{content:""; position:absolute; left:3px; top:14px; width:5px; height:5px;
  border-radius:50%; background:var(--text-3)}
.block.flag li::before{background:var(--flag)}
.newer li b.for{color:var(--bull)} .newer li b.against{color:var(--flag)}
.block.news a{text-decoration:underline; text-underline-offset:3px}
.unver{color:var(--flag); font-size:var(--t-small); font-weight:600; white-space:nowrap}
.unver::before{content:"("} .unver::after{content:")"}

/* ---- the numbers ---- */
div.group{margin:8px 0; padding:12px 14px}
.group .q,.group .ans{display:block}
.group .ans{margin:2px 0 10px; font-weight:400; color:var(--text-2)}
.scores{display:flex; flex-wrap:wrap; gap:8px 12px}
.score{display:inline-flex; align-items:center; gap:8px; font-size:var(--t-small);
  font-weight:400; color:var(--text-2)}
.chip{display:inline-block; min-width:36px; padding:5px 7px; border-radius:6px;
  font-size:var(--t-small); font-weight:600; line-height:1.2; text-align:center}

/* ---- the price line of the trade plan ---- */
.bar{position:relative; height:62px; margin:4px 6px 2px}
.bar .track{position:absolute; left:0; right:0; top:42px; height:4px; border-radius:2px;
  background:var(--line)}
.bar .now{position:absolute; top:0; white-space:nowrap; font-size:var(--t-small); line-height:1;
  font-weight:600; transform:translateX(-50%)}
.bar .now.left{transform:translateX(-6px)} .bar .now.right{transform:translateX(calc(-100% + 6px))}
.bar .pin{position:absolute; top:18px; width:2px; height:32px; margin-left:-1px; background:#fff}
.dot,.key{display:inline-block; width:14px; height:14px; border:2px solid var(--surface)}
.dot{position:absolute; top:37px; margin-left:-7px}
.lo{background:var(--bear); border-radius:3px} .mid{background:var(--text-2); border-radius:50%}
.hi{background:var(--bull); border-radius:50% 50% 3px 3px}
.key{width:12px; height:12px; margin-right:5px; vertical-align:-1px; flex:none}
.cases{display:grid; grid-template-columns:repeat(3,1fr); gap:8px; margin:6px 0 12px}
.case{display:flex; flex-direction:column; gap:4px; font-size:var(--t-small); line-height:1.35;
  color:var(--text-2)}
.case .k{min-height:2.7em} .case b{font-size:var(--t-head); line-height:1.2; font-weight:700;
  color:var(--text)} .case .diff{color:var(--text-3)}

/* ---- several stocks: the calls and the score table ---- */
.call-row{position:relative; margin:8px 0; padding:14px 46px 14px 16px; background:var(--raised)}
.call-row .tk{color:var(--text); font-weight:700; text-decoration:none}
/* the whole row is the link; the arrow points right because it goes to another place */
.call-row .tk::before{content:""; position:absolute; inset:0; border-radius:var(--radius)}
.call-row .tk::after{content:""; position:absolute; right:20px; top:50%; width:9px; height:9px;
  margin-top:-5px; border:solid var(--tap); border-width:0 2px 2px 0; transform:rotate(-45deg)}
.call-row .why{margin:8px 0; color:var(--text-2)}
.board-wrap{position:relative; margin-bottom:10px}
.board-wrap::after{content:""; position:absolute; top:0; right:0; bottom:0; width:30px;
  border-radius:0 var(--radius) var(--radius) 0; pointer-events:none;
  background:linear-gradient(90deg,transparent,var(--surface))}
.scroll-x{overflow-x:auto; -webkit-overflow-scrolling:touch}
.board-wrap .scroll-x{border-radius:var(--radius); background:var(--surface)}
table{border-collapse:separate; border-spacing:0; width:100%; min-width:max-content;
  font-size:var(--t-small); font-variant-numeric:tabular-nums}
th{font-weight:400; color:var(--text-3)}
th,td{white-space:nowrap; border-bottom:1px solid var(--line)}
tbody tr:last-child td{border-bottom:0}
.board th,.board td{padding:10px 7px; text-align:center}
.board .rk{color:var(--text-3)}
.board .tik{position:sticky; left:0; z-index:3; padding-left:14px; text-align:left;
  background:var(--surface)}
.tik .t{font-size:var(--t-body); font-weight:700}
.tik .n{display:block; max-width:120px; overflow:hidden; text-overflow:ellipsis;
  color:var(--text-3)}
.chip.comp{min-width:42px; font-weight:700}
table.peers th,table.peers td{padding:8px 9px; text-align:right}
table.peers th:first-child,table.peers td:first-child{padding-left:0; text-align:left}

/* ---- the end of the page ---- */
.macro{margin-top:6px; color:var(--text-3); font-size:var(--t-small)}
.note{padding:4px 0; color:var(--text-3); font-size:var(--t-small)}
.deep{display:flex; flex-direction:column; gap:8px}
.deepcmd{font-weight:600}

@media (min-width:560px){ body{padding-left:22px; padding-right:22px} }
"""


# Without this, a long section that closes leaves the reader far below it, in the next stock.
# A viewer that blocks scripts loses only this.
_SCRIPT = ("document.addEventListener('toggle',function(e){var d=e.target;"
           "if(!d.open&&d.getBoundingClientRect().top<0)d.scrollIntoView()},true)")


def document(title: str, body: str) -> str:
    b = HtmlBuilder()
    m = _ISO_DATE.search(title)
    datechip = f'<div class="datechip">{b.esc(m.group(1))}</div>' if m else ""
    header = (f'<header class="masthead"><div class="brand">{_LOGO}'
              f'<span>Shortlist</span></div>{datechip}</header>')
    return (
        "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'>"
        "<meta name='color-scheme' content='dark'>"
        "<meta name='theme-color' content='#0e131d'>"
        f"<title>{b.esc(title)}</title><style>{_CSS}</style></head>"
        f"<body><div class='wrap'>{header}{body}</div><script>{_SCRIPT}</script></body></html>"
    )
