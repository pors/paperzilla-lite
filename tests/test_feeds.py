import sys
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

import pytest
from bs4 import BeautifulSoup
from starlette.testclient import TestClient

from paperzilla_lite import cli, feeds
from paperzilla_lite.server import create_app

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "https://arxiv.org/abs/"


@pytest.fixture
def web(store, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            # Already December 18 in Athens, still December 17 in UTC.
            return cls(2026, 12, 17, 23, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(feeds, "datetime", Clock)
    store.put(password="test-password-hash")
    with TestClient(create_app(store, background=False), base_url=store.cfg.origin) as client:
        yield client


@pytest.fixture
def command(store, monkeypatch, capsys):
    monkeypatch.setattr(cli.Settings, "load", lambda: store.cfg)
    monkeypatch.setattr(cli.os, "umask", lambda mask: None)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["paperzilla-lite", *args])
        cli.main()
        return capsys.readouterr().out

    return run


def links(command, action="create"):
    output = command("feed", action)
    return [word for word in output.split() if word.startswith("https://")]


def test_private_links_and_revocation(store, web, command):
    assert web.get("/feed.atom?token=wrong").status_code == 404
    atom, rss = links(command)
    token = atom.split("token=")[1]
    assert token not in str(store.get("feed"))
    assert web.get("/feed.atom").status_code == web.get("/feed.rss?token=wrong").status_code == 404
    assert web.get(atom + "&token=bad").status_code == 404
    assert web.get(atom, headers={"Host": "another.example"}).status_code == 400
    assert web.post(rss).status_code == 405
    assert web.post("/mcp", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    with pytest.raises(SystemExit, match="feed rotate"):
        links(command)

    empty = web.get(atom)
    assert empty.status_code == web.head(rss).status_code == 200
    root = ET.fromstring(empty.content)
    assert root.findtext(ATOM + "updated") and not root.findall(ATOM + "entry")
    assert not ET.fromstring(web.get(rss).content).findall("./channel/item")
    assert token not in empty.text + str(empty.headers)
    assert empty.headers["cache-control"] == "private, no-cache"
    assert empty.headers["referrer-policy"] == "no-referrer"
    conditional = {"If-None-Match": '"other", W/' + empty.headers["etag"]}
    assert web.get(atom, headers=conditional).status_code == 304

    new_atom, new_rss = links(command, "rotate")
    assert web.get(atom, headers=conditional).status_code == web.get(rss).status_code == 404
    assert web.get(new_atom).content == empty.content
    assert web.get(new_rss).status_code == 200
    command("feed", "disable")
    assert web.get(new_atom).status_code == web.get(new_rss).status_code == 404
    assert store.get("password") == "test-password-hash"


def test_owner_reset_disables_feeds(store, command, monkeypatch):
    with pytest.raises(SystemExit, match="setup"):
        links(command)
    store.put(password="existing")
    links(command)

    async def verified(cfg):
        pass

    monkeypatch.setattr(cli, "check", verified)
    monkeypatch.setattr(cli, "new_password", lambda: "replacement")
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    command("setup")
    assert store.get("feed")
    command("setup", "--reset-password")
    assert store.get("password") == "replacement" and not store.get("feed")


def test_formats_share_safe_entries_and_validate_cache(store, profile, paper, web, command):
    atom, rss = links(command)
    empty = web.get(atom)
    store.save(profile)
    revision = profile.revision(store.cfg)
    with store.db(True) as db:
        db.execute(
            "UPDATE papers SET title=?,authors=?,abstract=?",
            ("α < β & γ", "A & B", "x < y & <img src='unsafe'>"),
        )
        db.execute(
            "INSERT INTO decisions VALUES(?,?,2,?,?)",
            (paper, revision, "hidden interest", "unverified reason"),
        )
        db.execute(
            "INSERT INTO checks VALUES(?,?,'uncertain','html',NULL,?)",
            (paper, revision, "Measured\x00 <script>alert(1)</script>"),
        )

    a = web.get(atom, headers={"If-None-Match": empty.headers["etag"]})
    r = web.get(rss)
    assert a.status_code == r.status_code == 200
    assert a.headers["content-type"] == "application/atom+xml"
    assert r.headers["content-type"] == "application/rss+xml"
    assert a.headers["etag"] != r.headers["etag"]
    assert web.get(atom, headers={"If-None-Match": a.headers["etag"]}).status_code == 304
    for response in (a, r):
        for secret in (
            atom.split("token=")[1],
            store.cfg.key,
            store.get("password"),
            profile.brief,
            profile.interests[0],
            "hidden interest",
            "unverified reason",
        ):
            assert secret not in response.text

    entry = ET.fromstring(a.content).find(ATOM + "entry")
    item = ET.fromstring(r.content).find("./channel/item")
    assert item.findtext("title") == entry.findtext(ATOM + "title") == "α < β & γ"
    assert entry.find(ATOM + "link").get("href") == item.findtext("link") == ARXIV + paper
    assert item.findtext("guid") == entry.findtext(ATOM + "id") == ARXIV + paper
    assert item.findtext("{*}creator") == entry.findtext("{*}author/{*}name") == "A & B"
    date = datetime(2026, 12, 17, 22, tzinfo=UTC)
    assert parsedate_to_datetime(item.findtext("pubDate")) == date
    assert datetime.fromisoformat(entry.findtext(ATOM + "updated")) == date
    assert item.findtext("description") == entry.findtext(ATOM + "summary")
    html = BeautifulSoup(item.findtext("description"), "html.parser")
    assert not html.find(["img", "script"])
    assert "Measured <script>" in html.text and "x < y & <img" in html.text


def test_feed_follows_brief_filters_and_order(store, profile, web, command):
    atom, rss = links(command)
    store.save(profile)
    revision = profile.revision(store.cfg)
    with store.db(True) as db:

        def insert(i, tier=2, edition="2026-12-18", subjects="cs.SE", rev=revision, withdrawn=0):
            key = f"2612.{i:05d}v1"
            db.execute(
                "INSERT INTO papers VALUES(?, 'Title','Author','Abstract',?,?,?,?)",
                (key, subjects, edition, edition, withdrawn),
            )
            if tier is not None:
                db.execute(
                    "INSERT INTO decisions VALUES(?,?,?,'Interest','Reason')", (key, rev, tier)
                )
            db.execute("INSERT INTO rankings VALUES(?,?,'pool',NULL,NULL,?)", (key, rev, i / 1000))

        insert(1)
        insert(2, subjects="math.CO cs.AI")
        insert(3, tier=1)
        insert(4, edition="2026-11-19")
        insert(5, edition="2026-11-18")
        insert(6, edition="2026-12-19")
        insert(7, withdrawn=1)
        insert(8, subjects="math.CO")
        insert(9, rev="old")
        insert(10, tier=-1)
        insert(11, tier=0)
        insert(12, tier=None)

    def items():
        a = ET.fromstring(web.get(atom).content)
        r = ET.fromstring(web.get(rss).content)
        urls = [e.text for e in a.findall("{*}entry/{*}id")]
        assert urls == [e.text for e in r.findall("channel/item/guid")]
        return urls

    assert items() == [ARXIV + f"2612.{i:05d}v1" for i in [2, 1, 4]]
    store.save(profile.model_copy(update={"adjacent": True}))
    expected = [p["url"] for p in store.listing("2026-12-18")["papers"]]
    assert len(expected) == 3
    assert items() == expected + [ARXIV + "2612.00004v1"]
    store.save(profile.model_copy(update={"interests": ["a new topic"]}))
    assert items() == []


def test_feed_limit_applies_after_subject_filtering(store, profile, web, command):
    atom, _ = links(command)
    store.save(profile)
    with store.db(True) as db:
        db.executemany(
            """INSERT INTO papers VALUES(?, 'Title','Author','Abstract',?,
                '2026-12-17','2026-12-18',0)""",
            [(f"2612.{i:05d}v1", "math.CO" if i < 10 else "cs.SE") for i in range(120)],
        )
        db.execute(
            "INSERT INTO decisions SELECT id,?,2,'Interest','Reason' FROM papers",
            (profile.revision(store.cfg),),
        )
    root = ET.fromstring(web.get(atom).content)
    ids = [e.text for e in root.findall("{*}entry/{*}id")]
    assert ids == [ARXIV + f"2612.{i:05d}v1" for i in range(10, 110)]
