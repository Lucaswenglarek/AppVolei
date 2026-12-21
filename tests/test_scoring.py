import pytest

from beach_referee.scoring import Match, MatchError, MatchRules


def play(m: Match, seq: str):
    for t in seq:
        m.award_point(t)  # type: ignore[arg-type]


def test_set_to_21_requires_two_point_lead():
    m = Match()
    play(m, "A" * 20 + "B" * 20)
    play(m, "A")
    assert m.state()["current_set"] == 1  # 21-20 não fecha
    play(m, "A")
    s = m.state()
    assert s["sets"][0]["winner"] == "A"
    assert s["sets"][0]["a"] == 22 and s["sets"][0]["b"] == 20
    assert s["current_set"] == 2
    assert s["score"] == {"A": 0, "B": 0}


def test_match_best_of_three_with_deciding_set_to_15():
    m = Match()
    play(m, "A" * 21)  # set 1 A
    play(m, "B" * 21)  # set 2 B
    s = m.state()
    assert s["current_set"] == 3 and s["sets"][2]["target"] == 15
    play(m, "B" * 14)
    assert m.state()["match_point"] and m.state()["set_point"] == "B"
    play(m, "B")
    s = m.state()
    assert s["winner"] == "B" and s["status"] == "finished"
    assert s["sets_won"] == {"A": 1, "B": 2}
    with pytest.raises(MatchError):
        m.award_point("A")


def test_side_switch_every_7_and_5_in_deciding_set():
    m = Match(team_a_side="left")
    play(m, "AAAABBB")  # 7 pontos
    s = m.state()
    assert s["side_switch_now"] and s["sides"]["A"] == "right"
    play(m, "A")
    assert not m.state()["side_switch_now"]
    play(m, "BBBBBB")  # total 14
    s = m.state()
    assert s["side_switch_now"] and s["sides"]["A"] == "left"

    m2 = Match(rules=MatchRules())
    play(m2, "A" * 21 + "B" * 21)
    play(m2, "AABBA")  # 5 pontos no set decisivo
    assert m2.state()["side_switch_now"]


def test_server_follows_rally_winner_and_alternates_per_set():
    m = Match(first_server="A")
    assert m.state()["server"] == "A"
    play(m, "B")
    assert m.state()["server"] == "B"
    play(m, "A" * 21)
    # set 2 começa com o saque da outra equipe
    assert m.state()["server"] == "B"


def test_undo_and_correct_recompute_score():
    m = Match()
    play(m, "AAB")
    m.undo_last()
    assert m.state()["score"] == {"A": 2, "B": 0}
    first = m.events[0]
    m.correct_point(first.id, "B")
    s = m.state()
    assert s["score"] == {"A": 1, "B": 1}
    assert m.events[0].original_team == "A"
    m.correct_point(first.id, None)
    assert m.state()["score"] == {"A": 1, "B": 0}


def test_correction_can_reopen_finished_match():
    m = Match(rules=MatchRules(sets_to_win=1, points_per_set=3, points_deciding_set=3))
    play(m, "AAA")
    assert m.is_finished
    m.correct_point(m.events[-1].id, "B")
    assert not m.is_finished
    assert m.state()["score"] == {"A": 2, "B": 1}


def test_duplicate_event_id_is_ignored():
    m = Match()
    assert m.award_point("A", event_id="contact-1") is not None
    assert m.award_point("A", event_id="contact-1") is None
    assert m.state()["score"]["A"] == 1
    assert m.submit_decision("A", 0.99, "dentro", "contact-1") == "duplicate"


def test_low_confidence_goes_to_review_not_scoreboard():
    m = Match(review_threshold=0.85)
    assert m.submit_decision("A", 0.6, "bola perto da linha", "c1") == "review"
    assert m.state()["score"]["A"] == 0
    assert len(m.state()["pending_reviews"]) == 1
    m.resolve_review("c1", "B")
    s = m.state()
    assert s["score"]["B"] == 1 and not s["pending_reviews"]
    assert s["points"][0]["source"] == "review"
    assert m.submit_decision("A", 0.95, "dentro", "c2") == "awarded"
    assert m.state()["score"]["A"] == 1


def test_undetermined_team_goes_to_review():
    m = Match()
    assert m.submit_decision(None, 0.99, "sem lado definido", "c9") == "review"


def test_pause_blocks_points():
    m = Match()
    m.pause()
    with pytest.raises(MatchError):
        m.award_point("A")
    m.resume()
    m.award_point("A")
    assert m.state()["score"]["A"] == 1


def test_manual_end_and_swap_sides():
    m = Match(team_a_side="left")
    m.swap_sides()
    assert m.state()["sides"] == {"A": "right", "B": "left"}
    m.end()
    assert m.status == "finished"


def test_point_cap():
    r = MatchRules(sets_to_win=1, points_per_set=21, points_deciding_set=21, point_cap=23)
    m = Match(rules=r)
    play(m, "AB" * 22)  # 22-22
    play(m, "A")  # 23-22 com teto 23
    assert m.state()["winner"] == "A"


def test_serialization_roundtrip_preserves_state():
    m = Match("Brasil", "Noruega")
    play(m, "AABAB")
    m.submit_decision("A", 0.5, "duvidoso", "c1")
    m.correct_point(m.events[1].id, "B")
    again = Match.from_dict(m.to_dict())
    s1, s2 = m.state(), again.state()
    for key in ("score", "sets", "server", "sides", "pending_reviews", "team_a"):
        assert s1[key] == s2[key]
    assert again.submit_decision("A", 0.99, "x", "c1") == "duplicate"


def test_invalid_rules():
    with pytest.raises(ValueError):
        MatchRules(win_by=0)
    with pytest.raises(ValueError):
        MatchRules(point_cap=10)
