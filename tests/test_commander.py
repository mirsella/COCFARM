"""The attack commander (farmbot/commander.py): simulated battles, plan to
finish, with the scorer and with a stand-in Ollama server whose answers are
good, bad, late or missing. Whatever it answers, everything is deployed."""

import csv
import json
import threading
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from farmbot import ai, armybar, commander, redline, roles, starlog, strategies
from farmbot.config import Config
from farmbot.game import T
from farmbot.geometry import Rect
from farmbot.result import Result
from farmbot.tasks import attack
from farmbot.vision import TemplateLibrary, Vision

from conftest import draw_button, fixture
from test_plan import AIR_TROOPS, GROUND_TROOPS, CountingBattle, _bar_860, facing, one_side
from test_redline import base_screen, battle_on
from test_roles import screen_with

BAR = [("troop", 8), ("troop", 6), ("troop", 10), ("single", 1), ("single", 1), ("spell", 2), ("spell", 1)]
NAMES = ["giant", "wall_breaker", "archer", None, None, "rage_spell", "healing_spell"]


@pytest.fixture(autouse=True)
def _results_elsewhere(monkeypatch, tmp_path):
    monkeypatch.setattr(attack, "RESULT_SCREENS", tmp_path / "results")


@pytest.fixture
def ollama():
    """A server that answers like Ollama. ``state["say"]``: called with the
    question, its words are the answer (None: an error instead)."""
    state = {"asked": [], "say": lambda text: "{}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self._send(200, {"models": [{"name": "small:1b"}]})

        def _send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                return self._send(200, {"capabilities": ["completion"]})
            state["asked"].append(body)
            said = state["say"](body["messages"][1]["content"])
            self._send(500, {"error": "out of memory"}) if said is None else self._send(
                200, {"message": {"content": said}})

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


def settings(how="full", by="ollama", url="http://127.0.0.1:9"):
    cfg = Config()
    cfg.human.enabled = False
    cfg.ai.commander, cfg.ai.commander_by, cfg.ai.enabled, cfg.ai.ollama_url = how, by, True, url
    return cfg


class Fought:
    """A simulated battle, and what went down when."""

    def __init__(self, make_game, monkeypatch, cfg, bar=BAR, names=NAMES, for_stars=True, start=None, ends_at=None,
                 unread=(), push=True, known=None):
        self.bar = bar
        self.sim = sim = CountingBattle(bar)
        self.line = redline.detect(screen_with(CountingBattle(bar)), Config().redline)
        self.drops = []  # (card, point, time)
        self.taps = []

        def tap(x, y):
            before = len(sim.deployed)
            sim.tap(x, y)
            self.taps.append((x, y, self.game.clock()))
            if len(sim.deployed) > before:
                self.drops.append((sim.selected, sim.deployed[-1][1], self.game.clock()))

        def screen(device):
            shown = screen_with(sim)
            if self.over():
                draw_button(shown, "buttons/return_home", 1400, 300)
            return shown

        def identify(shot, cards, known):
            at = {400 + i * 104: n for i, n in enumerate(names)}
            return {c: at[x] for c in cards for x in at if abs(c.left - x) < 20 and at[x]}

        def count(game, card, cfg):
            return next((c["count"] for i, c in enumerate(sim.cards)
                         if abs(c["left"] - card.left) < 20 and c["count"] and i not in unread), None)

        monkeypatch.setattr(roles, "pictures", lambda library: {"giant": [np.zeros((4, 4, 3), np.uint8)]})
        # (``known``: the only units the battle code's own pictures tell; the commander's tell them all)
        monkeypatch.setattr(roles, "identify", identify if known is None else lambda *a: {
            c: n for c, n in identify(*a).items() if n in known or n.endswith("_spell")})
        monkeypatch.setattr(commander, "tell", identify)
        monkeypatch.setattr(attack, "read_count", count)
        monkeypatch.setattr(commander, "start_thread", start or (lambda work: work()))
        self.game, _ = make_game(screen, on_tap=tap)
        self.game.town_hall = 5
        self.ends_at = ends_at
        self.cfg = cfg
        attack.attack(self.game, cfg, for_stars=for_stars, war_map=for_stars and push, push=push)

    def over(self):
        first = self.drops[0][2] if self.drops else None
        if self.ends_at is not None and first is not None and self.game.clock() - first >= self.ends_at:
            return True
        return first is not None and self.game.clock() - self.drops[-1][2] > 40 and self.all_out()

    def all_out(self):
        return all(c["count"] == 0 for c in self.sim.cards)

    def once(self):
        """Every unit went down, and none was tapped for twice."""
        return [len(self.times(i)) for i in range(len(self.bar))] == [n for _, n in self.bar]

    def times(self, card):
        return [t for c, _, t in self.drops if c == card]


def log_lines(tmp_path, what):
    file = tmp_path / commander.NAME
    lines = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []
    return [line for line in lines if line["what"] == what]


def follow(text):
    """A good model: a full plan, then the plan's next step when it's due."""
    if "strategy:" in text:
        return json.dumps({"strategy": 1, "side": 1, "waves": 2, "hero_walk": 1, "funnel": 1, "spells": 1, "why": "ok"})
    step = next(x for x in text.splitlines() if x.startswith("The plan's next step: "))
    if "due now" in step:
        wanted = step.removeprefix("The plan's next step: ").split(", due now")[0]
        for line in text.split("Orders possible now:\n")[1].splitlines():
            number, _, said = line.partition(". ")
            if said == wanted:
                return json.dumps({"order": int(number), "why": "due"})
    return '{"order": 1, "why": "nothing due"}'


# -- plan to finish ------------------------------------------------------------
def test_good_answers_plan_and_direct_the_battle(make_game, monkeypatch, ollama, tmp_path):
    ollama["say"] = follow
    b = Fought(make_game, monkeypatch, settings(url=ollama["url"]))
    assert b.all_out()
    [plan] = log_lines(tmp_path, "plan")
    assert plan["used"]["by"] == "ollama" and plan["used"]["waves"] == "tanks_first" and not plan["wrong"]
    assert max(b.times(0)) < min(b.times(1) + b.times(2))  # the Giants, then the rest behind them
    side = one_side([p for c, p, _ in b.drops if c in (0, 1, 2)], b.line)
    assert side == plan["used"]["side"]
    orders = log_lines(tmp_path, "order")
    assert {o["by"] for o in orders} <= {"ollama", "forced"} and not any(o["wrong"] for o in orders)
    assert {o["used"].split()[0] for o in orders} >= {"wave", "heroes", "spell", "wait"}
    assert b.once()
    [result] = log_lines(tmp_path, "result")
    assert result["failures"] == 0 and result["mode"] == "war" and result["army"]["units"]["giant"] == 8


BAD = ["not json at all", "{}", '{"order": 99}', '{"order": "nw side"}', '{"order": true}', '{"order": [2]}', "[1, 2]",
       '{"strategy": 9, "side": 1, "waves": 1, "hero_walk": 1, "funnel": 1, "spells": 1}']


@pytest.mark.parametrize("said", BAD)
def test_bad_answers_still_deploy_everything(make_game, monkeypatch, ollama, tmp_path, said):
    ollama["say"] = lambda text: said
    b = Fought(make_game, monkeypatch, settings(url=ollama["url"]))
    assert b.all_out()
    [plan] = log_lines(tmp_path, "plan")
    assert plan["wrong"] and plan["used"]["by"] == "scorer"  # (the scorer's plan in its place)
    assert len(ollama["asked"]) == commander.MOST_FAILURES  # not asked again after the third
    assert log_lines(tmp_path, "result")[0]["failures"] == commander.MOST_FAILURES


@pytest.mark.parametrize("why", ["not running", "an error"])
def test_missing_answers_still_deploy_everything(make_game, monkeypatch, ollama, tmp_path, why):
    ollama["say"] = lambda text: None
    cfg = settings(url=ollama["url"] if why == "an error" else "http://127.0.0.1:9")
    b = Fought(make_game, monkeypatch, cfg)
    assert b.all_out()
    assert "missing" in log_lines(tmp_path, "plan")[0]["wrong"]
    assert max(t for _, _, t in b.drops) - b.drops[0][2] < 60  # no waiting about for it


def test_late_answers_are_dropped_and_never_carried_out(make_game, monkeypatch, ollama, tmp_path):
    ollama["say"] = follow
    waiting = []

    b = Fought(make_game, monkeypatch, settings(url=ollama["url"]), start=waiting.append)
    assert b.all_out() and len(waiting) == commander.MOST_FAILURES
    down = len(b.drops)
    for work in waiting:  # the answers come in now: nobody listens any more
        work()
    assert len(ollama["asked"]) == commander.MOST_FAILURES and len(b.drops) == down
    assert "late" in log_lines(tmp_path, "plan")[0]["wrong"]
    assert log_lines(tmp_path, "result")[0]["failures"] == commander.MOST_FAILURES


def test_an_answer_to_an_earlier_question_isnt_taken_for_this_one(make_game):
    game, _ = make_game(lambda d: np.zeros((920, 2000, 3), np.uint8))
    waiting = []
    asker = commander.Asker(game)
    real, commander.start_thread = commander.start_thread, waiting.append
    try:
        assert asker.ask(lambda: {"order": 1}, 3)[0] is None
        commander.start_thread = lambda work: (waiting[0](), work())
        assert asker.ask(lambda: {"order": 2}, 3)[0] == {"order": 2}
    finally:
        commander.start_thread = real


def test_a_model_that_only_waits_cant_hold_the_troops_back(make_game, monkeypatch, ollama):
    ollama["say"] = lambda text: follow(text) if "strategy:" in text else '{"order": 1}'
    b = Fought(make_game, monkeypatch, settings(url=ollama["url"]))
    assert b.all_out()
    first = b.drops[0][2]
    assert max(b.times(0) + b.times(1) + b.times(2) + b.times(3) + b.times(4)) - first < commander.TROOPS_BY + 15


def test_answers_that_go_bad_halfway(make_game, monkeypatch, ollama, tmp_path):
    asked = []

    def say(text):
        asked.append(text)
        return follow(text) if len(asked) < 5 else "nonsense"

    ollama["say"] = say
    b = Fought(make_game, monkeypatch, settings(url=ollama["url"]))
    assert b.all_out() and log_lines(tmp_path, "result")[0]["failures"] == commander.MOST_FAILURES
    assert len(b.times(0)) == 8 and len(b.times(1)) == 6 and len(b.times(2)) == 10  # none twice, none left


@pytest.mark.parametrize("how", ["plan", "full"])
@pytest.mark.parametrize("unread", [(), (0, 1, 2, 5, 6)], ids=["counts read", "counts unread"])
def test_the_scorer_needs_no_ollama(make_game, monkeypatch, tmp_path, how, unread):
    monkeypatch.setattr(ai, "_call", lambda *a: pytest.fail("Ollama was asked"))
    cfg = settings(how, by="scorer")
    cfg.ai.enabled = False
    b = Fought(make_game, monkeypatch, cfg, unread=unread)
    assert b.all_out() and log_lines(tmp_path, "result")[0]["failures"] == 0
    assert {o["by"] for o in log_lines(tmp_path, "order")} <= {"schedule" if how == "plan" else "scorer", "forced"}
    assert log_lines(tmp_path, "order") and b.once()
    rages = b.times(5)
    assert min(rages) > max(b.times(0))
    if not unread:
        assert rages[1] - rages[0] > 4  # one at a time, not both at once


@pytest.mark.parametrize("ends_at", [4, 9, 20])
def test_a_battle_that_ends_early_is_left_alone(make_game, monkeypatch, tmp_path, ends_at):
    b = Fought(make_game, monkeypatch, settings(by="scorer"), ends_at=ends_at)
    end = b.drops[0][2] + ends_at
    assert not [t for _, _, t in b.drops if t > end + 14]  # (a card being tapped out then is finished)
    assert log_lines(tmp_path, "result")


def test_4x_waits_until_nothing_is_left_to_order(make_game, monkeypatch):
    sped = []
    monkeypatch.setattr(attack, "speed_up", lambda game, cfg: sped.append(game.clock()) or False)
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    assert sped and min(sped) >= max(t for _, _, t in b.drops)


def test_a_spell_the_game_didnt_take_is_cast_again(make_game, monkeypatch, tmp_path):
    """Live (21 Dec): a Freeze counted as cast was still on the bar at the end."""
    real, lost = CountingBattle.tap, []

    def tap(self, x, y):
        if self.selected == 6 and y < 700 and not lost:  # the Heal's tap on the base goes nowhere, once
            lost.append((x, y))
            return
        real(self, x, y)

    monkeypatch.setattr(CountingBattle, "tap", tap)
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    assert lost and b.all_out() and b.once()


def test_the_rest_follows_the_troops_when_the_game_refuses_their_side(make_game, monkeypatch, tmp_path):
    """Live (21 Dec): the north-east side was refused, the army went in from
    the south-west, and the Rages still went to the north-east."""
    real, line = CountingBattle.tap, redline.detect(screen_with(CountingBattle(BAR)), Config().redline)
    planned = []
    begin = commander.begin

    def begun(*a):
        head = begin(*a)
        planned.append(head.plan.side)
        return head

    def tap(self, x, y):
        if self.selected is not None and self.cards[self.selected]["kind"] != "spell" and planned and y < 740 \
                and facing((x, y), line) == planned[0]:
            return  # (red area)
        real(self, x, y)

    monkeypatch.setattr(commander, "begin", begun)
    monkeypatch.setattr(CountingBattle, "tap", tap)
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    assert b.all_out()
    spots = [facing(p, line) for c, p, _ in b.drops if c == 5]  # the Rages
    assert spots and planned[0] not in spots


@pytest.mark.parametrize("again", ["nw", "ne", "sw", "se"])
def test_a_battle_taken_up_again_keeps_the_side_the_army_went_in_from(make_game, monkeypatch, tmp_path, again):
    real, line = attack.attack, redline.detect(screen_with(CountingBattle(BAR)), Config().redline)
    monkeypatch.setattr(attack, "attack", lambda *a, **k: real(*a, **k, again=[again]))
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    assert b.all_out() and log_lines(tmp_path, "result")[0]["commander"]["side"] == again
    spots = [facing(p, line) for c, p, _ in b.drops if c == 0]  # the troops
    assert max(set(spots), key=spots.count) == again


def test_a_walking_hero_isnt_sent_out_with_the_others():
    """Live (21 Dec): "heroes" leading, the Queen went out beside them and her walk never came."""
    cfg = Config()
    cfg.attack.push_lead = "heroes"
    plan = commander.Plan(strategy="", side="ne", waves="all", hero_walk="queen", funnel="off", spells="with_push")
    assert commander.planned(cfg, plan, commander.RANKED).attack.push_lead == "quakes"
    assert commander.planned(cfg, replace(plan, hero_walk="off"), commander.RANKED).attack.push_lead == "heroes"
    assert cfg.attack.push_lead == "heroes"


def test_spells_behind_time_still_go_one_after_another(make_game, monkeypatch, tmp_path):
    """Live (21 Dec): a reward popup held the first Rage up, and the second went out a second after it."""
    real, held = commander.Commander._spell, []

    def spell(self, order):
        if not held:
            held.append(self.game.wait(15, exact=True))
        return real(self, order)

    monkeypatch.setattr(commander.Commander, "_spell", spell)
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    rages = sorted(b.times(5))
    assert b.all_out() and len(rages) > 1
    assert min(after - before for before, after in zip(rages, rages[1:])) > 5


def test_an_air_armys_heroes_wait_for_its_last_wave(make_game, monkeypatch, tmp_path):
    """Live (21 Dec): they went in behind the Lava Hounds, alone, 6 s before the Balloons."""
    made = []
    real = commander.Commander.steps

    def steps(self):
        self.read = None  # (not a ground army)
        self.plan = replace(self.plan, waves="tanks_first")
        out = real(self)
        made.append([(s.kind, s.at) for s in out if s.kind in ("wave", "heroes")])
        return out

    monkeypatch.setattr(commander.Commander, "steps", steps)
    monkeypatch.setattr(commander, "score_plan", _with_waves(commander.score_plan, "tanks_first"))
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    assert b.all_out() and made[0][-1][0] == "heroes" and len(made[0]) == 3


def test_what_is_left_after_the_heroes_led_doesnt_hold_the_army_back():
    """Live (24 Dec): the heroes led a ground army, then the siege machine went alone and the army 6 s after it."""
    from types import SimpleNamespace

    c = commander.Commander.__new__(commander.Commander)
    c.plan, c.sent, c.waves = commander.Plan(), 0, [[("valkyries", 0)]]
    c.heroes_left, c.read = ["siege"], SimpleNamespace(kind="ground")
    c.f = SimpleNamespace(spells=[], out=["king", "queen"], counts={})
    assert [s.kind for s in c.steps()] == ["wave", "heroes"]
    c.f.out = []  # (nobody out yet: they open the way)
    assert [s.kind for s in c.steps()] == ["heroes", "wave"]


# -- the strong defenses -----------------------------------------------------
EDGES = {"nw": [(590, 60), (80, 430)], "ne": [(590, 60), (1100, 430)],
         "sw": [(80, 430), (590, 780)], "se": [(1100, 430), (590, 780)]}
def test_an_army_that_flies_is_told_by_its_space_not_its_cards():
    """Live (Max, 24 Dec): 11 Electro Dragons beside a Healer and 2 Wizards were one flyer's card of three, so no
    air army, and the Air Defenses were never looked for."""
    flies = commander.flies
    assert flies(commander.Army(units={"electro_dragon": 11, "healer": 1, "wizard": 2}))
    assert flies(commander.Army(units={"electro_dragon": None, "wizard": 2}))  # (its count unread)
    assert not flies(commander.Army(units={"valkyrie": 30, "balloon": 5, "minion": 3}))  # two flyers' cards of three
    assert not flies(commander.Army(units={"yeti": 12, "healer": 5}))  # Healers follow walkers
    assert not flies(commander.Army()) and not flies(commander.Army(units={"balloon": 10}, unknown=2))


def test_the_air_defenses_are_looked_for_once_the_army_is_known_to_fly(monkeypatch):
    from types import SimpleNamespace

    from farmbot import buildings
    from farmbot.tasks import attack

    looked = []
    monkeypatch.setattr(buildings, "find", lambda vision, screen, name, likeness: looked.append(name) or [(5, 5)])
    game = SimpleNamespace(vision=None)
    air = commander.Army(units={"electro_dragon": 11, "wizard": 2})
    read = attack.BaseRead(None)
    commander.told_by_name(game, None, read, air)
    assert (read.kind, air.kind, read.air_defenses, len(looked)) == ("air", "air", [(5, 5)], 1)
    commander.told_by_name(game, None, read, air)  # known already: not looked for again
    walkers, read = commander.Army(units={"valkyrie": 37}), attack.BaseRead(None)
    commander.told_by_name(game, None, read, walkers)
    assert (read.kind, walkers.kind, len(looked)) == ("ground", "ground", 1)


BIG, SMALL = commander.Army(units={"yeti": 12, "healer": 5}), commander.Army(units={"valkyrie": 37})


def base_with(*placed):
    """An empty field with building pictures of the bot's own on it: (folder, picture, middle)."""
    screen = np.random.default_rng(3).integers(90, 130, (920, 1177, 3), np.uint8)
    for folder, name, (x, y) in placed:
        picture = cv2.imread(f"templates/buildings/{folder}/{name}.png")
        h, w = picture.shape[:2]
        screen[y - h // 2:y - h // 2 + h, x - w // 2:x - w // 2 + w] = picture
    return screen


def seen(screen, army):
    vision = Vision(TemplateLibrary("templates"))
    return commander.find_targets(vision, screen, EDGES, (590, 420), army, [])


@pytest.mark.parametrize("army, first", [(BIG, "monolith"), (SMALL, "scattershot")])
def test_the_strong_defenses_are_ranked_by_the_army(army, first):
    screen = base_with(("monolith", "m1", (700, 420)), ("scattershot", "m1", (500, 420)),
                       ("inferno_tower", "m1", (590, 300)), ("eagle_artillery", "m1", (590, 520)),
                       ("monolith", "m1", (60, 860)))  # (the last one off the base)
    found = seen(screen, army)
    assert sorted(t.name for t in found) == ["eagle_artillery", "inferno_tower", "monolith", "scattershot"]
    assert found[0].name == first
    facts = commander.target_facts(found, EDGES, list(EDGES), (590, 420))
    assert {f["name"]: f["depth"] for f in facts}["monolith"] in ("core", "middle")


def test_high_level_defenses_are_known_too():
    found = seen(base_with(("super_wizard_tower", "m1", (500, 420)), ("revenge_tower", "m2", (700, 420)),
                           ("monolith", "m2", (590, 300))), SMALL)
    assert [t.name for t in found] == ["super_wizard_tower", "revenge_tower", "monolith"]


def test_every_target_has_pictures_a_name_and_a_rank():
    library = TemplateLibrary("templates")
    for name, looks in commander.TARGETS.items():
        assert name in commander.TARGET_TEXT and all(name in d for d in commander.DANGER.values())
        assert all(library.has(f"buildings/{folder}") for folder, _ in looks)


def test_an_empty_field_has_no_strong_defenses():
    assert seen(base_with(), BIG) == []


def test_a_side_cut_short_leaves_no_defense_out():
    """Live (21 Dec): few points on the south sides, and the Eagle there was taken for scenery."""
    short = {**EDGES, "sw": [(80, 430), (300, 560)], "se": [(1100, 430), (900, 560)]}
    screen = base_with(("eagle_artillery", "m1", (590, 700)))
    found = commander.find_targets(Vision(TemplateLibrary("templates")), screen, short, (590, 420), BIG, [])
    assert [t.name for t in found] == ["eagle_artillery"]


def test_looking_for_the_strong_defenses_never_takes_long(monkeypatch):
    monkeypatch.setattr(commander, "LOOK_FOR", -1.0)
    assert seen(base_with(("monolith", "m1", (700, 420))), BIG) == []


def test_a_destroyed_defense_is_no_target():
    screen = base_with(("monolith", "m1", (700, 420)))
    target = seen(screen, BIG)[0]
    assert commander.standing(screen, target) and not commander.standing(base_with(), target)


def test_the_side_near_the_worst_defenses_scores_higher():
    near = [commander.Target("monolith", (900, 600), 3.0), commander.Target("inferno_tower", (850, 560), 2.5)]
    share = commander.targets_by_side(near, EDGES, list(EDGES), (590, 420))
    assert max(share, key=share.get) == "se" and share["nw"] < share["se"]
    assert commander.targets_by_side([], EDGES, list(EDGES), (590, 420)) == {}


def test_a_freeze_goes_on_the_strong_defense_by_the_push(make_game, monkeypatch, tmp_path):
    """The Freeze lands on it while it stands; no order ever carries a point."""
    names = [*NAMES[:-1], "freeze_spell"]
    real, spots = commander.Commander.spot, []

    def spot(self, zone, role):
        at = real(self, zone, role)
        if zone == commander.TARGET:
            spots.append(at)
        return at

    monkeypatch.setattr(commander.Commander, "spot", spot)
    monkeypatch.setattr(commander, "standing", lambda screen, target: True)
    monkeypatch.setattr(commander, "NEAR_PUSH", 1.0)
    monkeypatch.setattr(commander, "find_targets", lambda *a: [commander.Target("monolith", (610, 390), 3.0)])
    b = Fought(make_game, monkeypatch, settings(by="scorer"), names=names)
    assert b.all_out() and b.once() and spots and set(spots) == {(610, 390)}


def test_the_queens_healers_go_with_her_only_when_commanding(monkeypatch):
    from farmbot.tasks import walk
    from farmbot.vision import TemplateLibrary

    library = TemplateLibrary("templates")
    assert library.has(walk.HEALER_TOO) and not library.has(T.HEALER_CARD)  # (without the commander: as it was)
    assert "healer" in commander._troop_pictures(library) and "healer" not in roles.pictures(library)


def test_troops_only_the_plan_could_name_still_go_tanks_first(make_game, monkeypatch, tmp_path):
    names = ["archer", "wall_breaker", "yeti", None, None, "rage_spell", "healing_spell"]
    monkeypatch.setattr(commander, "score_plan", _with_waves(commander.score_plan, "tanks_first"))
    b = Fought(make_game, monkeypatch, settings(by="scorer"), names=names, known=("archer", "wall_breaker"))
    assert b.all_out() and b.once() and max(b.times(2)) < min(b.times(0) + b.times(1))


def _with_waves(real, waves):
    def plan(state, menus, known, attack=None):
        return {**real(state, menus, known, attack), "waves": [c.key for c in menus["waves"]].index(waves) + 1}
    return plan


@pytest.mark.parametrize("broken", ["_look", "_send", "_spell", "_hero_names", "_sides", "steps"])
@pytest.mark.parametrize("after", [0, 2])
def test_a_fault_in_the_commander_never_leaves_troops_on_the_bar(make_game, monkeypatch, tmp_path, broken, after):
    real, calls = getattr(commander.Commander, broken), []

    def fails(self, *a):
        calls.append(1)
        if len(calls) > after:
            raise KeyError("a fault")
        return real(self, *a)

    monkeypatch.setattr(commander.Commander, broken, fails)
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    assert calls and b.all_out() and log_lines(tmp_path, "result")


def test_with_no_side_left_the_normal_code_goes_on_at_once(make_game, monkeypatch):
    monkeypatch.setattr(commander.Commander, "_sides", lambda self: [])
    b = Fought(make_game, monkeypatch, settings(by="scorer"))
    assert b.all_out() and b.once() and max(b.times(0) + b.times(1) + b.times(2)) - b.drops[0][2] < 30


QUAKE_BAR = [("troop", 16), ("troop", 10), ("single", 1), ("single", 1), ("spell", 8), ("spell", 2)]
QUAKE_NAMES = ["giant", "archer", None, None, "earthquake_spell", "rage_spell"]


@pytest.mark.parametrize("funnel", ["off", "troops", "heroes"])
def test_earthquakes_and_a_funnel_still_go_first(make_game, monkeypatch, tmp_path, funnel):
    monkeypatch.setattr(attack, "quake_cards", lambda game, spells: [c for c in spells if c.left > 700 and c.left < 830])
    monkeypatch.setattr(attack, "_cards_like", lambda game, spells, name: [])
    planned = commander.planned

    def with_funnel(cfg, plan, mode):
        out = planned(cfg, plan, mode)
        out.attack.funnel, out.attack.quake_aim = funnel, "path"
        return out

    monkeypatch.setattr(commander, "planned", with_funnel)
    b = Fought(make_game, monkeypatch, settings(by="scorer"), bar=QUAKE_BAR, names=QUAKE_NAMES)
    assert b.all_out() and b.once()
    assert max(b.times(4)) < min(b.times(0) + b.times(1))  # the Earthquakes, then the army
    assert min(b.times(5)) > min(b.times(0))
    if funnel == "heroes":
        assert max(b.times(2) + b.times(3)) < min(b.times(0))
    assert log_lines(tmp_path, "order") and log_lines(tmp_path, "result")[0]["failures"] == 0

@pytest.mark.parametrize("ahead", [True, False])
def test_the_first_rage_ahead_is_down_before_the_troops(make_game, monkeypatch, ahead):
    """22 Dec: timed from the drop, the first Rage landed behind Valkyries already on their way in."""
    monkeypatch.setattr(attack, "quake_cards", lambda game, spells: [c for c in spells if 700 < c.left < 830])
    monkeypatch.setattr(attack, "_cards_like", lambda game, spells, name: [])
    cfg = settings(how="off")
    cfg.attack.rage_ahead, cfg.attack.quake_aim = ahead, "path"
    b = Fought(make_game, monkeypatch, cfg, bar=QUAKE_BAR, names=QUAKE_NAMES)
    troops = b.times(0) + b.times(1)
    assert b.all_out() and b.once()
    first = [t for t in b.times(5) if t < min(troops)]
    assert len(first) == (1 if ahead else 0)
    if ahead:
        assert max(b.times(4)) < first[0]  # (the walls are opened before it)
        assert max(b.times(5)) > max(troops)  # the other one follows the troops


@pytest.mark.parametrize("how", ["plan", "full"])
@pytest.mark.parametrize("ahead", [True, False])
def test_the_commander_keeps_rage_ahead_of_the_troops(make_game, monkeypatch, tmp_path, how, ahead):
    """It cast every Rage behind the troops, whatever the setting said."""
    cfg = settings(how=how, by="scorer")
    cfg.attack.rage_ahead = ahead
    b = Fought(make_game, monkeypatch, cfg)
    troops, rages = b.times(0) + b.times(1), sorted(b.times(5))
    assert b.all_out() and b.once() and len(rages) > 1
    assert (rages[0] < min(troops)) is ahead and rages[1] > min(troops)
    assert log_lines(tmp_path, "plan")[0]["used"]["spells"] == ("ahead" if ahead else "with_push")
    if ahead:
        assert min(after - before for before, after in zip(rages[1:], rages[2:])) > 5 if len(rages) > 2 else True


def test_valkyries_get_the_rage_that_won_and_battles_before_can_say_otherwise():
    state, m = menus({"valkyrie": 37}, ["barbarian_king"], {"rage_spell": 2, "healing_spell": 1}, town_hall=15)
    known = commander.knowledge()

    def timing(past):
        data = commander.score_plan({**state, "past": past}, m, known, Config().attack)
        return m["spells"][data["spells"] - 1].key

    went = lambda key, damage, n: [{"strategy": "", "waves": "all", "spells": key, "stars": 1,  # noqa: E731
                                    "damage": damage}] * n
    assert timing([]) == "ahead"
    assert timing(went("ahead", 40, 3) + went("with_push", 60, 3)) == "ahead"  # (six battles say little)
    assert timing(went("ahead", 20, 30) + went("with_push", 100, 30)) == "with_push"
    _, m = menus({"valkyrie": 37}, ["barbarian_king"], {"healing_spell": 1}, town_hall=15)
    assert "ahead" not in [c.key for c in m["spells"]]  # (no Rage brought)


def test_damage_tells_battles_with_the_same_stars_apart():
    assert commander.worth({"stars": 1, "damage": 95}) > commander.worth({"stars": 1, "damage": 45})
    assert commander.worth({"stars": 3, "damage": 100}) == 3 and commander.worth({"stars": 2, "damage": None}) == 2
    assert commander.worth({"stars": None, "damage": 50}) is None


def test_a_hero_walk_goes_first_and_the_army_follows(make_game, monkeypatch, tmp_path):
    from test_walk import _champion_walk

    _champion_walk(monkeypatch, lambda t: 1.0 if t < 4 else 0.5)
    cfg = settings(by="scorer")
    planned = commander.planned

    def walking(cfg, plan, mode):
        out = planned(cfg, plan, mode)
        out.attack.hero_walk, out.attack.walk_time, out.attack.hero_abilities = "champion", 12.0, False
        return out

    monkeypatch.setattr(commander, "planned", walking)
    b = Fought(make_game, monkeypatch, cfg, bar=[("troop", 8), ("troop", 12), ("single", 1), ("spell", 2)],
               names=["giant", "archer", None, "invisibility_spell"])
    assert b.all_out() and b.once()
    assert min(b.times(0)) - b.times(2)[0] >= 11 and log_lines(tmp_path, "result")[0]["failures"] == 0


@pytest.mark.parametrize("shown, green, tapped", [("4x", True, True), ("4x", False, False), ("1x", True, False)])
def test_4x_is_turned_back_only_when_it_shows(make_game, shown, green, tapped):
    from types import SimpleNamespace

    taps = []
    screen = np.zeros((920, 2000, 3), np.uint8)
    screen[380:420, 1860:1940] = (60, 200, 90) if green else (120, 120, 120)
    game, _ = make_game(lambda d: screen, on_tap=lambda x, y: taps.append((x, y)))
    game.refresh()
    game.has = lambda name: name in (T.SPEED, T.SPEED_ON)
    score = {T.SPEED: 0.95 if shown == "1x" else 0.5, T.SPEED_ON: 0.95 if shown == "4x" else 0.5}
    game.find = lambda name, threshold=0.85, region=None: SimpleNamespace(
        x=1900, y=400, w=80, h=40, score=score[name], center=(1900, 400)) if score[name] >= threshold else None
    game.tap_match = lambda m: taps.append((m.x, m.y))
    assert attack.slow_down(game, Config()) is tapped and bool(taps) is tapped
    assert attack.slow_down(game, Config()) is False  # (just tapped: it changes a moment later)


# -- the settings --------------------------------------------------------------
def test_off_asks_nobody_and_plays_the_same(make_game, monkeypatch, tmp_path):
    monkeypatch.setattr(commander, "_begin", lambda *a: pytest.fail("the commander looked"))
    cfg = settings("off")
    off = Fought(make_game, monkeypatch, cfg)
    assert off.all_out() and not log_lines(tmp_path, "plan") and not log_lines(tmp_path, "order")
    [line] = log_lines(tmp_path, "result")  # (how it was fought and went, for training later)
    assert line["commander"] is None and line["army"]["units"] == {"giant": 8, "wall_breaker": 6, "archer": 10}
    monkeypatch.setattr(commander, "begin", lambda *a: None)
    monkeypatch.setattr(commander, "note_bar", lambda *a: None)
    monkeypatch.setattr(commander, "finish", lambda *a: None)
    without = Fought(make_game, monkeypatch, settings("off"))
    assert off.taps == without.taps  # every tap, at the same moment, as with no commander at all


def test_suggest_only_writes_it_down(make_game, monkeypatch, ollama, tmp_path):
    ollama["say"] = follow
    off = Fought(make_game, monkeypatch, settings("off"))
    b = Fought(make_game, monkeypatch, settings("suggest", url=ollama["url"]))
    assert log_lines(tmp_path, "suggestion")[0]["answer"]["waves"] == 2 and not log_lines(tmp_path, "order")
    assert [(c, p) for c, p, _ in b.drops] == [(c, p) for c, p, _ in off.drops]


def test_each_kind_of_battle_has_its_switch():
    cfg = Config()
    assert cfg.ai.commander == "off" and cfg.ai.commander_by == "scorer"
    assert (cfg.ai.commander_war, cfg.ai.commander_ranked, cfg.ai.commander_farming) == (True, True, False)
    cfg.ai.commander = "full"
    assert [commander.wanted(cfg, m) for m in ("war", "ranked", "farming")] == ["full", "full", "off"]
    cfg.ai.commander_farming, cfg.ai.commander_war = True, False
    assert [commander.wanted(cfg, m) for m in ("war", "ranked", "farming")] == ["off", "full", "plan"]
    cfg.attack.league_bonus = True
    assert commander.wanted(cfg, "farming") == "off"
    cfg.ai.commander = "always"
    with pytest.raises(ValueError, match="ai.commander"):
        cfg.validate()


def test_one_farming_plan_serves_several_battles(make_game, monkeypatch, tmp_path):
    cfg = settings(by="scorer")
    cfg.ai.commander_farming = True
    names = ["barbarian", "wall_breaker", "archer", None, None, "rage_spell", "healing_spell"]
    b = Fought(make_game, monkeypatch, cfg, names=names, for_stars=False)
    assert b.all_out() and len(log_lines(tmp_path, "plan")) == 1 and not log_lines(tmp_path, "order")
    assert b.game.farm_plan["left"] == commander.FARM_REUSE - 1
    assert b.game.farm_plan["plan"].strategy == "TH3-6 Farming: Barch"
    b.game.farm_plan["left"] = 1
    for left in (0, commander.FARM_REUSE - 1):  # the last battle it serves, then a new plan
        b.sim.cards = CountingBattle(BAR).cards
        b.drops.clear()
        attack.attack(b.game, cfg)
        assert b.game.farm_plan["left"] == left
    assert len(log_lines(tmp_path, "plan")) == 2


def test_the_settings_are_never_changed(make_game, monkeypatch):
    cfg = settings(by="scorer")
    before = json.dumps(asdict(cfg), default=str)
    Fought(make_game, monkeypatch, cfg)
    assert json.dumps(asdict(cfg), default=str) == before


# -- real screenshots ---
@pytest.mark.parametrize("name, units", [("air_army_bar.png", AIR_TROOPS), *GROUND_TROOPS.items()])
def test_the_troops_on_a_real_bar_are_named(name, units):
    from types import SimpleNamespace

    from farmbot.vision import TemplateLibrary

    screen, library = fixture(name), TemplateLibrary("templates")
    game = SimpleNamespace(vision=SimpleNamespace(library=library))
    army = commander.read_army(game, screen, armybar.find_cards(screen, _bar_860()), {}, Config())
    assert list(army.units) == units and army.unknown == 0
    if name != "ground_army_bar_1.png":
        assert "archer_queen" in army.heroes


# -- what is offered -----------------------------------------------------------
def menus(units, heroes=(), spells=None, town_hall=9, mode="war", unknown=0, **base):
    army = commander.Army(units=units, spells=spells or {}, heroes=list(heroes), unknown=unknown)
    facts = {"sides": {"nw": {"points": 20, "air_defenses": None}}, "footprint": "unknown", "air_defenses": None,
             "ad_layout": "unknown", "castle_side": "unknown", **base}
    state = commander.plan_state(mode, town_hall, army, facts, [])
    return state, commander.plan_menus(state, Config().attack, commander.knowledge())


def test_only_strategies_the_army_can_play_are_offered():
    keys = lambda m: [c.key for c in m["strategy"]]  # noqa: E731
    assert keys(menus({"dragon": 10})[1]) == ["as set", "TH7-9 War: Mass Dragons"]
    assert keys(menus({"dragon": 10}, town_hall=15)[1]) == ["as set"]  # (not at that Town Hall)
    assert keys(menus({}, unknown=3)[1]) == ["as set"]  # cards not told apart are never guessed at
    assert keys(menus({"yeti": 9}, town_hall=16)[1]) == ["as set"]  # no Champion brought
    assert "TH16-19 War: Champion charge Yetis" in keys(menus({"yeti": 9}, ["royal_champion"], town_hall=16)[1])


def test_walks_funnels_and_split_waves_only_when_they_can_be_done():
    _, m = menus({"yeti": None})
    assert [len(m[k]) for k in ("hero_walk", "funnel", "waves", "spells")] == [1, 1, 1, 1]
    _, m = menus({"yeti": 8, "healer": 4, "archer": 6}, ["archer_queen"], {"earthquake_spell": 4})
    assert [c.key for c in m["hero_walk"]] == ["off", "queen"]
    assert [c.key for c in m["funnel"]] == ["off", "troops", "heroes"]
    assert [c.key for c in m["waves"]] == ["all", "tanks_first", "roles", "halves", "reserve"]


def test_what_isnt_known_is_said_to_be_unknown():
    state, m = menus({"giant": None}, unknown=2, town_hall=None)
    text = commander.plan_text(state, m, commander.knowledge())
    assert "Town Hall: unknown" in text and "giant x unknown" in text and "2 card(s) unknown" in text
    assert "Air Defenses found: unknown" in text


def test_every_strategy_the_knowledge_names_exists_and_every_source_too():
    data = json.loads(commander.KNOWLEDGE.read_text(encoding="utf-8"))
    for entry in data["armies"]:
        assert entry["strategy"] in ("", "TH* Farming: Barch") or strategies.named(entry["strategy"]), entry["name"]
        assert entry["sources"] and set(entry["sources"]) <= set(data["sources"])
        assert entry["mode"] == "farming" or entry["prefer"]["waves"] in commander.WAVE_TEXT
        assert entry["mode"] == "farming" or entry["prefer"]["spells"] in commander.SPELL_SHIFT
    assert all(s["date"] for s in data["sources"].values())
    assert commander.knowledge(commander.KNOWLEDGE.with_name("not there.json")) == []


def test_a_freeze_never_goes_where_the_army_stands():
    assert commander.ENTRY not in commander.SPELLS[roles.FREEZE][0] + commander.SPELLS[roles.ICE][0]


# -- the hand-made cases (tests/compare_commanders.py runs Ollama models over them too) --
def test_the_cases_are_sound():
    import commander_cases as cases

    assert len(cases.PLANS) + len(cases.ORDERS) >= 40
    assert len({c["name"] for c in cases.PLANS + cases.ORDERS}) == len(cases.PLANS) + len(cases.ORDERS)
    for c in cases.PLANS:
        for part, keys in [*c["good"].items(), *c["bad"].items()]:
            offered = {o.key for o in c["menus"][part]}
            assert set(c["good"].get(part, [])) & offered or part not in c["good"], c["name"]
            assert not set(keys) & set(c["bad"].get(part, [])) or keys is c["bad"][part], c["name"]
        assert "case" not in commander.plan_text(c["state"], c["menus"], commander.knowledge())
    for c in cases.ORDERS:
        offered = {o["key"] for o in c["options"]}
        assert c["good"] and set(c["good"]) <= offered and set(c["bad"]) <= offered, c["name"]
        assert not set(c["good"]) & set(c["bad"])
        assert "Orders possible now:" in commander.order_text(c["state"], c["options"])


def test_the_rules_do_well_on_the_cases_and_make_no_mistakes():
    import compare_commanders as compare

    plans, orders, _, wrong, notes = compare.run(commander.Scorer(commander.knowledge()))
    assert all(r[0] for r in plans + orders), notes
    assert not any(r[1] for r in plans + orders) and not any(wrong.values())
    assert max(r[2] for r in plans + orders) < 0.5  # at once


# -- battles before ------------------------------------------------------------
OLD = ["time", "mode", "stars", "damage", "push", "army", "note"]


def test_an_old_star_log_is_brought_up_to_date_with_its_lines_kept(tmp_path):
    from test_starlog import _game

    target = tmp_path / starlog.NAME
    with target.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([OLD, ["2026-11-20T10:00:00", "war", "2", "71", "nw", "air", "base 3, by hand"]])
    game = _game(push=["ne"], units=["dragon"], town_hall=9,
                 commander={"strategy": "as set", "waves": "all", "by": "scorer", "spells": "late"})
    starlog.record(game, Config(), "war", note="base 4")
    starlog.record(game, Config(), "ranked")
    with target.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["note"] for r in rows] == ["base 3, by hand", "base 4", ""] and rows[0]["damage"] == "71"
    assert rows[0]["units"] == "" and rows[1]["units"] == "dragon" and rows[1]["commander"] == "scorer"
    assert not any(None in r for r in rows) and set(starlog.FIELDS) <= set(rows[0])
    assert [p.name for p in tmp_path.glob("*.new")] == []


def test_similar_battles_are_found_and_count(tmp_path):
    with (tmp_path / starlog.NAME).open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, starlog.FIELDS)
        w.writeheader()
        for units, level, stars, waves in (("dragon", 9, 3, "halves"),) * 6 + (("dragon", 9, 1, "all"),) * 6 + (
                ("giant+archer", 9, 0, "halves"), ("dragon", 14, 0, "halves")):
            w.writerow({"units": units, "town_hall": level, "stars": stars, "damage": 25 + 25 * stars, "waves": waves})
    army = commander.Army(units={"dragon": 10})
    past = commander.similar(Config(), army, 9)
    assert len(past) == 12
    state, m = menus({"dragon": 10})
    pick = lambda p: m["waves"][commander.score_plan({**state, "past": p}, m, commander.knowledge(),  # noqa: E731
                                                     Config().attack)["waves"] - 1].key
    assert pick([]) == "all" and pick(past) == "halves"


