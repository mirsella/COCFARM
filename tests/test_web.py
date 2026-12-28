"""The dashboard in a browser."""

import contextlib
import hashlib
import http.client
import json
import re
import socket
import threading
import time
from urllib.parse import quote

import pytest

from farmbot import web, webauth
from farmbot.config import Config, ProfilesConfig


def snapshot():
    return {"version": "9.9", "updated": "12:00:00",
            "farms": [{"farm": 1, "account": "Ava", "state": "Running", "headline": "Attacking <b>", "detail": ""}],
            "tiles": [("Won", "67%", "2.1 stars on average")],
            "loot": {"attacks": 1, "gold": 1_200_000, "elixir": 0, "dark": 9_000,
                     "best": {"gold": 2_400_000, "elixir": 0, "dark": 9_000}},
            "days": [{"day": "Wed", "short": "1.2M", "gold": 1_200_000, "elixir": 0, "dark": 9_000}],
            "accounts": [{"account": a, "attacks": 1, "won": "100%", "stars": "2.0", "damage": "70%",
                          "searches": "4.0", "per_hour": "1M", "dark_per_hour": "5k"} for a in ("Ava", "Max")],
            "recent": [{"time": "Nov 20 10:00", "account": "Ava", "gold": "+1", "elixir": "+2", "dark": "+3",
                        "stars": "2★"}]}


PIN = "4071"


class Browser:
    """A browser: it keeps its cookie, and says where a button was pressed."""

    def __init__(self, board, host="127.0.0.1"):
        self.board, self.host, self.cookie = board, host, ""
        self.here = f"{host}:{board.port}"

    def ask(self, method, path, body=None, **headers):
        link = http.client.HTTPConnection(self.host, self.board.port, timeout=5)
        send = {"Host": self.here, "User-Agent": "Mozilla/5.0 (iPhone) Safari/1", "Cookie": self.cookie,
                **({"Origin": f"http://{self.here}", "Content-Type": "application/x-www-form-urlencoded"}
                   if method == "POST" else {}), **{k.replace("_", "-"): v for k, v in headers.items()}}
        try:
            link.request(method, path, body, {k: v for k, v in send.items() if v is not None})
            answer = link.getresponse()
            self.headers, page = answer.headers, answer.read().decode()
        finally:
            link.close()
        if "Set-Cookie" in self.headers:
            self.cookie = self.headers["Set-Cookie"].split(";")[0]
        return answer.status, page

    def get(self, path="/", **headers):
        return self.ask("GET", path, **headers)

    def post(self, path="/do", headers=None, **fields):
        from urllib.parse import urlencode

        return self.ask("POST", path, urlencode(fields), **(headers or {}))[0]

    def sign_in(self):
        assert self.post("/in", pin=PIN) == 303
        return self

    @property
    def token(self):
        return webauth.form_key(self.cookie.split("=", 1)[1])


@pytest.fixture
def dashboards():
    made = []

    def make(*a, pin=PIN, **kw):
        made.append(web.Dashboard(*a, **kw))
        if pin and not made[-1].devices.has_pin:
            made[-1].devices.set_pin(pin)
        return made[-1]

    yield make
    for d in made:
        d.close()


def test_off_by_default_and_this_pc_only():
    cfg = Config().web
    assert not (cfg.enabled or cfg.lan or cfg.control or cfg.control_lan)
    assert web.address(8765, False) == "http://127.0.0.1:8765/"


def test_the_page_shows_the_farms_escaped(dashboards):
    me = Browser(dashboards(snapshot, 0)).sign_in()
    code, page = me.get()
    assert code == 200 and "Ava</span>" in page and "Farm 1</span>" in page
    assert "Attacking &lt;b&gt;" in page and "<b>" not in page
    assert "Accounts side by side" in page and "Max" in page
    code, data = me.get("/api")
    assert code == 200 and json.loads(data)["farms"][0]["account"] == "Ava"
    assert me.get("/settings")[0] == 404


def test_a_stranger_sees_only_the_sign_in_page(dashboards):
    board = dashboards(snapshot, 0, control=lambda *a: 1 / 0)
    who = Browser(board)
    for path in ("/", "/api", "/settings", "/?token=t", "/open", "/open?ticket=guess", "/do?farm=1&do=stop"):
        code, page = who.get(path)
        assert code == 401 and "Sign in to TwinHalls" in page
        assert "main.sign{display:block" in page and "height:auto;min-height:0" in page  # (not laid out like the dashboard)
        assert not any(told in page for told in ("Ava", "9.9", "Farm 1", "Attacking"))
    who.cookie = f"{board.cookie}=guess"
    assert who.get()[0] == 401 and who.post(farm=1, do="stop", token=who.token) == 401
    assert "Python" not in who.headers["Server"]


def test_the_logo_shows_before_signing_in(dashboards):
    import http.client as client

    board = dashboards(snapshot, 0)
    link = client.HTTPConnection("127.0.0.1", board.port, timeout=5)
    link.request("GET", "/logo.png")
    answer = link.getresponse()
    assert answer.status == 200 and answer.headers["Content-Type"] == "image/png" and answer.read()[1:4] == b"PNG"
    link.close()


def test_the_pin_signs_devices_in(dashboards):
    board = dashboards(snapshot, 0)
    one, two = Browser(board), Browser(board)
    assert one.post("/in", pin=PIN) == 303 and one.get()[0] == 200
    assert {"HttpOnly", "SameSite=Strict"} <= {p.strip() for p in one_cookie(board).split(";")}
    assert two.post("/in", pin="4072") == 401 and two.get()[0] == 401 and "Wrong PIN" not in two.get()[1]
    assert two.post("/in", pin=PIN) == 303 and two.get()[0] == 200
    board.devices.set_pin("5820")  # (a new PIN signs everyone out)
    assert one.get()[0] == two.get()[0] == 401 and one.post("/in", pin=PIN) == 401


def one_cookie(board):
    b = Browser(board).sign_in()
    return b.headers["Set-Cookie"]


