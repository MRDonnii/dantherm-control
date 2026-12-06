import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/studio.css";
import { applyTheme, readThemeChoice } from "./api";
import { App } from "./App";

applyTheme(readThemeChoice());

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
