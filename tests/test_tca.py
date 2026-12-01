import pytest
from executrace.analytics.tca import Fill, calculate_pretrade_estimate, calculate_tca


def run(side, fills, target=100, decision=10, arrival=10, evaluation=10):
    return calculate_tca(side=side, target_qty=target, decision_price=decision,
                         arrival_price=arrival, evaluation_price=evaluation,
                         fills=fills)


def test_buy_adverse():
    assert run("BUY", [Fill(10.1, 100)]).implementation_shortfall == pytest.approx(10)


def test_sell_adverse():
    assert run("SELL", [Fill(9.9, 100)]).implementation_shortfall == pytest.approx(10)


def test_opportunity_cost():
    r = run("BUY", [Fill(10, 40)], evaluation=11)
    assert r.opportunity_cost == pytest.approx(60)
    assert r.fill_rate_pct == pytest.approx(40)


def test_no_fills():
    r = run("BUY", [], evaluation=11)
    assert r.executed_qty == 0
    assert r.execution_cost == 0
    assert r.opportunity_cost == pytest.approx(100)
    assert r.average_execution_price is None


def test_fees_included():
    assert run("BUY", [Fill(10, 100, fees=5)]).implementation_shortfall == pytest.approx(5)


def test_overfill_rejected():
    with pytest.raises(ValueError):
        run("BUY", [Fill(10, 101)])


def test_decomposition_reconciles():
    r = run("BUY", [Fill(10.3, 60, fees=2)], arrival=10.2, evaluation=10.5)
    assert r.implementation_shortfall == pytest.approx(
        r.delay_cost + r.execution_cost + r.opportunity_cost + r.explicit_cost
    )


def test_recommendations_for_no_fill():
    r = run("BUY", [], target=100, decision=10, arrival=10, evaluation=11)
    d = r.to_dict()
    assert d["recommendations"]
    assert "không có fill" in d["recommendations"][0]["reason"].lower()


def test_recommendations_flag_adverse_buy_execution():
    r = run("BUY", [Fill(10.5, 100)], target=100, decision=10, arrival=10, evaluation=10)
    d = r.to_dict()
    assert any("Giá khớp TB" in item["reason"] for item in d["recommendations"])


def test_pretrade_estimate_does_not_need_fill_or_neo_order_id():
    plan = calculate_pretrade_estimate(
        side="BUY", target_qty=600, decision_price=25000,
        bid=24950, ask=25050,
    )
    assert plan["status"] == "available"
    assert plan["slice_qty"] == 100
    assert plan["passive_limit"] == 24950
    assert plan["aggressive_limit"] == 25050
