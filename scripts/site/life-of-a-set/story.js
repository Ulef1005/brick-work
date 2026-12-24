/* The page "The life of a set". Without this file, or when its start fails, every link works and each chapter shows its own picture. */

// The videos play in the chapter's one player. Nothing is asked from YouTube before the press. First in the file: an error in the castle's part
// below must not take the videos with it.
(() => {
  const still = matchMedia('(prefers-reduced-motion: reduce)');

  // The bar below the frame names the video that plays: a row's video is not the one in the chapter's heading.
  function nowPlaying(title, length) {
    const bar = document.createElement('div');
    bar.className = 'ls-bar ls-now';
    const name = document.createElement('b');
    name.textContent = title;
    const time = document.createElement('span');
    time.className = 'ls-len';
    time.textContent = length;
    bar.append(name, time);
    return bar;
  }

  function play(link, player) {
    const { storyYt: id, storyTitle: title, storyLength: length } = link.dataset;
    const frame = document.createElement('iframe');
    frame.src = `https://www.youtube-nocookie.com/embed/${id}?autoplay=1&playsinline=1&rel=0`;
    frame.title = title;
    frame.allow = 'autoplay; encrypted-media; fullscreen; picture-in-picture';
    frame.allowFullscreen = true;
    frame.referrerPolicy = 'strict-origin-when-cross-origin';
    const box = document.createElement('div');
    box.className = 'ls-video';
    box.append(frame, nowPlaying(title, length));
    player.replaceChildren(box);
    player.scrollIntoView({ block: 'center', behavior: still.matches ? 'auto' : 'smooth' });
    frame.focus({ preventScroll: true });  // the scroll above goes on, the focus must not cut it short
  }

  document.addEventListener('click', event => {
    const link = event.target.closest('[data-story-yt]');
    if (!link) return;
    // A click with a modifier key opens the link, as everywhere.
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const player = link.closest('[data-chapter]').querySelector('.ls-player');
    if (!player) return;
    event.preventDefault();
    play(link, player);
  });
})();

