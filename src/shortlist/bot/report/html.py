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
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500;12..96,700;12..96,800&family=IBM+Plex+Mono:wght@400;500;600&family=Manrope:wght@400;500;600;700&display=swap');

:root{
  --bg:#090d18; --bg-2:#0c1120; --surface:#121a2e; --surface-2:#18223a;
  --line:#26334f; --line-soft:#1a2540;
  --text:#e9eef8; --text-2:#a3b0cc; --text-3:#8290af;
  --accent:#5ce7cd; --accent-2:#86a3ff;
  --bull:#5ad79c; --bear:#f5867f; --flag:#f4c074;
  --radius:18px; --r-sm:11px;
  --mono:'IBM Plex Mono',ui-monospace,SFMono-Regular,Menlo,monospace;
  --disp:'Bricolage Grotesque','Manrope',system-ui,sans-serif;
  --body:'Manrope',-apple-system,'Segoe UI',Roboto,system-ui,sans-serif;
}

*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{
  margin:0; padding:0 14px 56px; font-family:var(--body); color:var(--text);
  font-size:15px; line-height:1.55; letter-spacing:.005em;
  background:
    radial-gradient(1100px 560px at 88% -8%, rgba(92,231,205,.11), transparent 60%),
    radial-gradient(900px 520px at -8% 2%, rgba(134,163,255,.11), transparent 55%),
    var(--bg);
  background-attachment:fixed;
}
.wrap{max-width:760px; margin:0 auto}
a{color:var(--accent); text-decoration:none}

/* ---- masthead ---- */
.masthead{display:flex; align-items:center; justify-content:space-between;
  padding:16px 2px 12px; border-bottom:1px solid var(--line-soft)}
.brand{display:flex; align-items:center; gap:8px; color:var(--accent);
  font:700 12px/1 var(--mono); letter-spacing:.22em; text-transform:uppercase}
.brand .mark{filter:drop-shadow(0 0 8px rgba(92,231,205,.5))}
.datechip{padding:4px 11px; border-radius:999px;
  font:600 12px/1 var(--mono); letter-spacing:.04em; color:var(--accent);
  background:rgba(92,231,205,.10); border:1px solid rgba(92,231,205,.28)}

/* ---- sections ---- */
.sec{margin:26px 0 0; animation:rise .55s cubic-bezier(.2,.75,.25,1) both}
.sec:nth-of-type(1){animation-delay:.03s} .sec:nth-of-type(2){animation-delay:.10s}
.sec:nth-of-type(3){animation-delay:.17s} .sec:nth-of-type(4){animation-delay:.24s}
@keyframes rise{from{opacity:0; transform:translateY(14px)} to{opacity:1; transform:none}}
.sec-label{display:flex; align-items:center; gap:10px; margin:0 2px 12px;
  font:700 12px/1 var(--mono); letter-spacing:.2em; text-transform:uppercase; color:var(--text-3)}
.sec-label::after{content:""; flex:1; height:1px;
  background:linear-gradient(90deg,var(--line),transparent)}

/* ---- cards ---- */
.card{background:linear-gradient(180deg,var(--surface),var(--bg-2));
  border:1px solid var(--line); border-radius:var(--radius);
  padding:16px 17px; margin:13px 0; box-shadow:0 20px 44px -30px rgba(0,0,0,.85)}
.card h2{font-family:var(--disp); font-weight:700; font-size:17px; letter-spacing:-.01em;
  margin:0 0 12px; display:flex; align-items:baseline; gap:9px; flex-wrap:wrap}

/* ---- leaderboard heatmap ---- */
.board-wrap{position:relative}
.board-wrap::after{content:""; position:absolute; top:1px; right:1px; bottom:1px; width:30px;
  border-radius:0 var(--radius) var(--radius) 0; pointer-events:none;
  background:linear-gradient(90deg, transparent, rgba(18,26,46,.92))}
.scroll-x{overflow-x:auto; -webkit-overflow-scrolling:touch; border-radius:var(--radius);
  border:1px solid var(--line); background:var(--surface);
  box-shadow:0 20px 44px -30px rgba(0,0,0,.85)}
table.board{border-collapse:separate; border-spacing:0; width:100%; min-width:max-content}
.board th,.board td{padding:9px 7px; white-space:nowrap; text-align:center}
.board thead th{font:700 10px/1 var(--mono); letter-spacing:.1em; text-transform:uppercase;
  color:var(--text-3); border-bottom:1px solid var(--line)}
