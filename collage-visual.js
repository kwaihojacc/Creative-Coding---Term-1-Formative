(() => {
  const output = document.querySelector('#particle-visual');
  if (!output) return;
  const ctx = output.getContext('2d', {alpha: false});
  const TAU = Math.PI * 2;
  const spokes = 38;
  const rings = 12;
  const points = [{r: 0, a: 0, ring: 0, spoke: 0}];
  const edges = [];
  const ringStarts = [0];
  for (let ring = 1; ring <= rings; ring++) {
    ringStarts[ring] = points.length;
    const radius = Math.pow(ring / rings, 1.12);
    for (let spoke = 0; spoke < spokes; spoke++) {
      const angle = spoke / spokes * TAU + (ring % 2) * Math.PI / spokes;
      points.push({r: radius, a: angle, ring, spoke});
    }
  }
  for (let spoke = 0; spoke < spokes; spoke++) edges.push([0, ringStarts[1] + spoke]);
  for (let ring = 1; ring <= rings; ring++) {
    const inner = ringStarts[ring];
    const outer = ring < rings ? ringStarts[ring + 1] : -1;
    for (let spoke = 0; spoke < spokes; spoke++) {
      const next = (spoke + 1) % spokes;
      const a = inner + spoke, b = inner + next;
      edges.push([a, b]);
      if (ring < rings) {
        const c = outer + spoke, d = outer + next;
        edges.push([a, c], [a, d], [b, d]);
      }
    }
  }
  let color = '#64dcff';
  let lastColor = '';
  let backingSize = '';

  function hexRgb(hex) {
    const matches = String(hex || '').match(/[0-9a-f]{2}/gi);
    return matches && matches.length >= 3 ? matches.slice(0, 3).map(v => parseInt(v, 16)) : null;
  }

  function collageTint() {
    let winner = null, scoreMax = 0;
    for (const piece of pieces) {
      const rgb = hexRgb(piece.color);
      if (!rgb) continue;
      const maximum = Math.max(...rgb), minimum = Math.min(...rgb);
      const saturation = (maximum - minimum) / Math.max(maximum, 1);
      const area = Math.min(1, piece.w * piece.h / (180 * 230));
      const score = saturation * (0.35 + area);
      if (score > scoreMax) { scoreMax = score; winner = rgb; }
    }
    if (!winner) return '#64dcff';
    const [r, g, b] = winner.map(v => v / 255);
    const maximum = Math.max(r, g, b), minimum = Math.min(r, g, b), delta = maximum - minimum;
    let hue = 0;
    if (delta) {
      if (maximum === r) hue = ((g - b) / delta) % 6;
      else if (maximum === g) hue = (b - r) / delta + 2;
      else hue = (r - g) / delta + 4;
    }
    hue = (hue * 60 + 360) % 360;
    const saturation = 0.72, lightness = 0.68;
    const chroma = (1 - Math.abs(2 * lightness - 1)) * saturation;
    const x = chroma * (1 - Math.abs((hue / 60) % 2 - 1));
    const m = lightness - chroma / 2;
    const rgb = hue < 60 ? [chroma,x,0] : hue < 120 ? [x,chroma,0] :
      hue < 180 ? [0,chroma,x] : hue < 240 ? [0,x,chroma] :
      hue < 300 ? [x,0,chroma] : [chroma,0,x];
    return '#' + rgb.map(v => Math.round((v + m) * 255).toString(16).padStart(2, '0')).join('');
  }

  function draw(timestamp) {
    const rect = output.getBoundingClientRect();
    if (!rect.width || !rect.height) { requestAnimationFrame(draw); return; }
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const size = String(Math.round(rect.width * dpr)) + 'x' + String(Math.round(rect.height * dpr));
    if (size !== backingSize) {
      backingSize = size;
      output.width = Math.round(rect.width * dpr);
      output.height = Math.round(rect.height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    const width = rect.width, height = rect.height;
    ctx.fillStyle = '#030407';
    ctx.fillRect(0, 0, width, height);
    const playing = !!(audioContext && audioContext.state === 'running' && musicState.playing);
    const stateLabel = document.querySelector('#visual-status');
    stateLabel.textContent = playing ? 'Audio live' : 'Audio off';
    if (!playing) { requestAnimationFrame(draw); return; }

    if (lastColor !== pieces.map(p => p.color || '').join('|')) {
      lastColor = pieces.map(p => p.color || '').join('|');
      color = collageTint();
    }
    const energy = Math.max(0, Math.min(1, audioEnergy));
    const bass = Math.max(0, Math.min(1, audioBass));
    const high = Math.max(0, Math.min(1, audioHigh));
    const beatAge = musicState.beat_at_ms ? Math.max(0, (Date.now() - musicState.beat_at_ms) / 1000) : 9;
    const beat = beatAge < 0.18 ? 1 - beatAge / 0.18 : 0;
    const speed = 0.5 + high * 1.9 + energy * 1.2;
    const radial = 0.12 + bass * 0.12 + beat * 0.07;
    const twist = 0.025 + high * 0.11;
    const cx = width * (0.5 + Math.sin(timestamp * 0.00017) * 0.008);
    const cy = height * (0.5 + Math.cos(timestamp * 0.00013) * 0.012);
    const rx = width * 0.49, ry = height * 0.48;
    const positions = new Array(points.length);
    for (let i = 0; i < points.length; i++) {
      const p = points[i];
      const phase = p.a * 3 + p.r * 11 - timestamp * 0.001 * speed;
      const wave = Math.sin(phase) * radial + Math.sin(p.a * 7 + timestamp * 0.0007) * radial * 0.28;
      const r = Math.max(0, p.r * (1 + wave));
      const a = p.a + Math.sin(p.r * 9 - timestamp * 0.00065 * speed + p.a * 2) * twist;
      positions[i] = [cx + Math.cos(a) * r * rx, cy + Math.sin(a) * r * ry];
    }

    ctx.globalCompositeOperation = 'lighter';
    const alpha = 0.52 + energy * 0.34;
    ctx.strokeStyle = color;
    ctx.globalAlpha = alpha;
    ctx.lineWidth = 0.55 + energy * 0.12;
    ctx.beginPath();
    for (const [a, b] of edges) {
      ctx.moveTo(positions[a][0], positions[a][1]);
      ctx.lineTo(positions[b][0], positions[b][1]);
    }
    ctx.stroke();

    ctx.globalAlpha = 0.65 + energy * 0.3;
    ctx.fillStyle = color;
    for (let i = 0; i < positions.length; i++) {
      const [x, y] = positions[i];
      ctx.fillRect(x - 0.45, y - 0.45, 0.9, 0.9);
    }

    const glowRadius = Math.min(width, height) * (0.17 + bass * 0.04 + beat * 0.05);
    const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, glowRadius);
    glow.addColorStop(0, 'rgba(255,255,255,' + (0.48 + energy * 0.35) + ')');
    glow.addColorStop(0.18, color + 'cc');
    glow.addColorStop(1, color + '00');
    ctx.globalAlpha = 0.72 + beat * 0.22;
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(cx, cy, glowRadius, 0, TAU);
    ctx.fill();

    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = 1;
    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);
})();