// The castle follows the reader: 24 pictures put it together over the first field, then each chapter shows its own state of it.
(() => {
  const FRAMES = 24;                      // picture 0 is the finished castle, picture 23 its parts apart
  const LOAD_FIRST = [23, 0, 12, 6, 18];  // the start, the end and the steps between, so that early scrolling already shows a movement
  const still = matchMedia('(prefers-reduced-motion: reduce)');  // read when it matters: it can change while the page is open
  const wide = matchMedia('(min-width: 1001px)');  // the same width as in the stylesheet

  const main = document.getElementById('main');
  const opening = document.getElementById('top');
  const cast = main.querySelector('.ls-cast');
  const heroCanvas = main.querySelector('.ls-hero canvas');
  const canvases = [cast.querySelector('canvas'), heroCanvas];
  const chapters = [...main.querySelectorAll('[data-chapter]')];
  const darkWords = main.querySelector('.ls-words');
  const whiteWords = addWhiteWords();
  const pictures = addChapterPictures();
  const states = [...main.querySelectorAll('.ls-stage [data-state]')];
  const shots = [];
  let drawn = -1;
  let waiting = false;

  // A white copy of the caption lies exactly over the dark one; each is cut to the fields where it can be read.
  function addWhiteWords() {
    const copy = darkWords.cloneNode(true);
    copy.classList.add('ls-white');
    copy.setAttribute('aria-hidden', 'true');
    darkWords.after(copy);
    return copy;
  }

  // One empty picture per chapter. It gets its address only when the reader comes near (loadPicturesNear).
  function addChapterPictures() {
    return chapters.map(chapter => {
      if (!chapter.dataset.picture) return null;
      const picture = document.createElement('img');
      picture.alt = '';
      picture.dataset.state = chapter.dataset.chapter;
      cast.append(picture);
      return picture;
    });
  }

  // How far the castle is put together, 0 to 1: by the scroll through the first field, or on a phone by the canvas's place on the screen.
  function progress() {
    const height = innerHeight;
    let done;
    if (wide.matches) {
      done = scrollY / (opening.offsetHeight - height * .75);
    } else {
      const box = heroCanvas.getBoundingClientRect();
      done = 1 - (box.top + box.height * .5 - height * .28) / (height * .5);
    }
    return Math.max(0, Math.min(1, done));
  }

  // The wanted picture, or the nearest one that has arrived; -1 while there is none.
  function nearestShot(wanted) {
    let best = -1;
    shots.forEach((shot, index) => {
      if (!shot.complete || !shot.naturalWidth) return;
      if (best < 0 || Math.abs(index - wanted) < Math.abs(best - wanted)) best = index;
    });
    return best;
  }

  function drawCastle() {
    // The power makes the parts move fast at first and settle slowly.
    const best = nearestShot(still.matches ? 0 : Math.round((1 - progress()) ** 1.7 * (FRAMES - 1)));
    if (best < 0 || best === drawn) return;
    drawn = best;
    for (const canvas of canvases) {
      const context = canvas.getContext('2d');
      context.clearRect(0, 0, canvas.width, canvas.height);
      context.drawImage(shots[best], 0, 0);
    }
  }

  // The last chapter whose top has passed the middle of the screen.
  function currentChapter() {
    let current = 0;
    chapters.forEach((chapter, index) => {
      if (chapter.getBoundingClientRect().top < innerHeight * .5) current = index;
    });
    return current;
  }

  // The chapter before, the current one and the two after it: early enough to be there in time, and no picture the reader never reaches.
  function loadPicturesNear(current) {
    for (let index = Math.max(0, current - 1); index < Math.min(chapters.length, current + 3); index += 1) {
      const picture = pictures[index];
      if (picture && !picture.src) picture.src = chapters[index].dataset.picture;
    }
  }

  function showState(name) {
    states.forEach(element => element.classList.toggle('ls-on', element.dataset.state === name));
  }

  // The caption changes its colour exactly at the border of two fields: each copy is cut off where the field has the other tone.
  function cutWords() {
    whiteWords.style.top = `${darkWords.offsetTop}px`;
    whiteWords.style.left = `${darkWords.offsetLeft}px`;
    whiteWords.style.width = `${darkWords.offsetWidth}px`;
    const line = darkWords.getBoundingClientRect();
    const fields = chapters
      .map(chapter => ({ dark: chapter.hasAttribute('data-dark'), box: chapter.getBoundingClientRect() }))
      .filter(({ box }) => box.bottom > line.top && box.top < line.bottom);
    if (!fields.length) return;
    const upper = fields[0];
    const lower = fields[fields.length - 1];
    const border = fields.length > 1 ? lower.box.top - line.top : line.height;
    const cut = dark => {
      const above = upper.dark === dark ? 0 : border;
      const below = lower.dark === dark ? 0 : line.height - border;
      return `inset(${above}px 0 ${below}px 0)`;
    };
    darkWords.style.clipPath = cut(false);
    whiteWords.style.clipPath = cut(true);
  }

  function update() {
    drawCastle();
    if (!wide.matches) return;  // the stage is hidden, so its pictures must not load
    const current = currentChapter();
    loadPicturesNear(current);
    showState(chapters[current].dataset.chapter);
    cutWords();
  }

  // Many scroll events, one update per picture on the screen.
  function askForUpdate() {
    if (waiting) return;
    waiting = true;
    requestAnimationFrame(() => {
      waiting = false;
      update();
    });
  }

  // With reduced motion only the finished castle is loaded. Called again when that setting changes: it asks only for the pictures still missing.
  function loadShots() {
    const order = still.matches ? [0] : new Set([...LOAD_FIRST, ...Array(FRAMES).keys()]);
    for (const index of order) {
      if (shots[index]) continue;
      const shot = new Image();
      shot.onload = askForUpdate;
      shot.src = `s${String(index).padStart(2, '0')}.webp`;
      shots[index] = shot;
    }
  }

  update();  // before the listeners, so that a start that fails here leaves none behind
  loadShots();
  addEventListener('scroll', askForUpdate, { passive: true });
  addEventListener('resize', askForUpdate);
  still.addEventListener('change', () => {
    loadShots();
    askForUpdate();
  });
  // The very last step: without this mark the script in the page's head takes `ls-moving` away, and the page is static.
  document.documentElement.classList.add('ls-started');
})();