def test_which_pins_can_be_set():
    devices = webauth.Devices()
    for bad in ("123", "123456789", "12a4", "٤٠٧١", " 4071", "0000", "1234", "9876", "1212", "121212"):
        assert devices.set_pin(bad) and not devices.has_pin
    assert not devices.set_pin("4071") and devices.has_pin
    assert not devices.set_pin("") and not devices.has_pin


def test_guessing_the_pin_makes_a_device_wait_and_then_stops_everyone(tmp_path):
    clock = [1000.0]
    devices = webauth.Devices(tmp_path / webauth.FILE, lambda: clock[0])
    devices.set_pin(PIN)
    known = devices.use_pin(PIN, "x", "a")
    for _ in range(webauth.WRONG_EACH):
        assert devices.wait("a") == 0 and devices.use_pin("9999", "x", "a") is None
    assert devices.wait("a") == webauth.WAIT and devices.use_pin(PIN, "x", "a") is None  # (even the right one)
    assert devices.use_pin(PIN, "x", "b")  # (another device isn't held up)
    clock[0] += webauth.WAIT
    devices.use_pin("9999", "x", "a")
    assert devices.wait("a") == 2 * webauth.WAIT
    n = 0
    while not devices.locked:  # (from a new address each time)
        n += 1
        devices.use_pin("9999", "x", f"c{n}")
    assert n + webauth.WRONG_EACH + 1 == webauth.WRONG_ALL
    clock[0] += 86400
    again = webauth.Devices(tmp_path / webauth.FILE, lambda: clock[0])  # (COCFARM started again)
    assert again.locked and again.use_pin(PIN, "x", "d") is None and again.who(known)  # (who's in stays in)
    assert again.use_ticket(again.new_ticket(), "x")  # (as does this PC's own way in)
    again.allow()
    assert again.use_pin(PIN, "x", "d")


def test_your_own_slips_are_forgotten_once_you_are_in():
    devices = webauth.Devices()
    devices.set_pin(PIN)
    for _ in range(webauth.WRONG_ALL):
        devices.use_pin("9999", "x", "me")
        assert devices.use_pin(PIN, "x", "me")
    assert not devices.locked


def test_a_crowd_guessing_at_once_gets_no_more_tries():
    devices = webauth.Devices()
    devices.set_pin(PIN)
    guesses = [f"{n:04d}" for n in range(4060, 4100)]  # (the right one among them, but not in the first few)
    crowd = [threading.Thread(target=devices.use_pin, args=(g, "x", "a")) for g in guesses if g != PIN]
    [t.start() for t in crowd], [t.join() for t in crowd]
    assert devices._wrong_all == webauth.WRONG_EACH and devices.wait("a")


def test_the_page_says_why_a_pin_isnt_taken(dashboards):
    board = dashboards(snapshot, 0)
    who = Browser(board)
    said = [who.ask("POST", "/in", "pin=9999")[1] for _ in range(webauth.WRONG_EACH)]
    assert "Wrong PIN." in said[0] and "Try again in 1 minute." in said[-1]
    board.devices._wrong_all = webauth.WRONG_ALL
    assert "allow it again" in who.ask("POST", "/in", f"pin={PIN}")[1] and who.get()[0] == 401


def test_without_a_pin_other_devices_only_look(dashboards):
    lan = web.lan_address()
    if lan == "127.0.0.1" or not web.near(lan):
        pytest.skip("no network here")
    did, snap = [], snapshot()
    snap["farms"][0]["actions"] = ["stop"]
    board = dashboards(lambda: snap, 0, pin="", lan=True, control=lambda *a: did.append(a), control_lan=True)
    phone, here = Browser(board, lan), Browser(board)
    code, page = phone.get()
    assert code == 200 and "Ava" in page and "value='stop'" not in page and "Sign out" not in page
    assert phone.post(token=phone.token, farm=1, do="stop") == 403 and not did
    assert Browser(board, lan).get("/api")[0] == 303  # (only the page itself lets a device in)
    assert "value='stop'" in here.get()[1] and here.post(token=here.token, farm=1, do="stop") == 303 and did
    board.devices.set_pin(PIN)  # (set now: everyone has to type it, and then may)
    assert phone.get()[0] == here.get()[0] == 401
    assert phone.sign_in().post(token=phone.token, farm=1, do="stop") == 303


def test_tickets_run_out_and_devices_dont(tmp_path):
    clock = [1000.0]
    devices = webauth.Devices(tmp_path / webauth.FILE, lambda: clock[0])
    ticket = devices.new_ticket()
    clock[0] += webauth.TICKET_LASTS + 1
    assert devices.use_ticket(ticket, "x") is None
    ticket = devices.new_ticket()
    key = devices.use_ticket(ticket, "x")
    assert devices.who(key) == "x" and devices.use_ticket(ticket, "x") is None  # (once)
    clock[0] += 3 * 365 * 86400
    again = webauth.Devices(tmp_path / webauth.FILE, lambda: clock[0])  # (COCFARM started again, years later)
    assert again.who(key) == "x" and len(again.list()) == 1  # (signed in once: never asked again)


def test_a_signed_in_browser_is_never_asked_again(dashboards):
    board = dashboards(snapshot, 0)
    me = Browser(board).sign_in()
    signed = me.cookie
    assert me.get()[0] == 200 and me.cookie == signed
    assert f"Max-Age={webauth.COOKIE_LASTS}" in me.headers["Set-Cookie"]  # (each look keeps it for longer)


def test_the_devices_are_kept_without_their_keys(tmp_path):
    file = tmp_path / webauth.FILE
    one = webauth.Devices(file)
    one.set_pin(PIN)
    key = one.use_pin(PIN, "iPhone, Safari", "a")
    assert PIN not in json.loads(file.read_text())["pin"].values() and hashlib.sha256(PIN.encode()).hexdigest() not in file.read_text()
    assert key not in file.read_text() and webauth.form_key(key) not in file.read_text()
    again = webauth.Devices(file)
    assert again.who(key) == "iPhone, Safari"
    again.sign_out(again.list()[0][0])
    assert again.who(key) is None and webauth.Devices(file).who(key) is None
    for broken in ("{", "[]", '{"a": 1}', '{"a": {"name": "x"}}'):
        file.write_text(broken)
        spoilt = webauth.Devices(file)  # (there may have been a PIN: it isn't open to all now)
        assert spoilt.list() == [] and spoilt.has_pin and spoilt.locked and spoilt.let_in("x") is None
        assert not spoilt.set_pin(PIN) and spoilt.use_pin(PIN, "x", "a")


