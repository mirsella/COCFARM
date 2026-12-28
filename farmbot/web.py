"""Optional: a page in a browser with what the farms are doing.

Off until turned on (Settings → App → Dashboard in a browser). It shows
each farm's status, today's attacks and loot, the accounts side by side and
the latest attacks, never the alert addresses or the log. Nothing on it
starts, stops or changes anything unless "Allow control" (``web.control``,
off by default) is on too: then each farm has Start, Pause, Resume, Stop and
its mode.

It answers on this PC only (127.0.0.1), unless "Open from other devices" is
on. With a PIN set, every browser has to sign in with it (``farmbot/webauth.py``).
On top of that:

- other devices only look, unless there is a PIN and "Control from other
  devices" is on: the page isn't encrypted, so on a shared network the PIN
  or the cookie could be read;
- only this PC, private networks and Tailscale are answered, never an
  address on the internet;
- the request must name one of this PC's addresses (a web page whose name is
  made to point here doesn't), and a button's must come from the page itself
  and carry the device's form key;
- nothing secret is in the address, the page's data or the log.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import logging
import re
import secrets
import socket
import sys
import threading
from collections.abc import Callable
from functools import lru_cache
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from farmbot import look, webauth, webdata

log = logging.getLogger(__name__)

LOOK = 5  # seconds between the page's own looks for what's new
PICKING = 20  # ...that a mode picker being used holds them back, at most
REFRESH = 30  # ...between its reloads in a browser without scripts
MOST_SENT = 4096  # bytes in what a button sends
SLOWEST = 10  # seconds a visitor may keep the server waiting
MOST_AT_ONCE = 64  # requests under way
MOST_EACH = 8  # ...from one other device
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def lan_address() -> str:
    """This PC's address on the network (127.0.0.1 if it has none). The UDP
    "connect" sends nothing: it only picks the network card a packet would use."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def address(port: int, lan: bool) -> str:
    """The page's address, as typed into a browser."""
    return f"http://{lan_address() if lan else '127.0.0.1'}:{port}/"


def near(peer: str) -> bool:
    """Whether ``peer`` is this PC, on a private network or on Tailscale (so not on the internet)."""
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip in TAILSCALE


def _cell(value) -> str:
    return "—" if value is None or value == "" else html.escape(str(value))


ACTIONS = {"start": "Start", "pause": "Pause", "resume": "Resume", "stop": "Stop"}  # and "mode", with its name
KINDS = (("gold", "Gold"), ("elixir", "Elixir"), ("dark", "Dark elixir"))
PAGES = (("dashboard", "Dashboard", "PIE_SINGLE"), ("history", "History", "HISTORY"),
         ("builders", "Builders", "DEVELOPER_TOOLS"))
MOST_CARDS = 4  # accounts whose builders' jobs fit beside the list on the one-screen page
BUTTON_ICONS = {"start": "PLAY", "pause": "PAUSE", "resume": "PLAY", "stop": "CLOSE"}
AVATARS = ("#2f6fdf", "#0f8a5f", "#b5530f", "#8b3fbf", "#c42b6a", "#00838f", "#5b5fc7")  # (as the app's)
LOGO = Path(__file__).with_name("assets") / "cocfarm.png"

# The app's own colours (farmbot/look.py; the resources' and the states' are farmbot/gui.py's, which can't be
# imported here), so the page looks like the window.
COLOURS = {"window": look.WINDOW, "page": look.PAGE, "panel": look.PANEL, "edge": look.EDGE, "line": look.DIVIDER,
           "accent": look.ACCENT, "on-accent": look.ON_ACCENT, "ink": look.INK, "text": look.TEXT, "muted": look.MUTED,
           "subtle": look.SUBTLE, "bad": look.BAD, "warn": look.WARN, "good": look.GOOD,
           "gold": look.Tone("#f5c542", "#8a6100"), "elixir": look.Tone("#d58cff", "#8b3fbf"),
           "dark": look.Tone("#b4b4e6", "#4a4a8c")}
STATES = {"running": ("#ffffff", "#1f6feb"), "attacking": ("#ffffff", "#c2410c"), "paused": ("#1b1b1b", "#e3b341"),
          "waiting": ("#10233b", "#8cc8ff"), "problem": ("#ffffff", "#c42b1c")}  # the others are quiet


def _colours(dark: bool) -> str:
    return "".join(f"--{name}:{tone.dark if dark else tone.light};" for name, tone in COLOURS.items())


# (the avatars' colours and the chart's heights as classes: the page may not style itself inline)
CLASSES = ("".join(f".f{n}{{background:{colour}}}" for n, colour in enumerate(AVATARS))
           + "".join(f".h{n}{{height:{n}%}}" for n in range(101)))
