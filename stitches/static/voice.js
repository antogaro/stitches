/* Hands-free voice control for the counter.
 *
 * Speech recognition runs entirely in this browser (Vosk compiled to WebAssembly);
 * no audio leaves the machine. The recognizer is restricted to a tiny grammar, so
 * it only ever answers "next", "back", "undo" or [unk] (anything else).
 *
 * Commands are sent through htmx one after another, in order, so two commands
 * spoken in a row can never overwrite each other and lose a stitch.
 *
 * The microphone needs a secure context: https://, or http://localhost.
 */
(function () {
  "use strict";

  const VOSK_JS = "/static/vosk/vosk.js";
  const MODEL_URL = "/static/vosk/vosk-model-small-en-us-0.15.tar.gz";
  const COMMANDS = { next: "next", back: "back", undo: "back" };
  const GRAMMAR = JSON.stringify([...Object.keys(COMMANDS), "[unk]"]);
  // Words recognised with less confidence than this are ignored (and reported as unsure).
  // A guess: tune it against real use, and see the "unsure" messages in the status line.
  const MIN_CONF = 0.5;

  /** Turn a Vosk result into commands. Pure function, unit-tested with node. */
  function interpret(result, minConf = MIN_CONF) {
    const words =
      Array.isArray(result.result) && result.result.length
        ? result.result
        : String(result.text || "").split(/\s+/).filter(Boolean).map((word) => ({ word }));
    const actions = [];
    const unsure = [];
    for (const { word, conf } of words) {
      const action = COMMANDS[String(word).toLowerCase()];
      if (!action) continue;
      if (conf !== undefined && conf < minConf) unsure.push(word);
      else actions.push(action);
    }
    return { actions, unsure };
  }

  if (typeof module !== "undefined") module.exports = { interpret, COMMANDS, MIN_CONF };
  if (typeof document === "undefined") return;

  // ---- browser side ---------------------------------------------------------------

  const toggle = document.getElementById("voice-toggle");
  const statusEl = document.getElementById("voice-status");
  if (!toggle || !statusEl) return;

  const state = { listening: false, busy: false, model: null, ctx: null, stream: null, node: null, source: null, rec: null };
  let queue = Promise.resolve(); // commands run strictly in order

  const say = (msg) => (statusEl.textContent = msg);

  function fire(action) {
    const button = document.querySelector(`[data-cmd="${action}"]`);
    const url = button && button.getAttribute("hx-post");
    if (!url) return;
    beep(action);
    queue = queue
      .then(() => htmx.ajax("POST", url, { target: "#counter", swap: "outerHTML" }))
      .catch((err) => console.error("voice command failed", err));
  }

  function beep(action) {
    const ctx = state.ctx;
    if (!ctx) return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.frequency.value = action === "next" ? 880 : 440; // high = forward, low = back
    gain.gain.value = 0.08;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.08);
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const el = document.createElement("script");
      el.src = src;
      el.onload = resolve;
      el.onerror = () => reject(new Error("missing-assets"));
      document.head.appendChild(el);
    });
  }

  async function getModel() {
    if (!state.model) {
      if (!window.Vosk) await loadScript(VOSK_JS);
      state.model = await window.Vosk.createModel(MODEL_URL);
    }
    return state.model;
  }

  function onResult(result) {
    const { actions, unsure } = interpret(result);
    actions.forEach(fire);
    if (actions.length) say(`Heard: ${actions.join(", ")}`);
    else if (unsure.length) say(`Not sure about "${unsure.join(" ")}" - ignored`);
    console.debug("vosk result", result);
  }

  async function start() {
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      say("The microphone needs https:// or http://localhost. This address is neither.");
      return;
    }
    state.busy = true;
    toggle.disabled = true;
    // Create the AudioContext inside the click so autoplay rules let it run.
    const ctx = new AudioContext();
    state.ctx = ctx;
    try {
      say("Loading voice model (about 40 MB, first time only)...");
      const model = await getModel();
      say("Waiting for microphone permission...");
      state.stream = await navigator.mediaDevices.getUserMedia({
        video: false,
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
      await ctx.resume();

      const rec = new model.KaldiRecognizer(ctx.sampleRate, GRAMMAR);
      rec.setWords(true);
      rec.on("result", (m) => onResult(m.result));
      rec.on("partialresult", (m) => {
        if (m.result.partial) say(`Hearing: ${m.result.partial}`);
      });
      rec.on("error", (m) => say(`Voice error: ${m.error}`));
      state.rec = rec;

      // ScriptProcessor is deprecated but works in every browser without an extra worklet file.
      state.node = ctx.createScriptProcessor(4096, 1, 1);
      state.node.onaudioprocess = (e) => {
        try {
          rec.acceptWaveform(e.inputBuffer);
        } catch (err) {
          console.error("acceptWaveform failed", err);
        }
      };
      state.source = ctx.createMediaStreamSource(state.stream);
      state.source.connect(state.node);
      state.node.connect(ctx.destination); // required by Chrome; we never write output, so it is silent

      state.listening = true;
      toggle.textContent = "🎤 Voice: on";
      say('Listening. Say "next", "back" or "undo".');
    } catch (err) {
      await stop();
      if (err && err.message === "missing-assets") {
        say("Voice files are missing. Run scripts/fetch-vosk.sh once, then reload.");
      } else if (err && err.name === "NotAllowedError") {
        say("Microphone access was blocked. Allow it in the browser's site settings.");
      } else {
        say(`Could not start voice control: ${err && err.message ? err.message : err}`);
      }
      console.error(err);
    } finally {
      state.busy = false;
      toggle.disabled = false;
    }
  }

  async function stop() {
    state.listening = false;
    if (state.node) state.node.onaudioprocess = null;
    for (const part of [state.source, state.node]) if (part) part.disconnect();
    if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
    if (state.rec) state.rec.remove();
    if (state.ctx && state.ctx.state !== "closed") await state.ctx.close();
    Object.assign(state, { ctx: null, stream: null, node: null, source: null, rec: null });
    toggle.textContent = "🎤 Voice: off";
  }

  toggle.addEventListener("click", async () => {
    if (state.busy) return;
    if (state.listening) {
      await stop();
      say("Voice control off.");
    } else {
      await start();
    }
  });
})();
