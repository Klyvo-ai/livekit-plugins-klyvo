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
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #050608;
         color: #f2f2f2; font: 16px/1.4 system-ui, sans-serif; }
  main { width: min(420px, 100% - 32px); text-align: center; }
  klyvo-avatar { display: block; width: 100%; aspect-ratio: 1; border-radius: 16px; overflow: hidden; background: #15161a; }
  #status { min-height: 2.8em; margin: 12px 0; color: #c9c9cf; }
  button { font: inherit; padding: 10px 18px; border: 0; border-radius: 999px; cursor: pointer;
           background: #fdbddc; color: #050608; }
  button:disabled { opacity: .45; cursor: default; }
</style>
<script src="__API__/v1/player/klyvo-avatar.js"></script>
<script src="__API__/v1/player/klyvo-connect.js"></script>
</head>
<body><main>
  <klyvo-avatar id="avatar"></klyvo-avatar>
  <p id="status">Press Start and allow the microphone.</p>
  <button id="start">Start</button> <button id="end" disabled>End</button>
  <audio id="agent-audio" autoplay></audio>
</main>
<script type="module">
  import { Room, RoomEvent } from "https://cdn.jsdelivr.net/npm/livekit-client@2.26.3/+esm";

  const $ = (id) => document.getElementById(id);
  const say = (text) => { $("status").textContent = text; };
  const avatarEl = $("avatar");
  let room, unlink;

  avatarEl.addEventListener("klyvo-ready", () => say("Say hello! You can interrupt the agent at any time."));
  avatarEl.addEventListener("klyvo-error", (e) => say(`Avatar unavailable (${e.detail.code}): the voice continues.`));
  avatarEl.addEventListener("klyvo-sound-blocked", () => say("Tap the page to turn the sound on."));

  async function start() {
    $("start").disabled = true;
    say("Connecting...");
    avatarEl.enableSound();
    try {
      const { url, token } = await (await fetch("/token", { method: "POST" })).json();
      room = new Room();
      room.on(RoomEvent.TrackSubscribed, (track, pub, participant) => {
        if (track.kind === "audio") $("agent-audio").srcObject = new MediaStream([track.mediaStreamTrack]);
      });
      room.on(RoomEvent.Disconnected, () => end("Disconnected."));
      unlink = KlyvoConnect.livekit(room, avatarEl);   // reads the session from the agent's attributes
      await room.connect(url, token);
      await room.localParticipant.setMicrophoneEnabled(true);
      $("end").disabled = false;
      say("Waiting for the agent...");
    } catch (error) { end(`Could not start: ${error.message || error}`); }
  }

  async function end(message) {
    const r = room; room = null;
    try { unlink?.(); } catch {}
    try { avatarEl.end(); } catch {}
    try { await r?.disconnect(); } catch {}
    unlink = null;
    $("agent-audio").srcObject = null;
    $("end").disabled = true; $("start").disabled = false;
    if (message) say(message);
  }

  $("start").addEventListener("click", start);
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
