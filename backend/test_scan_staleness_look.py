"""The sweep must not spend every cycle on the same WAIT slot.

The freeze the reviewer found: the scheduler ranked slots by the newest candle judged, and a
slot that returned WAIT never writes a candle timestamp. So it stayed the stalest, was picked
again, returned WAIT again, and the sweep stopped at cursor 21 of 172 for 48 cycles while the
only paths that write a timestamp were paths that frozen slot never reached.
"""
import scan_scheduler


PAIRS = [("BTCUSD", "1m"), ("EURUSD", "1m"), ("XAUUSD", "1m")]
NOW = 1_800_000_000
# Ten intervals old: every slot is due, which is the state the frozen sweep was in - a new
# closed candle every minute, a strategy vote that never came, and a candle map never written.
STALE_CANDLE = NOW - 600


def _key(pair):
    return scan_scheduler.slot_key(*pair)


def test_a_slot_that_returned_wait_is_not_picked_again_until_the_others_are_looked_at():
    candles = {_key(pair): STALE_CANDLE for pair in PAIRS}
    looked: dict[str, int] = {}
    picked = []
    for step in range(len(PAIRS)):
        choice = scan_scheduler.next_slot(PAIRS, candles, NOW, last_looked=looked)
        assert choice["due"] is True
        slot = (choice["instrument"], choice["timeframe"])
        picked.append(slot)
        # The cycle ran and returned WAIT: it looked, and no new candle was judged.
        looked[_key(slot)] = NOW + step
    assert len(set(picked)) == len(PAIRS), f"a slot was picked twice before the others: {picked}"


def test_looking_at_a_slot_is_what_moves_it_back_in_the_queue():
    candles = {_key(pair): STALE_CANDLE for pair in PAIRS}
    first = scan_scheduler.next_slot(PAIRS, candles, NOW)
    slot = (first["instrument"], first["timeframe"])
    # Before the look is recorded the same slot is still the stalest, which is the bug.
    assert scan_scheduler.next_slot(PAIRS, candles, NOW)["instrument"] == first["instrument"]
    looked = {_key(slot): NOW}
    again = scan_scheduler.next_slot(PAIRS, candles, NOW + 1, last_looked=looked)
    assert (again["instrument"], again["timeframe"]) != slot


def test_a_slot_with_no_new_candle_is_still_not_due():
    candles = {_key(pair): NOW for pair in PAIRS}
    choice = scan_scheduler.next_slot(PAIRS, candles, NOW, last_looked={})
    assert choice.get("due") is False


def test_a_stale_feed_slot_does_not_take_the_next_cycle_too():
    """The reviewer's case: two slots, the first with a dead feed, both returning WAIT."""
    pairs = [("BTCUSD", "1m"), ("EURUSD", "1m")]
    candles = {_key(pairs[0]): STALE_CANDLE, _key(pairs[1]): STALE_CANDLE}
    looked: dict[str, int] = {}
    first = scan_scheduler.next_slot(pairs, candles, NOW, last_looked=looked)
    assert (first["instrument"], first["timeframe"]) == pairs[0]
    looked[_key(pairs[0])] = NOW          # it was looked at and the feed was stale
    second = scan_scheduler.next_slot(pairs, candles, NOW + 1, last_looked=looked)
    assert (second["instrument"], second["timeframe"]) == pairs[1]