def test_a_device_signed_out_on_the_pc_is_out_at_once(dashboards):
    did = []
    board = dashboards(snapshot, 0, control=lambda *a: did.append(a))
    me, other = Browser(board).sign_in(), Browser(board).sign_in()
    token = me.token
    board.devices.sign_out(webauth._hash(me.cookie.split("=", 1)[1]))
    assert me.get()[0] == 401 and me.post(token=token, farm=1, do="stop") == 401 and other.get()[0] == 200
    kept = other.cookie
    assert other.post("/out", token=other.token) == 303
    other.cookie = kept  # (the old cookie, kept by somebody)
    assert other.get()[0] == 401 and not did


def test_a_devices_name_is_never_the_visitors_words():
    assert webauth.device_name("Mozilla/5.0 (iPhone; CPU) Version/18 Safari/604") == "iPhone, Safari"
    assert webauth.device_name("Mozilla/5.0 (Windows NT 10.0) Chrome/140 Safari/537 Edg/140") == "Windows PC, Edge"
    assert webauth.device_name("<img src=x>\nERROR faked") == "Unknown device"


def test_other_sites_cant_use_the_page(dashboards):
    did = []
    board = dashboards(snapshot, 0, control=lambda *a: did.append(a))
    me = Browser(board).sign_in()
    good = dict(token=me.token, farm=1, do="stop")
    for origin in ("http://evil.example", "null", None, f"http://127.0.0.1:{board.port + 1}", f"https://{me.here}"):
        assert me.post(headers={"Origin": origin}, **good) == 403
    for host in ("evil.example", f"evil.example:{board.port}", "127.0.0.1", f"192.168.1.5:{board.port}"):  # (rebinding)
        assert me.get(Host=host)[0] == 403
        assert me.post(headers={"Host": host, "Origin": f"http://{host}"}, **good) == 403
    assert not did and me.post(**good) == 303 and did
    me.get()
    csp = me.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp and "script-src 'nonce-" in csp
    assert me.headers["X-Frame-Options"] == "DENY" and "Access-Control-Allow-Origin" not in me.headers


def test_nothing_secret_is_shown(dashboards, caplog):
    caplog.set_level("DEBUG")
    board = dashboards(snapshot, 0, control=lambda *a: None)
    me = Browser(board).sign_in()
    key = me.cookie.split("=", 1)[1]
    url = board.ticket_url()
    assert me.post(token=me.token, farm=1, do="stop") == 303
    pages = me.get()[1] + me.get("/api")[1]
    assert key not in pages and me.token not in me.get("/api")[1]
    assert key not in caplog.text and me.token not in caplog.text and url.split("=")[1] not in caplog.text
    assert "from: iPhone, Safari" in caplog.text  # (who did it is)


def test_only_near_addresses_are_answered():
    assert all(map(web.near, ("127.0.0.1", "192.168.1.9", "10.0.0.3", "172.20.1.1", "100.101.102.103")))
    assert not any(map(web.near, ("8.8.8.8", "100.128.0.1", "172.32.0.1", "nonsense", "")))


def test_other_devices_only_look_unless_allowed(dashboards):
    lan = web.lan_address()
    if lan == "127.0.0.1" or not web.near(lan):
        pytest.skip("no network here")
    did, snap = [], snapshot()
    snap["farms"][0]["actions"] = ["stop"]
    for allowed in (False, True):
        board = dashboards(lambda: snap, 0, lan=True, control=lambda *a: did.append(a), control_lan=allowed)
        phone = Browser(board, lan).sign_in()  # (this PC's network address: not loopback)
        page = phone.get()[1]
        assert "Ava" in page and ("value='stop'" in page) is allowed
        assert phone.post(token=phone.token, farm=1, do="stop") == (303 if allowed else 403)
        assert "value='stop'" in Browser(board).sign_in().get()[1]  # (this PC always has them)
        assert Browser(board, lan).get(f"/open?ticket={board.devices.new_ticket()}")[0] == 401  # (this PC's only)
    assert len(did) == 1


def test_a_visitor_that_says_nothing_doesnt_stop_the_others(dashboards, monkeypatch):
    monkeypatch.setattr(web, "SLOWEST", 8)
    board = dashboards(snapshot, 0)
    quiet = [socket.create_connection(("127.0.0.1", board.port)) for _ in range(10)]
    try:
        began = time.monotonic()
        assert Browser(board).get()[0] == 401 and time.monotonic() - began < 6
        for s in quiet:
            s.settimeout(20)
            assert s.recv(10) == b""  # (hung up on)
    finally:
        for s in quiet:
            s.close()


def test_a_crowd_from_one_device_leaves_room_for_the_rest(dashboards, monkeypatch):
    lan = web.lan_address()
    if lan == "127.0.0.1" or not web.near(lan):
        pytest.skip("no network here")
    board = dashboards(snapshot, 0, lan=True)
    crowd = [socket.create_connection((lan, board.port)) for _ in range(web.MOST_EACH + 5)]
    try:
        for s in crowd[web.MOST_EACH:]:
            s.settimeout(10)
            with contextlib.suppress(ConnectionError):
                assert s.recv(10) == b""  # (turned away)
        assert board.server._busy == {lan: web.MOST_EACH}
        assert Browser(board).get()[0] == 401  # (this PC still gets in)
    finally:
        for s in crowd:
            s.close()


def test_its_port_cant_be_taken_over(dashboards):
    board = dashboards(snapshot, 0)
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            s.bind(("127.0.0.1", board.port))


def test_it_can_be_restarted_on_its_port(dashboards):
    board = dashboards(snapshot, 0)
    me = Browser(board).sign_in()
    waiting = socket.create_connection(("127.0.0.1", board.port))  # (a browser still connected)
    board.close()
    again = web.Dashboard(snapshot, board.port, lan=True, devices=board.devices)
    try:
        assert me.get()[0] == 200  # (still signed in)
    finally:
        waiting.close()
        again.close()


