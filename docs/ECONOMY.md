# Economy estimate

The replay contains **orders**, not a resource ledger. There is no income figure,
no balance, and no completion event. So this module prices the orders that were
issued and reports the result as an explicit estimate.

## Three numbers, kept separate

| Number | Meaning |
|---|---|
| `gross` | Every order issued, priced. Includes orders later cancelled. |
| `cancelled` | Orders matched to a cancel packet. Cost subtracted. |
| `net` | `gross - cancelled`. Best available proxy for committed spending. |

None of these is "resources earned". **Income is not modelled.**

Conflating these is how replay analysers end up lying: a player who queued and
cancelled ten Riflemen did not spend 2,700 manpower, and a player who never
built anything did not "earn" the difference.

## Cost table

`coh_economy.py` ships a built-in table (`DEFAULT_COSTS`) covering units,
buildings, upgrades and abilities for all four factions. It is deliberately
conservative: **where a cost is uncertain the entry is omitted**, and the order
is then reported as *unpriced* rather than free.

Override it without touching code by creating `costs.json` next to
`coh_economy.py`:

```json
{
  "version": "2",
  "source": "my corrections for 2.700",
  "costs": {
    "UNIT": { "Riflemen": [270, 0, 0] },
    "UPGRADE": { "M1918 Browning Automatic Rifle (BAR)": [0, 60, 0] }
  }
}
```

Entries merge over the defaults, so you only specify what changed. The version
string is surfaced in the UI and in the in-game panel, so a stale table is
visible rather than silently wrong.

## Coverage

Every estimate reports how much of the order list it could price:

```
Coverage: 88.4% (38 priced, 5 unpriced)
```

Unpriced orders are listed by name and **excluded from totals**. They are never
counted as zero-cost.

## Cancel detection

Cancel packets are linked to the order they removed by
`coh_timeline.link_cancelled_orders` (ported from `@fknoobs/replay-parser`):

- `0x35` (cancel-queue) names the queue owner (`entity_id`) and the 1-based
  order index on that owner, counted over production and upgrade orders. When
  the index points past the known orders, the most recent production/upgrade
  order or reinforce on the same entity within two minutes is used instead.
- `0x2F` (cancel-construction) names the building site, which no placement
  packet carries, so it is matched to the player's most recent placed building
  that was not cancelled yet, within five minutes. Repeated cancels of the same
  site are linked once.

Cancelled orders are removed from the build order (`build_order.entries`) and
from the metrics/events, but kept in `build_order.all_entries` so the economy
estimate can still report `gross`, `cancelled` and `net` accurately.

## Validation

Against the two supplied replays:

| Map | Player | MP | Mu | Fuel | MP/min |
|---|---|---:|---:|---:|---:|
| Angoville Farms | Green Béret (Brit) | 2,490 | 300 | 180 | 131 |
| Angoville Farms | 张炜林 (Wehr) | 3,340 | 290 | 0 | 176 |
| Langres | Majaocamba (US) | 3,270 | 110 | 105 | 242 |
| Langres | CCOES COL (Wehr) | 2,980 | 100 | 0 | 220 |

CoH1 income is roughly 200–300 manpower/min, 10–20 munitions/min and 5–15
fuel/min. The computed rates sit inside those bands, which is the main sanity
check available without a ground-truth ledger. The tests assert these bounds so a
future cost-table mistake fails loudly.

## Where it appears

- **Economy** tab in the app: per-player net spending, per-minute rates, coverage,
  unpriced orders, cancelled orders, and the limits.
- **In-game HUD**: each player shows `spent: N mp / N mu / N fuel`, and the panel
  footer states the cost-table version and coverage.
- **Exported report**: `economy_estimate` key in the JSON.

## What would make this exact

A real ledger requires either:

1. reading live resource values from the game (needs a memory/SCAR source, which
   CoHFramework does not currently expose), or
2. a completion event stream, which the replay does not contain.

Until then this stays an estimate, and says so everywhere it appears.
