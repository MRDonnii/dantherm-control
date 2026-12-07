import { useCallback, useEffect, useMemo, useState } from "react";
import { DoorOpen, Plus, RotateCcw, Save, Trash2, Wand2 } from "lucide-react";
import { fetchJson, postJson } from "../api";
import type { Dict } from "../types";

const SENSOR_KINDS = ["temperature", "humidity", "co2", "pm25"] as const;
type SensorKind = (typeof SENSOR_KINDS)[number];

const DEFAULT_ROOM_TYPES: { id: string; label: string }[] = [
  { id: "normal", label: "Normalt rum" },
  { id: "bedroom", label: "Soverum" },
  { id: "bathroom", label: "Badeværelse" },
  { id: "kitchen", label: "Køkken" },
  { id: "source", label: "Kilde (brændeovn)" },
  { id: "outdoor", label: "Ude" },
  { id: "extract", label: "Kun kanalmåling (udsugning)" },
  { id: "excluded", label: "Ikke ventileret" },
];

const PRIORITIES = ["auto", "low", "normal", "high", "critical"] as const;
const PRIORITY_LABELS: Record<string, string> = {
  auto: "Auto",
  low: "Lav",
  normal: "Normal",
  high: "Høj",
  critical: "Kritisk",
};

const KIND_LABELS: Record<SensorKind, string> = {
  temperature: "Temperatur",
  humidity: "Fugt (RH)",
  co2: "CO₂",
  pm25: "PM2.5",
};

const INDOOR_TYPES = new Set(["normal", "bedroom", "bathroom", "kitchen"]);
const WEATHER_AREA_ID = "_weather";
const MAX_ROOMS = 32;
const CO2_LIMIT_MIN = 600;
const CO2_LIMIT_MAX = 2000;

export interface CatalogSensor {
  entity_id: string;
  name: string;
  kind: SensorKind;
  unit?: string;
}

export interface CatalogArea {
  area_id: string;
  area_name: string;
  sensors: CatalogSensor[];
}

export interface RoomSetupItem {
  id: string;
  name: string;
  area_id: string | null;
  area_name?: string | null;
  type: string;
  priority: string;
  control: boolean;
  enabled: boolean;
  unit_sensor: boolean;
  sensors: Record<SensorKind, string | null>;
  rh_setpoint?: number;
  rh_hysteresis?: number;
  max_level?: number;
  co2_limit?: number;
}

interface RoomsApiResponse {
  rooms?: RoomSetupItem[];
  catalog?: CatalogArea[] | null;
  room_types?: { id: string; label: string }[];
  max_rooms?: number;
}

export interface RoomsEditorPanelProps {
  csrf?: string | null;
  onUpdated: (c?: Dict) => void;
}

function slug(text: string): string {
  const folded = text
    .trim()
    .toLowerCase()
    .replace(/æ/g, "ae")
    .replace(/ø/g, "oe")
    .replace(/å/g, "aa")
    .replace(/ü/g, "u")
    .replace(/ö/g, "o")
    .replace(/ä/g, "a")
    .replace(/é/g, "e");
  return (folded.replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "rum").slice(0, 40);
}

function uniqueId(base: string, taken: Set<string>): string {
  let id = base;
  for (let n = 2; taken.has(id); n += 1) {
    id = `${base.slice(0, 36)}_${n}`;
  }
  return id;
}

function guessRoomType(name: string): string {
  const folded = name.toLocaleLowerCase("da");
  const words = folded.split(/[^a-z0-9æøå]+/);
  if (folded.includes("garage") || folded.includes("carport")) return "excluded";
  if (["brændeovn", "pejs", "stove", "fireplace"].some(m => folded.includes(m))) return "source";
  if (folded.includes("udsug") || folded.includes("extract")) return "extract";
  if (
    words.some(w => ["ude", "udenfor", "udeluft", "outdoor", "outside", "have", "terrasse", "terrassen"].includes(w)) ||
    folded.startsWith("udeluft") ||
    ["indkørsel", "indkorsel", "driveway", "altan", "balkon", "balcony"].some(m => folded.includes(m))
  ) {
    return "outdoor";
  }
  if (["bad", "bath", "brus", "shower", "toilet"].some(m => folded.includes(m)) || words.includes("wc")) {
    return "bathroom";
  }
  if (folded.includes("køkken") || folded.includes("kokken") || folded.includes("kitchen")) return "kitchen";
  if (folded.includes("sove") || folded.includes("bedroom")) return "bedroom";
  return "normal";
}

