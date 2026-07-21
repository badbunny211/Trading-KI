# User pattern files

Each JSON file in this folder is one pattern the engine checks on every tick,
on the last **closed** entry-timeframe bar. All ``conditions`` must evaluate to
true simultaneously for the pattern to fire.

## Fields

| Field         | Type              | Notes                                                              |
|---------------|-------------------|--------------------------------------------------------------------|
| `name`        | string            | Unique, kebab or snake case. Shown in Pushover message.            |
| `direction`   | `"long"`/`"short"`| Side the pattern predicts.                                         |
| `confidence`  | 0.0 – 1.0         | Weighted into the confluence score.                                |
| `timeframe`   | `"M15"`/`"H1"`... | Should equal `timeframes.entry` in `config.yaml`.                  |
| `symbols`     | list of strings   | Empty ⇒ all watched symbols.                                       |
| `conditions`  | list of objects   | See operators below.                                               |

## Condition operators

`>`, `<`, `>=`, `<=`, `==`, `!=`, `crossed_up`, `crossed_down`.

`crossed_up` means: on the previous bar `left <= right`, on the current bar
`left > right` (analogously for `crossed_down`).

## Value sources

Both `left` and `right` are objects; each is one of:

* `{ "const": <number> }` — a fixed constant.
* `{ "src": "close" }`, `"open"`, `"high"`, `"low"`.
* `{ "src": "ema", "period": 200 }` — EMA of close.
* `{ "src": "sma", "period": 50 }`.
* `{ "src": "rsi", "period": 14 }`.
* `{ "src": "atr", "period": 14 }`.
* `{ "src": "rolling_high", "period": 20, "offset": 1 }` — 20-bar high, shifted 1 bar back.
* `{ "src": "rolling_low",  "period": 20, "offset": 1 }`.

Optional `offset` (integer, default 0) shifts the series back by that many bars.
Useful for "the previous 20-bar high, not including now".

## How I turn your chart images into these files

When you send me a chart screenshot, I describe what I see, then translate
the setup into a pattern JSON:

1. Which timeframe, which symbol, which direction.
2. Where the entry trigger is (candle close, cross, break of a level).
3. What confirmations were visible (RSI zone, EMA position, structure).
4. I pick a confidence between 0.5 and 0.85 — higher only for very clean,
   repeatedly-tested setups.

You review the JSON. Any pattern in this folder is picked up automatically
on the next tick (no restart needed if you use `--reload-patterns`, otherwise
restart the process).

## Testing a pattern

```
pytest tests/test_patterns.py -q
```

Add a synthetic dataframe and assert the pattern matches. See existing tests
for examples.
