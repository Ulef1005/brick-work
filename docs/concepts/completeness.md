---
audience: user
verified: 0.9
---

# Completeness

*Since 0.5.0.*

**What it means.** Whether one copy of a set has everything it should: *Complete*, *Incomplete*, *Sealed* (never opened), or *Not checked* when nothing is recorded yet.

<!-- vale Microsoft.Adverbs = NO -->
**Roughly how it is calculated.** You can choose the value yourself, or let Brick Work work it out. Worked out, a copy is Complete once it is checked and none of its parts or minifigures is missing or damaged; otherwise it is Incomplete. A copy counts as checked when **Set is checked** is on, or when a Rebrickable pull set `checked_by` (it then reads **Checked on Rebrickable**). The set page line, the list of checks, the sell box and the listing text all follow that rule. Spare parts and the parts inside its minifigures do not count, but a missing whole minifigure does.
<!-- vale Microsoft.Adverbs = YES -->

**How to read it.** It is about this copy, not the set: two copies of the same set can differ. Incomplete with no missing parts usually means the copy has not been checked to the end yet.

**What changes it.** Finishing Set Inspector, marking parts or minifigures missing or damaged, allocating a part from an order or loose stock to the copy, or ticking "Set is checked." The **Mark as checked** button under the parts line on the set's page sets the same switch, with **Undo** in the receipt line. A value you chose yourself stays as chosen until you change it.

Exact definition: [Reference › Completeness](../reference/metrics.md#completeness). The words used here: [Sets, copies, lots and stock](collection-model.md).
