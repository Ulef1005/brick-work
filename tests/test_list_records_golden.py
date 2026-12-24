"""Golden text of `list_records.payload` (P066 #1031): field order and defaults of the positional record stay as they are."""
from brickwork.core import list_records

ROWS = [
    dict(item_type='S', item_no='1000-1', name='Castle', entity='wish', id='w1', quantity=2, theme='Castle', year=1990,
         max_price='5.00', max_price_currency='EUR', item_id='i-wish', list=['rebrickable|main']),
    dict(item_type='S', item_no='2000-1', name='Space', quantity=1, missing=3, damaged=1, theme='Space', year=2001, ids=['c1', 'c2'],
         conditions=['new', 'used'], statuses=['complete', 'incomplete'], storages=['s1'], places=['p1'], lots=['l1'],
         price=dict(price='12.50', currency='EUR', age='2026-10-08', stale=False, condition='new', guide='stock', source='bricklink'),
         instances=[dict(lot_id='l1', lot_name='Lot one', flags=[dict(kind='tag', shown_on_grid=True, name='Gift')]), dict(lot_id=None, flags=[])],
         properties=dict(subtheme=dict(value='Ice')), item_id='i-set', also='20-1', number_source='bricklink', added='2024-01-02',
         in_sets_missing=2, in_sets_damaged=1, bars=[[1, 2, 3, 0, 0, '']], via=['hand'], missing_parts=2, missing_figures=1, pdf_available=True),
    dict(item_type='P', item_no='3001', name='Brick 2x4', color_name='Red', color_id=5, rgb='C91A09', ink='ink', category='Bricks',
         quantity=10, missing=0, damaged=2, in_sets=4, image='3001.png', ids=['c3'], condition='new', completeness='complete',
         storage_id='s2', place_id='p2', lot_id='l2', instances=[dict(lot_id='l2', flags=[]), dict(lot_id='l2', flags=[])], item_id='i-part'),
    dict(item_type='M', item_no='fig-1', name='Knight', quantity=1, unresolved=True, ids=['c4'], flag_names=['Keep'], item_id='i-fig'),
]

HEAD = ('{"fields":["type","number","name","colour","color_id","rgb","ink","category","theme","year","quantity","missing","damaged","in_sets","image",'
        '"unresolved","entity","ids","condition","status","storage","place","flags","lot","duplicates","price","lot_links","defects","price_basis",'
        '"missing_parts","missing_figures","pdf_available","max_price","subtheme","tags","item_id","also","source","added","in_sets_missing",'
        '"in_sets_damaged","in_sets_defects","bars","via","list","still","build_state"],"rows":[')
WISH = '{"0":"S","1":"1000-1","2":"Castle","8":"Castle","9":1990,"10":2,"16":"wish","17":["w1"],"27":"2 wanted","32":"€5.00","35":"i-wish","44":["rebrickable|main"]}'
SET = ('{"0":"S","1":"2000-1","2":"Space","8":"Space","9":2001,"10":1,"11":3,"12":1,"17":["c1","c2"],"18":["new","used"],"19":["complete","incomplete"],'
       '"20":["s1"],"21":["p1"],"23":["l1"],"25":["EUR","12.50","2026-10-08",false,"€12.50","8 Oct"],"26":[["l1","Lot one"]],"27":"3 missing · 1 damaged",'
       '"28":["new","stock","bricklink"],"29":2,"30":1,"31":true,"33":"Ice","34":["Gift"],"35":"i-set","36":"20-1","37":"bricklink","38":"2024-01-02",'
       '"39":2,"40":1,"41":"2 missing · 1 damaged","42":[[1,2,3,0,0,""]],"43":["hand"]}')
PART = ('{"0":"P","1":"3001","2":"Brick 2x4","3":"Red","4":5,"5":"C91A09","6":"ink","7":"Bricks","10":10,"12":2,"13":4,"14":"3001.png","17":["c3"],'
        '"18":["new"],"19":["complete"],"20":["s2"],"21":["p2"],"23":["l2"],"24":true,"26":[["l2","l2"],["l2","l2"]],"27":"2 damaged","35":"i-part"}')
FIGURE = '{"0":"M","1":"fig-1","2":"Knight","10":1,"15":true,"17":["c4"],"22":["Keep"],"35":"i-fig"}'


def test_the_positional_records_are_exactly_these():
    assert str(list_records.payload(ROWS)) == HEAD + ','.join([WISH, SET, PART, FIGURE]) + ']}'


def test_a_query_and_a_sort_reorder_the_same_records():
    assert str(list_records.payload(ROWS, query='e', sort='name', direction='desc')) == HEAD + ','.join([SET, WISH, PART]) + ']}'
