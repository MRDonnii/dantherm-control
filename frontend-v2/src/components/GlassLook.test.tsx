// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { AppShell } from "./AppShell";
import { plantStatus } from "./GlassSidebar";
import { readLook, readNav, readSkin, readTheme, saveAppearance } from "../lib/appearance";

const api = vi.hoisted(() => ({ permissions: ["control", "configure", "diagnostics", "system", "users"] as string[], update: false }));
vi.mock("../lib/api", () => ({
  requestJson: async (endpoint: string) => endpoint === "/api/auth/status"
    ? { csrf: "t", configured: true, enabled: true, authenticated: true, username: "ejer", role: "user", permissions: api.permissions }
    : { available: true, bus_traffic: true, version: "1.2.0", effective_level: 3, max_level: 6, diagnostics_alarm_count: 0 },
  postJson: async () => ({ update_available: api.update, available_version: "1.2.1" }),
}));

const shell = (path = "/overview") => render(<MemoryRouter initialEntries={[path]}><AppShell><p>side</p></AppShell></MemoryRouter>);
const links = (selector: string) => [...document.querySelectorAll(`${selector} a`)].map(a => [a.getAttribute("href"), a.textContent]);

afterEach(() => { cleanup(); localStorage.clear(); api.permissions = ["control", "configure", "diagnostics", "system", "users"]; api.update = false; });

describe("Udseendet Glas", () => {
  it("is off by default and leaves the classic shell as it is", () => {
    shell();
    expect(readLook()).toBe("classic");
    expect(document.documentElement.dataset.skin).toBe("command");
    expect(document.documentElement.dataset.nav).toBe("side");
    expect(document.querySelector(".fd-navbar")).not.toBeNull();
    expect(document.querySelector(".gl")).toBeNull();
  });

  it("is chosen in the appearance menu, stored, and gives the classic choices back untouched", () => {
    saveAppearance({ skin: "aurora", nav: "top", theme: "light" });
    shell();
    fireEvent.click(screen.getAllByRole("button", { name: "Udseende" })[0]);
    fireEvent.click(document.querySelector<HTMLElement>(".fd-drop [role=menuitemradio]:nth-of-type(2)")!);
    expect(localStorage.getItem("hch5-v2-look")).toBe("glass");
    expect(document.documentElement.dataset.skin).toBe("glass");
    expect(document.documentElement.dataset.nav).toBe("glass");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.querySelector(".gl")).not.toBeNull();
    act(() => saveAppearance({ theme: "dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    act(() => saveAppearance({ look: "classic" }));
    expect([readSkin(), readNav(), readTheme()]).toEqual(["aurora", "top", "light"]);
    expect(document.documentElement.dataset.skin).toBe("aurora");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.querySelector(".fd-topnav")).not.toBeNull();
    act(() => saveAppearance({ look: "glass" }));
    expect(readTheme()).toBe("dark");
  });

  it("follows a change made in another tab", () => {
    shell();
    localStorage.setItem("hch5-v2-look", "glass");
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: "hch5-v2-look", newValue: "glass" })); });
    expect(document.querySelector(".gl")).not.toBeNull();
  });

  it.each([["administrator", ["control", "configure", "diagnostics", "system", "users"]], ["bruger", []]])("has the same pages as the old menu for %s", async (_, permissions) => {
    api.permissions = permissions;
    api.update = true;
    shell();
    await waitFor(() => expect(document.querySelector(".topbar-user")).not.toBeNull());
    await waitFor(() => expect(document.querySelector(".fd-navbar .fd-count") !== null).toBe(permissions.includes("system")));
    const classic = links(".fd-navbar .sidebar-nav");
    act(() => saveAppearance({ look: "glass" }));
    expect(links(".gl .sidebar-nav")).toEqual(classic);
    expect(document.querySelector('.gl .sidebar-nav [aria-current="page"]')?.textContent?.trim()).toBe("Overblik");
  });

  it("starts with closed groups and remembers the collapsed menu and the opened groups", () => {
    localStorage.setItem("hch5-v2-look", "glass");
    shell();
    expect(document.querySelectorAll(".gl-group:not([data-closed])")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Teknik og drift" }));
    fireEvent.click(screen.getByRole("button", { name: "Fold menu sammen" }));
    cleanup();
    shell();
    expect(document.querySelector(".gl[data-rail]")).not.toBeNull();
    expect(document.body.dataset.sidebar).toBe("collapsed");
    // I den smalle bjælke vises alle punkter altid.
    expect(document.querySelector(".gl-group[data-closed]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Fold menu ud" }));
    expect(document.querySelectorAll(".gl-group:not([data-closed])")).toHaveLength(1);
    expect(localStorage.getItem("hch5-v2-sidebar")).toBe("0");
  });

  it("tells the most important thing about the plant first", () => {
    const plant = { effective_level: 4, max_level: 6, diagnostics_alarm_count: 2 };
    expect(plantStatus(plant, true, 1, true)).toMatchObject({ title: "Trin 4 af 6", text: "2 advarsler", to: "/diagnostics", tone: "bad" });
    expect(plantStatus(plant, true, 0, false).to).toBe("/overview");
    expect(plantStatus({ ...plant, diagnostics_alarm_count: 0 }, true, 1, true)).toMatchObject({ text: "Opdatering klar", to: "/updates" });
    expect(plantStatus({ ...plant, diagnostics_alarm_count: 0 }, true, 0, true).text).toBe("Ingen advarsler");
    // Uden forbindelse påstås der intet om trinnet.
    expect(plantStatus(plant, false, 0, true)).toMatchObject({ title: "Anlægget", centre: "–", text: "Venter på data" });
    expect(plantStatus(null, true, 0, true).text).toBe("Forbundet");
  });
});
