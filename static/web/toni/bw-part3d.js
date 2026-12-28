// The page of one part in 3D (#1969): asks for the shape, shows it, repaints it and turns it. All wording is in the template.
const root = document.querySelector('[data-p3d-one]');

if (root) {
  const TURN = 0.2;
  const ZOOM = 1.25;
  const one = name => root.querySelector(`[data-p3d-${name}]`);
  const view = one('view'), stage = one('stage'), flat = one('flat'), nopic = one('nopic'), tools = one('tools'), credit = one('credit');
  const spinButton = one('spin'), fullButton = one('full');
  const radios = [...root.querySelectorAll('[role="radio"]')];
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
  let three = null, seen = null, control = null, spinning = false, pending = 0, last = 0;

  // --- what the page says ----------------------------------------------------------------------------------------

  const say = (...keys) => {
    for (const box of root.querySelectorAll('[data-p3d-say]')) {
      if (box.dataset.p3dSay !== 'no_colour') box.hidden = !keys.includes(box.dataset.p3dSay);
    }
  };
  const shapeSays = () => (root.dataset.shape === 'plain' ? ['plain'] : []);

  // --- the colour ------------------------------------------------------------------------------------------------

  const chosen = () => radios.find(r => r.getAttribute('aria-checked') === 'true');
  const colour = () => {
    const link = chosen();
    if (!link) return { rgb: root.dataset.grey, transparent: false };
    return { rgb: link.dataset.rgb || null, transparent: link.dataset.transparent === '1' };
  };

  const flatPicture = () => {
    const link = chosen();
    if (!link) return;
    flat.removeAttribute('srcset');
    flat.removeAttribute('sizes');
    if (!link.dataset.picture) {
      flat.removeAttribute('src');
      flat.hidden = true;
      nopic.hidden = false;
      return;
    }
    flat.setAttribute('src', link.dataset.picture);
    flat.hidden = false;
    nopic.hidden = true;
  };

  const choose = link => {
    for (const radio of radios) {
      const on = radio === link;
      radio.classList.toggle('on', on);
      radio.setAttribute('aria-checked', String(on));
      radio.tabIndex = on ? 0 : -1;
    }
    root.dataset.label = link.dataset.label;
    const name = document.createElement('b');
    name.textContent = `${link.dataset.name}.`;
    one('sentence').replaceChildren(name, ` ${link.dataset.sentence}`);
    one('part').setAttribute('href', link.dataset.part);
    const kind = link.dataset.kind || '';
    for (const span of root.querySelectorAll('[data-p3d-seen]')) {
      const words = kind === 'own' || kind === 'plain' ? span.dataset[kind] : '';
      span.textContent = words ? ` ${words}` : '';
    }
    flat.alt = kind === 'own' ? `Part ${root.dataset.number} in ${link.dataset.name}` : `Part ${root.dataset.number}`;
    const address = new URL(location.href);
    address.searchParams.set('colour', link.dataset.colour);
    history.replaceState(history.state, '', address);
    if (seen) {
      three.draw.paint(seen.shape, colour());
      seen.canvas.setAttribute('aria-label', root.dataset.label);
      redraw();
    } else {
      flatPicture();
    }
  };

  for (const [index, radio] of radios.entries()) {
    radio.tabIndex = radio === chosen() ? 0 : -1;
    radio.addEventListener('click', event => {
      if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      choose(radio);
    });
    radio.addEventListener('keydown', event => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1, ' ': 0 }[event.key];
      if (step === undefined) return;
      event.preventDefault();
      const next = radios[(index + step + radios.length) % radios.length];
      choose(next);
      next.focus();
    });
  }

  // --- drawing and turning ---------------------------------------------------------------------------------------

  // A frame only when something changed or the part spins.
  const redraw = () => {
    if (!pending && seen && !document.hidden) pending = requestAnimationFrame(tick);
  };
  const tick = time => {
    pending = 0;
    if (!seen || document.hidden) return;
    if (spinning) {
      seen.controls.update(last ? Math.min((time - last) / 1000, 0.1) : 1 / 60);
      last = time;
      redraw();
    }
    seen.renderer.render(seen.scene, seen.camera);
  };

  const spin = on => {
    spinning = on && !calm.matches && Boolean(seen);
    last = 0;
    spinButton.setAttribute('aria-pressed', String(spinning));
    if (seen) seen.controls.autoRotate = spinning;
    redraw();
  };

  const firstView = () => {
    const { camera, controls, shape } = seen;
    const first = three.draw.frame(shape, camera.aspect);
    camera.position.fromArray(first.position);
    controls.target.fromArray(first.target);
    controls.minDistance = first.distance * 0.4;
    controls.maxDistance = first.distance * 3;
    camera.near = first.distance * 0.02;
    camera.far = first.distance * 20;
    camera.updateProjectionMatrix();
    controls.update();
    seen.moved = false;
  };

  const reset = () => {
    if (!seen) return;
    spin(false);
    firstView();
    redraw();
  };

  const orbit = (across, down, factor) => {
    if (!seen) return;
    const { THREE } = three;
    const { camera, controls } = seen;
    const at = new THREE.Spherical().setFromVector3(camera.position.clone().sub(controls.target));
    at.theta += across;
    at.phi = Math.min(Math.max(at.phi + down, 0.01), Math.PI - 0.01);
    at.radius = Math.min(Math.max(at.radius * factor, controls.minDistance), controls.maxDistance);
    camera.position.setFromSpherical(at).add(controls.target);
    controls.update();
    seen.moved = true;
    redraw();
  };

  const keys = event => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const turn = { ArrowLeft: [-TURN, 0], ArrowRight: [TURN, 0], ArrowUp: [0, -TURN], ArrowDown: [0, TURN] }[event.key];
    if (turn) orbit(turn[0], turn[1], 1);
    else if (event.key === '+' || event.key === '=') orbit(0, 0, 1 / ZOOM);
    else if (event.key === '-') orbit(0, 0, ZOOM);
    else if (event.key === '0') reset();
    else if (event.key.toLowerCase() === 's') spin(!spinning);
    else return;
    event.preventDefault();
  };

  const resize = () => {
    const width = stage.clientWidth, height = stage.clientHeight;
    if (!seen || !width || !height) return;
    seen.renderer.setSize(width, height, false);
    seen.camera.aspect = width / height;
    seen.camera.updateProjectionMatrix();
    if (!seen.moved) firstView();
    seen.renderer.render(seen.scene, seen.camera);
  };

  // Put the flat picture back.
  const teardown = () => {
    if (!seen) return;
    spin(false);
    const old = seen;
    seen = null;
    cancelAnimationFrame(pending);
    pending = 0;
    old.observer.disconnect();
    old.controls.dispose();
    old.canvas.removeEventListener('webglcontextlost', lost);
    three.draw.dispose(old.shape);
    old.renderer.dispose();
    old.renderer.forceContextLoss();
    old.canvas.remove();
    flat.hidden = !flat.getAttribute('src');
    nopic.hidden = !flat.hidden;
    flatPicture();
    tools.hidden = true;
    credit.hidden = true;
    if (document.fullscreenElement === view) document.exitFullscreen().catch(() => {});
  };

  const fail = key => {
    teardown();
    say(key);
  };
  const lost = () => fail('no_webgl');

  const show = shape => {
    const { THREE, OrbitControls, draw } = three;
    const canvas = document.createElement('canvas');
    canvas.tabIndex = 0;
    canvas.setAttribute('role', 'application');
    canvas.setAttribute('aria-label', root.dataset.label);
    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    } catch (error) {
      if (error && typeof error === 'object') error.noWebgl = true;
      throw error;
    }
    let controls = null;
    try {
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      draw.setUp(renderer);
      draw.paint(shape, colour());
      const scene = draw.buildScene(renderer, shape);
      stage.append(canvas);
      const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 1000);
      controls = new OrbitControls(camera, canvas);
      controls.enableDamping = false;
      controls.enablePan = false;
      controls.autoRotateSpeed = 0.6;
      const observer = new ResizeObserver(resize);
      seen = { renderer, canvas, scene, camera, controls, observer, shape, moved: false };
      controls.addEventListener('change', redraw);
      controls.addEventListener('start', () => { if (seen) seen.moved = true; });
      canvas.addEventListener('pointerdown', () => {
        spin(false);
        canvas.focus({ preventScroll: true });
      });
      canvas.addEventListener('keydown', keys);
      canvas.addEventListener('webglcontextlost', lost);
      resize();                            // draws the first frame
      observer.observe(stage);
      flat.hidden = true;
      nopic.hidden = true;
      tools.hidden = false;
      credit.hidden = false;
      spinButton.hidden = calm.matches;
      fullButton.hidden = !(document.fullscreenEnabled && view.requestFullscreen);
    } catch (error) {
      if (!seen) {
        controls?.dispose();
        renderer.dispose();
        renderer.forceContextLoss();
        canvas.remove();
      }
      throw error;
    }
  };

  // --- asking for the shape --------------------------------------------------------------------------------------

  const webgl = () => {
    try {
      const context = document.createElement('canvas').getContext('webgl2');
      context?.getExtension('WEBGL_lose_context')?.loseContext();
      return Boolean(context);
    } catch {
      return false;
    }
  };

  const pause = (time, signal) => new Promise((resolve, reject) => {
    const stop = () => {
      clearTimeout(timer);
      reject(new DOMException('Stopped', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', stop);
      resolve();
    }, time);
    signal.addEventListener('abort', stop, { once: true });
  });

  // Ask until the answer is not `busy`, or for a minute in all. The times are read each time, so that a test can shorten them.
  const ask = async (retry, signal) => {
    const time = (name, usual) => Number(root.dataset[name]) || usual;
    const began = performance.now();
    let wait = time('p3dFirst', 1500);
    for (;;) {
      const answer = await window.BrickRequest.send(root.dataset.post, retry ? { retry: true } : {}, { csrf: root.dataset.csrf, signal, task: 'read' });
      const left = time('p3dGive', 60000) - (performance.now() - began);
      if (answer.state !== 'busy' || left <= 0) return answer;
      await pause(Math.min(wait, left), signal);
      wait = Math.min(wait * 1.5, time('p3dMost', 4000));
    }
  };

  const modules = async () => {
    const [draw, THREE, orbitModule] = await Promise.all([
      import('./bw-part3d-draw.js'), import('three'), import('three/addons/controls/OrbitControls.js'),
    ]);
    return { draw, THREE, OrbitControls: orbitModule.OrbitControls };
  };

  const run = async (again = false) => {
    control?.abort();
    const mine = control = new AbortController();
    const { signal } = mine;
    teardown();
    if (!webgl()) {
      fail('no_webgl');
      return;
    }
    let shape = null;
    try {
      let url = root.dataset.url;
      if (!url || (again && root.dataset.post)) {
        say('making');
        let answer;
        try {
          answer = await ask(again, signal);
        } catch (error) {
          if (signal.aborted) return;
          if (error.login) {
            location.reload();
            return;
          }
          const line = root.querySelector('[data-p3d-say="lost"] p');
          if (line) line.textContent = window.BrickRequest.say(error, 'read');
          say('lost');
          return;
        }
        root.dataset.state = answer.state;
        if (answer.state !== 'ready') {
          say(answer.state);
          return;
        }
        root.dataset.shape = answer.shape;
        root.dataset.url = url = answer.url;
        say('making', ...shapeSays());
      } else {
        say(...shapeSays());
      }
      three = three || await modules();
      shape = await three.draw.loadShape(url, { signal });
      signal.throwIfAborted();
      show(shape);
      say(...shapeSays());
    } catch (error) {
      if (shape && !seen) three.draw.dispose(shape);
      if (signal.aborted) return;
      fail(error?.noWebgl ? 'no_webgl' : 'failed');
    }
  };

  // --- the tools -------------------------------------------------------------------------------------------------

  one('zoom-in').addEventListener('click', () => orbit(0, 0, 1 / ZOOM));
  one('zoom-out').addEventListener('click', () => orbit(0, 0, ZOOM));
  one('reset').addEventListener('click', reset);
  spinButton.addEventListener('click', () => spin(!spinning));
  fullButton.addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else view.requestFullscreen().catch(() => {});
  });
  calm.addEventListener('change', () => {
    spin(false);
    spinButton.hidden = calm.matches;
  });
  // Without the focus or full screen the wheel scrolls the page: the event never reaches the controls.
  stage.addEventListener('wheel', event => {
    if (!stage.contains(document.activeElement) && document.fullscreenElement !== view) event.stopPropagation();
  }, { capture: true });
  for (const button of root.querySelectorAll('[data-p3d-retry]')) {
    button.addEventListener('click', () => {
      one('says')?.focus({ preventScroll: true });
      run(true);
    });
  }

  document.addEventListener('visibilitychange', () => {
    last = 0;
    redraw();
  });
  const wanted = () => ['not_made', 'ready', 'busy'].includes(root.dataset.state);
  window.addEventListener('pagehide', () => {
    control?.abort();
    spin(false);
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted && !seen && wanted()) run();
  });

  window.bwPart3d = Object.freeze({
    get ready() { return Boolean(seen); },
    azimuth: () => (seen ? seen.controls.getAzimuthalAngle() : null),
    distance: () => (seen ? seen.camera.position.distanceTo(seen.controls.target) : null),
    colours: () => (seen ? seen.shape.bwPart.materials.map(m => ({
      name: m.name, code: String(m.userData.code), hex: m.color.getHexString(), opacity: m.opacity,
      neutral: seen.shape.bwPart.neutral.includes(m), edge: seen.shape.bwPart.edges.includes(m),
    })) : []),
  });

  if (wanted()) run();
}
