from brickwork.core import gaps, orders


def test_the_orders_condition_letters_are_the_gaps_condition_letters():
    assert orders.LETTERS == gaps.CONDITION == {'new': 'N', 'used': 'U'}


def test_the_condition_word_of_a_letter_is_new_for_n_and_used_for_anything_else():
    assert [gaps.CONDITION_WORD.get(c, 'used') for c in ('N', 'U', None, 'X')] == ['new', 'used', 'used', 'used']
