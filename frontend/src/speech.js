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
