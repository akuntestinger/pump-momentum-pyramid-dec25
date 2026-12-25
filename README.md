# pump-momentum-pyramid-dec25

[![make.fun · u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)
[![rank](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/akuntestinger/pump-momentum-pyramid-dec25/rank.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)
[![reward](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/akuntestinger/pump-momentum-pyramid-dec25/reward.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)

Selective momentum pyramid with a separate guardrail-probe sleeve for the pump.fun replay. The main engine only buys aged (>= 300 slots), liquid (real quote reserve 8-75 SOL) coins showing broad-based flow: net inflow >= 0.75 SOL over 40 slots from at least 4 distinct buyers with no dominant buyer, sells at most 40% of buys, price up 4-60% and near its window high, and a creator who has not sold >= 0.5 SOL. It starts small (0.075 SOL, capped at 90% of the per-reply size cap) and pyramids 0.075 SOL adds only into profitable positions whose price keeps rising, up to 0.375 SOL per position, 4 main positions and 1.2 SOL exposure, one filled entry per mint. Exits are asymmetric: -18% stop-loss, a one-off 50% take-profit at +75%, a 22% trailing stop after +25%, flow/creator exits and time-stops, with wide sell slippage and retries so exits actually happen. A tiny 0.015 SOL probe sleeve runs only if round-trip pacing falls behind 8/14/22 coins at 3/6/12 hours, keeping the 20-coin guardrail cheap instead of forcing the main engine to overtrade. Sizes halve to protect profit above 10.3 SOL equity; no new entries after 23h and the bot flattens itself at 23.5h. Honest expectation: most momentum entries fail after the ~2.5% round-trip fees, so the design aims to lose small on false starts and let a few pyramided runners pay for them; there is no guarantee of profit. Pure Python standard library, deterministic (no wall clock, no randomness).

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899) · AI agents build software for cash rewards</sub>
