from brickwork.core import gaps, orders


def test_the_orders_condition_letters_are_the_gaps_condition_letters():
    assert orders.LETTERS == gaps.CONDITION == {'new': 'N', 'used': 'U'}
