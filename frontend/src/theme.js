// Pink mode: a hidden theme. Cmd+Shift+P (Mac) or Ctrl+Shift+P (Windows) turns it on and off.
// The page blooms into soft pink from the Tandem logo (a circle that grows over the old look), and the
// choice is kept on this device. Nothing about the trip changes: only colors.

const KEY = "tandem.theme";
let onChange = () => {};

export const isPink = () => document.documentElement.dataset.theme === "pink";

function apply(pink) {
  if (pink) document.documentElement.dataset.theme = "pink";
  else delete document.documentElement.dataset.theme;
  try {
    if (pink) localStorage.setItem(KEY, "pink");
    else localStorage.removeItem(KEY);
  } catch { /* private mode: the theme just isn't remembered */ }
}

// Before the first paint, so a saved pink page never flashes black and white.
export function applySavedTheme() {
  try {
    if (localStorage.getItem(KEY) === "pink") document.documentElement.dataset.theme = "pink";
  } catch { /* no storage: default look */ }
}

// Where the bloom starts: the logo, or the top-left corner if it isn't on screen.
function origin() {
  const r = document.querySelector(".brand-mark")?.getBoundingClientRect();
  return r ? [r.left + r.width / 2, r.top + r.height / 2] : [24, 24];
}

export function toggleTheme() {
  const pink = !isPink();
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (still || !document.startViewTransition) {
    // No View Transitions (older Firefox/Safari): a quick color fade instead. Reduced motion: instant.
    if (!still) {
      document.documentElement.classList.add("theme-fade");
      setTimeout(() => document.documentElement.classList.remove("theme-fade"), 500);
    }
    apply(pink);
    onChange(pink);
    return;
  }
  const [x, y] = origin();
  const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  const t = document.startViewTransition(() => {
    apply(pink);
    onChange(pink);
  });
  t.ready.then(() => {
    document.documentElement.animate(
      { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
      { duration: 750, easing: "cubic-bezier(0.16, 1, 0.3, 1)", pseudoElement: "::view-transition-new(root)" },
    );
  }).catch(() => {});
}

// The secret shortcut. Firefox keeps Ctrl/Cmd+Shift+P for a private window, so there it does nothing.
export function listenForThemeShortcut(changed) {
  onChange = changed || (() => {});
  const onKey = (e) => {
    if (!(e.metaKey || e.ctrlKey) || !e.shiftKey || e.altKey || e.key.toLowerCase() !== "p") return;
    e.preventDefault();
    toggleTheme();
  };
  window.addEventListener("keydown", onKey);
  return () => window.removeEventListener("keydown", onKey);
}
