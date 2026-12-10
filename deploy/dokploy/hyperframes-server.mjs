/**
 * Minimal HTTP wrapper around the HyperFrames CLI.
 *
 * Cadence POSTs an HTML composition here and gets back an MP4 path on the
 * shared volume. Keeping it this thin is deliberate: HyperFrames is driven by
 * its CLI, that CLI is the supported surface, and wrapping it in a long-lived
 * Node process would mean owning Chromium lifecycle bugs that the CLI already
 * handles (render locks, cancellation scopes, sandbox retries — all visible in
 * its src/utils/renderLock.ts and src/browser/launch.ts).
 *
 * One render at a time, by design. Each render launches Chromium; two at once
 * on a 2 GB container is an OOM kill, not throughput.
 */
import { spawn } from 'node:child_process';
import { mkdtemp, writeFile, rm, mkdir, symlink, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';

const PORT = Number(process.env.PORT || 8787);
const OUT_DIR = process.env.HYPERFRAMES_OUT || '/app/data/media';
const RENDER_TIMEOUT_MS = Number(process.env.RENDER_TIMEOUT_MS || 15 * 60 * 1000);

let busy = false;

function json(res, code, body) {
  const payload = JSON.stringify(body);
  res.writeHead(code, {
    'content-type': 'application/json',
    'content-length': Buffer.byteLength(payload),
  });
  res.end(payload);
}

async function readBody(req, limitBytes = 24 * 1024 * 1024) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > limitBytes) throw new Error('payload too large');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

function run(cmd, args, opts = {}) {
  return new Promise((resolve) => {
    const child = spawn(cmd, args, { ...opts, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    const timer = setTimeout(() => child.kill('SIGKILL'), RENDER_TIMEOUT_MS);
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, out, err });
    });
    child.on('error', (e) => {
      clearTimeout(timer);
      resolve({ code: -1, out, err: String(e) });
    });
  });
}

const server = createServer(async (req, res) => {
  if (req.method === 'GET' && req.url === '/health') {
    return json(res, 200, { ok: true, busy });
  }

  if (req.method !== 'POST' || req.url !== '/render') {
    return json(res, 404, { error: 'POST /render or GET /health' });
  }

  if (busy) {
    // Honest backpressure rather than queueing into an OOM.
    return json(res, 429, { error: 'a render is already running' });
  }

  let work;
  busy = true;
  try {
    const raw = await readBody(req);
    const {
      html,
      name = `hf_${Date.now()}`,
      width = 1080,
      height = 1920,
      fps = 30,
      durationMs,
      format = 'mp4',
      gifLoop = 0,
    } = JSON.parse(raw);

    if (!html || typeof html !== 'string') {
      return json(res, 400, { error: 'body needs an "html" string' });
    }

    const fmt = ['mp4', 'gif', 'webm', 'mov'].includes(String(format).toLowerCase())
      ? String(format).toLowerCase()
      : 'mp4';

    work = await mkdtemp(path.join(tmpdir(), 'hf-'));
    const input = path.join(work, 'index.html');
    await writeFile(input, html, 'utf8');
    await mkdir(OUT_DIR, { recursive: true });

    const sharedClips = process.env.CADENCE_CLIPS_DIR || path.join(OUT_DIR, 'clips');
    try {
      const st = await stat(sharedClips);
      if (st.isDirectory()) {
        await mkdir(path.join(work, 'assets'), { recursive: true });
        await symlink(sharedClips, path.join(work, 'assets', 'clips'), 'dir');
      }
    } catch (_) {}

    const safeName = String(name).replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 60) || 'render';
    const output = path.join(OUT_DIR, `${safeName}.${fmt}`);

    const args = [
      'render', work,
      '--output', output,
      '--format', fmt,
      '--fps', String(fmt === 'gif' ? Math.min(20, Number(fps) || 15) : fps),
      '--workers', '1',
      '--low-memory-mode',
      '--no-browser-gpu',
      '--quiet',
    ];
    if (fmt === 'gif') {
      args.push('--gif-loop', String(Number.isFinite(Number(gifLoop)) ? gifLoop : 0));
    }

    const result = await run('hyperframes', args, { cwd: work });

    if (result.code !== 0) {
      return json(res, 500, {
        error: 'render failed',
        exit: result.code,
        // The tail is where Chromium/ffmpeg say what actually went wrong.
        detail: (result.err || result.out).split('\n').slice(-12).join('\n'),
      });
    }
    return json(res, 200, { ok: true, output, name: path.basename(output) });
  } catch (err) {
    return json(res, 500, { error: String(err && err.message ? err.message : err) });
  } finally {
    busy = false;
    if (work) await rm(work, { recursive: true, force: true }).catch(() => {});
  }
});

server.listen(PORT, '0.0.0.0', () => {
  console.log(`hyperframes render worker on :${PORT} → ${OUT_DIR}`);
});

for (const sig of ['SIGTERM', 'SIGINT']) {
  process.on(sig, () => server.close(() => process.exit(0)));
}
