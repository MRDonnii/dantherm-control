// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  NAV_VIEWS,
  legacyRoute,
  normalizeTab,
  parseHash,
  resolveRoute,
  routeRoleGated,
  routeToHash,
  viewTabs,
  visibleViews,
} from "../src/nav.ts";

const all = { afterheat: true, role: "admin", authEnabled: true };
const noAfterheat = { afterheat: false, role: "admin", authEnabled: true };
const ids = ctx => visibleViews(ctx).map(v => v.id);
const tabIds = (view, ctx) => viewTabs(view, ctx).map(t => t.id);

test("menuen: otte sider i to grupper", () => {
  assert.deepEqual(NAV_VIEWS.map(v => v.id), [
    "overview", "history", "schedule", "comfort", "messages", "access", "setup", "system",
  ]);
  assert.deepEqual(NAV_VIEWS.filter(v => v.group === "admin").map(v => v.id), ["access", "setup", "system"]);
  assert.deepEqual(NAV_VIEWS.filter(v => v.dock).map(v => v.id), ["overview", "history", "schedule", "comfort", "messages"]);
});

test("gamle bogmærker lander det rigtige sted (og adressen skiftes)", () => {
  const cases = [
    ["#/settings", "#/comfort"],
    ["#/settings?tab=comfort", "#/comfort"],
    ["#/settings?tab=rooms", "#/setup?tab=rooms"],
    ["#/settings?tab=balancing", "#/setup?tab=balance"],
    ["#/settings?tab=account", "#/access?tab=login"],
    ["#/settings?tab=noget", "#/comfort"],
    ["#/technique", "#/setup"],
    ["#/technique?tab=afterheat", "#/setup?tab=afterheat"],
    ["#/technique?tab=hardware", "#/setup?tab=equipment"],
    ["#/technique?tab=diagnostics", "#/messages?tab=alarms"],
    ["#/system?tab=access", "#/access?tab=keys"],
    ["#/system?tab=pi", "#/system?tab=health"],
  ];
  for (const [from, to] of cases) {
    assert.equal(resolveRoute(from, all).replaceWith, to, from);
  }
  assert.deepEqual(resolveRoute("#/settings", all).route, { view: "comfort", tab: undefined });
  assert.deepEqual(resolveRoute("#/technique", all).route, { view: "setup", tab: "equipment" });
  assert.deepEqual(resolveRoute("#/technique?tab=diagnostics", all).route, { view: "messages", tab: "alarms" });
});

test("gyldige adresser bliver stående", () => {
  for (const hash of ["", "#", "#/", "#/schedule", "#/history", "#/comfort", "#/messages?tab=push", "#/system", "#/system?tab=updates", "#/setup?tab=balance"]) {
    assert.equal(resolveRoute(hash, all).replaceWith, null, hash);
  }
  assert.deepEqual(resolveRoute("#/schedule", all).route, { view: "schedule", tab: undefined });
  assert.deepEqual(resolveRoute("", all).route, { view: "overview", tab: undefined });
  assert.equal(legacyRoute("schedule"), null);
  assert.equal(legacyRoute("system", "health"), null);
});

test("ukendt fane falder tilbage til sidens standardfane", () => {
  assert.equal(normalizeTab("messages", "noget", all), "alarms");
  assert.equal(normalizeTab("messages", undefined, all), "alarms");
  assert.equal(normalizeTab("access", undefined, all), "remote");
  assert.equal(normalizeTab("setup", undefined, all), "equipment");
  assert.equal(normalizeTab("system", "pi", all), "health");
  assert.equal(normalizeTab("comfort", "x", all), undefined);
  const r = resolveRoute("#/messages?tab=noget", all);
  assert.deepEqual(r.route, { view: "messages", tab: "alarms" });
  assert.equal(r.replaceWith, "#/messages?tab=alarms");
  assert.equal(resolveRoute("#/ukendt", all).replaceWith, "");
  assert.equal(resolveRoute("#/comfort?tab=x", all).replaceWith, "#/comfort");
});

