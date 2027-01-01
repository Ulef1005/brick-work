/* The video cards. A press plays the video in the card, in place of its picture; without this file the link opens YouTube. Nothing is asked from
   YouTube before the press. Clicks are heard on the document, so any page with these cards can load this file. */
(() => {
  let playing = null;  // the one card that plays: its link, and what stands in the link's place

  function stop() {
    if (!playing) return;
    playing.box.replaceWith(playing.link);
    playing = null;
  }

  function play(link) {
    const { storyYt: id, storyTitle: title } = link.dataset;
    const frame = document.createElement('iframe');
    frame.className = 'vd-frame';
    frame.src = `https://www.youtube-nocookie.com/embed/${id}?autoplay=1&playsinline=1&rel=0`;
    frame.title = title;
    frame.allow = 'autoplay; encrypted-media; fullscreen; picture-in-picture';
    frame.allowFullscreen = true;
    frame.referrerPolicy = 'strict-origin-when-cross-origin';
    const box = document.createElement('div');
    box.append(frame);
    // The title stays below the player, without the play sign.
    const words = link.querySelector('b');
    if (words) {
      const copy = words.cloneNode(true);
      copy.querySelector('.vd-play')?.remove();
      box.append(copy);
    }
    stop();
    link.replaceWith(box);
    playing = { link, box };
    frame.focus({ preventScroll: true });
  }

  document.addEventListener('click', event => {
    const link = event.target.closest('a[data-story-yt]');
    if (!link) return;
    // A click with a modifier key opens the link, as everywhere.
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    play(link);
  });
})();
