from app.zello.base import parse_locations
from app.zello.mock import MockZelloClient


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


async def test_mock_produces_zello_format_and_moves() -> None:
    clk = Clock(1_700_000_000.0)
    m = MockZelloClient(n_searchers=6, clock=clk)
    clk.t += 120
    raw = m.raw_location_get()
    assert raw["code"] == "200" and raw["returned"] == len(raw["locations"]) > 0
    keys = {"username", "displayName", "latitude", "longitude", "speed", "heading", "altitude",
            "batteryLevel", "accuracy", "status", "lastReport", "lastReportDelay"}
    assert keys <= set(raw["locations"][0])
    first = {l.username: (l.latitude, l.longitude) for l in parse_locations(raw)}
    for l in parse_locations(raw):
        assert abs(l.latitude - 47.65) < 0.01 and abs(l.longitude - 19.28) < 0.02
    clk.t += 600
    later = {l.username: (l.latitude, l.longitude) for l in await m.get_locations()}
    moved = [u for u in first if u in later and first[u] != later[u]]
    assert len(moved) >= 4


async def test_mock_history_consistent_with_polling() -> None:
    clk = Clock(1_700_000_000.0)
    m = MockZelloClient(n_searchers=3, clock=clk)
    clk.t += 900
    now = {l.username: l for l in await m.get_locations()}
    user = "kovacs.peter"
    hist = await m.get_user_history(user, 1_700_000_000, int(clk.t))
    assert len(hist) > 10
    last = max(hist, key=lambda h: h.last_report)
    assert last.last_report == now[user].last_report
    assert (last.latitude, last.longitude) == (now[user].latitude, now[user].longitude)
