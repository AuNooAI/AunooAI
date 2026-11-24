from app.services import market_claim_publication as claim

def test_same_occurrence_cannot_survive_as_two_group_heads():
    cards = [{"event_id": name, "date": f"2026-11-0{index}",
              "headline_uri": f"https://publisher.example/{name}"}
             for index, name in enumerate(("first", "recap", "roundup", "unrelated"), 1)]
    excerpts = {card["headline_uri"]: card["event_id"] for card in cards}
    keys = {card["event_id"]: claim.version(card["event_id"]) for card in cards}
    def approval(left, right):
        return claim.RepeatApproval(
            left["event_id"], right["event_id"],
            claim.version((keys[left["event_id"]], claim.version(excerpts[left["headline_uri"]]))),
            claim.version((keys[right["event_id"]], claim.version(excerpts[right["headline_uri"]]))),
        )
    conflicts = []
    groups = claim._eligible_duplicates(
        cards, [approval(cards[0], cards[1]), approval(cards[0], cards[2])], keys, excerpts, conflicts=conflicts)
    assert [[card["event_id"] for card in group] for group in groups] == [
        ["first", "recap"], ["unrelated"]]
    assert [card["event_id"] for card in conflicts] == ["roundup"]

