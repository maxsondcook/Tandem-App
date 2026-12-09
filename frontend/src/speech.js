/** Browser speech-to-text. "stop" or "off" at the end ends listening and is not part of the address. */

export function speechRecognitionSupported() {
  return typeof window !== "undefined"
    && !!(window.SpeechRecognition || window.webkitSpeechRecognition);
}

const STOP_AT_END = /^(.*?)(?:\s+)?\b(stop|off)\b[\s.!?]*$/i;

export function applyTranscript(raw) {
  const text = String(raw || "").replace(/\s+/g, " ").trim();
  const match = text.match(STOP_AT_END);
  if (!match) return { text, stop: false };
  return { text: match[1].trim(), stop: true };
}

export function recognitionConstructor() {
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

/** Spoken directions. Empty text unlocks speech after a tap. No-op if the browser cannot speak. */
export function speak(message) {
  try {
    const synth = window.speechSynthesis;
    if (!synth || typeof window.SpeechSynthesisUtterance !== "function") return;
    synth.cancel();
    const utter = new window.SpeechSynthesisUtterance(message == null ? "" : String(message));
    utter.lang = "en-US";
    utter.rate = 1;
    window.setTimeout(() => {
      try { synth.speak(utter); } catch { /* unsupported */ }
    }, 0);
  } catch { /* unsupported */ }
}
