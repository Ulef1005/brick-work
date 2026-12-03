"""The pager dict of the two 15-row lists (the Figures list and the insurance report): pages 1, a middle page and the last page, and the links of page 1 (#1085)."""
from bs4 import BeautifulSoup

from brickwork.web import figure_views
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (the fixtures)
from tests.test_value_ui_57 import many


def figure_row(n):
    return dict(number_text=f'fig{n:03d}', name=f'Figure {n}', needs_evidence=False, where='loose', place='', missing_count=1, recommendation='Part out',
                gain='1.00', to_complete='2.00', parts_value='3.00', theme='', storage_id=None, storage_name=None)


def pager_of(app4, query):
    with app4.test_request_context('/'):
        return figure_views.listing([figure_row(n) for n in range(40)], dict(query))['pager']


def test_the_figures_pager_on_page_one_a_middle_page_and_the_last_page(app4):
    base = '/planning/complete-sets?tab=figures&sort=gain'
    first = pager_of(app4, {})
    assert first == dict(page=1, pages=3, total=40, first=1, last=15, prev=None, next=base + '&page=2',
                         items=[dict(n=1, url=base + '&page=1'), dict(n=2, url=base + '&page=2'), dict(n=3, url=base + '&page=3')])
    middle = pager_of(app4, {'page': '2', 'sort': 'name'})
    assert (middle['page'], middle['first'], middle['last']) == (2, 16, 30)
    named = '/planning/complete-sets?tab=figures&sort=name'
    assert middle['prev'] == named + '&page=1' and middle['next'] == named + '&page=3'
    last = pager_of(app4, {'page': '99'})
    assert (last['page'], last['first'], last['last'], last['next']) == (3, 31, 40, None) and last['prev'] == base + '&page=2'
    assert pager_of(app4, {'page': 'x'})['page'] == 1


def test_the_figures_pager_of_an_empty_list(app4):
    with app4.test_request_context('/'):
        pager = figure_views.listing([], {})['pager']
    assert pager == dict(page=1, pages=1, total=0, first=0, last=0, prev=None, next=None, items=[dict(n=1, url=pager['items'][0]['url'])])


def nav(client, url):
    page = BeautifulSoup(client.get(url).data, 'html.parser').select_one('nav.bc-pager')
    return ([(a.get_text(), a.get('href')) for a in page.select('.bc-page-number')], page.select_one('.bc-page-prev').get('href'),
            page.select_one('.bc-page-next').get('href'), page.select_one('p').get_text(' ', strip=True))


def test_the_insurance_pager_on_page_one_a_middle_page_and_the_last_page(coll, client):
    many(coll, 40)
    path = '/manage/insurance-report'
    numbers = [('1', path), ('2', path + '?page=2'), ('3', path + '?page=3')]
    assert nav(client, path)[:3] == (numbers, None, path + '?page=2')
    assert nav(client, path + '?page=2')[:3] == (numbers, path, path + '?page=3')
    assert nav(client, path + '?page=3')[:3] == (numbers, path + '?page=2', None)
    assert nav(client, path + '?page=3')[3].startswith('31 to 40 of 40')