function emptySensors(): Record<SensorKind, string | null> {
  return { temperature: null, humidity: null, co2: null, pm25: null };
}

function autoSensors(area: CatalogArea | undefined): Record<SensorKind, string | null> {
  const result = emptySensors();
  if (!area) return result;
  for (const kind of SENSOR_KINDS) {
    result[kind] = area.sensors.find(s => s.kind === kind)?.entity_id ?? null;
  }
  return result;
}

function normalizeRoom(raw: RoomSetupItem): RoomSetupItem {
  return {
    id: raw.id || slug(raw.name || "rum"),
    name: raw.name ?? "",
    area_id: raw.area_id ?? null,
    area_name: raw.area_name ?? null,
    type: raw.type || "normal",
    priority: raw.priority || "auto",
    control: raw.control !== false,
    enabled: raw.enabled !== false,
    unit_sensor: raw.unit_sensor === true,
    sensors: {
      temperature: raw.sensors?.temperature ?? null,
      humidity: raw.sensors?.humidity ?? null,
      co2: raw.sensors?.co2 ?? null,
      pm25: raw.sensors?.pm25 ?? null,
    },
    ...(raw.rh_setpoint !== undefined ? { rh_setpoint: raw.rh_setpoint } : {}),
    ...(raw.rh_hysteresis !== undefined ? { rh_hysteresis: raw.rh_hysteresis } : {}),
    ...(raw.max_level !== undefined ? { max_level: raw.max_level } : {}),
    ...(raw.co2_limit !== undefined ? { co2_limit: raw.co2_limit } : {}),
  };
}

function createBlankRoom(existing: RoomSetupItem[]): RoomSetupItem {
  const base = "Nyt rum";
  let label = base;
  const takenNames = new Set(existing.map(r => r.name.trim().toLocaleLowerCase("da")));
  for (let n = 2; takenNames.has(label.toLocaleLowerCase("da")); n += 1) {
    label = `${base} ${n}`;
  }
  return {
    id: uniqueId(slug(label), new Set(existing.map(r => r.id))),
    name: label,
    area_id: null,
    area_name: null,
    type: "normal",
    priority: "auto",
    control: true,
    enabled: true,
    unit_sensor: false,
    sensors: emptySensors(),
  };
}

function parseOptionalNumber(text: string): number | undefined {
  const trimmed = text.trim().replace(",", ".");
  if (!trimmed) return undefined;
  const value = Number(trimmed);
  return Number.isFinite(value) ? value : undefined;
}

function toRoomsPayload(rooms: RoomSetupItem[]): RoomSetupItem[] {
  return rooms.map(room => {
    const clean: RoomSetupItem = {
      ...room,
      name: room.name.trim(),
      sensors: {
        temperature: room.sensors.temperature || null,
        humidity: room.sensors.humidity || null,
        co2: room.sensors.co2 || null,
        pm25: room.sensors.pm25 || null,
      },
    };
    for (const key of ["rh_setpoint", "rh_hysteresis", "max_level", "co2_limit"] as const) {
      const val = clean[key];
      if (val === undefined || val === null || Number.isNaN(val)) {
        delete clean[key];
      }
    }
    if (!INDOOR_TYPES.has(clean.type)) {
      delete clean.co2_limit;
    }
    if (clean.type !== "bathroom") {
      delete clean.rh_setpoint;
      delete clean.rh_hysteresis;
      delete clean.max_level;
    }
    return clean;
  });
}

function validateRooms(rooms: RoomSetupItem[], maxRooms: number): string[] {
  const problems: string[] = [];
  const nameCounts = new Map<string, number>();
  for (const room of rooms) {
    const trimmed = room.name.trim();
    if (!trimmed) {
      problems.push("Alle rum skal have et navn.");
    }
    const key = trimmed.toLocaleLowerCase("da");
    if (key) nameCounts.set(key, (nameCounts.get(key) ?? 0) + 1);
    if (
      room.co2_limit !== undefined &&
      room.co2_limit !== null &&
      !(Number.isInteger(room.co2_limit) && room.co2_limit >= CO2_LIMIT_MIN && room.co2_limit <= CO2_LIMIT_MAX)
    ) {
      problems.push(`${trimmed || "Et rum"}: CO₂-grænse skal være et helt tal fra ${CO2_LIMIT_MIN} til ${CO2_LIMIT_MAX} ppm.`);
    }
  }
  for (const [key, count] of nameCounts) {
    if (count > 1) {
      const display = rooms.find(r => r.name.trim().toLocaleLowerCase("da") === key)?.name.trim() ?? key;
      problems.push(`Navnet "${display}" bruges af flere rum.`);
    }
  }
  if (rooms.filter(r => r.unit_sensor).length > 1) {
    problems.push("Anlæggets egen føler kan kun sidde i ét rum.");
  }
  if (rooms.length > maxRooms) {
    problems.push(`Højst ${maxRooms} rum understøttes.`);
  }
  return [...new Set(problems)];
}