STYLE = (f":root{{color-scheme:light dark;{_colours(False)}}}"
         f"@media(prefers-color-scheme:dark){{:root{{{_colours(True)}}}}}"
         + "".join(f".{state}{{--state:{back};--on-state:{text}}}" for state, (text, back) in {
             **STATES, "pausing": STATES["paused"], "stopping": STATES["paused"]}.items())
         + f"""
:root{{--round:{look.RADIUS}px;--inner:{look.INNER_RADIUS}px;--top:48px;--tabs:calc(60px + env(safe-area-inset-bottom))}}
""" + """
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--window);color:var(--text);font:14px/1.4 'Segoe UI Variable Text','Segoe UI',system-ui,
-apple-system,Roboto,sans-serif;font-variant-numeric:tabular-nums;-webkit-text-size-adjust:100%}
h1,h2,h3,p,dl,dd{margin:0}h1,h2,strong,dd,.name{color:var(--ink)}
h1{font-size:28px;font-weight:600;line-height:1.25}h2{font-size:16px;font-weight:600}h3{font-size:14px;font-weight:600}
.soft{color:var(--muted)}.small{font-size:12px}.lost{color:var(--bad)}
svg{width:16px;height:16px;fill:currentColor;flex:none}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.bar{position:sticky;top:0;z-index:3;height:calc(var(--top) + env(safe-area-inset-top));padding:env(safe-area-inset-top) 16px 0 14px;
display:flex;align-items:center;gap:8px;background:var(--window)}
.bar img{width:28px;height:28px}.bar strong{font-weight:400}.bar #when{margin-left:auto;text-align:right}
nav a,nav button{position:relative;display:flex;align-items:center;gap:16px;border:0;border-radius:5px;background:none;color:var(--ink);
font:inherit;text-decoration:none;cursor:pointer}nav a:hover,nav button:hover,nav [aria-current]{background:var(--subtle)}
main{background:var(--page);border:1px solid var(--edge);border-width:1px 0 0}
main>section{display:grid;gap:16px;grid-template-columns:minmax(0,1fr)}
.panel,.farm{background:var(--panel);border:1px solid var(--edge);border-radius:var(--round);min-width:0}
.panel{padding:16px 18px}.panel h2{margin-bottom:14px}
.farms{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(100%,400px),1fr))}
.farm{display:flex;flex-direction:column}
.now{display:flex;gap:18px;padding:17px 18px 16px 19px;flex:1}.now::before{content:'';width:4px;border-radius:2px;background:var(--state,var(--muted));flex:none}
.now>div{flex:1;min-width:0}.who{display:flex;gap:10px;align-items:center;margin-bottom:6px}.who .soft{margin-left:auto;white-space:nowrap}
.name{font-weight:600;overflow-wrap:anywhere}
.chip{border-radius:10px;padding:2px 10px;font-size:12px;font-weight:600;background:var(--state,transparent);color:var(--on-state,var(--muted));white-space:nowrap}
.headline{font-size:20px;font-weight:600;color:var(--ink);line-height:1.3;margin-bottom:2px}
form{margin:0}.mode{display:flex;align-items:center;gap:16px;margin:0 16px;padding:12px 0;border-top:1px solid var(--line)}
.mode label{flex:1;min-width:0;color:var(--ink)}.mode label span{display:block}
.do{display:flex;gap:10px;padding:12px 16px 16px;border-top:1px solid var(--line);margin-top:0}
button,select{font:inherit;touch-action:manipulation}
.do button,.sign button,.apply{display:flex;align-items:center;justify-content:center;gap:10px;min-height:36px;padding:0 16px;border-radius:5px;
border:1px solid var(--edge);background:var(--subtle);color:var(--ink);cursor:pointer}
.do button{flex:1;max-width:180px}.do button:hover,select:hover{border-color:var(--muted)}
button.start,button.resume{background:var(--accent)!important;color:var(--on-accent)!important;border-color:transparent!important}
button.start:hover,button.resume:hover{filter:brightness(1.08)}button:active{opacity:.8}button:disabled,select:disabled{opacity:.5;cursor:default}
select{min-height:36px;width:200px;max-width:52vw;padding:0 10px;border-radius:5px;border:1px solid var(--line);background:var(--line);color:var(--ink)}
.live .apply{display:none}
.loot{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:28px}
.loot>div{border-left:4px solid var(--kind);padding-left:12px}.loot dt{color:var(--kind);font-size:12px;font-weight:600}
.loot dd{font-size:28px;font-weight:600;line-height:1.3}.loot dd.small{font-size:12px;font-weight:400}
.gold{--kind:var(--gold)}.elixir{--kind:var(--elixir)}.dark{--kind:var(--dark)}
.facts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px 28px;margin-top:16px;padding-top:14px;border-top:1px solid var(--line)}
.facts strong{display:block;font-size:20px;font-weight:600;line-height:1.4}
.bars{display:flex;gap:5px;height:120px;margin-top:16px}.bars div{flex:1;display:flex;flex-direction:column;justify-content:flex-end;text-align:center;gap:6px;min-width:0}
.bars i{display:block;border-radius:3px 3px 0 0;background:var(--kind);min-height:2px;opacity:.6}.bars div:last-child i{opacity:1}
.bars span{height:18px}.room{flex:1;display:flex;flex-direction:column;justify-content:flex-end}
.people{display:flex;gap:4px;overflow-x:auto;scrollbar-width:none;border-bottom:1px solid var(--edge)}
.people a{display:flex;align-items:center;gap:8px;min-height:40px;padding:0 14px;color:var(--ink);text-decoration:none;white-space:nowrap;border-bottom:3px solid transparent;border-radius:5px 5px 0 0}
.people a:hover{background:var(--subtle)}.people [aria-current]{border-color:var(--accent);font-weight:600}
.face{display:inline-grid;place-items:center;width:24px;height:24px;border-radius:50%;color:#fff;font-size:12px;font-weight:600;flex:none}
.sr{position:absolute;clip-path:inset(50%)}.lines ul{list-style:none;margin:0;padding:0}.line{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:0 10px;align-items:center;padding:7px 0;border-top:1px solid var(--line)}
.lines li:first-child{border-top:0}.line .lost{grid-column:1/-1;padding-top:4px}.whom{display:flex;align-items:center;gap:10px;min-height:44px;min-width:0;color:inherit;text-decoration:none}
.whom>:last-child{min-width:0}.whom .name,.whom .small{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.whom b{font-weight:600}
.running b,.attacking b,.paused b,.pausing b,.stopping b,.waiting b,.problem b{display:inline-flex;align-items:center;gap:6px;color:var(--ink)}
.line :is(b)::before{content:'';width:8px;height:8px;border-radius:50%;background:var(--state)}.line:not(.running,.attacking,.paused,.pausing,.stopping,.waiting,.problem) b::before{display:none}
.lines .do{padding:0;margin:0;border:0;gap:8px;justify-content:flex-end}.lines .do button{flex:none;min-width:66px;min-height:44px;padding:0 10px;font-weight:600}
.lines .mode{margin:0;padding:0;border:0}.lines .mode>svg,.lines .mode label{display:none}
.work{columns:2 330px;column-gap:16px}.work .panel{break-inside:avoid}.work .panel:not(:last-child){margin-bottom:16px}
.top{display:flex;align-items:center;gap:12px;margin-bottom:14px}.top>:last-child{min-width:0}
.pairs{display:grid;gap:7px}.pairs>div{display:flex;justify-content:space-between;gap:16px}.pairs dt{color:var(--muted)}.pairs dd{text-align:right}
.head{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.panel .head h2{margin:0}.head .soft{margin-left:auto}
.pips{display:flex;gap:4px;margin:12px 0 4px}.pips i{flex:1;height:5px;border-radius:3px;background:var(--line)}.pips .on{background:var(--accent)}
.jobs{list-style:none;margin:0;padding:0}.jobs li{display:grid;grid-template-columns:1fr auto;gap:0 16px;padding:11px 0;border-top:1px solid var(--line)}
.jobs li:first-child{border-top:0}.sheet{display:none}.jobs b{font-weight:400;color:var(--ink)}.jobs li>:nth-child(even){text-align:right}.panel:has(.jobs){padding-bottom:6px}
.note{padding:10px 14px;border-radius:var(--inner);border:1px solid var(--edge);border-left:3px solid var(--warn);background:var(--panel)}
.levels{display:flex;flex-wrap:wrap;gap:8px}.levels span{padding:5px 11px;border-radius:5px;background:var(--subtle);color:var(--ink)}.levels b{margin-left:6px;font-weight:600}
details{border-top:1px solid var(--line)}summary{padding:12px 0;cursor:pointer;color:var(--ink)}.holds{columns:3 260px;column-gap:28px;padding-bottom:10px}
.holds div{display:flex;justify-content:space-between;gap:12px;padding:4px 0;break-inside:avoid}.holds dd{text-align:right}
table{width:100%;border-collapse:collapse}th{color:var(--muted);font-size:12px;font-weight:400}td{color:var(--ink)}
th,td{padding:10px 8px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--line)}
tr:last-child td{border-bottom:0}th:not(.n),td:not(.n){text-align:left}th:first-child,td:first-child{padding-left:0}th:last-child,td:last-child{padding-right:0}
.door{min-height:100vh;min-height:100dvh;display:flex;align-items:center;justify-content:center;background:var(--page);padding:24px 24px max(24px,14vh)}
main.sign{display:block;width:100%;max-width:380px;height:auto;min-height:0;overflow:visible;margin:0;padding:36px 32px 32px;border-width:1px;text-align:center}
.sign img{display:block;width:80px;height:80px;margin:0 auto 16px}.sign h1{font-size:24px;margin-bottom:6px}
.sign form{display:grid;gap:14px;margin-top:26px}.sign button{min-height:50px;font-size:16px;font-weight:600}
.sign input{font:inherit;font-size:28px;font-weight:600;letter-spacing:.08em;text-align:center;width:100%;min-height:64px;border-radius:var(--inner);
border:1px solid var(--muted);background:var(--page);color:var(--ink)}.sign input::placeholder{color:var(--muted);opacity:.45}
.sign input:focus{outline:2px solid var(--accent);outline-offset:-1px;border-color:transparent}.sign .lost{margin-top:16px}
.sign .help{margin-top:22px;padding-top:18px;border-top:1px solid var(--line);font-size:13px}.sign .help b{color:var(--ink);font-weight:600}
@media(max-width:699px){main.sign{background:none;border:0;padding:0}.door{align-items:flex-start;padding-top:max(40px,12vh)}}
@media(max-width:699px){.wide{display:none!important}main{min-height:calc(100vh - var(--top));padding:18px 14px calc(var(--tabs) + 20px)}
main>section>.phone:not(h2,.panel){display:grid;gap:16px;grid-template-columns:minmax(0,1fr)}main>section{scroll-margin-top:300px}main>section+section{margin-top:36px}.live main>section+section{margin-top:0}
.live[data-page=dashboard] main>section:not(#dashboard),.live[data-page=history] main>section:not(#history),
.live[data-page=builders] main>section:not(#builders){display:none}
nav [aria-current]::before{content:'';position:absolute;border-radius:2px;background:var(--accent)}
nav{position:fixed;bottom:0;left:0;right:0;z-index:4;height:var(--tabs);display:flex;gap:4px;padding:4px 6px env(safe-area-inset-bottom);flex-direction:row;background:var(--window);
border-top:1px solid var(--edge)}nav form{flex:1}nav a{flex:1}nav a,nav button{flex-direction:column;justify-content:center;gap:4px;width:100%;min-height:52px;padding:0;font-size:12px}
nav [aria-current]::before{top:0;left:calc(50% - 10px);width:20px;height:3px}nav svg{width:18px;height:18px}
h1{font-size:24px}.people{margin:-6px -14px 16px;padding:0 8px}.people a{min-height:46px}.do button{max-width:none;min-height:46px}select{min-height:46px;width:170px}
.live[data-page=dashboard] .one .do{position:fixed;left:0;right:0;bottom:var(--tabs);z-index:3;background:var(--window);border-top:1px solid var(--edge);padding:9px 14px}
.live[data-page=dashboard] main:has(.one .do){padding-bottom:calc(var(--tabs) + 86px)}
.loot,.facts{gap:14px}.loot>div{padding-left:9px;border-left-width:3px}.loot dd{font-size:clamp(17px,5.3vw,24px)}.facts strong{font-size:18px}
.history .loot{grid-template-columns:minmax(0,1fr);gap:18px}
#dashboard .loot{gap:8px}#dashboard .loot dd{font-size:clamp(14px,4.3vw,18px)}#dashboard .loot dd.small{display:none}
main>section{gap:12px}#dashboard .panel{padding:12px 14px}#dashboard .panel h2{margin-bottom:8px}#dashboard .title{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
.live[data-page=dashboard] .all .people,.lines .do svg{display:none}#dashboard .lines{padding:3px 12px}#dashboard .line{padding:3px 0}main{padding:12px 14px calc(var(--tabs) + 12px)}.history .bars{height:96px}
thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}table,tbody{display:block}
tr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px 10px;padding:12px 0;border-bottom:1px solid var(--line)}
tr:first-child{padding-top:0}tr:last-child{border-bottom:0;padding-bottom:0}
td,td:first-child{display:block;padding:0;border:0;text-align:left;white-space:normal;overflow-wrap:anywhere}
td::before{content:attr(data-of);display:block;color:var(--muted);font-size:12px}}
@media(min-width:700px){.phone,nav a{display:none!important}.title,nav span{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
nav{position:fixed;top:calc(env(safe-area-inset-top) + 2px);right:8px;z-index:4}nav button{justify-content:center;width:44px;height:44px}
.bar #when{margin-right:44px}.people{position:fixed;top:env(safe-area-inset-top);left:134px;right:200px;z-index:4;border:0}
.people a{min-height:var(--top);padding:0 12px}main{display:grid;gap:12px;padding:12px 14px;grid-template-columns:repeat(2,minmax(0,1fr)) minmax(0,1.12fr);align-items:start}
#builders{order:1}#history{order:2}.all #builders{display:none}.all #dashboard{grid-column:span 2}
.line{grid-template-columns:minmax(0,1fr) 74px 80px 88px 122px 190px;gap:0 10px;padding:5px 0}.line .n{text-align:right;color:var(--ink)}.line .lost{padding:0 0 4px}
.heads{border:0;padding:0;font-size:12px;line-height:1.3}.heads,.heads .n{color:var(--muted)}.lines .mode select{width:100%;max-width:none}.lines .do button{flex:1;max-width:91px;gap:7px;padding:0 8px;min-height:42px;font-size:14px}
.lines .do button:only-child{max-width:none}.cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}main>section{display:flex;flex-direction:column;gap:12px;min-width:0}main>section>*{flex:none}
.panel{padding:12px 16px}.panel h2{margin-bottom:10px}.headline{font-size:18px}.now{padding:12px 16px;gap:14px}.mode{padding:8px 0}.do{padding:8px 16px 12px}
.do button{max-width:none;min-height:46px;font-size:15px;font-weight:600}.mode select{width:130px;min-height:34px}.farms{gap:12px;grid-template-columns:minmax(0,1fr)}.loot,.facts{gap:10px}.facts{grid-template-columns:repeat(3,auto);justify-content:space-between}.loot>div{padding-left:8px;border-left-width:3px}
.loot dd{font-size:18px}.facts{margin-top:10px;padding-top:10px}.facts strong{font-size:16px}.bars{height:92px;margin-top:8px;gap:3px}
.bars .rest{display:none}.work,.extras{display:flex;flex-direction:column;gap:12px}.work .panel:not(:last-child){margin-bottom:0}.jobs li{padding:7px 0}
.panel:has(.jobs){padding-bottom:5px}.levels{display:grid;grid-template-columns:1fr 1fr;gap:4px 20px}.levels span{display:flex;justify-content:space-between;padding:0;background:none}
.bob .pairs{grid-template-columns:1fr 1fr;gap:4px 20px;margin-top:8px}.more{display:flex;gap:10px}.more button{flex:1;min-height:38px;border-radius:5px;
border:1px solid var(--edge);background:var(--panel);color:var(--ink);cursor:pointer}.more button:hover{border-color:var(--muted)}
.sheet:popover-open{display:block;width:min(1000px,92vw);max-height:86vh;overflow:auto;padding:20px 24px;color:var(--text);background:var(--panel);
border:1px solid var(--edge);border-radius:var(--round)}.sheet::backdrop{background:#0008}.sheet .holds{columns:3 230px}
.many .farm{display:grid;grid-template-columns:122px minmax(0,1fr);align-items:center}.many .now{grid-column:1/-1;padding-bottom:8px}.many .now>div>.soft{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.many .mode{margin:0;padding:0 0 10px 16px;border:0}.many .mode label,.many .mode svg{display:none}.many .mode select{width:100%;max-width:none;padding:0 4px}
.many .do{padding:0 16px 10px 10px;border:0}.many .do button{gap:8px;padding:0 6px;min-height:44px}.many .farm:not(:has(.mode)) .do{grid-column:1/-1;padding-left:16px}
.account{display:flex;flex-direction:column;color:inherit;text-decoration:none}.account:hover{border-color:var(--muted)}.account .top{margin-bottom:8px}
.account .top>.soft{margin-left:auto;text-align:right;white-space:nowrap}
.latest th,.latest td{border:0;padding:0;font-size:13px}.latest tr{display:grid;grid-template-columns:84px 32px repeat(3,minmax(0,1fr));gap:8px;width:100%;padding:7px 0;border-bottom:1px solid var(--line)}
.latest .of tr{grid-template-columns:84px minmax(0,1fr) 32px 68px 68px 50px;gap:6px}.latest td{overflow:hidden;text-overflow:ellipsis}.latest table,.latest tbody,.latest thead{display:block}}
@media(min-width:700px) and (max-width:999px),(min-width:700px) and (orientation:portrait){main{grid-template-columns:repeat(2,minmax(0,1fr))}
#history{grid-column:1/-1;flex-direction:row}#history>*{flex:1 1 0;min-width:0}.more button{min-height:44px}}
@media(min-width:1000px) and (min-height:600px) and (orientation:landscape),(min-width:700px) and (min-height:900px) and (orientation:portrait){
main{height:calc(100vh - var(--top) - env(safe-area-inset-top));height:calc(100dvh - var(--top) - env(safe-area-inset-top));overflow:hidden;align-items:stretch;grid-template-rows:minmax(0,1fr)}
main>section{min-height:0;overflow-y:auto;scrollbar-width:thin}
.latest,.account{display:flex;flex-direction:column;flex:1 1 0!important;min-height:104px;overflow:hidden}.latest>div,.latest table{display:flex;flex-direction:column;flex:1;min-height:0}
main>section>.cards{flex:1 1 0;min-height:104px;grid-auto-rows:minmax(0,1fr)}.cards .account{min-height:0}.account.quiet{flex:none!important;min-height:0}.latest tbody,.account .jobs{flex:1 1 0;min-height:0;display:flex;flex-flow:column wrap;overflow:hidden}.account .jobs li{width:100%;flex:none}.quiet .jobs{flex:none}}
@media(min-width:700px) and (min-height:900px) and (orientation:portrait){main{grid-template-rows:minmax(0,1fr) 340px}}
@media(min-width:1000px) and (max-height:859px) and (orientation:landscape),(min-width:700px) and (max-height:1199px) and (orientation:portrait){.many .now>div>.soft{display:none}.jobs li{display:flex;gap:8px;padding:5px 0}.jobs li>:nth-child(2){order:2}
.jobs li>:nth-child(3){order:1;margin-right:auto;align-self:center}.jobs li>:nth-child(4){display:none}.panel{padding:10px 14px}.panel h2{margin-bottom:6px}.pips{margin:8px 0 2px}
main{gap:10px;padding:10px 12px}main>section,.work,.extras,.farms{gap:10px}.mode label .small{display:none}.bars{height:76px}
.line{padding:3px 0}.whom{min-height:40px}.lines .do button{min-height:40px}.lines{padding-top:8px;padding-bottom:4px}}
@media(min-width:1000px) and (max-height:729px) and (orientation:landscape),(min-width:700px) and (max-height:1079px) and (orientation:portrait){
#dashboard .loot .small{display:none}.many .now{padding:8px 14px 6px}.many .headline{font-size:16px;margin:0}.many .who{margin-bottom:2px}.many .mode,.many .do{padding-bottom:8px}
.do button,.many .do button{min-height:38px}.jobs li{padding:4px 0}.note{padding:5px 12px;font-size:13px}main>section,.work,.extras,.farms{gap:8px}#builders .panel{padding-top:8px;padding-bottom:8px}}
@media(min-width:1000px) and (max-width:1179px),(min-width:700px) and (max-width:859px){.latest th,.latest td{font-size:12px}.latest .of tr{grid-template-columns:74px minmax(0,1fr) 28px 58px 58px 40px;gap:4px}.bob .pairs{font-size:12px;gap:4px 12px}.bob .pairs *{white-space:nowrap}
.line{grid-template-columns:minmax(0,1fr) 62px 64px 76px 90px 158px;gap:0 8px}.heads{white-space:nowrap}.lines .do button{font-size:13px;gap:5px;padding:0 5px}}
@media(min-width:1000px) and (max-width:1199px) and (orientation:landscape){.where{display:none}}
@media(min-width:1000px) and (max-height:679px) and (orientation:landscape){.line{padding:2px 0}.whom{min-height:36px;line-height:1.25}.lines .do button,.lines .mode select{min-height:36px}}
@media(prefers-reduced-motion:no-preference){button,nav a{transition:background-color .12s,filter .12s}}
""")