def test_a_broken_snapshot_is_a_500_not_a_crash(dashboards):
    def broken():
        raise RuntimeError("no")

    assert Browser(dashboards(broken, 0)).sign_in().get()[0] == 500


def test_the_old_password_is_forgotten(tmp_path):
    from farmbot.config import load_config, save_config

    file = tmp_path / "farmbot.toml"
    file.write_text('[web]\nenabled = true\nlan = true\ntoken = "s3cret-token"\n')
    cfg = load_config(file)
    assert cfg.web.enabled and not hasattr(cfg.web, "token")
    assert not cfg.web.lan  # (it isn't suddenly open to the whole network without its password)
    cfg.web.lan = True
    cfg.web.control = True
    save_config(cfg, file)
    assert load_config(file).web.control and load_config(file).web.lan  # (the file still loads, and saves)


NASTY = ["<script>alert(1)</script>", "'><img src=x onerror=alert(1)>", "../../farmbot.toml", "%2e%2e%2f", "\x00\r\nX: y",
         "'; DROP TABLE x;--", "$(calc.exe)", "| calc.exe", "{{7*7}}", "%n%s", "9" * 3000, "\u202e\ud7ff"]


def test_nothing_malicious_sent_gets_through(dashboards, tmp_path, monkeypatch, caplog):
    """From a device already signed in, which is the worst case."""
    monkeypatch.chdir(tmp_path)
    did = []
    board = dashboards(snapshot, 0, control=lambda *a: did.append(a))
    me = Browser(board).sign_in()
    token = me.token
    for nasty in NASTY:
        for fields in ({"farm": nasty, "do": "stop"}, {"farm": 1, "do": nasty}):
            assert me.post(token=token, **fields) in (400, 403)
        assert me.post(token=nasty, farm=1, do="stop") == 403 and me.post("/" + nasty.encode().hex(), token=token) == 400
        code, page = me.get("/?account=" + quote(nasty))
        assert code == 200 and "<script>alert" not in page and "<img src=x" not in page
        assert Browser(board).post("/in", pin=nasty) == 401
        board.devices.allow()
    assert not did
    for mode in NASTY:  # (a mode's name is only ever looked up among the farm's own: see _web_do)
        me.post(token=token, farm=1, do="mode", mode=mode)
    assert {d[:2] for d in did} == {(1, "mode")} and not list(tmp_path.iterdir())
    for path in ("/../farmbot.toml", "/..%2f..%2ffarmbot.toml", "/C:/Windows/win.ini", "/logo.png/../../x", "/web-devices.json"):
        assert me.get(path)[0] == 404
    assert "<script>" not in caplog.text


def test_junk_and_oversized_requests_are_refused_and_it_keeps_working(dashboards):
    board = dashboards(snapshot, 0, control=lambda *a: 1 / 0)
    me = Browser(board).sign_in()
    for method in ("PUT", "DELETE", "OPTIONS", "PATCH", "TRACE", "CONNECT", "<b>"):
        assert me.ask(method, "/")[0] in (400, 501)
    assert me.ask("POST", "/do", "x" * (web.MOST_SENT + 1))[0] == 400
    assert me.ask("POST", "/do", b"\x89PNG\r\n" + bytes(range(256)), Content_Type="multipart/form-data")[0] == 403
    for raw in (b"\x00" * 500, b"\x16\x03\x01\x02\x00\x01", b"GET " + b"/a" * 40000 + b" HTTP/1.1\r\n\r\n", b"GET //[ HTTP/1.1\r\nHost: "
                + me.here.encode() + b"\r\n\r\n", b"POST /in HTTP/1.1\r\nHost: " + me.here.encode() + b"\r\nContent-Length: -1\r\n\r\n",
                b"GET / HTTP/1.1\r\n" + b"X: y\r\n" * 200 + b"\r\n"):
        with socket.create_connection(("127.0.0.1", board.port), timeout=5) as s, contextlib.suppress(ConnectionError):
            s.sendall(raw)
            s.shutdown(socket.SHUT_WR)
            assert b" 200 " not in s.recv(200)
    assert me.get()[0] == 200


def test_the_page_can_do_nothing_to_the_browser_showing_it(dashboards):
    """Names come from the game, where players pick them."""
    snap = snapshot()
    bad = "</script><script>alert(1)</script><img src=x onerror=alert(1)>'\""
    snap["farms"][0].update(account=bad, headline=bad, detail=bad, state=bad, actions=["stop"], modes=[bad], mode=bad)
    for row in snap["accounts"] + snap["recent"]:
        row["account"] = bad
    snap["people"] = [person(bad), person("Max")]
    me = Browser(dashboards(lambda: snap, 0, control=lambda *a: None)).sign_in()
    for path in ("/", "/?account=" + quote(bad)):
        page = me.get(path)[1]
        assert "<script>alert" not in page and "<img src=x" not in page and page.count("<script") == 1
        assert not re.search(r"\son\w+\s*=|javascript:|https?://", re.sub(r"<(script|style).*?</\1>|&[a-z#0-9]+;[^<]*", "", page, flags=re.S))
        policy = me.headers["Content-Security-Policy"]
        assert "unsafe" not in policy and "default-src 'none'" in policy and "connect-src 'self'" in policy
        assert me.headers["X-Content-Type-Options"] == "nosniff"


def test_web_and_ai_are_this_pcs_settings_not_an_accounts():
    from farmbot.accounts import SHARED_SECTIONS

    assert "web" in SHARED_SECTIONS and "ai" in SHARED_SECTIONS