.board tbody tr{border-top:1px solid var(--line-soft)}
.board tbody tr:nth-child(even) td{background:rgba(255,255,255,.012)}
.board .rk{color:var(--text-3); font:600 12px/1 var(--mono)}
.board .tik{position:sticky; left:0; z-index:3; text-align:left; padding-left:14px;
  background:var(--surface); box-shadow:6px 0 10px -8px rgba(0,0,0,.75)}
.board thead .tik{background:var(--surface)}
.board tbody tr:nth-child(even) .tik{background:#141d33}
.tik .t{font:700 14px/1 var(--disp); color:var(--text)}
.tik .n{display:block; font-size:10.5px; color:var(--text-3); margin-top:2px; max-width:120px;
  overflow:hidden; text-overflow:ellipsis}
.chip{display:inline-block; min-width:30px; padding:6px 8px; border-radius:8px;
  font:600 12.5px/1 var(--mono); text-align:center; letter-spacing:.01em}
.chip.comp{min-width:40px; padding:8px 9px; font-size:14px; font-weight:700; border-radius:9px;
  box-shadow:0 4px 14px -6px rgba(0,0,0,.6)}
.tag{display:inline-block; font:600 10px/1.1 var(--mono); padding:4px 7px; border-radius:6px;
  margin:2px 4px 2px 0; letter-spacing:.02em; white-space:nowrap}
.tag-gate{background:rgba(245,134,127,.14); color:#ffb4af; border:1px solid rgba(245,134,127,.32)}
.tag-flag{background:rgba(244,192,116,.13); color:#f6d294; border:1px solid rgba(244,192,116,.30)}

/* ---- flag/gate glossary ---- */
.glossary{display:flex; flex-direction:column; gap:14px}
.gloss-group{display:flex; flex-direction:column; gap:6px}
.gloss-head{font:700 10px/1 var(--mono); letter-spacing:.1em; text-transform:uppercase;
  color:var(--text-3)}
.gloss-item{display:flex; flex-wrap:wrap; align-items:baseline; gap:8px}
.gloss-item .tag{flex:none}
.gloss-desc{color:var(--text-2); font-size:12.5px}

/* ---- one stock ---- */
.stock{margin:0 0 46px}
.stock>h1{font:800 clamp(26px,8vw,36px)/1.1 var(--disp); letter-spacing:-.02em; margin:0 2px;
  display:flex; align-items:baseline; gap:10px; flex-wrap:wrap}
.stock>h1 .nm{font:600 15px/1.3 var(--body); color:var(--text-2); letter-spacing:0}
.stock .facts{margin:5px 2px 14px; color:var(--text-2); font-size:14px}
.call.big .pill{font-size:19px; padding:9px 18px}
.conv{font-weight:600; font-size:14px; color:var(--text-2)}
.meaning{font:600 17px/1.45 var(--disp)}
.card p.change{display:inline-block; margin:0 0 6px; padding:5px 11px; border-radius:var(--r-sm);
  background:var(--surface-2); color:var(--text-2); font-size:13px}
.block>p{margin:0}

/* a warning: the plain label is the tap target, the detail is below it */
details.code{margin:8px 0; border-radius:var(--r-sm); background:var(--surface-2);
  border-left:3px solid var(--line)}
details.code>summary,details.num>summary{cursor:pointer; list-style:none}
details.code>summary::-webkit-details-marker,details.num>summary::-webkit-details-marker{display:none}
details.code>summary{padding:10px 13px; font-weight:600; font-size:14px}
details.code>p{margin:0; padding:0 13px 11px; color:var(--text-2); font-size:13px;
  overflow-wrap:anywhere}
details.code.gate{border-color:var(--bear)} details.code.gate>summary::before{content:"⛔ "}
details.code.warn{border-color:var(--flag)} details.code.warn>summary::before{content:"⚠️ "}

/* the price line of the trade plan */
.bar{position:relative; height:62px; margin:4px 6px 2px}
.bar .track{position:absolute; left:0; right:0; top:42px; height:4px; border-radius:2px;
  background:var(--line)}
.bar .now{position:absolute; top:0; white-space:nowrap; font:700 13px/1 var(--mono);
  transform:translateX(-50%)}
.bar .now.left{transform:translateX(-6px)} .bar .now.right{transform:translateX(calc(-100% + 6px))}
.bar .pin{position:absolute; top:18px; width:2px; height:32px; margin-left:-1px; background:#fff}
.dot,.key{display:inline-block; width:14px; height:14px; border:2px solid var(--surface)}
.dot{position:absolute; top:37px; margin-left:-7px}
.lo{background:var(--bear); border-radius:3px} .mid{background:var(--accent-2); border-radius:50%}
.hi{background:var(--bull); border-radius:50% 50% 3px 3px}
.key{width:12px; height:12px; margin-right:5px; vertical-align:-1px; flex:none}
.cases{display:grid; grid-template-columns:repeat(3,1fr); gap:8px; margin:6px 0 12px}
.case{display:flex; flex-direction:column; gap:4px; font-size:12px; line-height:1.35;
  color:var(--text-2)}
.case .k{min-height:2.7em} .case b{font:800 clamp(16px,5.2vw,22px)/1.1 var(--disp);
  color:var(--text)} .case .diff{font-size:11px; color:var(--text-3)}
.card p.floor{padding:10px 13px; border-radius:var(--r-sm); background:var(--surface-2);
  font-size:14px}
.card p.flagline{color:var(--flag); font-weight:600}

/* the full research: one closed card */
details.depth>summary{cursor:pointer; list-style:none; position:relative; padding-right:26px}
details.depth>summary::-webkit-details-marker{display:none}
details.depth>summary::after{content:"▸"; position:absolute; right:2px; top:0; font-size:18px;
  color:var(--accent)}
details.depth[open]>summary::after{content:"▾"}
details.depth>summary h2{margin:0 0 3px} details.depth>summary p{margin:0}

/* the numbers: a question and its answer open, the numbers one tap away */
.group{padding:13px 0; border-top:1px solid var(--line-soft)}
.card h2+.group,.card h2+.muted+.group{border-top:0; padding-top:0}
.card h2+.muted{margin-top:-4px}
.card .kicker{margin:0 0 10px; font-size:13px}
.newer li b.for{color:var(--bull)} .newer li b.against{color:var(--flag)}
.why+.muted{margin-top:4px}
details.group>summary{cursor:pointer; list-style:none; position:relative; padding-right:22px}
details.group>summary::-webkit-details-marker{display:none}
details.group>summary::after{content:"▸"; position:absolute; right:2px; top:0; color:var(--accent)}
details.group[open]>summary::after{content:"▾"}
.group .q,.group .ans{display:block}
.group .q{font:700 15px/1.35 var(--disp)}
.group .ans{margin:2px 0 8px; font-size:14px; color:var(--text-2)}
.scores{display:flex; flex-wrap:wrap; gap:6px 14px}
.score{display:inline-flex; align-items:center; gap:7px; font-size:12.5px; color:var(--text-2)}
details.group[open]>summary{margin-bottom:9px}
details.num{border-top:1px solid var(--line-soft)}
details.num>summary{display:flex; justify-content:space-between; align-items:baseline; gap:12px;
  padding:10px 0; font-size:13.5px}
details.num .k{color:var(--text-2); text-decoration:underline dotted var(--text-3);
  text-underline-offset:4px}
details.num .v{font:600 13.5px/1.3 var(--mono); text-align:right; flex:none; max-width:55%}
.v.pos{color:var(--bull)} .v.neg{color:var(--bear)}
.card details.num>p{margin:0 0 11px; color:var(--text-2); font-size:13px}

/* ---- research prose ---- */
.call{display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin:2px 0 12px}
.pill{display:inline-flex; align-items:center; gap:6px; padding:5px 12px; border-radius:999px;
  font:700 12.5px/1 var(--body); letter-spacing:.01em; box-shadow:0 6px 16px -8px rgba(0,0,0,.7)}
.card p{margin:9px 0; color:var(--text)} .card p b{color:#fff; font-weight:700}
.callout{margin:11px 0; padding:11px 14px; border-radius:0 var(--r-sm) var(--r-sm) 0;
  background:var(--surface-2)}
.callout.bull{border-left:3px solid var(--bull)} .callout.bear{border-left:3px solid var(--bear)}
.callout b{display:block; margin-bottom:3px} .callout p{margin:0}
.callout.bull b{color:var(--bull)} .callout.bear b{color:var(--bear)}
.block{margin:16px 0} .block>b{display:block; font:700 11px/1 var(--mono); letter-spacing:.14em;
  text-transform:uppercase; color:var(--text-3); margin-bottom:7px}
.block ul{margin:0; padding:0; list-style:none}
.block li{position:relative; padding:4px 0 4px 18px; color:var(--text-2); font-size:14px}
.block li::before{content:""; position:absolute; left:3px; top:11px; width:5px; height:5px;
  border-radius:50%; background:var(--text-3)}
.block.flag li::before{background:var(--flag)}
.block.news a{text-decoration:underline; text-underline-offset:2px}
details.more>summary{font:500 11.5px/1.4 var(--body); color:var(--text-3); cursor:pointer}
/* folds: supporting detail one tap away */
details.fold{border-top:1px solid var(--line-soft); padding-top:8px}
details.fold>summary{cursor:pointer; list-style:none; font:600 13.5px/1.4 var(--body);
  color:var(--text-2)}
details.fold>summary::-webkit-details-marker{display:none}
details.fold>summary::before{content:"▸  "; color:var(--accent)}
details.fold[open]>summary::before{content:"▾  "}
details.fold[open]>summary{margin-bottom:6px}
.block details.fold{border-top:0; padding-top:2px}

/* ---- calls strip ---- */
.calls{display:flex; flex-direction:column; gap:9px}
.call-row{background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:11px 13px}
.call-row .call{margin:0 0 6px}
.call-row .tk{font:700 15px/1 var(--disp); min-width:48px; text-decoration:underline;
  text-underline-offset:4px}
.call-row .why{color:var(--text-2); font-size:13.5px; line-height:1.45}
.muted,.card p.muted{color:var(--text-3); font-size:12.5px}
table.peers{border-collapse:collapse; width:100%; min-width:max-content; font-size:13px}
table.peers th,table.peers td{padding:6px 9px; white-space:nowrap; text-align:right;
  border-bottom:1px solid var(--line-soft)}
table.peers th:first-child,table.peers td:first-child{text-align:left}
table.peers th{font:600 11px/1.2 var(--mono); color:var(--text-3)}
/* evidence: the quote is one click away, so the default view stays as terse as the
   claim list was before grounding reached this surface. */
.unver{font:600 10px/1 var(--mono); letter-spacing:.08em; text-transform:uppercase;
       color:var(--flag); border:1px solid var(--flag); border-radius:3px;
       padding:2px 4px; opacity:.75; vertical-align:1px}
details.ev{margin:3px 0 2px}
details.ev summary{font:500 11px/1.4 var(--mono); color:var(--text-3); cursor:pointer;
                   letter-spacing:.06em; list-style:none}
details.ev summary::-webkit-details-marker{display:none}
details.ev summary::before{content:"“”  "; font:600 12px var(--mono)}
details.ev blockquote{margin:4px 0 0; padding:6px 10px; border-left:2px solid var(--line);
                      color:var(--text-2); font-size:12.5px; font-style:italic}
details.ev .src{display:block; margin-top:3px; font:500 10.5px var(--mono);
                color:var(--text-3); letter-spacing:.04em}

/* ---- footer / coverage ---- */
.cov{background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:15px 16px}
.sigs{display:flex; flex-wrap:wrap; gap:7px; margin-bottom:13px}
.sig{display:inline-flex; align-items:center; gap:6px; padding:5px 10px; border-radius:999px;
  font:600 11px/1 var(--mono); letter-spacing:.02em; border:1px solid var(--line)}
.sig.ok{color:var(--bull); background:rgba(90,215,156,.08); border-color:rgba(90,215,156,.28)}
.sig.no{color:var(--bear); background:rgba(245,134,127,.07); border-color:rgba(245,134,127,.26)}
.funnel{display:flex; flex-wrap:wrap; align-items:center; gap:6px 4px; margin-bottom:11px;
  font:500 12.5px/1.3 var(--mono); color:var(--text-2)}
.funnel b{color:var(--text); font-weight:600} .funnel .arw{color:var(--text-3)}
.funnel .drop{color:var(--flag)}
.note{display:flex; gap:8px; color:var(--text-3); font-size:12.5px; padding:4px 0}
.note::before{content:"›"; color:var(--accent); font-weight:700}
.macro{font:600 12.5px/1.5 var(--mono); color:var(--text-2); letter-spacing:.01em}
.deep{display:flex; flex-direction:column; gap:4px}
.deepcmd{font:600 13px/1.5 var(--mono); color:var(--text); background:var(--surface);
         border:1px solid var(--line); border-radius:var(--radius); padding:4px 8px}
.picks{display:flex; flex-direction:column; gap:3px}
.pick{font:13px/1.5 var(--mono); color:var(--text-2)}
.verdict{font:13px/1.5 var(--mono); color:var(--text-2)}
.verdict-ds{font:12px/1.5 var(--mono); color:var(--text-3); padding-left:14px}

@media (min-width:560px){ body{padding-left:22px; padding-right:22px} }
@media (prefers-reduced-motion:reduce){ *{animation:none !important} }
"""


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
        "<meta name='theme-color' content='#090d18'>"
        f"<title>{b.esc(title)}</title><style>{_CSS}</style></head>"
        f"<body><div class='wrap'>{header}{body}</div></body></html>"
    )