# Without it the page still works: all of it shows, it reloads itself, and "Change mode" sends the mode.
SCRIPT = """
const shell=document.querySelector('.shell');shell.classList.add('live');
const turn=()=>{const name=['history','builders'].find(p=>location.hash==='#'+p)||'dashboard';shell.dataset.page=name;
for(const a of document.querySelectorAll('nav a'))a.hash==='#'+name?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current');scrollTo(0,0)};
addEventListener('hashchange',turn);turn();
const kept=()=>[...document.querySelectorAll('details[open]')].map(d=>d.dataset.of);
let opened=0;document.addEventListener('focusin',()=>{opened=Date.now()});
const sheet=()=>{try{return document.querySelector('.sheet:popover-open')}catch{return null}};
const busy=()=>sheet()||document.activeElement&&document.activeElement.tagName==='SELECT'&&Date.now()-opened<PICKING*1000;
const show=async(answer)=>{if(answer.status===401){location.replace('/');return}if(!answer.ok)throw 0;
const fresh=new DOMParser().parseFromString((await answer.text()).replace(/<style[^]*?<[/]style>/,''),'text/html');
const old=document.querySelector('main'),next=fresh.querySelector('main');
if(old.dataset.is!==next.dataset.is){const on=document.activeElement,at=on&&on.closest('[data-key]');
const again=at&&on.value&&`[data-key="${CSS.escape(at.dataset.key)}"] button[value="${CSS.escape(on.value)}"]`;
const open=kept(),along=(document.querySelector('.people')||{}).scrollLeft;old.replaceWith(next);
for(const d of document.querySelectorAll('details'))d.open=open.includes(d.dataset.of);
if(along)document.querySelector('.people').scrollLeft=along;if(again){const b=document.querySelector(again);if(b)b.focus({preventScroll:true})}}
document.querySelector('#when').replaceWith(fresh.querySelector('#when'))};
let sending=false;
const look=async()=>{if(sending||busy()||document.hidden)return;
try{const from=location.search,answer=await fetch('/'+from,{cache:'no-store'});if(!sending&&!busy()&&from===location.search)await show(answer)}
catch{const w=document.querySelector('#when');w.textContent="Can't reach TwinHalls. Trying again.";w.className='small lost'}};
const send=async(form,button)=>{const data=new URLSearchParams(new FormData(form));
if(button&&button.name)data.set(button.name,button.value);
sending=true;for(const b of form.closest('[data-key]').querySelectorAll('button,select'))b.disabled=true;
try{await fetch(form.action,{method:'POST',body:data})}catch{}
await new Promise(r=>setTimeout(r,500));sending=false;document.activeElement.blur();look()};
document.addEventListener('click',e=>{const a=e.target.closest('a[data-who]');if(!a||e.ctrlKey||e.metaKey||e.shiftKey)return;
e.preventDefault();if(a.hash)location.hash=a.hash;history.pushState(null,'','/'+a.search+location.hash);look()});
addEventListener('popstate',()=>look());
document.addEventListener('submit',e=>{if(!e.target.closest('[data-key]'))return;e.preventDefault();send(e.target,e.submitter)});
document.addEventListener('change',e=>{if(e.target.name==='mode')send(e.target.form)});
setInterval(look,LOOK*1000);document.addEventListener('visibilitychange',look);
"""


