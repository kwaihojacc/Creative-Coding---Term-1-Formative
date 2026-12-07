r"""Build a small TouchDesigner particle visual driven by the live collage page.

In TouchDesigner, open the Textport, switch it to Python, then run:
exec(open(r'C:\path\to\touchdesigner_collage_visual.py', encoding='utf-8').read())

Keep the gallery server running and enable "Sync to TouchDesigner" on the canvas.
"""

CALLBACKS = r'''

import json
import time
import urllib.request
import numpy as np

def onCook(scriptOp):
    width, height = 1280, 720
    frame = np.zeros((height, width, 4), dtype=np.float32)
    now = time.time()
    lastPoll = scriptOp.fetch('lastPoll', 0.0)
    state = scriptOp.fetch('collageState', {})
    if now - lastPoll > 0.08:
        scriptOp.store('lastPoll', now)
        try:
            request = urllib.request.Request('http://127.0.0.1:8765/api/td-state', headers={'Cache-Control': 'no-cache'})
            with urllib.request.urlopen(request, timeout=0.025) as response:
                state = json.loads(response.read().decode('utf-8'))
            scriptOp.store('collageState', state)
        except Exception:
            pass

    music = state.get('music', {})
    pieces = state.get('pieces', [])
    if not state.get('enabled', False) or not music.get('playing', False) or not pieces:
        scriptOp.copyNumpyArray(frame)
        return

    energy = max(0.0, min(1.0, float(state.get('audio_energy', 0.0))))
    bass = max(0.0, min(1.0, float(state.get('audio_bass', energy))))
    high = max(0.0, min(1.0, float(state.get('audio_high', energy))))
    beatAt = float(music.get('beat_at_ms', 0.0))
    beatAge = max(0.0, (time.time() * 1000.0 - beatAt) / 1000.0)
    beat = max(0.0, 1.0 - beatAge / 0.18) if beatAge < 0.18 else 0.0

    try:
        color = str(state.get('particle_color', '#64dcff')).lstrip('#')
        rgb = np.asarray([int(color[i:i+2], 16) / 255.0 for i in (0, 2, 4)], dtype=np.float32)
        rgb = rgb / max(float(rgb.max()), 0.001)
    except Exception:
        rgb = np.asarray([0.35, 0.82, 1.0], dtype=np.float32)

    topology = scriptOp.fetch('webTopology', None)
    if topology is None:
        spokes, rings = 38, 12
        radii = [0.0]
        angles = [0.0]
        ringStarts = [0]
        edges = []
        for spoke in range(spokes):
            edges.append((0, 1 + spoke))
        for ring in range(1, rings + 1):
            ringStarts.append(len(radii))
            radius = (ring / rings) ** 1.12
            for spoke in range(spokes):
                radii.append(radius)
                angles.append((spoke / spokes) * 6.2831853 + (ring % 2) * 3.14159265 / spokes)
        for ring in range(1, rings + 1):
            inner = ringStarts[ring]
            outer = ringStarts[ring + 1] if ring < rings else -1
            for spoke in range(spokes):
                nxt = (spoke + 1) % spokes
                a, b = inner + spoke, inner + nxt
                edges.append((a, b))
                if ring < rings:
                    c, d = outer + spoke, outer + nxt
                    edges.extend(((a, c), (a, d), (b, d)))
        edgeA = np.asarray([edge[0] for edge in edges], dtype=np.int32)
        edgeB = np.asarray([edge[1] for edge in edges], dtype=np.int32)
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
        distance = np.sqrt(((xx - width * 0.5) / (width * 0.24)) ** 2 + ((yy - height * 0.5) / (height * 0.24)) ** 2)
        glowField = np.exp(-distance * distance * 2.2)
        topology = (np.asarray(radii, dtype=np.float32), np.asarray(angles, dtype=np.float32), edgeA, edgeB, glowField)
        scriptOp.store('webTopology', topology)

    radii, angles, edgeA, edgeB, glowField = topology
    seconds = time.time()
    speed = 0.5 + high * 1.9 + energy * 1.2
    radial = 0.12 + bass * 0.12 + beat * 0.07
    twist = 0.025 + high * 0.11
    phase = angles * 3.0 + radii * 11.0 - seconds * speed
    wave = np.sin(phase) * radial + np.sin(angles * 7.0 + seconds * 0.7) * radial * 0.28
    radius = np.maximum(0.0, radii * (1.0 + wave))
    angle = angles + np.sin(radii * 9.0 - seconds * speed * 0.65 + angles * 2.0) * twist
    centerX, centerY = width * 0.5, height * 0.5
    posX = centerX + np.cos(angle) * radius * width * 0.49
    posY = centerY + np.sin(angle) * radius * height * 0.48

    sampleCount = 24
    u = np.linspace(0.0, 1.0, sampleCount, dtype=np.float32)
    x1, x2 = posX[edgeA, None], posX[edgeB, None]
    y1, y2 = posY[edgeA, None], posY[edgeB, None]
    px = np.clip((x1 + (x2 - x1) * u).astype(np.int32), 0, width - 1)
    py = np.clip((y1 + (y2 - y1) * u).astype(np.int32), 0, height - 1)
    frame[py, px, :3] = rgb * (0.72 + energy * 0.28)
    frame[py, px, 3] = 1.0

    glow = glowField * (0.35 + energy * 0.25 + beat * 0.2)
    frame[:, :, :3] = np.maximum(frame[:, :, :3], glow[:, :, None])
    scriptOp.copyNumpyArray(frame)
    return

def onGetCookLevel(scriptOp):
    return CookLevel.ALWAYS

'''


def build_collage_visual():
	root = op('/project1')
	if root is None:
		raise RuntimeError('Open a TouchDesigner project before running this setup.')

	oldTop = root.op('collage_particles')
	if oldTop is not None:
		oldTop.destroy()
	oldCallbacks = root.op('collage_particles_callbacks')
	if oldCallbacks is not None:
		oldCallbacks.destroy()

	callbacks = root.create('textDAT', 'collage_particles_callbacks')
	callbacks.text = CALLBACKS
	top = root.create('scriptTOP', 'collage_particles')
	top.par.callbacks = callbacks.path
	top.nodeX = 0
	top.nodeY = 0
	top.openViewer()
	return top


collageParticleTOP = build_collage_visual()
print('Collage particle visual is listening at /api/td-state. Enable Sync to TouchDesigner on the collage page.')


