import pytest
from executrace.analytics.tca import Fill, calculate_tca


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