@lru_cache(None)
def _icon(name: str) -> str:
    """The app's icon ``name``, drawn in the colour of the text beside it."""
    try:
        from PySide6.QtCore import QFile
        from qfluentwidgets import FluentIcon, Theme

        file = QFile(FluentIcon[name].path(Theme.DARK))
        if not file.open(QFile.OpenModeFlag.ReadOnly):
            return ""
        svg = bytes(file.readAll().data()).decode()
    except (ImportError, KeyError, UnicodeDecodeError):
        return ""
    box, inside = re.search(r'viewBox="([\d. ]+)"', svg), re.search(r"<svg[^>]*>(.*)</svg>", svg, re.S)
    if not box or not inside:
        return ""
    drawing = re.sub(r'\s(fill|id|style)="[^"]*"', "", inside[1]).strip()
    return f"<svg viewBox='{box[1]}' aria-hidden='true'>{drawing}</svg>"


@lru_cache(None)
def _logo() -> bytes:
    """The app's logo, small."""
    from PySide6.QtCore import QBuffer, QIODevice, Qt
    from PySide6.QtGui import QImage

    small = QImage(str(LOGO)).scaled(112, 112, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    small.save(out, "PNG")
    return bytes(out.data().data())


def _head(title: str, nonce: str) -> str:
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1, viewport-fit=cover'>"
            f"<link rel='icon' href='/logo.png'><title>{title}</title><style nonce='{nonce}'>{STYLE}{CLASSES}</style>")


def _form(kind: str, farm: dict, token: str, inside: str) -> str:
    hidden = {"token": token, "farm": int(farm["farm"]), **({"account": farm["play"]} if farm.get("play") else {})}
    return (f"<form class='{kind}' method='post' action='/do'>" + "".join(
        f"<input type='hidden' name='{name}' value='{html.escape(str(value))}'>" for name, value in hidden.items())
        + f"{inside}</form>")