def test_an_old_result_isnt_taken_for_this_battles(make_game, monkeypatch, tmp_path):
    game, _ = make_game(lambda d: np.zeros((920, 2000, 3), np.uint8))
    game.last_result = before = Result(3, 100)
    commander.finish(game, Config(), "war", None, before, None)
    game.last_result = Result(1, 55)
    commander.finish(game, Config(), "war", None, before, None)
    assert [r["stars"] for r in log_lines(tmp_path, "result")] == [None, 1]


def test_a_model_can_only_answer_with_numbers_on_its_lists(monkeypatch):
    asked = []

    def chat(base, model, messages, timeout, json_answer=False, context=0, temperature=0.1):
        asked.append(json_answer)
        return '{"order": 1, "why": ""}'

    monkeypatch.setattr(ai, "chat", chat)
    monkeypatch.setattr(ai, "pick_model", lambda base, model, **k: "m")
    monkeypatch.setattr(commander, "start_thread", lambda work: work())
    cfg = Config()
    cfg.ai.enabled, cfg.ai.commander, cfg.ai.commander_by, cfg.ai.commander_ranked = True, "full", "ollama", True
    commander.warm(cfg, "ranked")
    assert asked[0]["properties"]["order"]["enum"] == [1]
    by = commander.Ollama([], "", "m")
    by._ask("", "", {"strategy": 3, "side": 2}, 5)
    assert asked[1]["properties"]["strategy"]["enum"] == [1, 2, 3] and asked[1]["required"] == ["strategy", "side", "why"]