def test_the_window_starts_and_stops_it(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qfluentwidgets")
    from farmbot import instances
    from farmbot.gui import FarmbotWindow, create_app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app()
    saved = instances.emulators, instances.choices
    instances.emulators, instances.choices = (lambda: []), (lambda cfg=None: [])
    FarmbotWindow.LAZY_PAGES, lazy = False, FarmbotWindow.LAZY_PAGES
    try:
        window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
        assert window.web_server is None if hasattr(window, "web_server") else True
        window.bindings["web.port"].set(str(port))
        window.bindings["web.enabled"].set(True)
        assert window._autosave() and window.web_server is not None
        assert window.web_address.text() == f"http://127.0.0.1:{port}/"
        me = Browser(window.web_server)
        assert me.get()[0] == 200  # (no PIN yet: it opens)
        assert me.get(window.web_server.ticket_url().split(str(port))[1])[0] == 303  # (the Open button)
        code, page = me.get()
        assert code == 200 and "Farm 1" in page and "action='/do'" not in page
        window.bindings["web.control"].set(True)
        assert window._autosave()
        me.board = window.web_server
        page = me.get()[1]
        assert "value='start'" in page and "Start</button>" in page and "<option selected>" in page
        assert me.post(token=me.token, farm=1, do="mode", mode="War") == 303
        window._poll()
        assert "<option selected>War</option>" in me.get()[1]
        from farmbot.gui import DevicesDialog

        dialog = DevicesDialog(window.web_devices, window)
        assert "No PIN" in dialog.about.text() and dialog.none_button.isHidden() and dialog.locked.isHidden()
        dialog.pin.setText("1234")
        dialog.set_button.click()
        assert "too easy" in dialog.said.text() and not window.web_devices.has_pin
        dialog.pin.setText(PIN)
        dialog.set_button.click()
        assert "PIN set" in dialog.said.text() and dialog.pin.text() == "" and not dialog.none_button.isHidden()
        dialog.set_button.click()  # (an empty box leaves the PIN alone)
        assert window.web_devices.has_pin and me.get()[0] == 401
        phone = Browser(window.web_server).sign_in()
        me.sign_in()
        dialog._tick()
        assert dialog.rows.count() == 2
        window.web_devices._wrong_all = webauth.WRONG_ALL
        dialog._tick()
        assert not dialog.locked.isHidden()
        dialog.allow_button.click()
        assert dialog.locked.isHidden() and not window.web_devices.locked
        dialog.all_button.click()
        assert me.get()[0] == phone.get()[0] == 401
        dialog.none_button.click()
        assert not window.web_devices.has_pin and me.get()[0] == 200
        dialog.done(0)
        assert not window.web_server.control_lan
        window.bindings["web.control_lan"].set(True)
        assert window._autosave() and window.web_server.control_lan
        window.bindings["web.enabled"].set(False)
        assert window._autosave() and window.web_server is None and window.web_address.text() == "Off"
        window.close()
        window.deleteLater()
        app.processEvents()
    finally:
        instances.emulators, instances.choices = saved
        FarmbotWindow.LAZY_PAGES = lazy


def test_control_is_off_by_default(dashboards):
    me = Browser(dashboards(snapshot, 0)).sign_in()
    assert me.post(token=me.token, farm=1, do="stop") == 403 and "action='/do'" not in me.get()[1]


def test_the_buttons_do_what_they_say_and_need_the_form_key(dashboards):
    did = []
    me = Browser(dashboards(snapshot, 0, control=lambda *a: did.append(a))).sign_in()
    t = me.token
    assert me.post(farm=1, do="stop") == 403 and me.post(token="no", farm=1, do="stop") == 403
    assert me.post(token="é", farm=1, do="stop") == 403
    assert me.post(f"/do?token={t}", farm=1, do="stop") == 403  # (in what's sent, not the address)
    assert me.post(token=t, farm=1, do="delete") == 400 and me.post(token=t, farm="x", do="stop") == 400
    assert me.post(token=t, farm="9" * 50, do="stop") == 400
    assert me.post("/", token=t, farm=1, do="stop") == 400 and me.post(token=t, farm=1, do="mode") == 400
    assert me.post(token=t, farm=1, do="stop", mode="x" * web.MOST_SENT) == 400
    assert me.get("/do?farm=1&do=stop")[0] == 404  # (a link can't)
    assert not did
    assert me.post(token=t, farm=2, do="stop") == 303
    assert me.post(token=t, farm=1, do="mode", mode="War & Farm") == 303
    assert me.post(token=t, farm=1, do="start", account="M&x") == 303  # (an account sharing the farm)
    assert did == [(2, "stop", "", ""), (1, "mode", "War & Farm", ""), (1, "start", "", "M&x")]


def test_todays_loot_and_the_weeks():
    page = web.render(snapshot())
    assert "Today, 1 attack<" in page and "1,200,000" in page and "Best day this week 2,400,000" in page
    assert "height:100%" in page and "height:0%" in page and "67%" in page  # (no elixir at all: no division)


def test_a_page_with_nothing_yet():
    page = web.render({"farms": []}, "t")
    assert "No farm is open" in page and "No attacks yet" in page and "Nothing to show yet" in page
    assert "Latest attacks" not in page and "Today," not in page


def test_it_wears_the_apps_colours_and_icons():
    from farmbot import look

    page = web.render(snapshot(), "t")
    for tone in (look.WINDOW, look.PAGE, look.PANEL, look.ACCENT):
        assert tone.dark in page and tone.light in page
    icons = {icon for *_, icon in web.PAGES} | set(web.BUTTON_ICONS.values()) | {"CANCEL"}
    assert all(web._icon(i).startswith("<svg viewBox=") for i in icons) and web._icon("NO_SUCH") == ""
    assert not any("<script" in web._icon(i) or "style=" in web._icon(i) for i in icons)
    assert web._logo().startswith(b"\x89PNG") and len(web._logo()) < 40_000


def test_the_states_look_as_in_the_app():
    gui = pytest.importorskip("farmbot.gui")
    from farmbot import webdata

    assert web.AVATARS == gui.AVATARS and webdata.OLD == gui.FarmbotWindow.VILLAGE_DATA_OLD
    assert web.STATES == {k: v for k, v in gui.STATES.items() if v[1] != "transparent"}
    for kind, tone in gui.RESOURCE_COLOURS.items():
        assert (web.COLOURS[kind].dark, web.COLOURS[kind].light) == (tone.dark, tone.light)


def test_each_farms_buttons_and_modes():
    snap = snapshot()
    snap["farms"][0].update(actions=["pause", "stop"], modes=["Farm", "<War>"], mode="<War>")
    page = web.render(snap, "t")
    assert "value='pause'" in page and "Pause</button>" in page and "value='stop'" in page and "Stop</button>" in page and "value='start'" not in page
    assert "<option selected>&lt;War&gt;</option>" in page and "<option>Farm</option>" in page
    assert "action='/do'" not in web.render(snap, "t", control=False) and "<form" not in web.render(snap)


class FakeFarm:
    """A farm's window, as the page's buttons see it."""

    def __init__(self, running=False, paused=False, starts=True):
        import threading

        self.running, self.starts, self.did, self.play_next = running, starts, [], []
        self.pause_event = threading.Event()
        if paused:
            self.pause_event.set()

    def _running(self):
        return self.running

    def switching_off(self):
        return False

    def start(self, show):
        self.did.append("start")
        self.running = self.starts

    def stop(self):
        self.did.append("stop")

    def stop_soon(self):
        self.did.append("stop_soon")

    def _modes_file(self):
        return "modes.json"

    def _use_mode(self, name):
        self.did.append(name)
        return "a setting has a mistake." if name == "Farm" else ""


@pytest.mark.parametrize("farm, do, did", [
    (dict(), "start", ["start"]),
    (dict(running=True), "start", []),                # an old page: running since
    (dict(running=True, paused=True), "start", []),
    (dict(running=True), "pause", ["stop"]),          # (the first press of the window's button)
    (dict(running=True, paused=True), "pause", []),   # a second press would stop it mid-battle
    (dict(running=True, paused=True), "resume", ["start"]),
    (dict(running=True), "resume", []),
    (dict(), "resume", []),
    (dict(running=True), "stop", ["stop_soon"]),
    (dict(), "stop", []),
    (dict(), "mode", ["War"]),
])
def test_what_each_button_does(monkeypatch, farm, do, did):
    gui = pytest.importorskip("farmbot.gui")
    from types import SimpleNamespace

    window, cfg = FakeFarm(**farm), Config()
    cfg.web.control = True
    monkeypatch.setattr(gui.instances, "numbers", lambda: [1])
    monkeypatch.setattr("farmbot.playmodes.load", lambda path: SimpleNamespace(names=lambda: ["Farm", "War"]))
    hub = SimpleNamespace(config=cfg, _web_said={1: "old"}, farm_window=lambda n, create=True: window,
                          farm_accounts=lambda n: ProfilesConfig(active="Ava"))
    gui.FarmbotWindow._web_do(hub, 1, do, "War")
    assert window.did == did and not hub._web_said
    window.did.clear()
    gui.FarmbotWindow._web_do(hub, 7, do, "War")  # no such farm
    cfg.web.control = False  # turned off since
    gui.FarmbotWindow._web_do(hub, 1, do, "War")
    assert not window.did


def test_start_on_an_account_sharing_a_farm_switches_to_it(monkeypatch):
    gui = pytest.importorskip("farmbot.gui")
    from types import SimpleNamespace

    cfg = Config()
    cfg.web.control = True
    monkeypatch.setattr(gui.instances, "numbers", lambda: [1])
    monkeypatch.setattr(gui.instances, "detect_accounts", lambda: True)
    farm = FakeFarm()
    hub = SimpleNamespace(config=cfg, _web_said={}, farm_window=lambda n, create=True: farm,
                          farm_accounts=lambda n: ProfilesConfig(active="Ava", switch_list=["Ava", "Kit", "Max"]))

    def start(account):
        farm.did.clear()
        gui.FarmbotWindow._web_do(hub, 1, "start", "", account)
        return farm.did, farm.play_next

    assert start("Kit") == (["start"], ["Kit"])         # stopped: started, for Kit
    assert start("Max") == ([], ["Max"])                # playing Ava: goes on, then switches (the last asked for)
    farm.pause_event.set()
    assert start("Kit") == (["start"], ["Kit"])         # paused: resumed to do it
    assert start("M ax.")[1] == ["M ax."] and start("Kit")[1] == ["Kit"]  # (as the game's list was read)
    assert start("<b>made up</b>") == ([], ["Kit"])     # not one of its accounts
    gui.FarmbotWindow._web_do(hub, 1, "stop", "")
    assert not farm.play_next                           # stopped: forgotten
    monkeypatch.setattr(gui.instances, "detect_accounts", lambda: False)
    assert start("Kit") == ([], [])                     # it couldn't tell which account it's on
    monkeypatch.setattr(gui.instances, "detect_accounts", lambda: True)
    farm.running = farm.starts = False
    assert start("Kit") == (["start"], []) and "couldn't start" in hub._web_said[1]


def test_a_farm_still_finishing_its_battle_isnt_called_paused():
    gui = pytest.importorskip("farmbot.gui")
    from farmbot.friendly import describe_status

    def state(text, farm):
        return gui.FarmbotWindow._web_state(farm, describe_status(text))

    asked = FakeFarm(running=True, paused=True)
    assert state("Pausing after the current action\u2026", asked) == "Pausing"
    assert state("Attacking", asked) == "Pausing"  # (the battle's own words since)
    assert state("Paused by you: press Resume to carry on", asked) == "Paused"
    assert state("Attacking", FakeFarm(running=True)) == "Attacking"
    asked.switching_off = lambda: True
    assert state("Attacking", asked) == "Stopping"


def test_what_didnt_work_is_said_on_the_page(monkeypatch):
    gui = pytest.importorskip("farmbot.gui")
    from types import SimpleNamespace

    cfg = Config()
    cfg.web.control = True
    monkeypatch.setattr(gui.instances, "numbers", lambda: [1])
    monkeypatch.setattr("farmbot.playmodes.load", lambda path: SimpleNamespace(names=lambda: ["Farm", "War"]))
    hub = SimpleNamespace(config=cfg, _web_said={}, farm_window=lambda n, create=True: FakeFarm(starts=False),
                          farm_accounts=lambda n: ProfilesConfig(active="Ava"))
    gui.FarmbotWindow._web_do(hub, 1, "start", "")
    assert "couldn't start" in hub._web_said[1]
    farm = FakeFarm()
    hub.farm_window = lambda n, create=True: farm
    gui.FarmbotWindow._web_do(hub, 1, "mode", "Farm")
    assert "a setting has a mistake" in hub._web_said[1] and farm.did == ["Farm"]
    gui.FarmbotWindow._web_do(hub, 1, "mode", "<b>made up</b>")
    assert "no such mode" in hub._web_said[1] and "made up" not in hub._web_said[1]
    assert farm.did == ["Farm"]  # (never tried)


def person(name="Ava", **over):
    earned = {k: snapshot()[k] for k in ("loot", "days", "tiles", "recent")}
    village = {"town_hall": 14, "read": "Sat 10 Dec, 14:02", "old": False, "heroes": [("Archer Queen", 80)],
               "groups": [{"title": "Home village builders", "busy": 1, "of": 6, "jobs": [
                              {"name": "Archer Tower", "to": 19, "left": "2d 4h", "ends": 5, "done": "Mon 12 Dec, 18:00"}]},
                          {"title": "Laboratory", "busy": 0, "of": 0, "jobs": []}],
               "bob": {"done": 1, "tasks": [("Gear Ups", 3, 3), ("Best troop level", 9, 18)]},
               "holds": [("Buildings", [("Cannon \u00d72", "2 at level 9")])]}
    return {"name": name, **earned, "village": village, "playing": [1] if name == "Ava" else [], "also": [], **over}


def test_the_builders_page():
    page = web.render({**snapshot(), "people": [person()]})
    for said in ("Home village builders", "1 of 6 busy", "Archer Tower", "To level 19", "2d 4h", "Mon 12 Dec, 18:00",
                 "5 builders free", "Nothing under way", "Archer Queen<b>80</b>", "Unlock B.O.B", "9 of 18",
                 "Cannon \u00d72"):
        assert said in page
    old = person()
    old["village"]["old"] = True
    page = web.render({**snapshot(), "people": [old]})
    assert "may be out of date" in page and "builders free" not in page and "of 6 busy" not in page  # (they may be busy by now)
    assert "hasn't been read yet" in web.render({**snapshot(), "people": [person(village=None)]})


def test_each_account_has_its_own_dashboard():
    snap = snapshot()
    snap["farms"].append({"farm": 2, "account": "Max", "state": "Stopped"})
    kit = person("<Kit>", also=[(1, "Ava")], recent=[], loot={**snap["loot"], "gold": 77})
    snap["people"] = [person(), person("Max", playing=[2]), kit]
    everyone, ava, kits = web.render(snap), web.render(snap, account="Ava"), web.render(snap, account="<Kit>")
    assert "href='/?account=%3CKit%3E'" in everyone and "<Kit>" not in everyone + kits
    assert "data-farm='1'" in everyone and "data-farm='2'" in everyone and everyone.count("<li class='line") == 2 * 3
    assert "data-farm='1'" in ava and "data-farm='2'" not in ava and "<li class='line" not in ava
    assert "Farm 1 plays one account at a time and is on Ava." in kits and "No attacks yet" in kits
    assert "data-farm='1'" in kits and "data-farm='2'" not in kits  # (the farm it shares)
    assert "<dd>77</dd>" in kits
    assert web.render(snap, account="nobody") == everyone  # (deleted since: all of them)
    assert "style=" not in everyone.split("<body>")[1].split("<script")[0]  # (the browser's told to ignore those)
    assert "role='navigation' aria-label='Accounts'" not in web.render({**snap, "people": [person()]})  # (one: no need)
    page = everyone.split("<main")[0]
    assert "9.9" not in page and "TwinHalls</strong>" in page  # (no version on it)


def test_every_account_has_its_own_buttons():
    snap = snapshot()
    snap["farms"][0].update(actions=["pause", "stop"], switches=True, next="", modes=["Farm"], mode="Farm")
    snap["farms"] += [{"farm": n, "account": a, "state": "Stopped", "switches": True, "actions": ["start"]}
                      for n, a in ((2, "Max"), (3, ""))]
    snap["people"] = [person(), person("<Kit>", also=[(1, "Ava")]), person("Max", playing=[2]), person("Zoe")]

    def line(name, **kw):
        page = web.render(snap, "t", **kw).split("id='history'")[0]
        return page.split(f"data-key='{name}'")[1].split("</li>")[0]

    assert "value='pause'" in line("Ava") and "value='stop'" in line("Ava") and "name='account'" not in line("Ava")
    kit = line("&lt;Kit&gt;")
    assert "value='start'" in kit and "name='account' value='&lt;Kit&gt;'" in kit and "Not playing" in kit
    assert "value='start'" in line("Max") and "name='account'" not in line("Max")
    assert "<button" not in line("Zoe") and "No farm" in line("Zoe")  # (nothing plays it)
    assert "value='start'" in line("Farm 3")                          # (a farm that hasn't seen an account)
    assert "<button" not in line("Ava", control=False) + line("&lt;Kit&gt;", control=False)
    own = web.render(snap, "t", account="<Kit>")
    assert "Start switches it to &lt;Kit&gt;." in own and "name='account' value='&lt;Kit&gt;'" in own
    snap["farms"][0]["next"] = "<Kit>"  # asked for: said, and not asked again
    assert "Starting" in line("&lt;Kit&gt;") and "<button" not in line("&lt;Kit&gt;")
    snap["farms"][0].update(next="", switches=False, said="Couldn't <switch>")
    assert "<button" not in line("&lt;Kit&gt;") and "Couldn&#x27;t &lt;switch&gt;" in line("Ava")


def test_all_of_it_is_on_one_screen_but_on_a_phone():
    snap = {**snapshot(), "people": [person(), person("Max", village=None)]}
    everyone, ava = web.render(snap), web.render(snap, account="Ava")
    assert everyone.count("class='panel account wide") == 2 and "class='panel account wide quiet'" in everyone
    assert "popovertarget='all-Buildings'" in ava and "id='all-Buildings'" in ava  # (a long list opens over the page)
    assert "<details" in ava  # (and unfolds on a phone)
    assert "<th>Account</th>" in everyone and "<th>Account</th>" not in ava.split("Latest attacks")[1]
    ten = web.render({**snap, "people": [person(f"P{n}", village=None if n else person()["village"]) for n in range(10)]})
    assert ten.count("<a class='whom'") == 2 * 10 and "account wide" not in ten and "2d 4h" in ten
    crowd = {**snapshot(), "farms": [{**snap["farms"][0], "farm": n} for n in (1, 2, 3)]}
    assert "class='farms many'" in web.render(crowd) and "class='farms many'" not in everyone


def test_the_account_is_picked_by_the_address(dashboards):
    snap = {**snapshot(), "people": [person(), person("M&x \u00e9", playing=[])]}
    me = Browser(dashboards(lambda: snap, 0)).sign_in()
    assert "No farm is set to play this account" in me.get("/?account=M%26x%20%C3%A9")[1]
    assert "No farm is set" not in me.get("/")[1]


def test_what_an_account_earned():
    from datetime import date, datetime

    from farmbot import webdata
    from farmbot.history import Row
    from farmbot.tasks.search import Loot

    today = date(2026, 12, 23)
    rows = [Row(datetime(2026, 12, d, 10, 5), Loot(9, 9, 9), Loot(g, 5, 1) if g else None, stars=2, account=a)
            for d, g, a in ((1, 900, "Ava"), (20, 300, "Ava"), (22, None, "Max"), (23, 100, "Ava"), (23, 40, "Max"))]
    told = webdata.earned(rows, today)
    assert (told["loot"]["gold"], told["loot"]["attacks"], told["loot"]["best"]["gold"]) == (140, 2, 300)
    assert len(told["days"]) == 7 and told["days"][-1]["day"] == "Wed" and told["tiles"][0][1] == "4"
    assert [r["time"] for r in told["recent"]] == ["Dec 23 10:05", "Dec 23 10:05", "Dec 22 10:05", "Dec 20 10:05",
                                                    "Dec 01 10:05"]
    assert told["recent"][0]["gold"] == "+40" and told["recent"][1]["account"] == "Ava" and len(told["recent"]) == 5
    people = webdata.people(["Kit"], rows, [(1, "Ava", ["Ava", "Max"]), (2, "", [])], lambda n: web.Path("none"),
                            datetime(2026, 12, 23, 12))
    assert [p["name"] for p in people] == ["Ava", "Kit", "Max"]
    ava, kit, max_ = people
    assert ava["loot"]["gold"] == 100 and max_["loot"]["gold"] == 40 and kit["loot"]["gold"] == 0
    assert ava["playing"] == [1] and max_["also"] == [(1, "Ava")] and not kit["playing"] + kit["also"]
    listed = webdata.people(["Kit"], [], [(1, "Ava", ["Ava", "K it.", "Zoe"])], lambda n: web.Path("none"),
                            datetime(2026, 12, 23, 12))  # (Zoe: in the game's list, never played yet)
    assert [(p["name"], p["also"]) for p in listed] == [("Ava", []), ("Kit", [(1, "Ava")]), ("Zoe", [(1, "Ava")])]
    assert webdata.earned([], today)["loot"]["best"]["gold"] == 0
    assert [webdata.short(n) for n in (950, 12_345, 1_250_000, -3_000_000_000)] == ["950", "12k", "1.2M", "-3.00B"]


def test_the_village_comes_from_its_kept_export(tmp_path):
    import os

    from farmbot import townhall, webdata

    now = 1_790_000_000
    export = {"timestamp": now, "buildings": [{"data": 1000001, "lvl": 14, "cnt": 1}, {"data": 1000007, "lvl": 9, "cnt": 1},
                                              {"data": 1000015, "lvl": 1, "cnt": 4},
                                              {"data": 1000009, "lvl": 18, "cnt": 1, "timer": 7260}],
              "heroes": [{"data": 28000001, "lvl": 80}]}
    path = tmp_path / "Ava.village.json"
    townhall.save(path, json.dumps(export), "2026-12-23")
    v = webdata.village(path, now)
    home, lab = v["groups"][0], next(g for g in v["groups"] if g["title"] == "Laboratory")
    assert v["town_hall"] == 14 and not v["old"] and ("Archer Queen", 80) in v["heroes"]
    assert (home["busy"], home["of"]) == (1, 4) and home["jobs"][0]["name"] == "Archer Tower"
    assert home["jobs"][0]["to"] == 19 and home["jobs"][0]["left"] == "2h 1m" and lab["jobs"] == []
    assert webdata.village(path, now + webdata.OLD + 1)["old"]
    assert webdata.village(path, now + 8000)["groups"][0]["busy"] == 0  # (done since)
    export["buildings"][0]["lvl"] = 15
    townhall.save(path, json.dumps(export), "2026-12-24")
    os.utime(path, (now, now))
    assert webdata.village(path, now)["town_hall"] == 15  # (read again once it changes)
    path.write_text("{")
    assert webdata.village(path, now) is None and webdata.village(tmp_path / "no.json", now) is None


def test_grey_text_reads_at_wcag_aa_on_the_page_in_both_schemes():
    """The grey notes sit on the page itself, not only on a panel: 4.5:1 on both."""
    import re

    def luminance(colour):
        if len(colour) == 4:  # #fff
            colour = "#" + "".join(c * 2 for c in colour[1:])
        r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    page = web.render({"farms": []})
    schemes = re.findall(r"\{[^{}]*?(--window:[^}]*)\}", page)
    assert len(schemes) == 2  # light, then dark
    for scheme in schemes:
        colours = dict(re.findall(r"--([\w-]+):(#[0-9a-f]{6}|#[0-9a-f]{3})\b", scheme))
        for back in (colours["window"], colours["page"], colours["panel"]):
            hi, lo = sorted((luminance(colours["muted"]), luminance(back)), reverse=True)
            assert (hi + 0.05) / (lo + 0.05) >= 4.5, (colours["muted"], back)
