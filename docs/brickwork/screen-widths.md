# Screen widths

These are the named screen-width limits of the browser pages (`static/web/toni/widths.js`, #1786).

| Name | Media query | Used by |
|---|---|---|
| `phoneOnly` | `(max-width: 767px)` | `bw-add.js`, `bw-build-scout.js`, `bw-collection.js` |
| `tabletUp` | `(min-width: 768px)` | `remaining.js` |
| `figuresOpen` | `(min-width: 701px)` | `bw-figures.js` |
| `instructionsPhone` | `(max-width: 700px)` | `bw-instructions.js` |
| `panelOverlay` | `(max-width: 1023px)` | `bw-checker.js`, `bw-collection.js`, `bw-planning.js`, `bw-prices.js` |
| `panelOverlayFine` | `(max-width: 1023.98px)` | `bw-planning-order.js` |
| `desktop` | `(min-width: 1024px)` | `bw-build-scout.js`, `bw-collection.js`, `bw-inventory.js`, `bw-sell.js` |

Nothing changes on screen: each name has the value the page used before.

## Odd values, kept as they are

- `1023.98px` (max-width): 1 script, `bw-planning-order.js`. The other overlay panels use `1023px`.
- `701px` (min-width): 1 script, `bw-figures.js`. The tablet layout starts at `768px`.
- `700px` (max-width): 1 script, `bw-instructions.js`. The other phone layouts end at `767px`.
- `768px` (min-width): 1 script, `remaining.js`. It is the counterpart of `767px` (max-width).

The media queries in the style sheets are not listed here, and no test enforces them.