function groupSensorsForKind(catalog: CatalogArea[], kind: SensorKind, areaId: string | null, isOutdoor: boolean) {
  const groups = catalog
    .map(area => ({
      id: area.area_id,
      label: area.area_name,
      sensors: area.sensors.filter(s => s.kind === kind),
    }))
    .filter(g => g.sensors.length > 0);
  const rank = (id: string) => {
    if (isOutdoor && id === WEATHER_AREA_ID) return 0;
    if (id === areaId) return 1;
    if (!isOutdoor && id === WEATHER_AREA_ID) return 3;
    return 2;
  };
  groups.sort((a, b) => rank(a.id) - rank(b.id) || a.label.localeCompare(b.label, "da"));
  return groups;
}

export function RoomsEditorPanel({ csrf, onUpdated }: RoomsEditorPanelProps) {
  const [rooms, setRooms] = useState<RoomSetupItem[]>([]);
  const [savedSnapshot, setSavedSnapshot] = useState<string>("[]");
  const [catalog, setCatalog] = useState<CatalogArea[]>([]);
  const [roomTypes, setRoomTypes] = useState<{ id: string; label: string }[]>(DEFAULT_ROOM_TYPES);
  const [maxRooms, setMaxRooms] = useState<number>(MAX_ROOMS);
  const [loading, setLoading] = useState<boolean>(true);
  const [saving, setSaving] = useState<boolean>(false);
  const [error, setError] = useState<string>("");
  const [notice, setNotice] = useState<string>("");

  const loadRooms = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await fetchJson<RoomsApiResponse>("/api/controller/rooms");
      const list = Array.isArray(data.rooms) ? data.rooms.map(normalizeRoom) : [];
      setRooms(list);
      setSavedSnapshot(JSON.stringify(list));
      setCatalog(Array.isArray(data.catalog) ? data.catalog : []);
      if (Array.isArray(data.room_types) && data.room_types.length > 0) {
        setRoomTypes(data.room_types);
      }
      if (typeof data.max_rooms === "number" && data.max_rooms > 0) {
        setMaxRooms(data.max_rooms);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke hente rum fra controlleren.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadRooms();
  }, [loadRooms]);

  const dirty = useMemo(() => JSON.stringify(rooms) !== savedSnapshot, [rooms, savedSnapshot]);
  const problems = useMemo(() => validateRooms(rooms, maxRooms), [rooms, maxRooms]);

  const counts = useMemo(() => {
    const control = rooms.filter(r => INDOOR_TYPES.has(r.type) && r.control).length;
    const viewOnly = rooms.filter(r => r.type !== "excluded" && (!INDOOR_TYPES.has(r.type) || !r.control)).length;
    const excluded = rooms.filter(r => r.type === "excluded").length;
    return { control, viewOnly, excluded };
  }, [rooms]);

  const updateRoom = (index: number, patch: Partial<RoomSetupItem>) => {
    setRooms(prev => prev.map((r, i) => (i === index ? { ...r, ...patch } : r)));
  };

  const handleTypeChange = (index: number, nextType: string) => {
    setRooms(prev =>
      prev.map((r, i) => {
        if (i !== index) return r;
        const nextIndoor = INDOOR_TYPES.has(nextType);
        const wasIndoor = INDOOR_TYPES.has(r.type);
        const updated: RoomSetupItem = {
          ...r,
          type: nextType,
          control: nextIndoor ? (wasIndoor ? r.control : true) : false,
        };
        if (!nextIndoor) {
          updated.unit_sensor = false;
          delete updated.co2_limit;
        }
        if (nextType !== "bathroom") {
          delete updated.rh_setpoint;
          delete updated.rh_hysteresis;
          delete updated.max_level;
        }
        return updated;
      }),
    );
  };

  const handleAreaChange = (index: number, areaId: string) => {
    const area = catalog.find(a => a.area_id === areaId);
    setRooms(prev =>
      prev.map((r, i) =>
        i === index
          ? {
              ...r,
              area_id: area?.area_id ?? null,
              area_name: area?.area_name ?? null,
              sensors: area ? autoSensors(area) : r.sensors,
            }
          : r,
      ),
    );
  };

  const handleUnitSensorToggle = (index: number, checked: boolean) => {
    setRooms(prev =>
      prev.map((r, i) => ({
        ...r,
        unit_sensor: i === index ? checked : checked ? false : r.unit_sensor,
      })),
    );
  };

  const handleAddAllFromHa = () => {
    const next = [...rooms];
    const added: string[] = [];
    const usedAreas = new Set(next.map(r => r.area_id).filter(Boolean));
    const usedNames = new Set(next.map(r => r.name.trim().toLocaleLowerCase("da")));
    const takenIds = new Set(next.map(r => r.id));

    for (const area of catalog) {
      if (next.length >= maxRooms) break;
      if (area.area_id === WEATHER_AREA_ID) continue;
      const hasClimate = area.sensors.some(s => s.kind === "temperature" || s.kind === "humidity");
      if (!hasClimate) continue;
      if (usedAreas.has(area.area_id) || usedNames.has(area.area_name.trim().toLocaleLowerCase("da"))) continue;

      const type = guessRoomType(area.area_name);
      const id = uniqueId(slug(area.area_name), takenIds);
      takenIds.add(id);
      usedAreas.add(area.area_id);
      usedNames.add(area.area_name.trim().toLocaleLowerCase("da"));
      next.push({
        id,
        name: area.area_name,
        area_id: area.area_id,
        area_name: area.area_name,
        type,
        priority: "auto",
        control: INDOOR_TYPES.has(type),
        enabled: true,
        unit_sensor: false,
        sensors: autoSensors(area),
      });
      added.push(area.area_name);
    }

    if (!next.some(r => r.unit_sensor)) {
      const dining = next.find(
        r => INDOOR_TYPES.has(r.type) && /spisestue/i.test(`${r.area_id ?? ""} ${r.name}`),
      );
      if (dining) dining.unit_sensor = true;
    }

    setRooms(next);
    setNotice(
      added.length > 0
        ? `Tilføjet ${added.length} rum fra Home Assistant (${added.join(", ")}). Tryk Gem for at aktivere.`
        : "Alle relevante områder fra Home Assistant er allerede tilføjet.",
    );
  };

  const handleAddBlank = () => {
    setRooms(prev => (prev.length >= maxRooms ? prev : [...prev, createBlankRoom(prev)]));
    setNotice("");
  };

  const handleDeleteRoom = (index: number) => {
    setRooms(prev => prev.filter((_, i) => i !== index));
  };

  const handleCancel = () => {
    setRooms(JSON.parse(savedSnapshot) as RoomSetupItem[]);
    setError("");
    setNotice("");
  };

  const handleSave = async () => {
    if (problems.length > 0) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const roomsPayload = toRoomsPayload(rooms);
      const res = await postJson<Dict>("/api/controller/config", { room_setup: roomsPayload }, csrf);
      const nextController =
        res && typeof res === "object" && "controller" in res && res.controller && typeof res.controller === "object"
          ? (res.controller as Dict)
          : res;
      onUpdated(nextController);
      const refreshed = await fetchJson<RoomsApiResponse>("/api/controller/rooms");
      const list = Array.isArray(refreshed.rooms) ? refreshed.rooms.map(normalizeRoom) : roomsPayload;
      setRooms(list);
      setSavedSnapshot(JSON.stringify(list));
      setNotice("Rumopsætningen er gemt.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke gemme rumopsætningen.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="panel-stack">
      <article className="s-card">
        <div className="s-card-head">
          <div>
            <h3>Rum &amp; Home Assistant-følere</h3>
            <p>Vælg hvilke rum og sensorer fra Home Assistant der styrer eller vises i anlægget.</p>
          </div>
          <span className="chip">
            {rooms.length > 0
              ? `${counts.control} styrer · ${counts.viewOnly} kun visning · ${counts.excluded} ignoreres`
              : "Ingen rum sat op"}
          </span>
        </div>

        <div className="panel-toolbar">
          <button
            type="button"
            className="btn-primary"
            disabled={loading || catalog.length === 0 || rooms.length >= maxRooms}
            onClick={handleAddAllFromHa}
          >
            <Wand2 size={15} /> Tilføj alle rum fra HA
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={loading || rooms.length >= maxRooms}
            onClick={handleAddBlank}
          >
            <Plus size={15} /> Tilføj rum
          </button>
          <button type="button" className="btn-ghost" disabled={loading || saving} onClick={() => void loadRooms()}>
            <RotateCcw size={14} /> Genindlæs
          </button>
          <div className="panel-toolbar-meta">
            <span className="chip">
              Katalog: <strong>{catalog.length}</strong> områder
            </span>
          </div>
        </div>

        {error && (
          <div className="panel-alert is-error" role="alert">
            {error}
          </div>
        )}
        {notice && !error && (
          <div className="panel-alert is-ok" role="status">
            {notice}
          </div>
        )}
        {!loading && catalog.length === 0 && (
          <div className="panel-alert is-warn" role="status">
            <DoorOpen size={16} />
            <span>
              Home Assistant har endnu ikke sendt et områdekatalog. Du kan stadig oprette rum manuelt eller vente til integrationen synkroniserer.
            </span>
          </div>
        )}
      </article>

      {loading ? (
        <article className="s-card">
          <span className="inline-notice">Henter rumopsætning…</span>
        </article>
      ) : rooms.length === 0 ? (
        <article className="s-card">
          <div className="s-card-head">
            <div>
              <h3>Ingen rum endnu</h3>
              <p>Tryk &quot;Tilføj alle rum fra HA&quot; eller &quot;Tilføj rum&quot; for at oprette dit første rum.</p>
            </div>
          </div>
        </article>
      ) : (
        <div className="rooms-editor-list">
          {rooms.map((room, index) => {
            const isIndoor = INDOOR_TYPES.has(room.type);
            const isExcluded = room.type === "excluded";
            const typeOptions = roomTypes.some(t => t.id === room.type)
              ? roomTypes
              : [...roomTypes, { id: room.type, label: room.type }];

            return (
              <article
                key={`${room.id}-${index}`}
                className={`s-card room-editor-card${isExcluded || !room.control ? " is-excluded" : ""}`}
              >
                <div className="room-editor-head">
                  <input
                    type="text"
                    className="room-editor-name"
                    aria-label="Rummets navn"
                    maxLength={64}
                    value={room.name}
                    placeholder="Rumnavn"
                    onChange={e => updateRoom(index, { name: e.target.value })}
                  />
                  <label className="room-control-pill">
                    <input
                      type="checkbox"
                      checked={isIndoor && room.control}
                      disabled={!isIndoor}
                      onChange={e => updateRoom(index, { control: e.target.checked })}
                    />
                    <span>
                      {!isIndoor ? (isExcluded ? "Ignoreres" : "Kun visning") : room.control ? "Styrer ventilation" : "Kun visning"}
                    </span>
                  </label>
                  <button
                    type="button"
                    className="btn-danger-outline"
                    aria-label={`Slet ${room.name || "rum"}`}
                    onClick={() => handleDeleteRoom(index)}
                  >
                    <Trash2 size={14} /> Slet
                  </button>
                </div>

                <div className="room-editor-fields">
                  <div className="field">
                    <label htmlFor={`room-type-${index}`}>Rumtype</label>
                    <select
                      id={`room-type-${index}`}
                      value={room.type}
                      onChange={e => handleTypeChange(index, e.target.value)}
                    >
                      {typeOptions.map(opt => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="field">
                    <label htmlFor={`room-prio-${index}`}>Prioritet</label>
                    <select
                      id={`room-prio-${index}`}
                      value={room.priority}
                      disabled={!isIndoor}
                      onChange={e => updateRoom(index, { priority: e.target.value })}
                    >
                      {PRIORITIES.map(p => (
                        <option key={p} value={p}>
                          {PRIORITY_LABELS[p] ?? p}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="field">
                    <label htmlFor={`room-area-${index}`}>HA-område</label>
                    <select
                      id={`room-area-${index}`}
                      value={room.area_id ?? ""}
                      onChange={e => handleAreaChange(index, e.target.value)}
                    >
                      <option value="">Intet område</option>
                      {room.area_id && !catalog.some(a => a.area_id === room.area_id) && (
                        <option value={room.area_id}>{room.area_name || room.area_id}</option>
                      )}
                      {catalog.map(area => (
                        <option key={area.area_id} value={area.area_id}>
                          {area.area_name}
                        </option>
                      ))}
                    </select>
                  </div>

                  {!isExcluded &&
                    SENSOR_KINDS.map(kind => {
                      const current = room.sensors[kind] ?? "";
                      const groups = groupSensorsForKind(catalog, kind, room.area_id, room.type === "outdoor");
                      const knownInCatalog =
                        !current || groups.some(group => group.sensors.some(sensor => sensor.entity_id === current));
                      return (
                        <div className="field" key={kind}>
                          <label htmlFor={`room-${index}-${kind}`}>{KIND_LABELS[kind]}</label>
                          <select
                            id={`room-${index}-${kind}`}
                            value={current}
                            onChange={e =>
                              updateRoom(index, {
                                sensors: { ...room.sensors, [kind]: e.target.value || null },
                              })
                            }
                          >
                            <option value="">Ingen</option>
                            {!knownInCatalog && (
                              <option value={current}>{current} (ikke i kataloget)</option>
                            )}
                            {groups.map(group => (
                              <optgroup key={group.label} label={group.label}>
                                {group.sensors.map(sensor => (
                                  <option key={sensor.entity_id} value={sensor.entity_id}>
                                    {sensor.name}
                                  </option>
                                ))}
                              </optgroup>
                            ))}
                          </select>
                        </div>
                      );
                    })}

                  {isIndoor && (
                    <div className="field">
                      <label htmlFor={`room-co2-${index}`}>CO₂-grænse (ppm)</label>
                      <input
                        id={`room-co2-${index}`}
                        type="number"
                        min={CO2_LIMIT_MIN}
                        max={CO2_LIMIT_MAX}
                        step={50}
                        placeholder="Husets standard"
                        value={room.co2_limit ?? ""}
                        onChange={e => updateRoom(index, { co2_limit: parseOptionalNumber(e.target.value) })}
                      />
                    </div>
                  )}

                  {room.type === "bathroom" && (
                    <>
                      <div className="field">
                        <label htmlFor={`room-rh-${index}`}>Fugt start (%)</label>
                        <input
                          id={`room-rh-${index}`}
                          type="number"
                          min={35}
                          max={90}
                          step={1}
                          placeholder="Standard"
                          value={room.rh_setpoint ?? ""}
                          onChange={e => updateRoom(index, { rh_setpoint: parseOptionalNumber(e.target.value) })}
                        />
                      </div>
                      <div className="field">
                        <label htmlFor={`room-hyst-${index}`}>Hysterese (%)</label>
                        <input
                          id={`room-hyst-${index}`}
                          type="number"
                          min={1}
                          max={20}
                          step={0.5}
                          placeholder="Standard"
                          value={room.rh_hysteresis ?? ""}
                          onChange={e => updateRoom(index, { rh_hysteresis: parseOptionalNumber(e.target.value) })}
                        />
                      </div>
                    </>
                  )}
                </div>

                {isIndoor && (
                  <label className="switch-row">
                    <span>Anlæggets egen rumføler (T5 / RH) sidder i dette rum</span>
                    <input
                      type="checkbox"
                      checked={room.unit_sensor}
                      onChange={e => handleUnitSensorToggle(index, e.target.checked)}
                    />
                  </label>
                )}

                <div className="room-editor-foot">
                  <span>ID: {room.id}</span>
                  <span>
                    {SENSOR_KINDS.filter(k => Boolean(room.sensors[k])).length} / {SENSOR_KINDS.length} følere valgt
                  </span>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {problems.length > 0 && (
        <div className="panel-alert is-error" role="alert">
          <div>
            {problems.map(problem => (
              <div key={problem}>{problem}</div>
            ))}
          </div>
        </div>
      )}

      {dirty && (
        <div className="save-bar" role="region" aria-label="Ikke-gemte rumændringer">
          <div className="save-bar-info">
            <strong>Du har ugemte ændringer i rumopsætningen</strong>
            <span>Gem for at sende den opdaterede rumliste til controlleren.</span>
          </div>
          <div className="save-bar-actions">
            <button type="button" className="btn-secondary" disabled={saving} onClick={handleCancel}>
              <RotateCcw size={14} /> Fortryd
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={saving || problems.length > 0}
              onClick={() => void handleSave()}
            >
              <Save size={14} /> {saving ? "Gemmer…" : "Gem rum"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
