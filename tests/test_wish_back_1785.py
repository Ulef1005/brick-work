"""A wish archived on its own page, in Chrome: the reader lands on the list the wish was opened from, and Undo brings it back (#1785). Invented data."""
from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)
from tests.test_add_faults_1793 import measured

PROBE = '''<!doctype html><iframe style="border:0;width:1200px;height:900px" src="%s"></iframe>
<script>
const frame = document.querySelector('iframe'), seen = {};
const send = data => fetch('/probe/result', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
const loaded = act => new Promise(done => { frame.addEventListener('load', done, {once: true}); act(); });
const page = () => frame.contentDocument, at = () => frame.contentWindow.location.pathname + frame.contentWindow.location.search;
const wish = () => page().querySelector('a[href^="/collection/wishes/%s"]');
frame.addEventListener('load', async () => {
 try {
  await loaded(() => wish().click());
  seen.wish = at();
  await loaded(() => page().querySelector('form[data-bc-action="archive"] .bc-danger').click());
  seen.landed = at(); seen.gone = !wish(); seen.undo = !page().querySelector('[data-bp-undo]').hidden;
  await loaded(() => page().querySelector('[data-bp-undo]').click());
  seen.after = at(); seen.back = !!wish();
 } catch (error) { seen.error = String(error); }
 await send(seen);
}, {once: true});
</script>'''


@rendered.group
def test_archive_lands_on_the_list_and_undo_brings_the_wish_back(world, coll, client, tmp_path):
    own = coll.db.execute('SELECT wishlist_id FROM wish WHERE id=?', (world.wish_part,)).fetchone()[0]
    start = f'/planning/wishlist?list={own}'
    seen = measured(client, 1200, tmp_path / 'chrome', PROBE % (start, world.wish_part))
    assert seen == dict(wish=f'/collection/wishes/{world.wish_part}?list={own}', landed=start, gone=True, undo=True, after=start, back=True)
