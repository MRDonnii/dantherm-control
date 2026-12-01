// @vitest-environment jsdom
import { act, render, screen, cleanup } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyAppearance, readLook, readTheme, saveAppearance } from "../lib/appearance";
import { roomAirRows } from "../lib/roomAir";
import { PearlOverview, PearlRooms } from "./PearlOverview";

const root = document.documentElement;
beforeEach(() => { localStorage.clear(); vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ samples: [] }), { status: 200, headers: { "Content-Type": "application/json" } }))); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Perle", () => {
  it("is opt-in, builds on Glas and leaves nothing behind when left again", () => {
    expect(readLook()).toBe("classic");
    saveAppearance({ look: "pearl" });
    expect(readLook()).toBe("pearl");
    expect(readTheme("pearl")).toBe("light");
    applyAppearance(root, "pearl", "command", "side", "light");
    expect([root.dataset.skin, root.dataset.variant]).toEqual(["glass", "pearl"]);
    applyAppearance(root, "glass", "command", "side", "dark");
    expect([root.dataset.skin, root.dataset.variant]).toEqual(["glass", undefined]);
    applyAppearance(root, "classic", "command", "side", "dark");
    expect([root.dataset.skin, root.dataset.nav, root.dataset.variant]).toEqual(["command", "side", undefined]);
  });
  it("keeps its own theme", () => {
    saveAppearance({ look: "pearl" }); saveAppearance({ theme: "dark" });
    expect(readTheme("pearl")).toBe("dark");
    expect(localStorage.getItem("hch5-v2-glass-theme")).toBeNull();
    expect(localStorage.getItem("hch5-v2-theme")).toBeNull();
  });
  it("shows a dash instead of an invented number", async () => {
    await act(async () => { render(<MemoryRouter><PearlOverview controller={{}} name="" live={false} stale={false} level={null} decision="Afventer" supplyPercent={null} extractPercent={null} co2={null} humidity={null} supply={null} outdoor={null} recovery={null} target="off" onSensor={() => {}}/></MemoryRouter>); });
    expect(screen.getByText("Venter på anlægget")).toBeTruthy();
    expect(screen.getAllByText("—").length).toBeGreaterThan(3);
  });
  it("uses the room's own CO2 limit", () => {
    const state = { co2_setpoint: 800, smart_rooms: { Køkken: { co2: 900, co2_limit: 1200 }, Stue: { co2: 900 } } };
    const rows = Object.fromEntries(roomAirRows(state).map(room => [room.name, room]));
    expect(rows["Køkken"].rows[0].limit).toBe(1200);
    expect(rows["Køkken"].over).toBe(false);
    expect(rows["Stue"].over).toBe(true);
    render(<PearlRooms controller={state}/>);
    expect(screen.getByText("Over grænsen")).toBeTruthy();
  });
});