def test_lightning_goes_on_the_core_not_on_an_air_defense():
    """Live (24 Dec, 150 battles with an air army): on the nearest Air Defense it did 7 points less damage."""
    head = object.__new__(commander.Commander)
    head.f = SimpleNamespace(castle=None, air_defense=(500, 300), zap_at=lambda: None)
    head._target = lambda: None
    head._role = lambda card: roles.ZAP
    assert head._zones(None)[0] == commander.CORE
    head.f.castle = (600, 350)  # (the castle's troops first, as before)
    assert head._zones(None)[0] == commander.CASTLE
    head.f.zap_at = lambda: (420, 280)  # (what the player picked before all of it)
    head.f.view = lambda: ({}, {}, (600, 400), None, None)
    assert head._zones(None) == [commander.PICKED] and head.spot(commander.PICKED, roles.ZAP) == (420, 280)
    head._role = lambda card: roles.POISON
    assert commander.PICKED not in head._zones(None)  # Lightning only


@pytest.mark.parametrize("heroes, units, walks", [
    (["royal_champion"], {"yeti": 8, "healer": 4}, "champion"),
    (["archer_queen"], {"yeti": 8, "healer": 4}, "queen"),
    (["barbarian_king"], {"yeti": 8, "healer": 4}, "off"),
])
def test_a_walk_whose_hero_is_missing_goes_to_the_other_one(heroes, units, walks):
    state, m = menus(units, heroes, town_hall=None)
    cfg = Config()
    cfg.attack.hero_walk = "queen"
    m["strategy"] = m["strategy"][:1]  # (as set: a Queen walk)
    plan = commander.read_plan(commander.score_plan(state, m, commander.knowledge(), cfg.attack), m, "scorer")
    assert plan.hero_walk == walks


