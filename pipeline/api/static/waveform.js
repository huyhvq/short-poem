/**
 * Waveform rendering with Web Audio API (`decodeAudioData`) and HTML5 `<canvas>`.
 * Zero external chart libraries.
 */

/**
 * Downsample decoded PCM channel samples into normalized amplitude peaks `[0..1]`.
 * @param {Float32Array|number[]|null|undefined} channelData
 * @param {number} [binCount=120]
 * @returns {number[]}
 */
export function extractWaveformPeaks(channelData, binCount = 120) {
  const count = Math.floor(Number(binCount));
  if (!channelData || !channelData.length || !Number.isFinite(count) || count <= 0) {
    return [];
  }

  const len = channelData.length;
  const rawPeaks = new Array(count);
  let globalMax = 0;

  for (let i = 0; i < count; i += 1) {
    const start = Math.floor((i * len) / count);
    const end = Math.min(len, Math.max(start + 1, Math.floor(((i + 1) * len) / count)));
    let peak = 0;
    for (let j = start; j < end; j += 1) {
      const sample = Math.abs(channelData[j] || 0);
      if (sample > peak) peak = sample;
    }
    rawPeaks[i] = peak;
    if (peak > globalMax) globalMax = peak;
  }

  if (globalMax <= 0) {
    return rawPeaks.fill(0);
  }
  return rawPeaks.map((peak) => Math.min(1, Math.max(0, peak / globalMax)));
}

function peakAmplitude(raw) {
  if (typeof raw === "number") {
    return Math.min(1, Math.max(0, Math.abs(raw)));
  }
  if (raw && typeof raw === "object") {
    const hi = Math.max(Math.abs(raw.min || 0), Math.abs(raw.max || 0));
    return Math.min(1, Math.max(0, hi));
  }
  return 0;
}

/**
 * Draw normalized peaks as symmetric vertical bars onto a 2D `<canvas>` context.
 * @param {HTMLCanvasElement|object} canvas
 * @param {Array<number|{min:number,max:number}>} peaks
 * @param {{color?: string, playedColor?: string, background?: string, playedRatio?: number}} [style]
 */
export function drawWaveformCanvas(
  canvas,
  peaks,
  { color = "#38bdf8", playedColor = "#f59e0b", background = "#0f172a", playedRatio = 0 } = {}
) {
  if (!canvas || typeof canvas.getContext !== "function") return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const width = Number(canvas.width) || 300;
  const height = Number(canvas.height) || 64;

  ctx.clearRect(0, 0, width, height);
  if (background && background !== "transparent") {
    ctx.fillStyle = background;
    ctx.fillRect(0, 0, width, height);
  }

  if (!Array.isArray(peaks) || peaks.length === 0) {
    ctx.fillStyle = color;
    ctx.fillRect(0, Math.floor(height / 2), width, 1);
    return;
  }

  const ratio = Number.isFinite(Number(playedRatio))
    ? Math.min(1, Math.max(0, Number(playedRatio)))
    : 0;
  const playedBins = Math.floor(ratio * peaks.length);
  const step = width / peaks.length;
  const barWidth = Math.max(1, step * 0.72);

  for (let i = 0; i < peaks.length; i += 1) {
    const amp = peakAmplitude(peaks[i]);
    const barHeight = Math.max(2, amp * Math.max(2, height - 4));
    const x = i * step + (step - barWidth) / 2;
    const y = (height - barHeight) / 2;
    ctx.fillStyle = i < playedBins ? playedColor : color;
    ctx.fillRect(x, y, barWidth, barHeight);
  }
}

/**
 * Fetch an audio URL, decode it via Web Audio `decodeAudioData`, extract peaks,
 * render onto `<canvas>`, and clean up the AudioContext when owned locally.
 * @param {{
 *   audioUrl: string,
 *   canvas: HTMLCanvasElement|object,
 *   fetchFn?: typeof fetch,
 *   AudioContextCtor?: typeof AudioContext,
 *   audioContext?: AudioContext,
 *   binCount?: number,
 *   style?: object,
 * }} options
 */
export async function loadAndDrawWaveform({
  audioUrl,
  canvas,
  fetchFn = globalThis.fetch,
  AudioContextCtor = globalThis.AudioContext || globalThis.webkitAudioContext,
  audioContext = null,
  binCount = 120,
  style = {},
}) {
  if (!audioUrl) {
    throw new Error("audioUrl is required");
  }
  if (typeof fetchFn !== "function") {
    throw new Error("fetchFn is not available");
  }

  const response = await fetchFn(audioUrl);
  if (!response || response.ok === false) {
    const status = response ? response.status : "unknown";
    throw new Error(`Failed to fetch audio (${status}): ${audioUrl}`);
  }
  const arrayBuffer = await response.arrayBuffer();

  let ctx = audioContext;
  let ownsContext = false;
  if (!ctx) {
    if (typeof AudioContextCtor !== "function") {
      throw new Error("AudioContext is not available");
    }
    ctx = new AudioContextCtor();
    ownsContext = true;
  }

  try {
    const audioBuffer = await ctx.decodeAudioData(arrayBuffer);
    const channelData = audioBuffer.getChannelData(0);
    const peaks = extractWaveformPeaks(channelData, binCount);
    drawWaveformCanvas(canvas, peaks, style);
    return {
      peaks,
      duration: Number(audioBuffer.duration || 0),
      sampleRate: Number(audioBuffer.sampleRate || 0),
    };
  } finally {
    if (ownsContext && ctx && typeof ctx.close === "function") {
      await ctx.close();
    }
  }
}
