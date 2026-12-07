const mediaPanel = document.querySelector('#td-visual');
const mediaContext = mediaPanel.getContext('2d');
const mediaStatus = document.querySelector('#visual-status');
const soundButton = document.querySelector('#sound-toggle');
const syncButton = document.querySelector('#td-sync');
const streamHost = '127.0.0.1:8766';
let mediaSocket = null;
let connectionId = 0;
let retry = null;
let streamReady = false;
let audioContext = null;
let audioTime = 0;
let sampleRate = 44100;
let drawing = false;
let latestPicture = null;
let firstAudioTime = Infinity;
let lastFrameAt = 0;
let freshFrames = 0;
let healthTimer;
const staleAfter = 2000;

function displaySignal(text) {
  if (mediaStatus.textContent === text) return;
  mediaStatus.textContent = text;
  const live = text === 'Live';
  mediaStatus.closest('.signal').dataset.state = live ? 'live' : 'idle';
  document.querySelector('#signal-heading').textContent = live ? 'Live signal' : 'Signal';
}

function displayAudio() {
  const state = audioContext?.state;
  const now = audioContext?.currentTime;
  const playing = state === 'running' && now >= firstAudioTime && now < audioTime;
  const label = !audioContext ? 'Stopped' : state !== 'running' ? state : playing ? 'Playing' : 'Waiting';
  const output = document.querySelector('#audio-status');
  if (output.textContent !== label) output.textContent = label;
}

function updateMediaControls() {
  displayAudio();
  soundButton.disabled = !streamReady || (!pieces.length && !audioContext);
  soundButton.textContent = audioContext ? 'Stop music' : 'Play music';
  soundButton.setAttribute('aria-pressed', String(!!audioContext));
  syncButton.textContent = tdSyncEnabled ? 'Disconnect TouchDesigner' : 'Connect TouchDesigner';
  syncButton.setAttribute('aria-pressed', String(tdSyncEnabled));
}

function stopAudio() {
  const previous = audioContext;
  audioContext = null;
  audioTime = 0;
  firstAudioTime = Infinity;
  if (previous) previous.close().catch(() => {});
  if (streamReady && mediaSocket?.readyState === WebSocket.OPEN) mediaSocket.send('stop');
  updateMediaControls();
}

function playChunk(packet) {
  if (!audioContext || audioContext.state !== 'running') return;
  const frames = (packet.byteLength - 1) / 4;
  if (!Number.isInteger(frames) || !frames) return;
  const now = audioContext.currentTime;
  if (audioTime > now + 0.35) return;
  const buffer = audioContext.createBuffer(2, frames, sampleRate);
  const pcm = new DataView(packet, 1);
  for (let ch = 0; ch < 2; ch++) {
    const channel = buffer.getChannelData(ch);
    for (let i = 0; i < frames; i++) channel[i] = pcm.getInt16(4 * i + 2 * ch, true) / 32768;
  }
  const source = audioContext.createBufferSource();
  source.buffer = buffer;
  source.connect(audioContext.destination);
  if (audioTime < now + 0.005) {
    if (audioTime <= now) firstAudioTime = now + 0.10;
    audioTime = now + 0.10;
  }
  source.start(audioTime);
  audioTime += buffer.duration;
  if (document.querySelector('#audio-status').textContent !== 'Playing') displayAudio();
}

async function paintLatest() {
  if (drawing) return;
  drawing = true;
  try {
    while (latestPicture) {
      const { blob, id } = latestPicture;
      latestPicture = null;
      const frame = await createImageBitmap(blob);
      if (id === connectionId) {
        mediaContext.drawImage(frame, 0, 0, mediaPanel.width, mediaPanel.height);
        const now = performance.now();
        freshFrames = lastFrameAt && now - lastFrameAt < staleAfter ? freshFrames + 1 : 1;
        lastFrameAt = now;
        displaySignal(freshFrames >= 2 ? 'Live' : 'Waiting for stream');
      }
      frame.close();
    }
  } catch {
    freshFrames = 0;
    if (streamReady) displaySignal('Frame decode error');
  } finally {
    drawing = false;
  }
}

