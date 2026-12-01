// @vitest-environment jsdom
import { act, render, screen, cleanup } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readLook } from "../lib/appearance";
import { roomAirRows } from "../lib/roomAir";
import { GlassOverview, GlassRooms } from "./GlassOverview";

beforeEach(() => { localStorage.clear(); vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ samples: [] }), { status: 200, headers: { "Content-Type": "application/json" } }))); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Glas: Overblik", () => {
  it("opens Glas for a browser that had chosen the short-lived Perle look", () => {
    localStorage.setItem("hch5-v2-look", "pearl");
    expect(readLook()).toBe("glass");
  });
  it("shows a dash instead of an invented number", async () => {
    await act(async () => { render(<MemoryRouter><GlassOverview controller={{}} name="" live={false} stale={false} level={null} decision="Afventer" supplyPercent={null} extractPercent={null} co2={null} humidity={null} supply={null} outdoor={null} recovery={null} target="off" onSensor={() => {}}/></MemoryRouter>); });
    expect(screen.getByText("Venter på anlægget")).toBeTruthy();
    expect(screen.getAllByText("—").length).toBeGreaterThan(3);
  });
  it("uses the room's own CO2 limit", () => {
    const state = { co2_setpoint: 800, smart_rooms: { Køkken: { co2: 900, co2_limit: 1200 }, Stue: { co2: 900 } } };
    const rows = Object.fromEntries(roomAirRows(state).map(room => [room.name, room]));
    expect(rows["Køkken"].rows[0].limit).toBe(1200);
    expect(rows["Køkken"].over).toBe(false);
    expect(rows["Stue"].over).toBe(true);
    render(<GlassRooms controller={state}/>);
    expect(screen.getByText("Over grænsen")).toBeTruthy();
  });
});
