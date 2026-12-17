import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/ibm-plex-sans/latin-700.css";
import App from "./App.jsx";
import ShareView from "./ShareView.jsx";
import "./styles.css";
import { applySavedTheme } from "./theme.js";

applySavedTheme();

// /s/<id> is a shared ride (Share my ETA): a friend following the rider, not the planner.
const shared = window.location.pathname.match(/^\/s\/([\w-]{8,64})\/?$/);

createRoot(document.getElementById("root")).render(
  <StrictMode>
    {shared ? <ShareView id={shared[1]} /> : <App />}
  </StrictMode>,
);
