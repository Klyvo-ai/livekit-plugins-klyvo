"""Page and token endpoint for examples/agent.py.

    python examples/web.py        # http://localhost:7890

Serves the visitor page at "/" and "/token", which gives the page a LiveKit token for a
new room (the agent is dispatched to it). Only for local testing: in production, mint
tokens in your own backend, behind your login.
"""

from __future__ import annotations

import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dotenv import load_dotenv
from livekit import api

load_dotenv()

PORT = int(os.getenv("PORT", "7890"))
KLYVO_API = os.getenv("KLYVO_BASE_URL", "https://api.klyvo-ai.com").rstrip("/")

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LiveKit agent with a Klyvo avatar</title>
<style>
  :root { color-scheme: dark; --bg: #050608; --panel: #101114; --line: #24262c; --text: #f2f2f4; --muted: #a3a5ad;
          --accent: #fdbddc; --on-accent: #050608; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; background: var(--bg); color: var(--text);
         font: 16px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; display: grid; place-items: center; }
  .app { width: min(1040px, 100% - 32px); padding: 24px 0; display: grid; gap: 16px; }
  header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  h1 { margin: 0; font-size: 17px; font-weight: 600; }
  .status { display: inline-flex; align-items: center; gap: 8px; color: var(--muted); font-size: 14px; }
  .status::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: #55575f; }
  .status[data-state="live"]::before { background: #6fd39b; }
  .status[data-state="speaking"]::before { background: var(--accent); }
  .status[data-state="error"]::before { background: #ff6b6b; }
  .stage { display: grid; gap: 16px; grid-template-columns: 1fr; }
  @media (min-width: 820px) { .stage { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); } }
  klyvo-avatar { display: block; width: 100%; aspect-ratio: 1; border-radius: 16px; overflow: hidden; background: var(--panel); }
  .chat { position: relative; min-height: 240px; max-height: min(520px, 60vh); background: var(--panel);
          border: 1px solid var(--line); border-radius: 16px; overflow-y: auto; padding: 16px; }
  @media (min-width: 820px) { .chat { max-height: none; aspect-ratio: 1; } }
  .chat ol { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
  .chat .empty { margin: 0; color: var(--muted); }
  .chat ol:not(:empty) + .empty { display: none; }
  .msg { max-width: 85%; padding: 8px 12px; border-radius: 14px; background: #1c1d22; white-space: pre-wrap; }
  .msg.you { justify-self: end; background: var(--accent); color: var(--on-accent); }
  .msg.draft { opacity: .6; }
  .bar { display: flex; flex-wrap: wrap; gap: 10px; }
  button { font: inherit; padding: 10px 18px; border-radius: 999px; cursor: pointer; border: 1px solid var(--line);
           background: transparent; color: var(--text); }
  button.primary { background: var(--accent); color: var(--on-accent); border-color: var(--accent); }
  button:disabled { opacity: .4; cursor: default; }
  button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
</style>
<script src="__API__/v1/player/klyvo-avatar.js"></script>
<script src="__API__/v1/player/klyvo-connect.js"></script>
</head>
<body><main class="app">
  <header><h1>LiveKit agent with a Klyvo avatar</h1><span id="status" class="status" role="status">Ready</span></header>
  <section class="stage">
    <klyvo-avatar id="avatar"></klyvo-avatar>
    <div class="chat" id="chat"><ol id="log"></ol><p class="empty">Press Start and allow the microphone. The conversation appears here.</p></div>
  </section>
  <div class="bar">
    <button id="start" class="primary">Start conversation</button>
    <button id="mic" disabled>Mute microphone</button>
    <button id="end" disabled>End</button>
  </div>
  <audio id="agent-audio" autoplay></audio>
</main>
<script type="module">
  import { Room, RoomEvent } from "https://cdn.jsdelivr.net/npm/livekit-client@2.26.3/+esm";

  const $ = (id) => document.getElementById(id);
  const avatarEl = $("avatar");
  let room, unlink, micOn = true;

  function status(text, state = "") { $("status").textContent = text; $("status").dataset.state = state; }

  // One bubble per transcript segment; it grows while the text streams in. The visitor's words can
  // arrive just after the agent started answering: then they go above that answer.
  const bubbles = new Map();
  function show(id, who, text, final) {
    if (!text.trim()) return;
    let li = bubbles.get(id);
    if (!li) {
      li = document.createElement("li");
      li.dataset.t = Date.now();
      bubbles.set(id, li);
      const last = $("log").lastElementChild;
      if (who === "you" && last?.classList.contains("agent") && Date.now() - last.dataset.t < 3000) last.before(li);
      else $("log").append(li);
    }
    li.className = `msg ${who}${final ? "" : " draft"}`;
    li.textContent = text.trim();
    $("chat").scrollTop = $("chat").scrollHeight;
  }

  avatarEl.addEventListener("klyvo-ready", () => status("Say hello. You can interrupt at any time.", "live"));
  avatarEl.addEventListener("klyvo-speaking", () => status("Speaking", "speaking"));
  avatarEl.addEventListener("klyvo-silence", () => room && status("Listening", "live"));
  avatarEl.addEventListener("klyvo-error", (e) => status(`Avatar unavailable (${e.detail.code}). The voice continues.`, "error"));
  avatarEl.addEventListener("klyvo-sound-blocked", () => status("Tap the page to turn the sound on.", "error"));

  async function start() {
    $("start").disabled = true;
    status("Connecting");
    avatarEl.enableSound();
    try {
      const res = await fetch("/token", { method: "POST" });
      if (!res.ok) throw new Error(`token request failed (${res.status})`);
      const { url, token } = await res.json();
      room = new Room();
      room.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === "audio") $("agent-audio").srcObject = new MediaStream([track.mediaStreamTrack]);
      });
      room.on(RoomEvent.Disconnected, () => end("Disconnected."));
      room.on(RoomEvent.ParticipantDisconnected, (p) => { if (p.isAgent || p.kind === 4) end("The agent left."); });
      // The agent sends its transcripts (and the visitor's) as text streams.
      room.registerTextStreamHandler("lk.transcription", async (reader, participant) => {
        const attrs = reader.info.attributes || {};
        const trackSid = attrs["lk.transcribed_track_id"];
        const mine = participant.identity === room?.localParticipant.identity ||
          [...(room?.localParticipant.trackPublications.values() || [])].some((p) => p.trackSid === trackSid);
        const id = attrs["lk.segment_id"] || reader.info.id;
        let text = "";
        for await (const chunk of reader) { text += chunk; show(id, mine ? "you" : "agent", text, false); }
        // the visitor's words come as interim results first; the agent's are final when the stream ends
        const final = !mine || (reader.info.attributes || {})["lk.transcription_final"] !== "false";
        show(id, mine ? "you" : "agent", text, final);
      });
      unlink = KlyvoConnect.livekit(room, avatarEl);   // reads the session from the agent's attributes
      await room.connect(url, token);
      await room.localParticipant.setMicrophoneEnabled(true);
      micOn = true;
      $("mic").disabled = $("end").disabled = false;
      status("Waiting for the agent");
    } catch (error) { end(`Could not start: ${error.message || error}`); }
  }

  async function toggleMic() {
    if (!room) return;
    try {
      await room.localParticipant.setMicrophoneEnabled(!micOn);
      micOn = !micOn;
      $("mic").textContent = micOn ? "Mute microphone" : "Unmute microphone";
    } catch (error) { status(`Microphone: ${error.message || error}`, "error"); }
  }

  async function end(message) {
    const r = room; room = null;
    try { unlink?.(); } catch {}
    try { avatarEl.end(); } catch {}
    try { await r?.disconnect(); } catch {}
    unlink = null;
    $("agent-audio").srcObject = null;
    $("mic").textContent = "Mute microphone";
    $("mic").disabled = $("end").disabled = true; $("start").disabled = false;
    if (message) status(message);
  }

  $("start").addEventListener("click", start);
  $("mic").addEventListener("click", toggleMic);
  $("end").addEventListener("click", () => end("Conversation ended."));
