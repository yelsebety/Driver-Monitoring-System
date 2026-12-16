// The camera in My dashboard (the driver's page).
//
// Start: the browser asks "Allow camera?", shows the video, and opens a
// WebSocket to the API (ws://127.0.0.1:8000/ws/camera?token=...).
// About 10 times a second it sends one camera picture (JPEG); the API answers
// with the behavior, the boxes to draw and the voice clip to play
// (backend/app/live_camera.py + backend/core/frame_processor.py).
// The next picture is sent only after the answer, so a slow laptop simply
// processes fewer pictures per second instead of falling behind.
//
// R (mod_my_dashboard.R) starts and stops it with two messages:
//   dms_camera_start {ws_url, input}   dms_camera_stop {}
// and hears back through Shiny.setInputValue(input, {type, message, ...}).

(function () {
  var W = 640, H = 480, MIN_GAP_MS = 100;       // at most 10 pictures a second
  var cam = null;                               // the running camera, or null

  function el(id) { return document.getElementById(id); }

  function tell(input, data) {                  // -> R
    if (window.Shiny && input) {
      data.nonce = Math.random();
      Shiny.setInputValue(input, data, { priority: "event" });
    }
  }

  function setStatus(text, color) {
    var s = el("dms-cam-status");
    if (s) { s.textContent = text; s.style.color = color || "#555"; }
  }

  function showBox(show) {
    var b = el("dms-cam-box");
    if (b) b.style.display = show ? "block" : "none";
  }

  // ---------------------------------------------------------------- sound
  var currentAudio = null, audioCtx = null;

  function beep(times, freq) {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      for (var i = 0; i < times; i++) {
        var o = audioCtx.createOscillator(), g = audioCtx.createGain();
        o.frequency.value = freq; o.connect(g); g.connect(audioCtx.destination); g.gain.value = 0.3;
        var t = audioCtx.currentTime + i * 0.22;
        o.start(t); o.stop(t + 0.15);
      }
    } catch (e) {}
  }

  function play(clip) {
    if (!clip) return;
    if (clip.indexOf("beep:") === 0) {          // no voice clip on the server: beeps
      beep(clip === "beep:Drowsy" ? 3 : 2, clip === "beep:Drowsy" ? 2500 : 1500);
      return;
    }
    try {
      if (currentAudio) currentAudio.pause();   // a new message replaces the old one
      currentAudio = new Audio("dms-sounds/" + clip);
      currentAudio.play().catch(function () {});
    } catch (e) {}
  }

  // ---------------------------------------------------------------- drawing
  function draw(r) {
    var canvas = el("dms-cam-canvas"), video = el("dms-cam-video");
    if (!canvas || !video) return;
    var ctx = canvas.getContext("2d");
    // the picture as a mirror (more natural for the driver); boxes are mirrored too
    ctx.save(); ctx.translate(W, 0); ctx.scale(-1, 1);
    ctx.drawImage(video, 0, 0, W, H);
    ctx.restore();
    if (!r) return;
    var sx = W / (r.frame_size ? r.frame_size[0] : W), sy = H / (r.frame_size ? r.frame_size[1] : H);
    function box(b, color, width, label) {
      var x1 = W - b[2] * sx, x2 = W - b[0] * sx, y1 = b[1] * sy, y2 = b[3] * sy;
      ctx.strokeStyle = color; ctx.lineWidth = width; ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
      if (label) { ctx.fillStyle = color; ctx.font = "bold 15px Arial"; ctx.fillText(label, x1, Math.max(16, y1 - 6)); }
    }
    if (r.mouth) box(r.mouth, "#ff8000", 1, null);
    (r.boxes || []).forEach(function (d) { box(d.box, "#ffa000", 3, d.label + " (" + d.conf.toFixed(2) + ")"); });

    ctx.fillStyle = "rgba(0,0,0,0.55)"; ctx.fillRect(0, 0, W, 78);
    ctx.font = "bold 26px Arial";
    ctx.fillStyle = { "Normal": "#7CFC00", "Drowsy": "#ff5252", "Distracted": "#ffab40",
                      "Using Phone": "#e040fb", "Eating": "#18ffff", "Drinking": "#40c4ff" }[r.behavior] || "#fff";
    ctx.fillText(r.behavior, 12, 32);
    ctx.font = "16px Arial"; ctx.fillStyle = "#fff";
    ctx.fillText((r.reason || "") + "   |   EAR " + (r.ear == null ? "-" : r.ear.toFixed(2)) +
                 "   |   Head " + (r.head_pose || "-"), 12, 60);

    if (r.seconds_without_face != null) {
      ctx.fillStyle = "rgba(198,40,40,0.85)"; ctx.fillRect(0, H - 40, W, 40);
      ctx.fillStyle = "#fff"; ctx.font = "bold 18px Arial";
      ctx.fillText("No face - the session ends in " + Math.max(0, Math.ceil(15 - r.seconds_without_face)) + " s",
                   12, H - 13);
    }
    if (r.emergency_banner) {
      ctx.fillStyle = "rgba(198,0,0,0.9)"; ctx.fillRect(0, H / 2 - 30, W, 56);
      ctx.fillStyle = "#fff"; ctx.font = "bold 22px Arial";
      ctx.fillText("EMERGENCY - HELP HAS BEEN REQUESTED", 40, H / 2 + 6);
    }
  }

  function verificationText(v) {
    return { pending: ["Checking your face...", "#555"],
             verified: ["Face verified", "#2e7d32"],
             mismatch: ["The face in the seat is another driver: an admin will review this session.", "#c62828"],
             not_verified: ["Your face was not recognized: an admin will review this session.", "#ef6c00"]
           }[v] || ["", "#555"];
  }

  // ---------------------------------------------------------------- the loop
  function sendNext() {
    if (!cam || !cam.ws || cam.ws.readyState !== 1 || cam.waiting) return;
    var video = el("dms-cam-video");
    if (!video || video.readyState < 2) { setTimeout(sendNext, 100); return; }
    var wait = Math.max(0, MIN_GAP_MS - (Date.now() - cam.lastSent));
    setTimeout(function () {
      if (!cam || cam.waiting) return;
      cam.grab.getContext("2d").drawImage(video, 0, 0, W, H);
      cam.grab.toBlob(function (blob) {
        if (!cam || !blob || cam.ws.readyState !== 1) return;
        cam.waiting = true; cam.lastSent = Date.now();
        cam.ws.send(blob);
      }, "image/jpeg", 0.7);
    }, wait);
  }

  function stopTracks() {
    if (cam && cam.stream) cam.stream.getTracks().forEach(function (t) { t.stop(); });
  }

  function finish(message, color) {
    stopTracks();
    cam = null;
    setStatus(message, color);
    setTimeout(function () { if (!cam) showBox(false); }, 6000);
  }

  // Opened through the phone address (https://<computer>:8443, start_system.py --phone):
  // the camera connection goes through the same address, under /dms-api
  // (backend/phone_proxy.py passes it on to the API). On the computer itself: as given.
  function wsAddress(url) {
    if (window.location.protocol !== "https:") return url;
    var path = url.replace(/^wss?:\/\/[^\/]+/, "");
    return "wss://" + window.location.host + "/dms-api" + path;
  }

  function start(cfg) {
    if (cam) return;
    var input = cfg.input;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      tell(input, { type: "error", message: "This browser cannot open the camera here. On this computer open " +
                                            "http://127.0.0.1:3838; on a phone start the system with " +
                                            "python start_system.py --phone and open the https address it shows." });
      return;
    }
    showBox(true);
    setStatus("Opening the camera... allow it when the browser asks.", "#555");
    // facingMode "user": on a phone, the front camera (the one that sees the driver)
    navigator.mediaDevices.getUserMedia({ video: { width: W, height: H, facingMode: "user" }, audio: false })
      .then(function (stream) {
        var video = el("dms-cam-video");
        video.srcObject = stream; video.play();
        var grab = document.createElement("canvas"); grab.width = W; grab.height = H;
        cam = { stream: stream, grab: grab, waiting: false, lastSent: 0, input: input, last: null };
        var ws = new WebSocket(wsAddress(cfg.ws_url));
        ws.binaryType = "arraybuffer";
        cam.ws = ws;
        ws.onmessage = function (ev) {
          var m; try { m = JSON.parse(ev.data); } catch (e) { return; }
          if (!cam) return;
          if (m.type === "loading") setStatus(m.message, "#555");
          else if (m.type === "started") {
            setStatus("Session " + m.session_code + " is running." +
                      (m.face_check ? " Checking your face..." : ""), "#2e7d32");
            tell(input, { type: "started", session_code: m.session_code });
            sendNext();
          } else if (m.type === "result") {
            cam.waiting = false; cam.last = m;
            draw(m); play(m.play);
            var v = verificationText(m.verification_status);
            setStatus("Session " + m.session_code + " is running - " + m.saved + " events saved." +
                      (v[0] ? "  " + v[0] : ""), v[1] === "#555" ? "#2e7d32" : v[1]);
            sendNext();
          } else if (m.type === "info") {
            play(m.play); setStatus(m.message, "#2e7d32");
          } else if (m.type === "ended") {
            tell(input, { type: "ended", reason: m.reason, message: m.message });
            finish(m.message, m.reason === "manual_stop" ? "#555" : "#c62828");
          } else if (m.type === "error") {
            tell(input, { type: "error", message: m.message });
            finish(m.message, "#c62828");
          }
        };
        ws.onclose = function () {
          if (cam && cam.ws === ws) {
            tell(input, { type: "ended", reason: "connection", message: "The connection to the API was closed." });
            finish("The connection to the API was closed.", "#c62828");
          }
        };
        ws.onerror = function () {
          if (cam && cam.ws === ws) {
            tell(input, { type: "error", message: "Cannot reach the API at " + cfg.ws_url.split("/ws/")[0] +
                                                  ". Is it running?" });
            finish("Cannot reach the API.", "#c62828");
          }
        };
        (function preview() {                    // keep the video moving between answers
          if (!cam) return;
          if (cam.waiting || !cam.last) draw(cam.last);
          requestAnimationFrame(preview);
        })();
      })
      .catch(function (e) {
        var msg = (e && e.name === "NotAllowedError")
          ? "The camera was blocked. Click the camera icon in the address bar, allow it, and press Start again."
          : "The camera could not be opened (" + (e && e.name ? e.name : e) + "). Is another program using it?";
        tell(input, { type: "error", message: msg });
        finish(msg, "#c62828");
      });
  }

  function stop() {
    if (cam && cam.ws && cam.ws.readyState === 1) {
      setStatus("Ending the session...", "#555");
      cam.ws.send(JSON.stringify({ type: "stop" }));
    } else {
      finish("Session ended.", "#555");
    }
  }

  function send(type) {
    if (cam && cam.ws && cam.ws.readyState === 1) cam.ws.send(JSON.stringify({ type: type }));
  }

  if (window.Shiny) {
    Shiny.addCustomMessageHandler("dms_camera_start", start);
    Shiny.addCustomMessageHandler("dms_camera_stop", function (m) { stop(); });
    Shiny.addCustomMessageHandler("dms_camera_send", function (m) { send(m.type); });
  } else {
    document.addEventListener("DOMContentLoaded", function () {
      Shiny.addCustomMessageHandler("dms_camera_start", start);
      Shiny.addCustomMessageHandler("dms_camera_stop", function (m) { stop(); });
      Shiny.addCustomMessageHandler("dms_camera_send", function (m) { send(m.type); });
    });
  }
  // closing or reloading the page ends the session (the API sees the camera stop)
  window.addEventListener("beforeunload", function () { if (cam && cam.ws) cam.ws.close(); });
})();