function resetMedia() {
  ++connectionId;
  clearInterval(healthTimer);
  lastFrameAt = freshFrames = 0;
  clearTimeout(retry);
  streamReady = false;
  stopAudio();
  const previous = mediaSocket;
  mediaSocket = null;
  if (previous) previous.close();
  latestPicture = null;
  mediaContext.clearRect(0, 0, mediaPanel.width, mediaPanel.height);
}

async function connectMedia() {
  resetMedia();
  if (!tdSyncEnabled) return;
  const id = connectionId;
  displaySignal('Connecting');
  function disconnected(reason = 'Disconnected · retrying') {
    if (id !== connectionId) return;
    resetMedia();
    displaySignal(reason);
    retry = setTimeout(connectMedia, 2000);
  }
  try {
    const response = await fetch('http://' + streamHost + '/session', {
      cache: 'no-store', credentials: 'omit', signal: AbortSignal.timeout(4000)
    });
    if (!response.ok) throw new Error();
    const token = await response.text();
    if (id !== connectionId) return;
    const socket = new WebSocket('ws://' + streamHost + '/');
    mediaSocket = socket;
    socket.binaryType = 'arraybuffer';
    retry = setTimeout(() => disconnected('Handshake timeout · retrying'), 5000);
    socket.onopen = () => { if (id === connectionId) socket.send(token); };
    socket.onclose = () => disconnected();
    socket.onerror = () => disconnected('Connection error · retrying');
    socket.onmessage = ({ data }) => {
      if (id !== connectionId) return;
      if (typeof data === 'string') {
        let format;
        try { format = JSON.parse(data); } catch { return disconnected('Invalid stream format'); }
        if (format?.channels !== 2 || !(format.sampleRate > 0)) return disconnected('Invalid stream format');
        clearTimeout(retry);
        sampleRate = format.sampleRate;
        streamReady = true;
        displaySignal('Connected · waiting for frames');
        const connectedAt = performance.now();
        clearInterval(healthTimer);
        healthTimer = setInterval(() => {
          displayAudio();
          const age = performance.now() - (lastFrameAt || connectedAt);
          if (age >= staleAfter && lastFrameAt) displaySignal('Stale stream');
          if (age >= 8000) disconnected('Stream timeout · retrying');
        }, 200);
        updateMediaControls();
        return;
      }
      const tag = new Uint8Array(data)[0];
      if (tag === 2) playChunk(data);
      if (tag === 1) {
        latestPicture = { blob: new Blob([new Uint8Array(data, 1)], { type: 'image/jpeg' }), id };
        paintLatest();
      }
    };
  } catch {
    disconnected('Connection error · retrying');
  }
}

soundButton.addEventListener('click', async () => {
  if (audioContext) return stopAudio();
  if (!streamReady) return;
  try {
    const ctx = new AudioContext();
    audioContext = ctx;
    ctx.addEventListener('statechange', displayAudio);
    await ctx.resume();
    if (ctx !== audioContext || !streamReady) return;
    mediaSocket.send('play');
    updateMediaControls();
  } catch {
    stopAudio();
    statusText('Could not start audio playback in this browser.');
  }
});

syncButton.addEventListener('click', () => {
  tdSyncEnabled = !tdSyncEnabled;
  if (tdSyncEnabled) {
    queueTDState();
    connectMedia();
  } else {
    resetMedia();
    displaySignal('Disconnected');
  }
});

window.addEventListener('pagehide', resetMedia);
window.addEventListener('pageshow', e => { if (e.persisted && tdSyncEnabled) connectMedia(); });
window.addEventListener('focus', () => load().catch(error => statusText(error.message)));
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) load().catch(error => statusText(error.message));
});
load().then(() => connectMedia()).catch(error => statusText(error.message));