</script></body></html>"""


LOCAL_HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}


class Handler(BaseHTTPRequestHandler):
    def _local(self) -> bool:
        # local testing only: refuse requests that name another host (DNS rebinding) or another site
        if self.headers.get("Host") not in LOCAL_HOSTS:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin.split("://", 1)[-1] in LOCAL_HOSTS

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if not self._local():
            return self._send(403, b"forbidden", "text/plain")
        if self.path != "/":
            return self._send(404, b"not found", "text/plain")
        page = PAGE.replace("__API__", json.dumps(KLYVO_API)[1:-1])
        self._send(200, page.encode(), "text/html; charset=utf-8")

    # DO NOT DEPLOY: anyone who reaches /token can join a room with your agent
    def do_POST(self) -> None:  # noqa: N802
        if not self._local():
            return self._send(403, b"forbidden", "text/plain")
        if self.path != "/token":
            return self._send(404, b"not found", "text/plain")
        room = "klyvo-" + secrets.token_hex(4)
        token = (
            api.AccessToken(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
            .with_identity("visitor-" + secrets.token_hex(3))
            .with_grants(api.VideoGrants(room_join=True, room=room))
            .to_jwt()
        )
        body = json.dumps({"url": os.environ["LIVEKIT_URL"], "token": token}).encode()
        self._send(200, body, "application/json")

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    print(f"Open http://localhost:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
