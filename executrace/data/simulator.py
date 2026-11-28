from executrace.analytics.tca import Fill, calculate_tca


def sample_order():
    # Illustrative simulation only; not actual NEO executions.
    fills = [
        Fill(27080, 2000, 20000, 27055, "09:15:00"),
        Fill(27100, 2500, 25000, 27075, "09:20:00"),
        Fill(27120, 2000, 20000, 27095, "09:25:00"),
    ]
    result = calculate_tca(
        side="BUY", target_qty=10000, decision_price=27000,
        arrival_price=27050, evaluation_price=27200, fills=fills,
        quoted_bid=27050, quoted_ask=27100, market_vwap=27090
    )
    return fills, result


if __name__ == "__main__":
    _, result = sample_order()
    for key, value in result.to_dict().items():
        print(f"{key}: {value}")