test("uden eftervarme forsvinder fanen Eftervarme & ventil", () => {
  assert.deepEqual(tabIds("setup", noAfterheat), ["equipment", "balance", "rooms"]);
  assert.deepEqual(tabIds("setup", all), ["equipment", "afterheat", "balance", "rooms"]);
  assert.deepEqual(resolveRoute("#/technique?tab=afterheat", noAfterheat), {
    route: { view: "setup", tab: "equipment" },
    replaceWith: "#/setup?tab=equipment",
  });
});

test("roller: en almindelig bruger ser ikke Opsætning og System", () => {
  const user = { afterheat: true, role: "user", authEnabled: true };
  const tech = { afterheat: true, role: "technician", authEnabled: true };
  assert.deepEqual(ids(user), ["overview", "history", "schedule", "comfort", "messages", "access"]);
  assert.deepEqual(ids(tech), NAV_VIEWS.map(v => v.id));
  assert.deepEqual(ids(all), NAV_VIEWS.map(v => v.id));
  assert.deepEqual(tabIds("access", user), ["login"]);
  assert.deepEqual(tabIds("access", tech), ["login", "keys"]);
  assert.deepEqual(tabIds("access", all), ["remote", "login", "users", "keys"]);
  assert.deepEqual(tabIds("messages", user), ["alarms", "push"]);
  assert.deepEqual(tabIds("messages", tech), ["alarms", "push", "mail"]);
  assert.equal(normalizeTab("access", undefined, user), "login");
  assert.equal(normalizeTab("access", undefined, tech), "login");
  assert.deepEqual(resolveRoute("#/setup?tab=rooms", user), { route: { view: "overview", tab: undefined }, replaceWith: "" });
  assert.equal(resolveRoute("#/settings?tab=rooms", user).replaceWith, "");
  assert.equal(resolveRoute("#/access?tab=users", tech).replaceWith, "#/access?tab=login");
});

test("roller: uden login eller med ukendt rolle vises alt", () => {
  const everything = NAV_VIEWS.map(v => v.id);
  assert.deepEqual(ids({ afterheat: true, role: "user", authEnabled: false }), everything);
  assert.deepEqual(ids({ afterheat: true, role: null, authEnabled: true }), everything);
  assert.deepEqual(ids({ afterheat: true }), everything);
  assert.deepEqual(ids({ afterheat: true, role: "gæst", authEnabled: true }), everything);
  assert.deepEqual(tabIds("access", { afterheat: true }), ["remote", "login", "users", "keys"]);
});

test("adresser bygges og læses ens", () => {
  assert.equal(routeToHash({ view: "overview" }), "");
  assert.equal(routeToHash({ view: "overview", tab: "x" }), "#/overview?tab=x");
  assert.equal(routeToHash({ view: "access", tab: "login" }), "#/access?tab=login");
  assert.deepEqual(parseHash("#/access?tab=login"), { view: "access", tab: "login" });
  assert.deepEqual(parseHash("#/comfort"), { view: "comfort", tab: undefined });
  assert.deepEqual(parseHash(""), { view: "", tab: undefined });
});

test("sider og faner med rollekrav venter på rollen", () => {
  for (const view of ["setup", "system"]) assert.equal(routeRoleGated({ view }), true, view);
  assert.equal(routeRoleGated({ view: "access", tab: "remote" }), true);
  assert.equal(routeRoleGated({ view: "access", tab: "users" }), true);
  assert.equal(routeRoleGated({ view: "access", tab: "keys" }), true);
  assert.equal(routeRoleGated({ view: "access", tab: "login" }), false);
  assert.equal(routeRoleGated({ view: "messages", tab: "mail" }), true);
  assert.equal(routeRoleGated({ view: "messages", tab: "alarms" }), false);
  for (const view of ["overview", "history", "schedule", "comfort"]) assert.equal(routeRoleGated({ view }), false, view);
  // Før rollen kendes, ændres adressen ikke: en administrator med bogmærke beholder sin side.
  assert.equal(resolveRoute("#/access?tab=remote", { afterheat: true }).replaceWith, null);
  assert.deepEqual(resolveRoute("#/access", { afterheat: true }).route, { view: "access", tab: "remote" });
});