def _mode(farm: dict, token: str) -> str:
    """Farm ``farm``'s mode picker (its ``modes``)."""
    if not farm.get("modes"):
        return ""
    options = "".join(f"<option{' selected' if m == farm.get('mode') else ''}>{html.escape(m)}</option>"
                      for m in farm["modes"])
    return _form("mode", farm, token, f"{_icon('PLAY')}<label for='mode{farm['farm']}'>Mode<span class='small soft'>A saved "
                 "way to play.</span></label><input type='hidden' name='do' value='mode'>"
                 f"<select id='mode{farm['farm']}' name='mode' aria-label='Mode'>{options}</select>"
                 "<button class='apply'>Change mode</button>")


def _buttons(farm: dict, token: str) -> str:
    """Farm ``farm``'s buttons (its ``actions``)."""
    buttons = "".join(f"<button class='{do}' name='do' value='{do}'>{_icon(BUTTON_ICONS[do])}{ACTIONS[do]}</button>"
                      for do in farm.get("actions", []))
    return _form("do", farm, token, buttons) if buttons else ""


def _said(farm: dict) -> str:
    """Why what was asked of the farm didn't work."""
    return f"<div class='lost small'>{html.escape(farm['said'])}</div>" if farm.get("said") else ""


def _own(person: dict, farms: dict[int, dict]) -> dict:
    """What the account is doing and what can be done with it, as one of the snapshot's farms: the farm playing
    it, or (sharing one with other accounts, which it plays one at a time) a Start of its own (``play``)."""
    name = person["name"]
    playing = [farms[n] for n in person["playing"] if n in farms]
    if playing:
        return next((f for f in playing if f.get("actions") != ["start"]), playing[0])
    if person["playing"]:
        return {"farm": person["playing"][0], "account": name, "state": "Not open"}
    if not person["also"]:
        return {"farm": 0, "account": name, "state": "No farm", "detail": "No farm is set to play this account."}
    n, now_on = person["also"][0]
    farm, on = farms.get(n, {}), now_on or "another account"
    if farm.get("next") == name:
        return {"farm": n, "account": name, "state": "Starting", "play": name,
                "detail": f"Farm {n} switches to it once it's done with what it's doing on {on}."}
    can = bool(farm.get("actions") and farm.get("switches"))
    return {"farm": n, "account": name, "state": "Not playing", "play": name, "actions": ["start"] if can else [],
            "detail": f"Farm {n} plays one account at a time and is on {on}."
                      + (f" Start switches it to {name}." if can else "")}


def _farm(farm: dict, token: str | None) -> str:
    state, n = str(farm.get("state") or ""), int(farm["farm"])
    name, detail = farm.get("account") or f"Farm {n}", farm.get("detail")
    return (f"<article class='farm {html.escape(state.lower())}' data-farm='{n}' data-key='{html.escape(name)}'>"
            f"<div class='now'><div><div class='who'><span class='name'>{html.escape(name)}</span>"
            + (f"<span class='chip'>{_cell(state)}</span>" if farm.get("headline") else "")
            + (f"<span class='small soft'>Farm {n}</span>" if n else "") + "</div>"
            f"<div class='headline'>{_cell(farm.get('headline') or state)}</div>"
            + (f"<div class='soft'>{html.escape(detail)}</div>" if detail else "")
            + f"{_said(farm)}</div></div>{_mode(farm, token) + _buttons(farm, token) if token else ''}</article>")


def _lines(people: list[dict], farms: list[dict], token: str | None) -> str:
    """Every account on a line of its own, with its buttons (and, but on a phone, today's loot, what's done
    next and its mode); then the farms that haven't seen an account yet."""
    by = {f["farm"]: f for f in farms}
    lines = [(p, _own(p, by)) for p in people]
    seen = {n for p in people for n in p["playing"]}
    lines += [(None, f) for f in farms if f["farm"] not in seen]
    rows = ""
    for person, farm in lines:
        n, state = int(farm["farm"]), str(farm.get("state") or "")
        name = person["name"] if person else farm.get("account") or f"Farm {n}"
        v = person["village"] if person else None
        jobs = [j for g in v["groups"] for j in g["jobs"]] if v and not v["old"] else []
        where = ", ".join(filter(None, (f"farm {n}" if n and name != f"Farm {n}" else "", f"TH {v['town_hall']}" if v else "")))
        what = (f"{_face(name)}<span><span class='name'>{html.escape(name)}</span><span class='small soft'>"
                f"<b>{_cell(state)}</b><span class='wide where'>{', ' + where if where else ''}</span></span></span>")
        what = f"<a class='whom' {_to(name)}>{what}</a>" if person else f"<span class='whom'>{what}</span>"
        loot = person["loot"] if person else None
        rows += (f"<li class='line {html.escape(state.lower())}' data-farm='{n}' data-key='{html.escape(name)}'>{what}"
                 + "".join(f"<span class='wide n'>{value}</span>" for value in (
                     webdata.short(loot["gold"]) if loot else "", webdata.short(loot["elixir"]) if loot else "",
                     _cell(min(jobs, key=lambda j: j["ends"])["left"]) if jobs else ""))
                 + f"<div class='wide'>{_mode(farm, token) if token else ''}</div>"
                 f"<div>{_buttons(farm, token) if token else ''}</div>{_said(farm)}</li>")
    return ("<section class='panel lines'><h2 class='sr'>Accounts</h2><div class='line heads wide' aria-hidden='true'><span>Account</span>"
            "<span class='n'>Gold today</span><span class='n'>Elixir today</span><span class='n'>Next upgrade</span>"
            f"<span>{'Mode' if token else ''}</span><span></span></div><ul>{rows}</ul></section>")


def _attacks(n: int) -> str:
    return f"{n:,} attack" + ("" if n == 1 else "s")


def _today(loot: dict) -> str:
    rows = "".join(f"<div class='{kind}'><dt>{name}</dt><dd>{loot[kind]:,}</dd>"
                   f"<dd class='small soft'>Best day this week {loot['best'][kind]:,}</dd></div>" for kind, name in KINDS)
    return f"<section class='panel'><h2>Today, {_attacks(loot['attacks'])}</h2><dl class='loot'>{rows}</dl></section>"


def _week(days: list[dict], tiles: list) -> str:
    """Each resource's week over its own bars, as on the app's History page, and how it went under them."""
    columns = ""
    for kind, name in KINDS:
        top = max((d[kind] for d in days), default=0) or 1
        bars = "".join(f"<div title='{html.escape(d['day'])}: {d[kind]:,}'><div class='room'>"
                       f"<i class='h{100 * d[kind] / top:.0f}'></i></div>"
                       f"<span class='small soft'>{html.escape(d['day'][:1])}<span class='rest'>{html.escape(d['day'][1:])}</span></span></div>"
                       for d in days)
        columns += (f"<div class='{kind}'><dt>{name}</dt><dd>{sum(d[kind] for d in days):,}</dd>"
                    f"<dd class='bars'>{bars}</dd></div>")
    facts = "".join(f"<div><span class='small soft'>{html.escape(label)}</span><strong>{_cell(value)}</strong>"
                    f"<span class='small soft'>{html.escape(note or '')}</span></div>" for label, value, note in tiles)
    return (f"<section class='panel history'><h2>Last 7 days</h2><dl class='loot'>{columns}</dl>"
            + (f"<div class='facts'>{facts}</div>" if facts else "") + "</section>")


def _table(headers: list[str], rows: list[list], words: int = 1) -> str:
    """A table (on a phone, a block a row with each value's name over it). The first ``words`` columns are text."""
    def of(i: int) -> str:
        return "" if i < words else " class='n'"

    head = "".join(f"<th{of(i)}>{html.escape(h)}</th>" for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f"<td{of(i)} data-of='{html.escape(headers[i])}'>{_cell(v)}</td>"
                                    for i, v in enumerate(row)) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _face(name: str) -> str:
    return f"<span class='face f{sum(map(ord, name)) % len(AVATARS)}' aria-hidden='true'>{html.escape(name[:1].upper())}</span>"


