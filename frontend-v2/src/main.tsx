import React from "react";
import ReactDOM from "react-dom/client";
import { HashRouter } from "react-router-dom";
import { App } from "./App";
import { syncThemeColor } from "./components/AppShell";
import { applyAppearance, readLook, readNav, readSkin, readTheme } from "./lib/appearance";
import "./styles/tokens.css";
import "./styles/app.css";
import "./styles/pro-dashboard.css";
import "./styles/pro-shell.css";
import "./styles/light.css";
import "./styles/fd-shared.css";
import "./styles/fleetdeck-app.css";
import "./styles/overview-fd.css";
import "./styles/overview-grid.css";
import "./styles/mobile.css";
import "./styles/glass.css";
import "./styles/glass-menu.css";
import "./styles/glass/overview.css";
import "./styles/glass/data.css";
import "./styles/glass/control.css";
import "./styles/glass/admin.css";
import "./styles/glass/hero.css";

// Temaet sættes før første billede, så baggrund og statuslinje ikke blinker hvidt.
const root = document.documentElement;
const theme = readTheme();
applyAppearance(root, readLook(), readSkin(), readNav(), theme !== "system" ? theme : window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light");
syncThemeColor();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <HashRouter>
      <App />
    </HashRouter>
  </React.StrictMode>,
);