def test_a_missing_walker_is_said_once(caplog):
    _, m = menus({"yeti": 8, "healer": 4}, ["barbarian_king"])
    cfg = Config()
    cfg.attack.hero_walk = "queen"
    caplog.set_level("INFO")
    plan = commander.Plan(strategy="", side="ne", waves="all", hero_walk="off", funnel="off", spells="with_push")
    commander.say_walk(cfg.attack, plan, m)
    assert len(caplog.records) == 1 and "Archer Queen walk" in caplog.text and "no walk" in caplog.text
    caplog.clear()
    commander.say_walk(cfg.attack, replace(plan, hero_walk="champion"), m)
    assert "the Royal Champion walks instead" in caplog.text
    caplog.clear()
    cfg.attack.hero_walk = "off"
    commander.say_walk(cfg.attack, plan, m)
    assert not caplog.records


def test_heroes_refused_all_along_the_front_move_the_push_before_the_troops(make_game):
    """A ground army's heroes lead: with every one refused, the plan's side changes, once, before the first wave."""
    battle = CountingBattle([("troop", 8), ("single", 1)], Rect(0, 0, 1, 1))  # (every spot refused)
    game, _ = make_game(lambda d: battle_on(base_screen(), battle), on_tap=battle.tap)
    head = commander.Commander(game, Config(), commander.WAR, commander.Scorer([]), live=True)
    head.plan = commander.Plan(strategy="", side="ne", waves="all", hero_walk="off", funnel="off", spells="with_push")
    hero = next(c for c in attack._bar_cards(game, Config()) if c.kind == "single")
    edges = {s: [(600, 300), (640, 320)] for s in ("ne", "nw", "se", "sw")}
    asked = []

    def other_front():
        asked.append(1)
        head.plan = replace(head.plan, side="nw")
        return True

    points = attack.cycle_points(edges, ["ne"])
    head.f = commander.Field([], [hero], [], {}, {}, view=lambda: (edges, edges, (700, 450), points, points),
                             other_front=other_front)
    head.heroes_left, head.hero_tries, head.placed, head.tries = [hero], 0, 0, 0
    head.troops_at = head.heroes_at = None
    head.refused, head.placed_at = set(), {}
    assert head._heroes({"side": "ne"}) is False
    assert asked == [1] and head.plan.side == "nw" and head.refused == {"ne"}
    assert head.heroes_left == [hero] and head.hero_tries == 0 and head.tries == 0  # sent again, from there


@pytest.mark.parametrize("how", ["plan", "full"])
def test_heroes_and_spells_go_down_with_no_troops_left(make_game, monkeypatch, tmp_path, how):
    """A battle taken up again after an error, its troops all out: they waited for troops until it ended."""
    ends = Fought.over

    def over(self):
        self.began_at = getattr(self, "began_at", None) or self.game.clock()
        return self.game.clock() - self.began_at > 170 or ends(self)

    monkeypatch.setattr(Fought, "over", over)
    battle = Fought(make_game, monkeypatch, settings(how, by="scorer"), bar=[(k, n) for k, n in BAR if k != "troop"],
                    names=[None, None, "rage_spell", "healing_spell"])
    assert battle.all_out()