def _to(name: str) -> str:
    """The attributes of a link to the account ``name`` ("": all of them)."""
    return f"href='/{'?account=' + quote(name, safe='') if name else ''}' data-who"


def _next(village: dict) -> str:
    """What's done next in ``village``."""
    if village["old"]:
        return ""
    jobs = [(g["jobs"][0]["name"], g["jobs"][0]["left"], g["jobs"][0]["ends"]) for g in village["groups"] if g["jobs"]]
    return "{0} in {1}".format(*min(jobs, key=lambda j: j[2])) if jobs else ""


def _builders(village: dict) -> str:
    """"4 of 6", of the home village's builders."""
    home = next((g for g in village["groups"] if g["of"]), None)
    return f"{home['busy']} of {home['of']}" if home and not village["old"] else ""


def _pairs(pairs: list[tuple[str, object]]) -> str:
    return "<dl class='pairs'>" + "".join(f"<div><dt>{name}</dt><dd>{_cell(value)}</dd></div>"
                                          for name, value in pairs) + "</dl>"


def _on(person: dict) -> str:
    """Which farm plays the account, or has it in turn with others."""
    if person["playing"]:
        return f", on farm {person['playing'][0]}"
    return f", shares farm {person['also'][0][0]}" if person["also"] else ""


def _work_lines(people: list[dict]) -> str:
    """Every account's builders in short, a line each (a phone's Builders page): tapped, the account's own open."""
    rows = ""
    for p in people:
        v = p["village"]
        busy, soon = (_builders(v), _next(v)) if v else ("", "")
        short = f"{busy} builders busy" if busy else f"Last read {v['read'].split(',')[0]}" if v else "Village not read yet"
        rows += (f"<li class='line'><a class='whom' {_to(p['name'])}>{_face(p['name'])}<span><span class='name'>"
                 f"{html.escape(p['name'])}</span><span class='small soft'>{html.escape(short)}</span>"
                 + (f"<span class='small soft'>{html.escape(soon)}</span>" if soon else "") + "</span></a></li>")
    return f"<section class='panel lines phone'><ul>{rows}</ul></section>"


def _job(job: dict) -> str:
    return (f"<li><b>{html.escape(job['name'])}</b><b>{html.escape(job['left'])}</b>"
            f"<span class='small soft'>{'To level ' + str(job['to']) if job['to'] else ''}</span>"
            f"<span class='small soft'>{html.escape(job['done'])}</span></li>")


def _group(group: dict, old: bool) -> str:
    """A village's builders, or a laboratory: how many are busy, then what each is on."""
    busy, of = group["busy"], 0 if old else group["of"]  # (an old reading doesn't tell who's busy by now)
    count = f"<span class='soft'>{busy} of {of} busy</span>" if of else ""
    pips = "<div class='pips' aria-hidden='true'>" + "".join(
        f"<i{' class=on' if i < busy else ''}></i>" for i in range(of)) + "</div>" if of else ""
    rows = "".join(map(_job, group["jobs"]))
    free = of - busy
    if of and free:
        rows += f"<li><span class='soft'>{free} builder{'' if free == 1 else 's'} free</span></li>"
    elif not rows:
        rows = f"<li><span class='soft'>{'Nothing known to be under way' if old else 'Nothing under way'}</span></li>"
    return (f"<section class='panel'><div class='head'><h2>{html.escape(group['title'])}</h2>{count}</div>{pips}"
            f"<ul class='jobs'>{rows}</ul></section>")


def _account(person: dict) -> str:
    """An account on the one-screen page: what's being built, soonest done first."""
    v = person["village"]
    where = (f"Town Hall {v['town_hall']}" if v else "Village not read yet") + _on(person)
    busy = _builders(v) if v else ""
    jobs = sorted((j for g in v["groups"] for j in g["jobs"]), key=lambda j: j["ends"]) if v else []
    if jobs:
        rows = "".join(map(_job, jobs))
    else:
        rows = ("<li><span class='soft'>" + ("Read once a farm plays it" if not v else
                f"Last read {html.escape(v['read'].split(',')[0])}" if v["old"] else "Nothing under way") + "</span></li>")
    return (f"<a class='panel account wide{'' if jobs else ' quiet'}' {_to(person['name'])}><div class='top'>{_face(person['name'])}<div>"
            f"<div class='name'>{html.escape(person['name'])}</div><div class='small soft'>{where}</div></div>"
            + (f"<span class='small soft'>{busy} builders busy</span>" if busy else "")
            + f"</div><ul class='jobs'>{rows}</ul></a>")


def _bob(v: dict) -> str:
    """How far the 6th builder is, while it's being worked toward."""
    if not v["bob"]:
        return ""
    done = v["bob"]["done"]
    return (f"<section class='panel bob'><div class='head'><h2>Unlock B.O.B, the 6th builder</h2><span class='soft'>{done} of 4 "
            "done</span></div><div class='pips' aria-hidden='true'>"
            + "".join(f"<i{' class=on' if i < done else ''}></i>" for i in range(4)) + "</div>"
            + _pairs([(name, f"{min(have, need)} of {need}") for name, have, need in v["bob"]["tasks"]]) + "</section>")


def _extras(v: dict, sheets: bool) -> str:
    """What else is known of a village: its heroes and all it has, in lists that unfold (after how far
    B.O.B is), or (``sheets``) that open over the page, a button each."""
    out = ""
    if v["heroes"]:
        out += ("<section class='panel'><h2>Heroes</h2><div class='levels'>" + "".join(
            f"<span>{html.escape(name)}<b>{level}</b></span>" for name, level in v["heroes"]) + "</div></section>")
    if not sheets:
        out += _bob(v)
    lists = [(title, len(rows), "<dl class='holds'>" + "".join(
        f"<div><dt>{html.escape(name)}</dt><dd class='soft'>{html.escape(detail)}</dd></div>" for name, detail in rows)
        + "</dl>") for title, rows in v["holds"]]
    if lists and sheets:
        out += "<div class='more'>" + "".join(
            f"<button popovertarget='all-{title}'>{title} ({n})</button>" for title, n, _ in lists) + "</div>" + "".join(
            f"<div class='sheet' popover id='all-{title}'><h2>{title}</h2>{inside}</div>" for title, _, inside in lists)
    elif lists:
        out += "<section class='panel'><h2>In the village</h2>" + "".join(
            f"<details data-of='{title}'><summary>{title} ({n})</summary>{inside}</details>"
            for title, n, inside in lists) + "</section>"
    return out


def _village(person: dict) -> str:
    """An account's builders and laboratories."""
    v = person["village"]
    if v is None:
        return ("<p class='soft'>This village hasn't been read yet. TwinHalls reads it in the game once a day while a farm "
                "plays the account.</p>")
    note = (f"<p class='note'>Read {html.escape(v['read']) or 'a while ago'}, so this may be out of date. It's read "
            "again when a farm plays this account.</p>" if v["old"] else "")
    return note + "<div class='work'>" + "".join(_group(g, v["old"]) for g in v["groups"]) + "</div>"


