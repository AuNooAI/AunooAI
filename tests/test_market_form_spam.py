"""The bot check on the public market forms (market_contact.spam_reason):
the 8 Nov 2026 bot's posts are held, ordinary posts are not."""

from app.services import market_contact as mc

OK = dict(honeypot="", elapsed_ms=12_000)


def test_the_8_nov_bot_is_held_for_its_note():
    # the tip it sent to aisocnews.com, word for word
    assert mc.spam_reason(**OK, email="bgt.a.mu.c.c@gmail.com",
                          texts=[("note", "cjTDXTndgroJTAVPiGOGBFAr")]) == "note is a random string"


def test_the_dotted_gmail_address_is_held_on_its_own():
    assert mc.spam_reason(**OK, email="bgt.a.mu.c.c@gmail.com", texts=[("note", None)]) == "dotted gmail address"
    assert mc.spam_reason(**OK, email="r.ib.i.l.i.d.o.d.9.4@gmail.com", texts=[]) == "dotted gmail address"
    assert mc.spam_reason(**OK, email="jane.doe@gmail.com", texts=[]) is None


def test_honeypot_and_timing():
    assert mc.spam_reason(honeypot="x", elapsed_ms=12_000, email=None, texts=[]) == "honeypot field filled"
    assert mc.spam_reason(honeypot="", elapsed_ms=None, email=None, texts=[]) == "posted without loading the form"
    assert mc.spam_reason(honeypot="", elapsed_ms=900, email=None, texts=[]).startswith("submitted 0.9s")
    assert mc.spam_reason(honeypot=None, elapsed_ms=4_000, email=None, texts=[]) is None


def test_real_names_and_words_pass():
    for v in ("Oliver Rochford", "McDonald", "LinkedIn iPhone", "Stellar Cyber Positioned Among Top Two",
              "Artemis was named to the Cyber 60", "kalman@artemissecurity.com", "SOCNova", "VP of Security Operations"):
        assert not mc.looks_random(v), v
    assert mc.spam_reason(**OK, email="kalman@artemissecurity.com",
                          texts=[("name", "Kalman"), ("title", "CEO"), ("note", "Artemis won the award")]) is None


def test_random_strings_are_caught():
    for v in ("EhBnYpEYNVuykvmCH", "fdzTGKSPskwCzbXTwOUpP", "Hbnxdojai LLC fdzTGKSPskwCzbXTwOUpP", "a1b2c3d4e5f6g7h8"):
        assert mc.looks_random(v), v
    # the sign-up names alone slip through: six letters, one case change
    assert not mc.looks_random("Imuymn")


def test_tor_exits_from_the_shared_file(tmp_path, monkeypatch):
    f = tmp_path / "tor_exits.txt"
    f.write_text("23.129.64.148\n204.8.96.146\n37.228.129.162\n")
    monkeypatch.setattr(mc, "TOR_EXITS_FILE", str(f))
    monkeypatch.setattr(mc, "_tor_cache", {"mtime": None, "checked": 0.0, "ips": frozenset()})
    # the 8 Nov 2026 tip, from its real address, with every other field innocent
    assert mc.spam_reason(**OK, email="editor@example.com", ip="37.228.129.162",
                          texts=[("note", "Stellar Cyber named a leader")]) == "Tor exit address"
    assert mc.spam_reason(**OK, email="editor@example.com", ip="5.9.100.178", texts=[]) is None
    assert not mc.is_tor_exit(None)
    # a missing file switches the rule off instead of holding everyone
    monkeypatch.setattr(mc, "TOR_EXITS_FILE", str(tmp_path / "missing.txt"))
    monkeypatch.setattr(mc, "_tor_cache", {"mtime": None, "checked": 0.0, "ips": frozenset()})
    assert not mc.is_tor_exit("37.228.129.162")
