// Login illustration, rendered locally from the H7 chassis silhouettes.
(() => {
  const canvas = document.getElementById('loginField');
  const ctx = canvas?.getContext('2d');
  if (!ctx) return;

  const cols = 60, rows = 30, count = cols * rows;
  const weights = [0.38, 1.12, 2.28, 3.8];
  const opacity = [0.15, 0.64, 0.93, 1];
  function sampleChassis() {
    const scratch = document.createElement('canvas');
    scratch.width = scratch.height = 300;
    const source = scratch.getContext('2d');
    source.fillRect(0, 0, 300, 300);
    source.setTransform(.83, 0, 0, .83, -113, 2);
    const faces = [
      [255, 'M151 191v51c0 15 22 29 40 29 12 0 21-8 21-20v-49z M424 175v51c0 15 22 29 40 29 12 0 21-8 21-20v-49z'],
      [90, 'm169 158 151-88 155 86-155 90z'],
      [214, 'm169 158 151 88v48l-151-88z'],
      [135, 'm320 246 155-90v49l-155 89z'],
      [175, 'm233 157 87-50 88 49-88 51z'],
      [247, 'm276 155 44-26 44 25-44 26z']
    ];
    for (const [shade, path] of faces) {
      source.fillStyle = 'rgb(' + [shade, shade, shade].join(',') + ')';
      source.fill(new Path2D(path));
    }
    const pixels = source.getImageData(0, 0, 300, 300).data;
    const tones = new Float32Array(count);
    for (let y = 0; y < 300; y++) {
      for (let x = 0; x < 300; x++) {
        tones[Math.floor(y / 10) * cols + Math.floor(x / 5)] += pixels[(300 * y + x) * 4] / (255 * 50);
      }
    }
    return tones;
  }

  const tones = sampleChassis();
  const dx = new Float32Array(count), dy = new Float32Array(count);
  const vx = new Float32Array(count), vy = new Float32Array(count);
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  let width = 0, height = 0, frame = 0, visible = false, last = 0, time = 0;
  let pointer = null, hit = null, pulse = 0;
  function schedule() {
    if (visible && !document.hidden && !frame) frame = requestAnimationFrame(draw);
  }
  // Each label tracks a separate region of the chassis, in line-grid coordinates.
  const boxes = [
    {label: 'LIDAR / PERCEPTION', col: 14, row: 12, align: 'right'},
    {label: 'ROBOT BASE', col: 30, row: 9, align: 'center'},
    {label: 'MOTION / CONTROL', col: 46, row: 18, align: 'left'}
  ];
  const signal = new Float32Array(count);
  let nextScan = 0;
  let ink, textColor;
  function refreshColors() {
    const style = getComputedStyle(canvas);
    ink = style.color;
    textColor = style.getPropertyValue('--field-label-color').trim();
    schedule();
  }
  function scanBox(box, cell) {
    let strongest = -Infinity;
    for (let row = box.row - 4; row <= box.row + 4; row++) {
      for (let col = box.col - 6; col <= box.col + 6; col++) {
        const i = row * cols + col;
        if (!tones[i]) continue;
        let score = 0;
        for (let j = -1; j <= 1; j++) {
          for (let k = -2; k <= 2; k++) {
            const n = i + j * cols + k;
            score += signal[n] + Math.hypot(dx[n], dy[n]) / cell;
          }
        }
        if (score <= strongest) continue;
        strongest = score;
        box.tx = col + .5 + dx[i] / cell;
        box.ty = row * 2 + 1 + dy[i] / cell;
      }
    }
  }
  function moveBox(box, dt) {
    if (box.x === undefined || motion.matches) {
      box.x = box.tx;
      box.y = box.ty;
      box.vx = box.vy = 0;
      return;
    }
    const steps = Math.max(1, Math.ceil(dt * 120));
    const step = dt / steps;
    for (let i = 0; i < steps; i++) {
      box.vx += ((box.tx - box.x) * 144 - 24 * box.vx) * step;
      box.vy += ((box.ty - box.y) * 144 - 24 * box.vy) * step;
      box.x += box.vx * step;
      box.y += box.vy * step;
    }
  }
  function drawBoxes(now, dt, left, top, cell) {
    const scan = now >= nextScan || motion.matches;
    if (scan) nextScan = now + 100;
    for (const box of boxes) {
      if (scan || box.tx === undefined) scanBox(box, cell);
      moveBox(box, dt);
    }
    ctx.save();
    ctx.font = '10px ui-monospace, monospace';
    ctx.textBaseline = 'bottom';
    ctx.lineWidth = 1;
    // Clip each connection to the two live rectangle edges.
    ctx.strokeStyle = ink;
    ctx.globalAlpha = .72;
    ctx.beginPath();
    for (let i = 1; i < boxes.length; i++) {
      const from = boxes[i - 1], to = boxes[i];
      const sx = to.x - from.x, sy = to.y - from.y;
      const span = Math.max(Math.abs(sx) / 3, Math.abs(sy) / 2);
      if (span <= 2) continue;
      ctx.moveTo(left + (from.x + sx / span) * cell, top + (from.y + sy / span) * cell);
      ctx.lineTo(left + (to.x - sx / span) * cell, top + (to.y - sy / span) * cell);
    }
    ctx.stroke();
    ctx.globalAlpha = 1;
    for (const box of boxes) {
      const x = left + box.x * cell, y = top + box.y * cell;
      const w = 6 * cell, h = 4 * cell;
      ctx.strokeStyle = ink;
      ctx.strokeRect(x - w / 2, y - h / 2, w, h);
      const size = ctx.measureText(box.label).width;
      const labelX = box.align === 'right' ? x + w / 2 - size
                   : box.align === 'left' ? x - w / 2 : x - size / 2;
      ctx.fillStyle = textColor;
      ctx.fillText(box.label, Math.max(2, Math.min(width - size - 2, labelX)), y - h / 2 - 3);
    }
    ctx.restore();
  }
  refreshColors();
  new MutationObserver(refreshColors).observe(document.documentElement, {
    attributes: true, attributeFilter: ['data-theme']
  });
  function draw(now) {
    frame = 0;
    if (!visible || document.hidden || !width || !height) return;
    const dt = Math.min((now - last) / 1000, 1 / 30);
    last = now;
    if (!motion.matches) time += dt;
    const cell = Math.min(width / 62, height / 54);
    const left = (width - cell * cols) / 2, top = (height - cell * rows * 2) / 2;
    if (pointer) {
      const rect = canvas.getBoundingClientRect();
      const next = {x:pointer.x - rect.left, y:pointer.y - rect.top};
      if (!hit || Math.hypot(next.x - hit.x, next.y - hit.y) > 1.5) {
        hit = next;
        pulse = motion.matches ? 0 : 1;
      }
    }
    ctx.clearRect(0, 0, width, height);
    const paths = weights.map(() => new Path2D());
    for (let i = 0; i < count; i++) {
      if (tones[i] === 0) continue;
      const col = i % cols, row = Math.floor(i / cols);
      const x = left + (col + .5) * cell, y = top + (row * 2 + 1) * cell;
      const wave = .5 * (Math.sin(col * .23 + row * .29 - time * .65) + Math.sin(row * .47 - col * .12 - time * .52));
      const light = tones[i] * (.94 + wave * .12);
      signal[i] = light;
      const level = light < .12 ? 0 : light < .42 ? 1 : light < .89 ? 2 : 3;
      let tx = 0, ty = 0;
      if (hit && pulse > .005) {
        const rx = x - hit.x, ry = y - hit.y, distance = Math.hypot(rx, ry) || 1;
        const force = 25 * pulse * Math.max(0, 1 - distance / (cell * 15)) ** 2 / distance;
        tx = force * rx;
        ty = force * ry * .58;
      }
      vx[i] += ((tx - dx[i]) * 145 - vx[i] * 19) * dt;
      vy[i] += ((ty - dy[i]) * 145 - vy[i] * 19) * dt;
      dx[i] += vx[i] * dt;
      dy[i] += vy[i] * dt;
      const half = cell - .35;
      paths[level].moveTo(x + dx[i], y + dy[i] - half);
      paths[level].lineTo(x + dx[i], y + dy[i] + half);
    }
    pulse *= Math.exp(-5.5 * dt);
    ctx.strokeStyle = ink;
    paths.forEach((path, i) => {
      ctx.globalAlpha = opacity[i];
      ctx.lineWidth = weights[i] * cell / 5.25;
      ctx.stroke(path);
    });
    ctx.globalAlpha = 1;
    drawBoxes(now, dt, left, top, cell);
    if (!motion.matches) schedule();
  }
  new ResizeObserver(([entry]) => {
    ({width, height} = entry.contentRect);
    const ratio = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    schedule();
  }).observe(canvas);
  new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; schedule(); }).observe(canvas);
  function track(event) { pointer = {x:event.clientX, y:event.clientY}; schedule(); }
  function clear() { pointer = hit = null; pulse = 0; schedule(); }
  canvas.addEventListener('pointermove', track);
  canvas.addEventListener('pointerdown', track);
  canvas.addEventListener('pointerleave', clear);
  canvas.addEventListener('pointercancel', clear);
  canvas.addEventListener('pointerup', e => { if (e.pointerType !== 'mouse') clear(); });
  motion.addEventListener('change', () => {
    for (const values of [dx, dy, vx, vy]) values.fill(0);
    pulse = 0;
    schedule();
  });
  document.addEventListener('visibilitychange', schedule);
})();