def render(snap: dict, token: str | None = None, control: bool = True, nonce: str = "", account: str = "",
           leave: bool = True) -> str:
    """The page for ``snap`` (see :meth:`Dashboard.snapshot`'s keys), of
    every account or only ``account``, with a Sign out button (``leave``) when given
    the form key (``token``) and, with ``control``, the farms' buttons. It looks
    like the app's window. On a tablet or computer all of it is on one
    screen, side by side (``wide`` parts); on a phone it's pages, with tabs
    along the bottom (``phone`` parts). ``nonce`` marks its own style and script as
    the only ones to run."""
    people = snap.get("people", [])
    person = next((p for p in people if p["name"] == account), None)
    shown = person or snap  # what's earned: the account's, or everyone's
    farms = snap.get("farms", [])
    several = person is None and len(people) > 1
    links = "".join(f"<a href='#{page}' title='{name}'>{_icon(icon)}<span>{name}</span></a>" for page, name, icon in PAGES)
    who = "<div class='people' role='navigation' aria-label='Accounts'>" + "".join(
        f"<a {_to(name)}{' aria-current=true' if name == (person['name'] if person else '') else ''}>"
        f"{_face(name) if name else ''}{html.escape(name) or 'All accounts'}</a>"
        for name in ["", *(p["name"] for p in people)]) + "</div>" if len(people) > 1 else ""

    def page(name: str, about: str, inside: str) -> str:
        return f"<section id='{name.lower()}'><div class='title'><h1>{name}</h1><p class='soft'>{about}</p></div>{inside}</section>"

    key = token if control else None
    if several:
        dashboard = _today(shown["loot"]) + _lines(people, farms, key)
        if len(people) <= MOST_CARDS:
            dashboard += f"<div class='wide cards'>{''.join(map(_account, people))}</div>"
    else:
        cards = [_own(person, {f["farm"]: f for f in farms})] if person else farms
        dashboard = (f"<div class='farms{' one' if len(cards) == 1 else ' many' if len(cards) > 2 else ''}'>"
                     + "".join(_farm(f, key) for f in cards) + "</div>") if cards else "<p>No farm is open.</p>"
        if shown.get("loot"):
            dashboard += _today(shown["loot"])
    one = person or (people[0] if len(people) == 1 else None)
    if one and one["village"]:
        dashboard += f"<div class='wide extras'>{_extras(one['village'], True)}</div>"
    if person:
        dashboard += f"<div class='phone'>{_village(person)}</div>"

    recent, accounts = shown.get("recent", []), [] if person else snap.get("accounts", [])
    history = _week(shown.get("days", []), shown.get("tiles", [])) if recent else \
        "<p class='soft'>No attacks yet. Once TwinHalls has made some, the loot of each day and every attack show here.</p>"
    if len(accounts) >= 2:
        history += "<section class='panel phone'><h2>Accounts side by side, last 7 days</h2>" + _table(
            ["Account", "Attacks", "Won", "Stars", "Damage", "Searched", "Gold + elixir/h", "Dark/h"],
            [[a["account"], a["attacks"], a["won"], a["stars"], a["damage"], a["searches"], a["per_hour"],
              a["dark_per_hour"]] for a in accounts]) + "</section>"
    if recent:
        of = 0 if person else 1  # (one account's own don't say whose)
        history += f"<section class='panel latest'><h2>Latest attacks</h2><div class='{'of' if of else 'own'}'>" + _table(
            ["Time", *["Account"] * of, "Stars", "Gold", "Elixir", "Dark"],
            [[r["time"], *[r["account"]] * of, r["stars"], r["gold"], r["elixir"], r["dark"]] for r in recent],
            1 + of) + "</div></section>"

    if one:
        v = one["village"]
        work = _village(one) + (f"<div class='wide'>{_bob(v)}</div><div class='phone'>{_extras(v, False)}</div>" if v else "")
    else:
        work = _work_lines(people) if people else \
            "<p class='soft'>Nothing to show yet. Accounts show here once a farm has played them.</p>"
    out = (f"<form method='post' action='/out'><input type='hidden' name='token' value='{html.escape(token)}'>"
           f"<button title='Sign out'>{_icon('CANCEL')}<span>Sign out</span></button></form>" if token and leave else "")
    of = f" of {html.escape(person['name'])}" if person else ""
    main = "".join((
        who, page("Dashboard", f"What {html.escape(person['name']) if person else 'TwinHalls'} is doing right now, and what it "
                               "has earned.", dashboard),
        page("History", f"The loot and every attack{of}." if person else "What TwinHalls has earned, and every attack it made.",
             history),
        page("Builders", f"What's being built and researched in {html.escape(person['name'])}'s village, and when it's done." if person else
             "What's being built and researched, and when it's done.", work)))
    return "".join((
        _head("TwinHalls", nonce), f"<noscript><meta http-equiv='refresh' content='{REFRESH}'></noscript></head><body>",
        "<header class='bar'><img src='/logo.png' alt=''><strong>TwinHalls</strong>",
        f"<span id='when' class='small soft'>Updated {html.escape(snap.get('updated', ''))}</span></header>",
        f"<div class='shell' data-page='dashboard'><nav aria-label='Pages'>{links}{out}</nav>",
        # (what the page's own looks compare: the browser rewrites the rest)
        f"<main class='{'all' if several else 'only'}' data-is='{hashlib.sha256(main.encode()).hexdigest()[:16]}'>{main}</main></div><script nonce='{nonce}'>",
        SCRIPT.replace("LOOK", str(LOOK)).replace("PICKING", str(PICKING)), "</script></body></html>"))


def sign_in_page(nonce: str, problem: str = "") -> str:
    """Asks for the PIN. It says nothing about the farms, nor the version."""
    if problem:
        problem = f"<p class='lost' role='alert'>{html.escape(problem)}</p>"
    return (f"{_head('Sign in', nonce)}</head><body class='door'><main class='panel sign'><img src='/logo.png' alt=''>"
            f"<h1>Sign in to TwinHalls</h1><p class='soft'>Type your PIN.</p>{problem}"
            "<form method='post' action='/in'><input name='pin' type='password' aria-label='PIN' "
            f"inputmode='numeric' autocomplete='current-password' maxlength='{webauth.PIN_LENGTH[1]}' required autofocus>"
            "<button class='start'>Sign in</button></form><p class='soft help'>Forgot it? In TwinHalls on the PC, open "
            "<b>Settings</b>, <b>App</b>, <b>PIN and devices</b> and set a new one.</p></main></body></html>")


