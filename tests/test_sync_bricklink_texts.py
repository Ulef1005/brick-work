from markupsafe import escape

from brickwork.web import sync_bricklink_steps as steps


def test_preview_summary_mixed():
    assert steps._preview_summary(
        1,
        [{"state": "new"}, {"state": "differs"}, {"state": "gone"}],
    ) == (
        "2 come in, 1 differs and 1 is gone at BrickLink. "
        "A lot gone there is never removed here unless you tick it."
    )


def test_preview_summary_orders_only():
    assert steps._preview_summary(2, []) == "2 come in."


def test_preview_summary_empty():
    assert steps._preview_summary(0, []) == ""


def test_finished_subtitle_without_time():
    assert steps._finished_subtitle(None, 2, 3) == "Finished just now · 2 of 3 done"


def test_finished_subtitle_keeps_the_time_element():
    shown = escape(steps._finished_subtitle('2020-11-24T18:20:00Z', 3, 3))
    assert shown == 'Finished <time datetime="2020-11-24T18:20:00Z" data-bw-time="comma">24 Nov 2020, 18:20 UTC</time> · 3 of 3 done'


def test_result_summary_fallbacks():
    assert steps._result_summary([], 0, [], orders_on=True) == "No orders were pulled in this run."
    assert steps._result_summary([], 0, [], orders_on=False) == "Nothing was changed in this run."


def test_result_summary_orders_and_lots():
    lot = {
        "status": "done",
        "action": "add",
        "label": "Brick 2 x 4 · Red",
        "here": None,
        "remote": 340,
    }
    assert steps._result_summary([2, 1], 0, [lot]) == (
        "2 orders pulled into Orders (2 and 1 lots) · 1 lot of loose stock added: "
        "Brick 2 x 4 · Red, 340 pieces."
    )