def _refused(devices: webauth.Devices, address: str) -> str:
    """Why the PIN from ``address`` wasn't taken."""
    if devices.locked:
        return ("Too many wrong PINs, so nobody can sign in now. In TwinHalls on the PC, open Settings, App, "
                "PIN and devices and allow it again.")
    if wait := devices.wait(address):
        minutes = -(-wait // 60)
        return f"Too many wrong PINs. Try again in {minutes} minute{'s' if minutes > 1 else ''}."
    return "Wrong PIN."


class _Server(ThreadingHTTPServer):
    """Turns strangers away before reading anything, and lets nobody take all its threads."""

    daemon_threads = True
    # Linux needs REUSEADDR to restart after closing a browser connection.
    # Keep exclusive binding on Windows, where reuse can take over a listener.
    allow_reuse_address = sys.platform.startswith("linux")

    def __init__(self, *a):
        self._busy: dict[str, int] = {}
        self._busy_lock = threading.Lock()
        super().__init__(*a)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def verify_request(self, request, client_address):
        return near(client_address[0])

    def process_request(self, request, client_address):
        peer = client_address[0]
        with self._busy_lock:
            full = (sum(self._busy.values()) >= MOST_AT_ONCE
                    or self._busy.get(peer, 0) >= MOST_EACH and not ipaddress.ip_address(peer).is_loopback)
            if not full:
                self._busy[peer] = self._busy.get(peer, 0) + 1
        if full:
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:  # (no thread to be had)
            self._done(peer)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._done(client_address[0])

    def _done(self, peer: str) -> None:
        with self._busy_lock:
            self._busy[peer] -= 1
            if not self._busy[peer]:
                del self._busy[peer]

    def handle_error(self, request, client_address):
        log.debug("Dashboard in a browser: a visitor's request broke off", exc_info=True)


class Dashboard:
    """The page's server: ``snapshot`` (called on the server's thread: no
    Qt in it) gives what's shown, to the signed-in ``devices``. ``control``
    (on that thread too) does what a button asks: the farm, what to do
    (``ACTIONS`` or "mode") and the mode's name. None: the page only shows.
    ``control_lan``: other devices have the buttons too, not only this PC, if there's a PIN."""

    def __init__(self, snapshot: Callable[[], dict], port: int, lan: bool = False,
                 devices: webauth.Devices | None = None, host: str | None = None,
                 control: Callable[[int, str, str], None] | None = None, control_lan: bool = False):
        self.snapshot, self.lan, self.wanted_port = snapshot, lan, port
        self.devices = devices if devices is not None else webauth.Devices()
        self.control, self.control_lan = control, control_lan
        dashboard = self

        class Handler(BaseHTTPRequestHandler):
            timeout = SLOWEST

            def log_message(self, *a):
                pass

            def version_string(self):
                return "TwinHalls"  # (not Python's version)

            def _send(self, code: int, body: str | bytes, kind: str = "text/plain", nonce: str = "",
                      headers: tuple[tuple[str, str], ...] = ()) -> None:
                data = body.encode() if isinstance(body, str) else body
                own = f"'nonce-{nonce}'" if nonce else "'none'"
                self.send_response(code)
                for name, value in (
                        ("Content-Type", f"{kind}; charset=utf-8" if isinstance(body, str) else kind), ("Content-Length", str(len(data))),
                        ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                        ("X-Frame-Options", "DENY"), ("Cross-Origin-Resource-Policy", "same-origin"),
                        ("Cross-Origin-Opener-Policy", "same-origin"),
                        ("Referrer-Policy", "same-origin"),  # (no-referrer would hide the buttons' Origin too)
                        ("Content-Security-Policy",
                         f"default-src 'none'; script-src {own}; style-src {own}; "
                         "img-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
                        *headers):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def _go(self, headers: tuple[tuple[str, str], ...] = ()) -> None:
                self._send(303, "", headers=(("Location", "/"), *headers))

            def _cookie(self, key: str, lasts: int) -> tuple[str, str]:
                return ("Set-Cookie", f"{dashboard.cookie}={key}; Path=/; HttpOnly; SameSite=Strict; Max-Age={lasts}")

            def _here(self) -> str:
                """This PC's address the visitor connected to, as the browser has to write it."""
                host, port = self.connection.getsockname()[:2]
                return f"{host}:{port}"

            def _this_pc(self) -> bool:
                return ipaddress.ip_address(self.client_address[0]).is_loopback

            def _named_right(self) -> bool:
                hosts = self.headers.get_all("Host") or []
                here = self._here()
                if len(hosts) == 1 and (hosts[0] == here or self._this_pc()
                                        and hosts[0] == f"localhost:{here.rsplit(':', 1)[1]}"):
                    return True
                self._send(403, "TwinHalls: open the address shown in Settings > App")
                return False

            def _key(self) -> str:
                try:
                    kept = SimpleCookie(self.headers.get("Cookie") or "").get(dashboard.cookie)
                except CookieError:
                    return ""
                return kept.value if kept else ""

            def _name(self) -> str:
                return webauth.device_name(self.headers.get("User-Agent") or "")

            def _may_control(self) -> bool:
                return dashboard.control is not None and (
                    self._this_pc() or dashboard.control_lan and dashboard.devices.has_pin)

            def _ask(self, problem: str = "") -> None:
                if not dashboard.devices.has_pin:  # (nothing to ask for: the page itself lets it in)
                    self._go()
                    return
                nonce = secrets.token_urlsafe(16)
                self._send(401, sign_in_page(nonce, problem), "text/html", nonce)

            def do_POST(self):
                self.close_connection = True  # (what isn't read of a body too long isn't taken for a request)
                length = self.headers.get("Content-Length") or ""
                size = int(length) if length.isascii() and length.isdecimal() and len(length) < 10 else -1
                # Read before refusing anything, or Windows cuts the visitor off before the answer is there.
                sent = self.rfile.read(min(size, 4 * MOST_SENT)) if size > 0 else b""
                if not self._named_right():
                    return
                if self.headers.get("Origin") != f"http://{self.headers['Host']}":
                    self._send(403, "TwinHalls: this has to come from the page itself")
                    return
                if not 0 <= size <= MOST_SENT:
                    self._send(400, "Bad request")
                    return
                fields = parse_qs(sent.decode("utf-8", "replace"))
                path = urlparse(self.path).path

                def field(name: str) -> str:
                    return (fields.get(name) or [""])[0]

                if path == "/in":
                    peer = self.client_address[0]
                    key = dashboard.devices.use_pin(field("pin"), self._name(), peer)
                    if key:
                        self._go((self._cookie(key, webauth.COOKIE_LASTS),))
                    else:
                        self._ask(_refused(dashboard.devices, peer))
                    return
                key = self._key()
                who = dashboard.devices.who(key)
                if who is None:
                    self._ask()
                    return
                if not hmac.compare_digest(field("token").encode(), webauth.form_key(key).encode()):
                    self._send(403, "TwinHalls: this page is out of date. Reload it.")
                    return
                if path == "/out":
                    dashboard.devices.leave(key)
                    self._go((self._cookie("", 0),))
                    return
                if not self._may_control():
                    self._send(403, "TwinHalls: this device can only look (see Settings > App)")
                    return
                farm, do, mode, account = field("farm"), field("do"), field("mode"), field("account")
                if path != "/do" or not (farm.isascii() and farm.isdecimal() and len(farm) < 6) \
                        or not (do in ACTIONS or do == "mode" and mode):
                    self._send(400, "Bad request")
                    return
                log.info("Dashboard in a browser: farm %s: %s (from: %s)", farm, do, who)
                try:
                    dashboard.control(int(farm), do, mode, account)
                except Exception:
                    log.exception("Dashboard: %s farm %s failed", do, farm)
                    self._send(500, "TwinHalls couldn't do that (see its log)")
                    return
                self._go()  # (back to the page, so reloading it doesn't send it again)

            def do_GET(self):
                if not self._named_right():
                    return
                url = urlparse(self.path)
                if url.path == "/open":  # (this PC's own browser, sent here by the Open button)
                    ticket = (parse_qs(url.query).get("ticket") or [""])[0]
                    key = dashboard.devices.use_ticket(ticket, self._name()) if self._this_pc() else None
                    if key:
                        self._go((self._cookie(key, webauth.COOKIE_LASTS),))
                    else:
                        self._ask()
                    return
                if url.path == "/logo.png":  # (the sign-in page's too)
                    self._send(200, _logo(), "image/png")
                    return
                key = self._key()
                if dashboard.devices.who(key) is None:
                    key = dashboard.devices.let_in(self._name()) if url.path == "/" else None
                    if key is None:
                        self._ask()
                        return
                if url.path not in ("/", "/api"):
                    self._send(404, "Not found")
                    return
                try:
                    snap = dashboard.snapshot()
                except Exception:
                    log.exception("Dashboard page not made")
                    self._send(500, "TwinHalls couldn't make the page (see its log)")
                    return
                if url.path == "/api":
                    self._send(200, json.dumps(snap), "application/json")
                else:
                    nonce = secrets.token_urlsafe(16)
                    self._send(200, render(snap, webauth.form_key(key), self._may_control(), nonce,
                                           (parse_qs(url.query).get("account") or [""])[0],
                                           leave=dashboard.devices.has_pin), "text/html", nonce,
                               (self._cookie(key, webauth.COOKIE_LASTS),))  # (kept from now on again)

        self.server = _Server((host or ("0.0.0.0" if lan else "127.0.0.1"), port), Handler)
        self.port = self.server.server_address[1]
        self.cookie = f"cocfarm{self.port}"  # (browsers share cookies between the ports of an address)
        self.thread = threading.Thread(target=self.server.serve_forever, name="dashboard", daemon=True)
        self.thread.start()
        log.info("Dashboard in a browser: %s", address(self.port, lan))

    def ticket_url(self) -> str:
        """The address that signs this PC's own browser in, once."""
        return f"http://127.0.0.1:{self.port}/open?ticket={self.devices.new_ticket()}"

    def close(self) -> None:
        """Stops the dashboard's server."""
        self.server.shutdown()
        self.server.server_close()
